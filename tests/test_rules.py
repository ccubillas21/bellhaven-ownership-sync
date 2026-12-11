"""The billing rule and the guards. The guards must hold even when a proposal is wrong or hand-made."""
import rules
from world import BELL, OLD, accounts, cfg


def guard(action, account_id, fields, accts=None, **extra):
    return rules.check_guards(dict({"action": action, "account_id": account_id, "fields": fields}, **extra), accts or accounts(), cfg())


def acct(account_id, accts=None):
    return next(a for a in (accts or accounts()) if a["account_id"] == account_id)


def test_billing_rule_needs_revenue_and_money_owed_together():
    base = {"parent_id": OLD}
    assert rules.parent_move(dict(base, lifetime_revenue=50000, outstanding_ar=2000), BELL) == "chow"
    assert rules.parent_move(dict(base, lifetime_revenue=50000, outstanding_ar=0), BELL) == "reparent"
    assert rules.parent_move(dict(base, lifetime_revenue=0, outstanding_ar=2000), BELL) == "reparent"
    assert rules.parent_move(dict(base, lifetime_revenue=0, outstanding_ar=0), BELL) == "reparent"
    assert rules.parent_move({"parent_id": BELL, "lifetime_revenue": 9, "outstanding_ar": 9}, BELL) == "none"


def test_reparenting_a_protected_account_is_refused_whoever_approves():
    problems = guard("update", "F1", {"parent_id": BELL})
    assert problems and "parent must not change" in " ".join(problems)
    assert guard("update", "G1", {"parent_id": BELL}) == []  # revenue but nothing owed: allowed


def test_an_account_is_only_ever_moved_under_bellhaven():
    assert guard("update", "G1", {"parent_id": "P-BUY"})


def test_old_owner_account_with_billing_history_takes_only_the_link():
    assert guard("update", "F1", {"name": "Something Else"})
    assert guard("update", "F1", {"status": "Needs Review", "note": "x"})


def test_protected_account_is_never_a_duplicate_or_inactive():
    assert guard("update", "S1", {"duplicate_of_account": "A1", "status": "Inactive"})
    assert guard("update", "S1", {"status": "Inactive"})
    assert guard("update", "S1", {"status": "Needs Review", "note": "check"}) == []  # flagging it is allowed


def test_chow_link_stands_alone_and_points_at_another_operators_live_account():
    assert guard("update", "S1", {"chow_current_account": "S2"}) == []
    assert guard("update", "S1", {"chow_current_account": "S2", "status": "Inactive"})
    assert guard("update", "S1", {"chow_current_account": "A1"})      # same parent: not a change of ownership
    assert guard("update", "S1", {"chow_current_account": "NOPE"})
    assert guard("update", "U1", {"chow_current_account": "U2"})      # no billing history: the link is not for this


def test_duplicate_needs_a_live_bellhaven_account_to_point_at():
    assert guard("update", "D2", {"duplicate_of_account": "D1", "status": "Inactive"}) == []
    assert guard("update", "D2", {"duplicate_of_account": "D1"})                          # must go Inactive in the same write
    assert guard("update", "E2", {"duplicate_of_account": "E1", "status": "Inactive"})    # E1 is not under Bellhaven yet
    assert guard("update", "D2", {"duplicate_of_account": "D2", "status": "Inactive"})


def test_fields_outside_the_list_are_never_written():
    assert guard("update", "A1", {"lifetime_revenue": 1})
    assert guard("update", "A1", {"phone": "(555) 000-0000"})  # phone is evidence only unless config adds it
    assert guard("update", "A1", {"status": "Closed"})
    assert guard("update", "NOPE", {"name": "x"})


def new_account(**changes):
    return dict({"name": "Bellhaven of Victor", "parent_id": BELL, "billing_street": "1 New St", "billing_city": "Victor",
                 "billing_state": "OH", "billing_zip": "40099", "care_type": "Assisted Living", "phone": "", "status": "Active", "note": ""}, **changes)


def test_create_is_allowed_only_for_a_facility_the_crm_does_not_have():
    assert guard("create", None, new_account()) == []
    assert guard("create", None, new_account(billing_street="100 Oak Road West", billing_zip="40001"))       # A1 is there
    assert guard("create", None, new_account(name="Bellhaven of Bravo", billing_city="Bravo"))               # same name and city
    assert guard("create", None, new_account(billing_street="600 Cedar Dr", billing_zip="40006"))            # old owner's account is there
    assert guard("create", None, new_account(parent_id=OLD))
    assert guard("create", None, new_account(lifetime_revenue=50000))
    assert guard("create", None, new_account(billing_zip=""))


def chow(account_id, accts=None, **changes):
    body = new_account(name="Bellhaven of Foxtrot", billing_street="600 Cedar Dr", billing_city="Foxtrot", billing_zip="40006", **changes)
    return guard("chow_create_link", account_id, {"create": body}, accts)


def test_chow_create_needs_billing_history_and_no_bellhaven_account_there_yet():
    assert chow("F1") == []
    accts = accounts()
    accts.append(dict(acct("F1", accts), account_id="F2", parent_id=BELL, lifetime_revenue=0, outstanding_ar=0))
    assert chow("F1", accts)                                                        # the new account already exists
    assert chow("F1", accts, ) and chow("F1", accts) != []
    assert rules.check_guards({"action": "chow_create_link", "account_id": "F1", "created_account_id": "F2",
                               "fields": {"create": new_account(name="Bellhaven of Foxtrot", billing_street="600 Cedar Dr",
                                                                billing_city="Foxtrot", billing_zip="40006")}}, accts, cfg()) == []  # a retry of the same proposal
    body = new_account(name="Bellhaven of Golf", billing_street="700 Walnut Ln", billing_city="Golf", billing_zip="40007")
    assert guard("chow_create_link", "G1", {"create": body})                         # nothing owed: re-parent instead


def test_duplicate_and_link_must_be_about_the_same_building():
    assert guard("update", "D2", {"duplicate_of_account": "A1", "status": "Inactive"})   # A1 is a live Bellhaven account, elsewhere
    assert guard("update", "S1", {"chow_current_account": "U2"})                          # a live account of another operator, elsewhere
    body = new_account(name="Bellhaven of Foxtrot", billing_street="1 Wrong St", billing_city="Foxtrot", billing_zip="40006")
    assert guard("chow_create_link", "F1", {"create": body})
