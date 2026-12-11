"""Approve, reject and Needs Review against a fake CRM. Nothing here can reach the real one."""
import pytest

import apply
import match
from crm import FakeCRM, HttpCRM, WritesDisabled
from store import Store
from world import BELL, accounts, cfg, contacts, locations


@pytest.fixture
def world():
    config, crm, store = cfg(echo="E1"), FakeCRM(accounts(), contacts()), Store(":memory:")
    _, proposals = match.propose(locations(), crm.list_accounts(), crm.list_contacts(), config, "2026-01-02")
    store.sync_proposals(store.start_run("test"), proposals)
    find = lambda account_id, action="update", n=0: [p for p in store.list_proposals() if p["account_id"] == account_id and p["action"] == action][n]["id"]
    return config, crm, store, find


def test_approve_writes_reads_back_and_logs_before_and_after(world):
    config, crm, store, find = world
    pid = find("I1")
    result = apply.approve(store, crm, config, pid)
    assert result["ok"] and crm.get_account("I1")["name"] == "Bellhaven at India Ridge"
    assert store.get_proposal(pid)["status"] == "approved" and crm.writes == [("PATCH", "I1", {"name": "Bellhaven at India Ridge"})]
    (row,) = store.list_audit(pid)
    assert row["ok"] and row["before"]["name"] == "Bellhaven of India Ridge" and row["after"]["name"] == "Bellhaven at India Ridge"


def test_reject_writes_nothing(world):
    config, crm, store, find = world
    pid = find("I1")
    assert apply.reject(store, pid, "not sure")["ok"]
    assert crm.writes == [] and store.get_proposal(pid)["status"] == "rejected" and store.list_audit() == []
    assert not apply.approve(store, crm, config, pid)["ok"]  # a decided proposal cannot be approved afterwards


def test_stale_proposal_is_not_written(world):
    config, crm, store, find = world
    pid = find("I1")
    crm.accounts["I1"]["phone"] = "(555) 999-0000"  # someone changed the account after the proposal was made
    result = apply.approve(store, crm, config, pid)
    assert result.get("stale") and crm.writes == [] and store.get_proposal(pid)["status"] == "stale"


def test_guard_refusal_leaves_the_proposal_pending_and_the_crm_alone(world):
    config, crm, store, find = world
    duplicate, kept = find("E2"), find("E1")
    result = apply.approve(store, crm, config, duplicate)  # the account to keep is not under Bellhaven yet
    assert result.get("refused") and crm.writes == [] and store.get_proposal(duplicate)["status"] == "pending"
    assert "Approve its own card first" in store.get_proposal(duplicate)["last_error"]
    assert apply.approve(store, crm, config, kept)["ok"] and apply.approve(store, crm, config, duplicate)["ok"]
    assert crm.get_account("E2")["duplicate_of_account"] == "E1" and crm.get_account("E2")["status"] == "Inactive"
    assert crm.get_account("E1")["parent_id"] == BELL


def test_create_makes_exactly_one_account(world):
    config, crm, store, find = world
    pid = next(p["id"] for p in store.list_proposals() if p["grp"] == "charlie")
    assert apply.approve(store, crm, config, pid)["ok"]
    new_id = store.get_proposal(pid)["created_account_id"]
    new = crm.get_account(new_id)
    assert new["parent_id"] == BELL and new["billing_street"] == "300 Elm St" and new["lifetime_revenue"] == 0
    assert [w[0] for w in crm.writes] == ["POST"] and crm.get_account("C1")["parent_id"] == "P-BUY"


def test_chow_creates_the_new_account_and_only_links_the_old_one(world):
    config, crm, store, find = world
    before = crm.get_account("F1")
    pid = find("F1", "chow_create_link")
    assert apply.approve(store, crm, config, pid)["ok"]
    new_id = store.get_proposal(pid)["created_account_id"]
    after = crm.get_account("F1")
    assert after["chow_current_account"] == new_id and after["parent_id"] == "P-OLD"
    assert {k for k in before if before[k] != after[k]} <= {"chow_current_account", "updated_at"}  # left exactly as it was
    new = crm.get_account(new_id)
    assert new["parent_id"] == BELL and new["lifetime_revenue"] == 0 and new["outstanding_ar"] == 0
    assert [w[0] for w in crm.writes] == ["POST", "PATCH"] and len(store.list_audit(pid)) == 2


def test_read_back_mismatch_is_caught_and_stops(world):
    config, crm, store, find = world
    crm.drop = {"name"}  # this fake silently ignores the name, like an API that accepts a write and does not apply it
    pid = find("I1")
    result = apply.approve(store, crm, config, pid)
    assert not result["ok"] and "mismatch" in result["message"]
    assert store.get_proposal(pid)["status"] == "pending" and store.list_audit(pid)[-1]["ok"] is False


def test_a_retry_after_a_half_finished_chow_never_creates_twice(world):
    config, crm, store, find = world
    pid = find("F1", "chow_create_link")
    crm.drop = {"chow_current_account"}  # the create works, the link does not stick
    assert not apply.approve(store, crm, config, pid)["ok"]
    crm.drop = set()
    assert apply.approve(store, crm, config, pid)["ok"]
    assert [w[0] for w in crm.writes] == ["POST", "PATCH", "PATCH"]
    assert crm.get_account("F1")["chow_current_account"] == store.get_proposal(pid)["created_account_id"]


def test_po_box_choices_exclude_each_other(world):
    config, crm, store, find = world
    keep, replace = find("H1", n=0), find("H1", n=1)
    assert apply.reject(store, replace, "the PO Box is the billing address")["ok"]
    assert apply.approve(store, crm, config, keep)["ok"]
    account = crm.get_account("H1")
    assert account["billing_street"] == "PO Box 9" and "800 Spruce Ct" in account["note"]
    assert store.get_proposal(replace)["status"] == "rejected"


def test_approving_one_choice_supersedes_the_other(world):
    config, crm, store, find = world
    keep, replace = find("H1", n=0), find("H1", n=1)
    assert apply.approve(store, crm, config, replace)["ok"]
    assert store.get_proposal(keep)["status"] == "superseded" and crm.get_account("H1")["billing_street"] == "800 Spruce Ct"


def test_needs_review_instead_of_the_fix(world):
    config, crm, store, find = world
    pid = find("I1")
    assert apply.set_needs_review(store, crm, config, pid, "ask the regional manager", today="2026-01-02")["ok"]
    account = crm.get_account("I1")
    assert account["status"] == "Needs Review" and "ask the regional manager" in account["note"] and account["name"] == "Bellhaven of India Ridge"
    assert store.get_proposal(pid)["status"] == "needs_review"


def test_needs_review_is_only_for_cards_where_the_rule_is_not_met(world):
    config, crm, store, find = world
    pid = find("G1")  # rule met
    assert apply.set_needs_review(store, crm, config, pid).get("refused") and crm.writes == []


def test_real_client_is_read_only_unless_built_live():
    client = HttpCRM("http://127.0.0.1:9", "not-a-token")  # raises before any request is made
    with pytest.raises(WritesDisabled):
        client.update_account("A1", {"name": "x"})
    with pytest.raises(WritesDisabled):
        client.create_account({"name": "x"})


def test_a_new_account_that_does_not_read_back_right_is_never_waved_through(world):
    config, crm, store, find = world
    pid = next(p["id"] for p in store.list_proposals() if p["grp"] == "charlie")
    crm.drop = {"care_type"}  # the create works but one field does not stick
    assert not apply.approve(store, crm, config, pid)["ok"]
    assert not apply.approve(store, crm, config, pid)["ok"]  # a retry checks the same account again...
    assert [w[0] for w in crm.writes] == ["POST"]            # ...and never creates a second one
    assert store.get_proposal(pid)["status"] == "pending"


def test_create_response_without_an_id_still_finds_the_new_account(world):
    config, crm, store, find = world
    real_create = crm.create_account
    crm.create_account = lambda fields: {"ok": True} if real_create(fields) else None  # an API that does not echo the account
    pid = next(p["id"] for p in store.list_proposals() if p["grp"] == "charlie")
    assert apply.approve(store, crm, config, pid)["ok"]
    assert crm.get_account(store.get_proposal(pid)["created_account_id"])["name"] == "Charlie Manor"


def test_a_double_click_on_approve_creates_one_account(world):
    import threading
    import time
    config, crm, store, find = world
    real_create = crm.create_account

    def slow_create(fields):  # a slow API leaves time for a second click
        time.sleep(0.2)
        return real_create(fields)
    crm.create_account = slow_create
    pid = next(p["id"] for p in store.list_proposals() if p["grp"] == "charlie")
    results = []
    clicks = [threading.Thread(target=lambda: results.append(apply.approve(store, crm, config, pid))) for _ in range(2)]
    [t.start() for t in clicks]
    [t.join() for t in clicks]
    assert [w[0] for w in crm.writes] == ["POST"] and sorted(r["ok"] for r in results) == [False, True]
