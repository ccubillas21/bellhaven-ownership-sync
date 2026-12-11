"""The daily job. Read the website and the CRM, work out what should change, and put the proposals in the review queue.
It never writes to the CRM. Only an approval in the review app does.

  .venv/bin/python src/run.py                      pull the website and the CRM (read-only) and update the queue
  .venv/bin/python src/run.py --print              same, but only print the proposals; the queue is not touched
  .venv/bin/python src/run.py --snapshot latest    print the proposals from a saved pull (offline). Or give a folder.
"""
import json
import sys
from datetime import date
from pathlib import Path

import config
import match
import pull
import scrape
from crm import FakeCRM, HttpCRM
from store import Store


def scrape_problem(parsed, last_good, cfg):
    """Why this scrape should not be trusted, or '' when it is fine. A bad scrape must never turn into proposals."""
    if parsed["problems"]:
        return "The website did not parse cleanly: " + "; ".join(parsed["problems"][:5]) + "."
    found, stated = len(parsed["locations"]), parsed["stated_count"]
    if stated is None:
        return "The home page no longer states how many communities there are, so the scrape cannot check itself."
    if found != stated:
        return f"The scraper found {found} locations, but the website states {stated}."
    if last_good and last_good.get("slugs"):
        vanished = sorted(set(last_good["slugs"]) - {loc["slug"] for loc in parsed["locations"]})
        if len(vanished) > cfg["guards"]["max_vanished_locations"]:
            return (f"{len(vanished)} locations vanished since the last good run ({', '.join(vanished[:5])}...). "
                    f"That looks like a broken scrape, not a sale.")
    return ""


def run_pipeline(store, crm, site_dir, cfg, today=None, source=""):
    """One run: parse the saved site pages, read the CRM, propose, and reconcile with what was already decided."""
    run_id = store.start_run(source or str(site_dir))
    parsed = scrape.parse_site(site_dir)
    slugs = [loc["slug"] for loc in parsed["locations"]]
    stop = scrape_problem(parsed, store.last_good_run(), cfg)
    if not stop:
        try:
            summary, proposals = match.propose(parsed["locations"], crm.list_accounts(), crm.list_contacts(), cfg,
                                               today or date.today().isoformat())
        except match.Stop as e:
            stop = str(e)
    if stop:
        store.finish_run(run_id, "stopped", stop, len(slugs), parsed["stated_count"], slugs, None)
        return {"ok": False, "run_id": run_id, "message": "Stopped, nothing proposed. " + stop}
    counts = store.sync_proposals(run_id, proposals)
    waiting = counts["new"] + counts["still_pending"] + counts["reopened"]
    message = (f"{len(slugs)} locations read (the website states {parsed['stated_count']}). {counts['new']} new proposals, "
               f"{counts['already_decided']} already decided and skipped, {waiting} waiting for review.")
    store.finish_run(run_id, "ok", message, len(slugs), parsed["stated_count"], slugs, summary)
    return {"ok": True, "run_id": run_id, "message": message, "counts": counts, "summary": summary}


def load_snapshot(folder):
    """A saved pull as (site folder, fake CRM holding its accounts and contacts)."""
    folder = pull.snapshots()[-1] if str(folder) == "latest" else Path(folder)
    read = lambda name: json.loads((folder / name).read_text(encoding="utf-8"))
    return folder / "site", FakeCRM(read("crm_accounts.json"), read("crm_contacts.json"))


def print_proposals(site_dir, crm, cfg):
    parsed = scrape.parse_site(site_dir)
    stop = scrape_problem(parsed, None, cfg)
    if stop:
        sys.exit("Stopped, nothing proposed. " + stop)
    summary, proposals = match.propose(parsed["locations"], crm.list_accounts(), crm.list_contacts(), cfg, date.today().isoformat())
    for row in summary:
        print(f"{'' if row['score'] is None else row['score']:>4} {'YOUR CALL' if row['needs_call'] else '':<9} {row['klass']:<24} {row['name']}")
    print()
    for p in proposals:
        print(f"{'rule met' if p['rule_met'] else 'YOUR CALL':<9} {p['klass']:<24} {p['title']}")
    print(f"\n{len(summary)} locations, {len(proposals)} proposals. Nothing was written anywhere.")


def main(argv):
    cfg = config.load()
    if "--snapshot" in argv:
        site_dir, crm = load_snapshot(argv[argv.index("--snapshot") + 1])
        return print_proposals(site_dir, crm, cfg)
    crm = HttpCRM.from_env()  # read-only client
    folder = pull.snapshot(crm, crm.base)
    if "--print" in argv:
        return print_proposals(folder / "site", crm, cfg)
    result = run_pipeline(Store(config.ROOT / "state" / "sync.db"), crm, folder / "site", cfg, source=f"live pull {folder.name}")
    print(result["message"])
    sys.exit(0 if result["ok"] else 2)


if __name__ == "__main__":
    main(sys.argv[1:])
