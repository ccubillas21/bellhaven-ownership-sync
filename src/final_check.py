"""The final check, for after the review queue is worked. Read-only.

  .venv/bin/python src/final_check.py     pulls the website and the CRM as they are now, and compares with the first pull
"""
import json
import sys
from collections import Counter

import rules
from normalize import clean_street, zip5


def final_check(locations, stated_count, accounts, baseline, cfg, pending=None):
    """-> [(passed, text)]. `baseline` is the CRM as it was before any write."""
    bellhaven, abbreviations = cfg["crm"]["bellhaven_parent_id"], cfg["street_abbreviations"]
    by_id = {a["account_id"]: a for a in accounts}
    live = [a for a in accounts if a["parent_id"] == bellhaven and a["status"] == "Active" and not rules.is_handled(a)]
    out = [(len(locations) == stated_count, f"The scraper read {len(locations)} locations; the website states {stated_count}.")]

    wrong = []
    for loc in locations:
        mine = [a for a in live if rules.same_address(a, loc["street"], loc["zip"], abbreviations)
                or rules.same_name_and_city(a, loc["name"], loc["city"], loc["state"])]
        if len(mine) != 1:
            wrong.append(f"{loc['name']} has {len(mine)}")
    out.append((not wrong, f"Each of the {len(locations)} website locations has exactly one active Bellhaven account with no duplicate or CHOW flag."
                + (f" Not yet: {'; '.join(wrong)}." if wrong else "")))

    protected = [a for a in baseline if rules.is_protected(a)]
    touched = []
    for old in protected:
        now = by_id.get(old["account_id"], {})
        moved = sorted(k for k in old if k not in ("updated_at", "parent_name") and now.get(k) != old[k])
        never = {"parent_id", "duplicate_of_account", "lifetime_revenue", "outstanding_ar"} | ({"status"} if now.get("status") == "Inactive" else set())
        if old["parent_id"] != bellhaven:  # another operator's account: left exactly as it is, apart from the link
            never = set(moved) - {"chow_current_account"}
        if set(moved) & never:
            touched.append(f"{old['name']}: {', '.join(sorted(set(moved) & never))}")
    out.append((not touched, f"None of the {len(protected)} accounts with revenue history and money owed changed parent, was set Inactive or "
                             f"was marked as a duplicate. The ones under other operators changed nothing but the CHOW link."
                             + (f" Changed: {'; '.join(touched)}." if touched else "")))

    bad = [a["name"] for a in accounts if a.get("duplicate_of_account")
           and not (a["status"] == "Inactive" and by_id.get(a["duplicate_of_account"]) in live)]
    out.append((not bad, f"Every duplicate is Inactive and points at a live Bellhaven account ({sum(1 for a in accounts if a.get('duplicate_of_account'))} duplicates)."
                + (f" Wrong: {', '.join(bad)}." if bad else "")))

    bad = []
    for a in accounts:
        target = by_id.get(a.get("chow_current_account") or "")
        if a.get("chow_current_account") and not (target and target["status"] == "Active" and not rules.is_handled(target)
                                                  and target["parent_id"] != a["parent_id"]):
            bad.append(a["name"])
    out.append((not bad, f"Every CHOW link points at an active, unflagged account under another parent ({sum(1 for a in accounts if a.get('chow_current_account'))} links)."
                + (f" Wrong: {', '.join(bad)}." if bad else "")))

    shared = [k for k, n in Counter((clean_street(a["billing_street"], abbreviations), zip5(a["billing_zip"])) for a in live if a["billing_street"]).items() if n > 1]
    out.append((not shared, "No two live Bellhaven accounts share an address." + (f" Shared: {'; '.join(f'{street}, {zip_code}' for street, zip_code in shared)}." if shared else "")))
    if pending is not None:
        out.append((pending == 0, f"The review queue is empty ({pending} proposals still waiting)."))
    return out


if __name__ == "__main__":
    import config
    import pull
    import scrape
    from crm import HttpCRM
    from store import Store
    cfg, crm = config.load(), HttpCRM.from_env()
    folder = pull.snapshot(crm, crm.base)
    parsed = scrape.parse_site(folder / "site")
    first = json.loads((pull.snapshots()[0] / "crm_accounts.json").read_text(encoding="utf-8"))
    waiting = Store(config.ROOT / "state" / "sync.db").counts().get("pending", 0)
    results = final_check(parsed["locations"], parsed["stated_count"], crm.list_accounts(), first, cfg, pending=waiting)
    for passed, text in results:
        print("PASS" if passed else "FAIL", text)
    sys.exit(0 if all(p for p, _ in results) else 1)
