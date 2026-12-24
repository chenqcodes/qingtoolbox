import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from urllib.error import HTTPError
from xml.etree import ElementTree as ET

from manifest import KEY, MANIFEST, NS, ORIGIN, build, digest
from notify import (ENDPOINT, KEY_URL, changes, fresh_state, load_state,
                    production_pages, retry_deadline, sync)

HOME = ORIGIN + "/"
SAT = HOME + "tools/sat-pass/"
A = HOME + "tools/a/"
B = HOME + "tools/b/"
C = HOME + "tools/c/"


def sitemap(path, root, item, urls):
    tree = ET.Element(NS + root)
    for url in urls:
        ET.SubElement(ET.SubElement(tree, NS + item), NS + "loc").text = url
    ET.ElementTree(tree).write(path, encoding="utf-8")


class ManifestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name)
        (self.dist / f"{KEY}.txt").write_text(KEY)
        (self.dist / "index.html").write_text("<title>Home</title>")
        page = self.dist / "tools/sat-pass/index.html"
        page.parent.mkdir(parents=True)
        page.write_text("<title>ISS</title>")
        (self.dist / "data").mkdir()
        self.tle("a", "old")
        children = [HOME + "sitemap-0.xml", HOME + "sitemap-1.xml"]
        sitemap(self.dist / "sitemap-index.xml", "sitemapindex", "sitemap", children)
        sitemap(self.dist / "sitemap-0.xml", "urlset", "url", [HOME])
        self.child([SAT])

    def tle(self, first, fetched):
        (self.dist / "data/iss-tle.json").write_text(json.dumps(
            {"line1": first, "line2": "b", "fetchedAt": fetched}))

    def child(self, urls):
        sitemap(self.dist / "sitemap-1.xml", "urlset", "url", urls)

    def snapshot(self):
        checksum = build(self.dist)
        raw = (self.dist / MANIFEST).read_bytes()
        self.assertEqual(digest(raw), checksum)
        return json.loads(raw)

    def test_rebuild_and_real_changes(self):
        old = self.snapshot()
        self.assertEqual(set(old), {HOME, SAT})
        self.tle("a", "new")
        (self.dist / "404.html").write_text("noindex")
        self.assertEqual(old, self.snapshot())
        self.tle("updated", "new")
        self.assertEqual(changes(old, self.snapshot()), [{"url": SAT, "kind": "modified"}])
        old = self.snapshot()
        (self.dist / "index.html").write_text("<title>Updated</title>")
        self.assertEqual(changes(old, self.snapshot()), [{"url": HOME, "kind": "modified"}])

    def test_bad_sitemaps_abort_before_diff(self):
        for url in ("https://other.example/", HOME + "../", HOME + "?q=1", HOME):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.child([url])
                self.snapshot()
        self.child([A])
        with self.assertRaises(FileNotFoundError):
            self.snapshot()
        self.child([])
        with self.assertRaises(ValueError):
            self.snapshot()

    def test_wrong_built_key(self):
        (self.dist / f"{KEY}.txt").write_text("wrong")
        with self.assertRaises(ValueError):
            self.snapshot()


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.old = {HOME: "0" * 64, A: "1" * 64, B: "2" * 64}
        self.new = {HOME: "0" * 64, B: "3" * 64, C: "4" * 64}
        self.state = fresh_state(self.old)
        self.events = []

    def save(self, state, event):
        self.events.append((deepcopy(state), deepcopy(event)))

    def test_first_run_and_timer_send_nothing(self):
        sync(self.old, None, self.save, self.fail)
        self.assertEqual(self.events[0][1]["result"], "baseline")
        sync(self.old, self.events[0][0], self.save, self.fail)
        self.assertEqual(len(self.events), 1)

    def test_payload_for_all_kinds(self):
        def post(url, raw):
            self.assertEqual(url, ENDPOINT)
            self.assertEqual(json.loads(raw), {"host": "tools.cqzzz.top", "key": KEY,
                             "keyLocation": KEY_URL, "urlList": [A, B, C]})
            return 200, b""
        sync(self.new, self.state, self.save, post)
        state, event = self.events[-1]
        self.assertEqual(event["changes"], [{"url": A, "kind": "deleted"},
                         {"url": B, "kind": "modified"}, {"url": C, "kind": "added"}])
        self.assertEqual(state["pages"], self.new)
        sync(self.new, state, self.save, self.fail)

    def test_partial_batch_retry_and_202(self):
        calls = []
        def post(url, raw):
            calls.append(json.loads(raw)["urlList"])
            if len(calls) == 2:
                raise HTTPError(url, 503, "unavailable", {}, None)
            return 202, b""
        with self.assertRaises(HTTPError):
            sync(self.new, self.state, self.save, post, batch_size=1)
        self.assertEqual(self.events[0][1]["result"], "key_validation_pending")
        self.assertEqual(self.events[1][1]["result"], "failed")
        sync(self.new, self.events[-1][0], self.save, post)
        self.assertEqual(calls, [[A], [B], [B, C]])

    def test_rejections_and_timeout_preserve_baseline(self):
        for status in (400, 403, 422, 500, None):
            def reject(url, raw):
                if status is None:
                    raise TimeoutError("timeout")
                raise HTTPError(url, status, "rejected", {}, None)
            with self.subTest(status=status), self.assertRaises(OSError):
                sync(self.new, self.state, self.save, reject)
            self.assertEqual(self.events[-1][0]["pages"], self.old)

    def test_retry_after_survives_runs(self):
        def limited(url, raw):
            raise HTTPError(url, 429, "slow down", {"Retry-After": "86400"}, None)
        with self.assertRaises(HTTPError):
            sync(self.new, self.state, self.save, limited, clock=lambda: 10)
        with self.assertRaisesRegex(RuntimeError, "86410"):
            sync(self.new, self.events[-1][0], self.save, self.fail, clock=lambda: 100)
        self.assertEqual(retry_deadline("Thu, 01 Jan 1970 00:03:00 GMT", 1), 180)
        self.assertEqual(retry_deadline("invalid", 1), 0)

    def test_persistence_failure_halts_later_batches(self):
        calls = []
        def post(url, raw):
            calls.append(json.loads(raw)["urlList"])
            return 200, b""
        def broken(*_):
            raise RuntimeError("push failed")
        with self.assertRaisesRegex(RuntimeError, "push failed"):
            sync(self.new, self.state, broken, post, batch_size=1)
        self.assertEqual(calls, [[A]])

    def test_live_verification_blocks_stale_release_and_wrong_key(self):
        raw = json.dumps(self.old).encode()
        for manifest, key in [(b"stale", KEY.encode()), (raw, b"<html>fallback</html>")]:
            with self.subTest(key=key), self.assertRaisesRegex(RuntimeError, "verification failed"):
                production_pages(digest(raw), lambda url: (200, key if ".txt?" in url else manifest),
                                 pause=lambda _: None)
        self.assertEqual(production_pages(digest(raw),
                         lambda url: (200, KEY.encode() if ".txt?" in url else raw),
                         pause=lambda _: None), self.old)

    def test_existing_broken_state_is_not_reinitialized(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            with self.assertRaises(FileNotFoundError):
                load_state(path)
            path.write_text(json.dumps(fresh_state({})))
            with self.assertRaises(ValueError):
                load_state(path)


if __name__ == "__main__":
    unittest.main()
