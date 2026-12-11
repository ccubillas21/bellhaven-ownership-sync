"""The review app, offline: an in-memory store, a FakeCRM and the made-up fixture pages."""
from pathlib import Path

import pytest

import config
import crm as crm_mod
from app import create_app
from store import Store

SITE = Path(__file__).parent / "fixtures" / "site"
CFG = config.load()
PARENT = CFG["crm"]["bellhaven_parent_id"]


def account(aid, name, **kw):
    a = {"account_id": aid, "name": name, "parent_id": PARENT, "parent_name": "", "billing_street": "1 Test Way",
         "billing_city": "Testville", "billing_state": "OH", "billing_zip": "45000", "care_type": "Assisted Living",
         "status": "Active", "phone": "", "lifetime_revenue": 0, "outstanding_ar": 0, "chow_current_account": "",
         "duplicate_of_account": "", "note": ""}
    a.update(kw)
    return a


def proposal(fp, acct, title, **kw):
    p = {"fingerprint": fp, "grp": "loc:" + fp, "sort": 1, "klass": "rename", "action": "update", "title": title,
         "account_id": acct["account_id"], "fields": {"name": "New Name " + fp}, "before": acct, "rule_met": True,
         "alt_group": None, "allow_needs_review": False,
         "evidence": {"location": {"name": "Testville Care", "city": "Testville", "state": "OH", "slug": fp},
                      "score": {"total": 85, "rows": [{"signal": "Street", "site": "1 Test Way", "crm": "1 Test Way",
                                                       "match": True, "points": 40, "max": 40},
                                                      {"signal": "Phone", "site": "555", "crm": "", "match": False,
                                                       "points": 0, "max": 10}]},
                      "rule": {"met": True, "text": "Rule text."}, "billing": None, "account": dict(acct, contacts=[]),
                      "others": [], "nearest": [], "reasons": ["Same street."], "suggestion": "",
                      "changes": [{"field": "name", "label": "Name", "from": acct["name"], "to": "New Name " + fp}],
                      "writes": [{"method": "PATCH", "path": "/api/v1/accounts/" + acct["account_id"],
                                  "body": {"name": "New Name " + fp}}]}}
    p.update(kw)
    return p


@pytest.fixture
def env():
    accts = [account("ACC1", "Testville Care"), account("ACC2", "Sampleton Care"), account("ACC3", "Orphan Care")]
    fake = crm_mod.FakeCRM(accts)
    store = Store(":memory:")
    rid = store.start_run("test")
    store.sync_proposals(rid, [proposal("a", accts[0], "Rename Testville"),
                               proposal("b", accts[1], "Rename Sampleton"),
                               proposal("c", accts[2], "Call on Orphan", rule_met=False, allow_needs_review=True)])
    store.finish_run(rid, "ok", "3 locations read.", 3, 3, ["a", "b", "c"],
                     [{"slug": "a", "name": "Testville Care", "city": "Testville", "state": "OH", "klass": "rename",
                       "needs_call": False, "score": 85, "account_id": "ACC1", "account_name": "Testville Care", "detail": ""}])
    app = create_app(store, fake, CFG, "rehearsal", lambda: SITE, fake.list_accounts(), SITE)
    yield app.test_client(), store, fake
    store.close()


def pid(store, title):
    return next(p["id"] for p in store.list_proposals() if p["title"] == title)


def test_queue_shows_titles_and_banner(env):
    client, _, _ = env
    html = client.get("/").get_data(as_text=True)
    assert "Rename Testville" in html and "Rename Sampleton" in html and "Call on Orphan" in html
    assert "Rehearsal: a copy of the CRM in memory. Nothing here reaches the real CRM." in html
    assert html.index("Needs your call") < html.index("Rule met")
    assert "Set Needs Review instead" in html and html.count("Set Needs Review instead") == 1


def test_approve_writes_and_moves_to_decided(env):
    client, store, fake = env
    r = client.post(f"/proposals/{pid(store, 'Rename Testville')}/approve", data={"note": "ok"})
    assert r.status_code == 302 and "#g-loc-a" in r.headers["Location"]
    assert fake.accounts["ACC1"]["name"] == "New Name a"
    assert "Rename Testville" not in client.get("/").get_data(as_text=True)
    decided = client.get("/decided").get_data(as_text=True)
    assert "Rename Testville" in decided and "approved" in decided
    assert "verified" in decided


def test_reject_writes_nothing(env):
    client, store, fake = env
    client.post(f"/proposals/{pid(store, 'Rename Sampleton')}/reject")
    assert fake.writes == []
    assert store.get_proposal(pid(store, "Rename Sampleton"))["status"] == "rejected"


def test_needs_review_only_when_allowed(env):
    client, store, fake = env
    client.post(f"/proposals/{pid(store, 'Rename Testville')}/needs-review")
    assert fake.writes == [] and store.get_proposal(pid(store, "Rename Testville"))["status"] == "pending"
    client.post(f"/proposals/{pid(store, 'Call on Orphan')}/needs-review")
    assert fake.accounts["ACC3"]["status"] == "Needs Review"
    assert store.get_proposal(pid(store, "Call on Orphan"))["status"] == "needs_review"


def test_stale_proposal_writes_nothing(env):
    client, store, fake = env
    fake.accounts["ACC1"]["name"] = "Changed Elsewhere"
    client.post(f"/proposals/{pid(store, 'Rename Testville')}/approve")
    assert fake.writes == []
    p = store.get_proposal(pid(store, "Rename Testville"))
    assert p["status"] == "stale"
    html = client.get("/").get_data(as_text=True)
    assert "Stale" in html and "/approve" not in html.split("Rename Testville")[1].split("Rename Sampleton")[0]


def test_bad_audit_row_shows_banner(env):
    client, store, _ = env
    store.add_audit(1, "ACC1", "PATCH", "/x", {}, {}, {}, {}, False, "Read-back mismatch.")
    assert "The last write did not verify" in client.get("/").get_data(as_text=True)


def test_other_pages_and_run(env):
    client, _, _ = env
    for path in ("/decided", "/locations", "/audit", "/check"):
        assert client.get(path).status_code == 200, path
    assert "Testville Care" in client.get("/locations").get_data(as_text=True)
    assert client.post("/run").status_code == 302


def test_a_page_on_another_website_cannot_post_a_decision(env):
    client, store, fake = env
    target = f"/proposals/{pid(store, 'Rename Testville')}/approve"
    assert client.post(target, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post(target, base_url="http://evil.example").status_code == 403  # a foreign name pointed at this machine
    assert fake.writes == [] and store.get_proposal(pid(store, "Rename Testville"))["status"] == "pending"
    assert client.post(target, headers={"Origin": "http://localhost"}).status_code == 302 and len(fake.writes) == 1


def test_queue_shows_the_least_certain_cards_first(env):
    client, store, fake = env
    accts = fake.list_accounts()
    def scored(fp, acct, title, total, **kw):
        p = proposal(fp, acct, title, **kw)
        p["evidence"]["score"]["total"] = total
        return p
    store.sync_proposals(store.start_run("order"), [
        scored("high", accts[0], "Card scoring 85", 85, rule_met=False),
        scored("low", accts[1], "Card scoring 45", 45, rule_met=False),
        scored("pick", accts[2], "Card with two choices", 60, rule_met=False, alt_group="choice"),
        scored("sure", accts[0], "Rule met card", 100)])
    page = client.get("/").get_data(as_text=True)
    order = [page.index(t) for t in ("Card with two choices", "Card scoring 45", "Card scoring 85", "Rule met card")]
    assert order == sorted(order)


def test_cards_under_the_billing_rule_get_a_marker_and_their_own_section(env):
    client, store, fake = env
    accts = fake.list_accounts()
    owed = proposal("owed", accts[0], "Card with billing history")
    owed["evidence"]["billing"] = {"lifetime_revenue": 51250, "outstanding_ar": 3800, "protected": True, "text": "Billing rule."}
    store.sync_proposals(store.start_run("billing"), [owed, proposal("plain", accts[1], "Plain rule met card")])
    page = client.get("/").get_data(as_text=True)
    assert "Revenue $51,250, owed $3,800" in page
    assert page.index("Billing rule applies") < page.index("Card with billing history") < page.index("Plain rule met card")


def test_two_options_for_one_account_are_one_decision(env):
    client, store, fake = env
    acct = fake.list_accounts()[0]
    replace = proposal("replace", acct, "Testville Care: replace the address", grp="pair", sort=0, alt_group="pair", rule_met=False,
                       fields={"billing_street": "9 New St"})
    keep = proposal("keep", acct, "Testville Care: keep the address, add a note", grp="pair", sort=1, alt_group="pair", rule_met=False,
                    fields={"note": "Building at 9 New St."})
    keep["evidence"]["suggestion"] = "Suggested. The address is the billing address."
    store.sync_proposals(store.start_run("pair"), [replace, keep])
    page = client.get("/").get_data(as_text=True)
    assert "Testville Care: replace the address?" in page and "If you reject (suggested):" in page
    no, yes = pid(store, "Testville Care: replace the address"), pid(store, "Testville Care: keep the address, add a note")
    assert client.post(f"/proposals/{no}/reject-for/{yes}", data={"note": "billing address"}).status_code == 302
    assert store.get_proposal(no)["status"] == "rejected" and store.get_proposal(yes)["status"] == "approved"
    assert fake.writes == [("PATCH", "ACC1", {"note": "Building at 9 New St."})] and fake.accounts["ACC1"]["billing_street"] == "1 Test Way"
    assert client.post(f"/proposals/{no}/reject-for/{yes}").status_code == 302 and len(fake.writes) == 1  # a second click does nothing
