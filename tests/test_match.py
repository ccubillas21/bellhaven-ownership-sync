"""The matcher, the score and the proposals, on the made-up world in tests/world.py."""
import pytest

import match
from world import BELL, accounts, cfg, contacts, locations

TODAY = "2026-01-02"


def run(accts=None, locs=None, config=None, today=TODAY):
    summary, proposals = match.propose(locs or locations(), accts or accounts(), contacts(), config or cfg(echo="E1"), today)
    return {r["slug"]: r for r in summary}, proposals


def for_group(proposals, grp):
    return [p for p in proposals if p["grp"] == grp]


def test_dirty_address_is_a_confident_match_with_nothing_to_write():
    rows, proposals = run()
    assert rows["alpha"]["klass"] == match.CONFIDENT and rows["alpha"]["score"] == 100 and not rows["alpha"]["needs_call"]
    assert for_group(proposals, "alpha") == []  # "Road West" vs "Rd W" is cosmetic and is never proposed


def test_zip_typo_becomes_a_fix_and_never_a_create():
    rows, proposals = run()
    (p,) = for_group(proposals, "bravo")
    assert p["action"] == "update" and p["account_id"] == "B1" and p["fields"] == {"billing_zip": "40002"}
    assert rows["bravo"]["score"] == 85 and p["rule_met"] is False and p["allow_needs_review"] is True


def test_same_name_in_another_state_scores_zero_and_is_left_alone():
    rows, proposals = run()
    (p,) = for_group(proposals, "charlie")
    assert p["action"] == "create" and p["fields"]["parent_id"] == BELL and p["fields"]["billing_state"] == "OH"
    lookalike = next(o for o in p["evidence"]["others"] if o["account_id"] == "C1")
    assert lookalike["score"] == 0 and "different state" in lookalike["why"]
    assert not [q for q in proposals if q["account_id"] == "C1"]


def test_new_account_never_carries_revenue_or_money_owed():
    _, proposals = run()
    for p in proposals:
        body = p["fields"].get("create") if p["action"] == "chow_create_link" else p["fields"] if p["action"] == "create" else {}
        assert "lifetime_revenue" not in body and "outstanding_ar" not in body


def test_cluster_keeps_the_highest_score_and_marks_the_rest_as_duplicates():
    rows, proposals = run()
    made = {p["account_id"]: p for p in for_group(proposals, "delta")}
    assert rows["delta"]["account_id"] == "D1" and set(made) == {"D2", "D3"}  # nothing to change on D1 itself
    for p in made.values():
        assert p["klass"] == match.DUPLICATE and p["fields"]["duplicate_of_account"] == "D1" and p["fields"]["status"] == "Inactive"
        assert p["rule_met"] is True
    assert "note" not in made["D2"]["fields"]                       # no contacts on it: exactly the two fields
    assert "Tia Lind (Admissions Director)" in made["D3"]["fields"]["note"] and "D1" in made["D3"]["fields"]["note"]


def test_shared_address_costs_ten_points():
    rows, _ = run()
    assert rows["delta"]["score"] == 90  # street 40 + zip 15 + name 20 + administrator 15 + phone 10 - 10 shared


def test_a_tie_proposes_nothing_until_a_person_picks():
    rows, proposals = run(config=cfg())
    assert rows["echo"]["klass"] == match.TIE and rows["echo"]["needs_call"] and for_group(proposals, "echo") == []
    # ...and the tied accounts are not mistaken for anything else meanwhile
    assert not [p for p in proposals if p["account_id"] in ("E1", "E2", "E3")]


def test_a_tie_broken_in_config_still_comes_to_the_reviewer():
    rows, proposals = run(config=cfg(echo="E1"))
    made = {p["account_id"]: p for p in for_group(proposals, "echo")}
    assert made["E1"]["fields"] == {"parent_id": BELL, "name": "Bellhaven of Echo"}
    assert made["E2"]["fields"]["duplicate_of_account"] == "E1" and made["E3"]["fields"]["duplicate_of_account"] == "E1"
    assert rows["echo"]["score"] == 45 and all(p["rule_met"] is False for p in made.values())


def test_override_is_ignored_when_it_is_not_one_of_the_tied_accounts():
    rows, proposals = run(config=cfg(echo="A1"))
    assert rows["echo"]["klass"] == match.TIE and for_group(proposals, "echo") == []


def test_revenue_and_money_owed_means_new_account_plus_link():
    _, proposals = run()
    (p,) = for_group(proposals, "foxtrot")
    assert p["klass"] == match.CHOW and p["action"] == "chow_create_link" and p["account_id"] == "F1"
    assert set(p["fields"]) == {"create"} and p["fields"]["create"]["parent_id"] == BELL
    assert p["fields"]["create"]["care_type"] == "Skilled Nursing"  # website wording mapped to the CRM's


def test_revenue_but_nothing_owed_is_reparented_directly():
    _, proposals = run()
    (p,) = for_group(proposals, "golf")
    assert p["action"] == "update" and p["fields"] == {"parent_id": BELL} and p["rule_met"] is True
    assert "Not both above zero" in p["evidence"]["billing"]["text"]


def test_po_box_offers_two_choices_and_suggests_keeping_it():
    _, proposals = run()
    replace, keep = for_group(proposals, "hotel")  # the replacement is shown first, the suggested choice second
    assert keep["alt_group"] == replace["alt_group"] and keep["alt_group"]
    assert set(keep["fields"]) == {"note"} and "800 Spruce Ct" in keep["fields"]["note"] and "PO Box 9" in keep["fields"]["note"]
    assert replace["fields"] == {"billing_street": "800 Spruce Ct"}
    assert keep["rule_met"] is False and replace["rule_met"] is False


def test_po_box_note_is_not_proposed_twice():
    accts = accounts()
    next(a for a in accts if a["account_id"] == "H1")["note"] = "[2026-01-01 ownership sync] Building address: 800 Spruce Ct."
    _, proposals = run(accts=accts)
    assert [p["fields"] for p in for_group(proposals, "hotel")] == [{"billing_street": "800 Spruce Ct"}]


def test_address_only_match_is_flagged_and_look_alike_person_does_not_count():
    rows, proposals = run()
    (p,) = for_group(proposals, "india")  # the CRM contact is Ivy Ives, the website says Ida Ives
    assert p["fields"] == {"name": "Bellhaven at India Ridge"} and rows["india"]["score"] == 55 and p["rule_met"] is False


def test_sold_with_billing_history_gets_the_link_and_nothing_else():
    _, proposals = run()
    (p,) = for_group(proposals, "account:S1")
    assert p["klass"] == match.CHOW and p["action"] == "update" and p["fields"] == {"chow_current_account": "S2"}
    assert not [q for q in proposals if q["account_id"] == "S2"]


def test_gone_from_the_website_with_nothing_at_the_address_is_needs_review():
    _, proposals = run()
    (p,) = for_group(proposals, "account:T1")
    assert p["klass"] == match.GONE and p["fields"]["status"] == "Needs Review" and "Verify ownership" in p["fields"]["note"]
    assert "parent_id" not in p["fields"] and p["rule_met"] is True


def test_sold_without_billing_history_comes_to_the_reviewer():
    _, proposals = run()
    (p,) = for_group(proposals, "account:U1")
    assert p["fields"]["status"] == "Needs Review" and "Buyer Care of Uniform" in p["fields"]["note"] and p["rule_met"] is False


def test_unrelated_and_parent_accounts_are_never_proposed():
    _, proposals = run()
    touched = {p["account_id"] for p in proposals}
    assert not touched & {"X1", "C1", "S2", "U2", "A1", "D1", "P-BELL", "P-OLD", "P-BUY"}


def test_fingerprint_ignores_the_date_but_follows_the_evidence():
    _, monday = run(today="2026-01-05")
    _, tuesday = run(today="2026-01-06")
    assert [p["fingerprint"] for p in monday] == [p["fingerprint"] for p in tuesday]
    accts = accounts()
    next(a for a in accts if a["account_id"] == "B1")["phone"] = "(555) 999-9999"  # one signal less for Bravo
    _, changed = run(accts=accts)
    before, after = for_group(monday, "bravo")[0], for_group(changed, "bravo")[0]
    assert before["fingerprint"] != after["fingerprint"]
    assert len({p["fingerprint"] for p in monday}) == len(monday)


def test_flagged_accounts_are_skipped_on_the_next_run():
    accts = accounts()
    by_id = {a["account_id"]: a for a in accts}
    by_id["D2"].update(duplicate_of_account="D1", status="Inactive")
    by_id["S1"]["chow_current_account"] = "S2"
    rows, proposals = run(accts=accts)
    assert [p["account_id"] for p in for_group(proposals, "delta")] == ["D3"]
    assert for_group(proposals, "account:S1") == []
    assert not [p for p in proposals if p["account_id"] == "S2"]  # the buyer's account does not become "gone" or "new"


def test_after_a_chow_the_new_account_is_the_match_and_the_old_one_is_left_alone():
    accts = accounts()
    old = next(a for a in accts if a["account_id"] == "F1")
    old["chow_current_account"] = "F2"
    accts.append(dict(old, account_id="F2", parent_id=BELL, lifetime_revenue=0, outstanding_ar=0, chow_current_account="",
                      phone="(555) 100-0006"))
    rows, proposals = run(accts=accts)
    assert rows["foxtrot"]["account_id"] == "F2" and rows["foxtrot"]["klass"] == match.CONFIDENT
    assert for_group(proposals, "foxtrot") == []


def test_unknown_care_offering_stops_the_run():
    locs = locations()
    locs[0]["care_offerings"] = ["Hospice"]
    with pytest.raises(match.Stop, match="Hospice"):
        run(locs=locs)


def test_one_line_config_change_adds_phone_to_the_fixes():
    config = cfg(echo="E1")
    config["sync"]["fields"].append("phone")
    _, proposals = run(config=config)
    (p,) = for_group(proposals, "india")
    assert p["fields"] == {"name": "Bellhaven at India Ridge", "phone": "(555) 100-0009"}


def test_create_is_flagged_when_an_account_shares_the_street():
    accts = accounts()
    next(a for a in accts if a["account_id"] == "I1").update(name="Totally Other Name", billing_zip="49999")  # renamed AND a bad zip
    rows, proposals = run(accts=accts)
    (p,) = for_group(proposals, "india")
    assert p["action"] == "create" and p["rule_met"] is False and rows["india"]["needs_call"]
    assert any("Careful: Totally Other Name" in r for r in p["evidence"]["reasons"])
    (clean,) = for_group(proposals, "charlie")
    assert clean["rule_met"] is True  # a same-name account in another state does not trigger it


def test_best_match_that_is_not_active_proposes_nothing_for_the_location():
    accts = accounts()
    next(a for a in accts if a["account_id"] == "D1")["status"] = "Inactive"
    rows, proposals = run(accts=accts)
    assert rows["delta"]["klass"] == match.NOT_ACTIVE and rows["delta"]["needs_call"] and for_group(proposals, "delta") == []
    assert not [p for p in proposals if p["account_id"] in ("D1", "D2", "D3")]  # and none of them is called "gone"


def test_extra_account_with_billing_history_is_linked_or_flagged_never_a_duplicate():
    import rules
    accts = accounts()
    by_id = {a["account_id"]: a for a in accts}
    by_id["D2"].update(lifetime_revenue=9000, outstanding_ar=700)   # the old owner's copy
    by_id["D3"].update(lifetime_revenue=8000, outstanding_ar=600)   # a second Bellhaven copy
    _, proposals = run(accts=accts)
    made = {p["account_id"]: p for p in for_group(proposals, "delta")}
    assert made["D2"]["fields"] == {"chow_current_account": "D1"} and made["D2"]["rule_met"] is False
    assert made["D3"]["fields"]["status"] == "Needs Review" and "duplicate_of_account" not in made["D3"]["fields"]
    for p in made.values():  # every card the matcher makes must be approvable
        assert rules.check_guards(p, accts, cfg(echo="E1")) == []


def test_an_inactive_account_at_the_address_is_not_a_buyer():
    accts = accounts()
    next(a for a in accts if a["account_id"] == "S2")["status"] = "Inactive"
    _, proposals = run(accts=accts)
    (p,) = for_group(proposals, "account:S1")
    assert p["fields"]["status"] == "Needs Review" and "chow_current_account" not in p["fields"]
