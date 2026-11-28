from __future__ import annotations

import re
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin

BASE = "https://fafifa.com"

class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.scripts = []
        self.forms = []
        self.inputs = []
        self.title = False
        self.title_text = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "script" and a.get("src"):
            self.scripts.append(a["src"])
        elif tag == "form":
            self.forms.append(a)
        elif tag == "input":
            self.inputs.append(a)

    def handle_data(self, data):
        if self.title:
            self.title_text.append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.title = False

def get(url: str):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; SM27DataResearch/1.0; +https://github.com/idzelenski/soccer-master-27)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, dict(r.headers), r.read()

urls = [
    BASE + "/robots.txt",
    BASE + "/sitemap.xml",
    BASE + "/sitemap_index.xml",
    BASE + "/players",
    BASE + "/league/premier-league",
]
for url in urls:
    print("\n=== URL", url, "===")
    try:
        status, headers, raw = get(url)
        body = raw.decode("utf-8", "replace")
        print("STATUS", status, "TYPE", headers.get("Content-Type"), "BYTES", len(raw), "FINAL", headers.get("Location", ""))
        if url.endswith(".txt") or url.endswith(".xml"):
            print(body[:6000])
            continue
        p = Links()
        p.feed(body)
        print("TITLE", " ".join(p.title_text)[:200])
        print("LINKS", len(p.links))
        for href in p.links[:100]:
            if any(x in href for x in ("/player/", "/league/", "/club/", "/team/", "page=", "offset=", "sort=")):
                print("LINK", href)
        print("SCRIPTS", p.scripts[:30])
        print("FORMS", p.forms[:10])
        print("INPUTS", p.inputs[:30])
        for token in ("__NEXT_DATA__", "__nuxt", "application/ld+json", "api/"):
            print("TOKEN", token, "POS", body.find(token))
        print("HTML_HEAD", re.sub(r"\\s+", " ", body[:1600]))
    except Exception as exc:
        print("ERROR", type(exc).__name__, str(exc)[:500])
