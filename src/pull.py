"""Snapshot the raw inputs: every Bellhaven community page, and every CRM account and contact.

Read-only: GET requests only. Each pull is kept in data/raw/<UTC time>/ (never committed) so runs can be compared.
Run:  .venv/bin/python src/pull.py
"""
import json
import re
import time
from datetime import datetime, timezone

import requests

from config import ROOT

RAW = ROOT / "data" / "raw"
LINK = r'href="(/communities/[^"?#]+)"'


def pull_site(base, out):
    """Save every community page. The directory is paginated and does not list every location,
    so links are also taken from the home and about pages."""
    out.mkdir(parents=True, exist_ok=True)
    session = requests.Session()

    def get(path, **params):
        r = session.get(base.rstrip("/") + path, params=params, timeout=30)
        r.raise_for_status()
        time.sleep(0.2)  # be polite
        return r.text

    links = []
    for page in range(1, 51):  # an out-of-range page repeats the last one, so stop when a page adds nothing new
        html = get("/communities", page=page)
        (out / f"_list_page_{page}.html").write_text(html, encoding="utf-8")
        found = [l for l in dict.fromkeys(re.findall(LINK, html)) if l not in links]
        if not found:
            break
        links += found
    for path, name in (("/", "home"), ("/about", "about")):
        html = get(path)
        (out / f"_page_{name}.html").write_text(html, encoding="utf-8")
        links += [l for l in dict.fromkeys(re.findall(LINK, html)) if l not in links]
    for link in links:
        (out / f"{link.rsplit('/', 1)[-1]}.html").write_text(get(link), encoding="utf-8")
    return links


def snapshot(crm, base):
    """Pull the website and the CRM into a new folder under data/raw/ and return the folder."""
    out = RAW / datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    pull_site(base, out / "site")
    (out / "crm_accounts.json").write_text(json.dumps(crm.list_accounts(), indent=1), encoding="utf-8")
    (out / "crm_contacts.json").write_text(json.dumps(crm.list_contacts(), indent=1), encoding="utf-8")
    return out


def snapshots():
    """Saved snapshot folders, oldest first."""
    return sorted(p for p in RAW.glob("*/") if (p / "crm_accounts.json").exists())


if __name__ == "__main__":
    from crm import HttpCRM
    client = HttpCRM.from_env()
    folder = snapshot(client, client.base)
    print(f"{folder.relative_to(ROOT)}: {len(list((folder / 'site').glob('[!_]*.html')))} community pages, "
          f"{len(json.loads((folder / 'crm_accounts.json').read_text()))} accounts")
