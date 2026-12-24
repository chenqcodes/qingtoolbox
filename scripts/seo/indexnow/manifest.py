"""Build a deterministic manifest of production canonical URLs (Python standard library)."""
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

HOST = "tools.cqzzz.top"
ORIGIN = f"https://{HOST}"
MANIFEST = "indexnow-manifest.json"
KEY = "899b455223d2692fa145f334738b534d"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def site_path(url):
    # Current Astro routes use plain ASCII slugs. Reject aliases and unsafe paths.
    if not isinstance(url, str) or not url.startswith(ORIGIN + "/"):
        raise ValueError(f"Unexpected URL: {url!r}")
    path = url[len(ORIGIN):]
    if not re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*", path):
        raise ValueError(f"Unexpected canonical path: {path}")
    return path


def validate(pages):
    if not isinstance(pages, dict) or ORIGIN + "/" not in pages:
        raise ValueError("Missing production homepage in manifest")
    for url, fingerprint in pages.items():
        site_path(url)
        if not isinstance(fingerprint, str) or not re.fullmatch("[0-9a-f]{64}", fingerprint):
            raise ValueError(f"Invalid fingerprint for {url}")
    return pages


def locations(path, root, item):
    tree = ET.parse(path).getroot()
    if tree.tag != NS + root:
        raise ValueError(f"Unexpected sitemap root in {path}")
    rows = tree.findall(NS + item)
    if not rows:
        raise ValueError(f"Empty sitemap: {path}")
    return [row.findtext(NS + "loc", default="").strip() for row in rows]


def build(dist):
    if (dist / f"{KEY}.txt").read_text(encoding="utf-8").strip() != KEY:
        raise ValueError("Built IndexNow key file is missing or incorrect")
    pages = {}
    for child in locations(dist / "sitemap-index.xml", "sitemapindex", "sitemap"):
        if not re.fullmatch(re.escape(ORIGIN) + r"/sitemap-[0-9]+\.xml", child):
            raise ValueError(f"Unexpected child sitemap: {child}")
        for url in locations(dist / urlsplit(child).path[1:], "urlset", "url"):
            route = site_path(url)
            if url in pages:
                raise ValueError(f"Duplicate URL: {url}")
            html = (dist / route[1:] / "index.html").read_bytes()
            signature = digest(html)
            if route == "/tools/sat-pass/":
                tle = json.loads((dist / "data/iss-tle.json").read_bytes())
                elements = [tle["line1"], tle["line2"]]
                signature = digest(json.dumps([signature, *elements]).encode())
            pages[url] = signature
    data = (json.dumps(validate(pages), sort_keys=True, indent=2) + "\n").encode()
    (dist / MANIFEST).write_bytes(data)
    return digest(data)


if __name__ == "__main__":
    print(build(Path(sys.argv[1])))
