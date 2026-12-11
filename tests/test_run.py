"""The daily run end to end on the made-up world: safe re-runs, the scrape guard, and the final check."""
import apply
import scrape
from crm import FakeCRM
from final_check import final_check
from run import run_pipeline
from store import Store
from world import accounts, cfg, contacts, locations, write_site


def setup(tmp_path, locs=None, stated=None):
    return cfg(echo="E1"), FakeCRM(accounts(), contacts()), Store(":memory:"), write_site(tmp_path / "site", locs or locations(), stated)


def work_the_queue(store, crm, config, reject=()):
    """Approve everything, rejecting the titles named in `reject`. A refused card (waiting on another card) is retried."""
    for _ in range(3):
        for p in store.list_proposals("pending"):
            if any(text in p["title"] for text in reject):
                apply.reject(store, p["id"], "rejected in test")
            else:
                apply.approve(store, crm, config, p["id"])


def test_second_run_proposes_nothing_new(tmp_path):
    config, crm, store, site = setup(tmp_path)
    first = run_pipeline(store, crm, site, config, today="2026-01-02")
    assert first["ok"] and first["counts"]["new"] == 15  # bravo 1, charlie 1, delta 2, echo 3, foxtrot 1, golf 1, hotel 2, india 1, sierra 1, tango 1, uniform 1
    second = run_pipeline(store, crm, site, config, today="2026-01-03")
    assert second["counts"]["new"] == 0 and second["counts"]["still_pending"] == 15 and crm.writes == []


def test_after_the_queue_is_worked_a_rerun_is_empty_and_the_final_check_passes(tmp_path):
    config, crm, store, site = setup(tmp_path)
    baseline = crm.list_accounts()
    run_pipeline(store, crm, site, config, today="2026-01-02")
    parsed = scrape.parse_site(site)
    before = final_check(parsed["locations"], parsed["stated_count"], crm.list_accounts(), baseline, config, pending=15)
    assert not all(ok for ok, _ in before)
    work_the_queue(store, crm, config, reject=["replace the PO Box"])
    assert store.counts().get("pending", 0) == 0
    again = run_pipeline(store, crm, site, config, today="2026-01-03")
    assert again["counts"]["new"] == 0 and store.counts().get("pending", 0) == 0  # approved AND rejected stay decided
    results = final_check(parsed["locations"], parsed["stated_count"], crm.list_accounts(), baseline, config, pending=0)
    assert all(ok for ok, _ in results), [text for ok, text in results if not ok]
    assert crm.get_account("X1") == next(a for a in baseline if a["account_id"] == "X1")  # an unrelated account is untouched


def test_a_rejected_proposal_returns_only_when_the_evidence_changes(tmp_path):
    config, crm, store, site = setup(tmp_path)
    run_pipeline(store, crm, site, config)
    rename = next(p for p in store.list_proposals() if p["account_id"] == "I1")
    apply.reject(store, rename["id"])
    assert run_pipeline(store, crm, site, config)["counts"]["new"] == 0
    crm.accounts["I1"]["phone"] = "(555) 100-0009"  # now the phone matches the website: new evidence
    assert run_pipeline(store, crm, site, config)["counts"]["new"] == 1


def test_count_mismatch_stops_the_run_and_proposes_nothing(tmp_path):
    config, crm, store, site = setup(tmp_path, stated=10)
    result = run_pipeline(store, crm, site, config)
    assert not result["ok"] and "states 10" in result["message"] and store.list_proposals() == []


def test_many_locations_vanishing_stops_the_run_but_one_sale_does_not(tmp_path):
    config, crm, store, site = setup(tmp_path)
    assert run_pipeline(store, crm, site, config)["ok"]
    waiting = store.counts()["pending"]
    broken = write_site(tmp_path / "broken", locations()[:4])
    result = run_pipeline(store, crm, broken, config)
    assert not result["ok"] and "vanished" in result["message"] and store.counts()["pending"] == waiting  # queue untouched
    sold = write_site(tmp_path / "sold", locations()[:-1])  # one location leaves the website: that is what the system is for
    result = run_pipeline(store, crm, sold, config)
    assert result["ok"]
    gone = [p for p in store.list_proposals("pending") if p["account_id"] == "I1"]
    assert len(gone) == 1 and gone[0]["fields"]["status"] == "Needs Review"


def test_final_check_catches_a_protected_account_that_changed_parent(tmp_path):
    config, crm, store, site = setup(tmp_path)
    baseline = crm.list_accounts()
    crm.accounts["F1"]["parent_id"] = "P-BELL"  # what the billing rule forbids
    parsed = scrape.parse_site(site)
    results = final_check(parsed["locations"], parsed["stated_count"], crm.list_accounts(), baseline, config)
    assert any(not ok and "Bellhaven of Foxtrot" in text for ok, text in results)
