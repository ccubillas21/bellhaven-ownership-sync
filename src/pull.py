"""Snapshot the raw inputs: every Bellhaven community page from the website, and every CRM account and contact.

Read-only: GET requests only. Writes to data/raw/<run date>/ so each pull is kept and can be compared.
Run:  .venv/bin/python src/pull.py
"""
import json, os, re, time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
BASE = os.environ["BASE"].rstrip("/")
API = {"Authorization": f"Bearer {os.environ['CRM_TOKEN']}"}
OUT = ROOT / "data" / "raw" / datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%MZ")
s = requests.Session()


def get(url, **kw):
    r = s.get(url, timeout=30, **kw)
    r.raise_for_status()
    time.sleep(0.2)  # be polite
    return r


def pull_site():
    """Walk /communities?page=N until a page adds no new links, then save every community page."""
    (OUT / "site").mkdir(parents=True, exist_ok=True)
    links, page = [], 1
    while True:
        html = get(f"{BASE}/communities", params={"page": page}).text
        (OUT / "site" / f"_list_page_{page}.html").write_text(html, encoding="utf-8")
        found = [l for l in dict.fromkeys(re.findall(r'href="(/communities/[^"?#]+)"', html)) if l not in links]
        if not found:
            break
        links += found
        page += 1
    # The list pages are not the only place locations appear: also take community links from the other site pages.
    for extra in ("/", "/about"):
        html = get(BASE + extra).text
        (OUT / "site" / f"_page_{extra.strip('/') or 'home'}.html").write_text(html, encoding="utf-8")
        links += [l for l in dict.fromkeys(re.findall(r'href="(/communities/[^"?#]+)"', html)) if l not in links]
    for link in links:
        slug = link.rsplit("/", 1)[-1]
        (OUT / "site" / f"{slug}.html").write_text(get(BASE + link).text, encoding="utf-8")
    return links


def pull_api(path):
    rows, page = [], 1
    while True:
        d = get(f"{BASE}/api/v1/{path}", headers=API, params={"page": page, "page_size": 100}).json()
        rows += d["data"]
        if len(rows) >= d["total"] or not d["data"]:
            break
        page += 1
    (OUT / f"crm_{path}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return rows


if __name__ == "__main__":
    links = pull_site()
    accounts, contacts = pull_api("accounts"), pull_api("contacts")
    print(f"{OUT.relative_to(ROOT)}: {len(links)} community pages, {len(accounts)} accounts, {len(contacts)} contacts")
