"""Compare the live release to the durable ledger and checkpoint each received batch."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from manifest import HOST, KEY, MANIFEST, ORIGIN, digest, validate

ENDPOINT = "https://api.indexnow.org/indexnow"
KEY_URL = f"{ORIGIN}/{KEY}.txt"
REF = "refs/heads/indexnow-state"
BATCH = 1000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, data=None):
    headers = {"User-Agent": "qingtoolbox-indexnow/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    else:
        headers["Cache-Control"] = "no-cache"
    req = Request(url, data=data, headers=headers)
    with build_opener(NoRedirect()).open(req, timeout=25) as response:
        return response.status, response.read()


def production_pages(expected, get=request, pause=time.sleep):
    # A stale CDN response or an old Actions retry must never roll the ledger back.
    for delay in (0, 3, 9, 18):
        pause(delay)
        try:
            query = f"?release={expected}&check={time.time_ns()}"
            status, raw = get(f"{ORIGIN}/{MANIFEST}{query}")
            if status != 200 or digest(raw) != expected:
                raise ValueError("Production manifest differs from this deployment")
            status, key = get(KEY_URL + query)
            if status != 200 or key.decode("utf-8").strip() != KEY:
                raise ValueError("Production key body mismatch")
            return validate(json.loads(raw))
        except (OSError, HTTPException, ValueError) as error:
            last_error = error
    raise RuntimeError(f"Production verification failed: {last_error}")


def fresh_state(pages):
    return {"version": 1, "host": HOST, "pages": pages.copy(), "retryAfter": 0}


def load_state(path):
    state = json.loads(path.read_bytes())
    if state["version"] != 1 or state["host"] != HOST:
        raise ValueError("Unexpected ledger schema or host")
    validate(state["pages"])
    if type(state["retryAfter"]) is not int or state["retryAfter"] < 0:
        raise ValueError("Invalid retry deadline")
    return state


def changes(old, new):
    result = []
    for url in sorted(old.keys() | new.keys()):
        if old.get(url) == new.get(url):
            continue
        kind = "deleted" if url not in new else "added" if url not in old else "modified"
        result.append({"url": url, "kind": kind})
    return result


def retry_deadline(value, now):
    if not value:
        return 0
    try:
        return int(now) + max(0, int(value))
    except ValueError:
        try:
            return int(parsedate_to_datetime(value).timestamp())
        except (TypeError, ValueError, OverflowError):
            return 0


def summary(message):
    print(message, flush=True)
    if filename := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(filename, "a", encoding="utf-8") as stream:
            print(message + "\n", file=stream)


def sync(pages, state, save, post=request, batch_size=BATCH, clock=time.time):
    if state is None:
        save(fresh_state(pages), {"result": "baseline", "count": len(pages)})
        summary(f"IndexNow baseline: {len(pages)} canonical URLs, 0 submissions.")
        return
    delta = changes(state["pages"], pages)
    if not delta:
        summary("IndexNow: 0 changed URLs, 0 submissions.")
        return
    if state["retryAfter"] > clock():
        raise RuntimeError(f"IndexNow deferred until Unix time {state['retryAfter']}")
    for start in range(0, len(delta), batch_size):
        batch = delta[start:start + batch_size]
        payload = {"host": HOST, "key": KEY, "keyLocation": KEY_URL,
                   "urlList": [item["url"] for item in batch]}
        event = {"changes": batch}
        try:
            status, _ = post(ENDPOINT, json.dumps(payload).encode())
            if status not in (200, 202):
                raise ValueError(f"Unexpected IndexNow HTTP {status}")
        except (OSError, HTTPException, ValueError) as error:
            event.update(result="failed", error=str(error))
            if isinstance(error, HTTPError):
                event["http"] = error.code
                state["retryAfter"] = max(0, retry_deadline(error.headers.get("Retry-After"), clock()))
            save(state, event)
            raise
        for item in batch:
            url = item["url"]
            if url in pages:
                state["pages"][url] = pages[url]
            else:
                del state["pages"][url]
        state["retryAfter"] = 0
        result = "received" if status == 200 else "key_validation_pending"
        save(state, dict(event, result=result, http=status))
        summary(f"IndexNow HTTP {status}: {len(batch)} URLs ({result}).")


def checkpoint(directory, state, event):
    record = {**event, "utc": datetime.now(timezone.utc).isoformat(),
              "deploySha": os.environ["GITHUB_SHA"], "run": os.environ["GITHUB_RUN_ID"],
              "attempt": os.environ["GITHUB_RUN_ATTEMPT"]}
    ledger = directory / "state.json"
    ledger.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    with (directory / "submissions.jsonl").open("a", encoding="utf-8") as stream:
        print(json.dumps(record, sort_keys=True), file=stream)
    def git(*args):
        return subprocess.check_output(["git", "-C", directory, *args], text=True).strip()
    git("add", "--", "state.json", "submissions.jsonl")
    git("commit", "-qm", f"IndexNow {record['result']} (run {record['run']})")
    # Use checkout's authenticated primary worktree. Never force push or update main.
    subprocess.run(["git", "push", "origin", f"{git('rev-parse', 'HEAD')}:{REF}"], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("expected")
    parser.add_argument("--initialize", action="store_true")
    args = parser.parse_args()
    state = None if args.initialize else load_state(args.directory / "state.json")
    pages = production_pages(args.expected)
    sync(pages, state, lambda updated, event: checkpoint(args.directory, updated, event))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        summary(f"IndexNow stopped: {exc}")
        sys.exit(1)
