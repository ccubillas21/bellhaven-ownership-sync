"""The billing rule (CHOW) and the guards. Pure functions, no network.

The guards run right before every write, on freshly fetched accounts, whoever clicked approve.
They return plain-English reasons to refuse. An empty list means the write may go ahead.
"""
from normalize import clean_street, clean_text, zip5

STATUSES = ("Active", "Inactive", "Needs Review")
UPDATE_FIELDS = {"name", "parent_id", "billing_street", "billing_zip", "care_type", "phone", "status", "note",
                 "duplicate_of_account", "chow_current_account"}
# Revenue and money owed are not in this list, so they can never be copied onto a new account.
CREATE_FIELDS = {"name", "parent_id", "billing_street", "billing_city", "billing_state", "billing_zip",
                 "care_type", "phone", "status", "note"}


def is_protected(account):
    """Revenue history AND money still owed: billing needs this account preserved."""
    return (account.get("lifetime_revenue") or 0) > 0 and (account.get("outstanding_ar") or 0) > 0


def is_handled(account):
    """Already flagged as a duplicate, or as the old side of a change of ownership. Re-runs leave it alone."""
    return bool(account.get("duplicate_of_account") or account.get("chow_current_account"))


def parent_move(account, target_parent_id):
    """What the billing rule says when an account should sit under another parent.
    'none'      it is already there
    'chow'      revenue history AND money owed: do not touch it; create a new account and link old to new
    'reparent'  no revenue history, or nothing owed: change the parent directly"""
    if account.get("parent_id") == target_parent_id:
        return "none"
    return "chow" if is_protected(account) else "reparent"


def same_address(account, street, zip_code, abbreviations):
    return bool(account.get("billing_street")) and zip5(account.get("billing_zip")) == zip5(zip_code) \
        and clean_street(account["billing_street"], abbreviations) == clean_street(street, abbreviations)


def same_name_and_city(account, name, city, state):
    return clean_text(account.get("name")) == clean_text(name) and clean_text(account.get("billing_city")) == clean_text(city) \
        and clean_text(account.get("billing_state")) == clean_text(state)


def check_guards(proposal, accounts, cfg):
    """Reasons to refuse this proposal's write, given the CRM as it is right now."""
    by_id = {a["account_id"]: a for a in accounts}
    action, fields = proposal["action"], proposal["fields"]
    if action == "update":
        return _check_update(by_id.get(proposal["account_id"]), fields, by_id, cfg)
    if action == "create":
        return _check_create(fields, accounts, cfg, bellhaven_only=False, skip=proposal.get("created_account_id"))
    if action == "chow_create_link":
        old = by_id.get(proposal["account_id"])
        if old is None:
            return ["The old account no longer exists in the CRM."]
        problems = []
        if not is_protected(old):
            problems.append("The old account has no revenue history with money owed, so the billing rule says change its parent directly.")
        if old["parent_id"] == cfg["crm"]["bellhaven_parent_id"]:
            problems.append("The old account is already under Bellhaven.")
        if is_handled(old):
            problems.append("The old account is already linked or flagged.")
        new = fields["create"]
        if not same_address(old, new.get("billing_street"), new.get("billing_zip"), cfg["street_abbreviations"]):
            problems.append("The new account is not at the old account's address, so it is not the same facility.")
        return problems + _check_create(fields["create"], accounts, cfg, bellhaven_only=True, skip=proposal.get("created_account_id"))
    return [f"Unknown action: {action}."]


def _check_update(now, fields, by_id, cfg):
    bellhaven, abbreviations = cfg["crm"]["bellhaven_parent_id"], cfg["street_abbreviations"]
    if now is None:
        return ["The account no longer exists in the CRM."]
    problems = []
    allowed = UPDATE_FIELDS if "phone" in cfg["sync"]["fields"] else UPDATE_FIELDS - {"phone"}
    if not fields:
        problems.append("Nothing to write.")
    if set(fields) - allowed:
        problems.append(f"These fields are never written: {', '.join(sorted(set(fields) - allowed))}.")
    if "status" in fields and fields["status"] not in STATUSES:
        problems.append(f"Status must be one of {', '.join(STATUSES)}.")
    protected = is_protected(now)
    if "parent_id" in fields and fields["parent_id"] != bellhaven:
        problems.append("This system only ever moves an account under the Bellhaven parent.")
    if protected:
        why = "Billing rule: this account has revenue history and money owed."
        if "parent_id" in fields:
            problems.append(f"{why} Its parent must not change. Create a new account and link the old one to it instead.")
        if "duplicate_of_account" in fields or fields.get("status") == "Inactive":
            problems.append(f"{why} It is never marked as a duplicate or set Inactive here.")
        if "chow_current_account" in fields and set(fields) != {"chow_current_account"}:
            problems.append(f"{why} On a change of ownership it gets the link and nothing else.")
        elif now["parent_id"] != bellhaven and set(fields) != {"chow_current_account"}:
            problems.append(f"{why} It belongs to another operator, so only the change-of-ownership link may be set on it.")
    if "duplicate_of_account" in fields:
        keep = by_id.get(fields["duplicate_of_account"])
        if fields.get("status") != "Inactive":
            problems.append("A duplicate must be set Inactive in the same write.")
        if keep is None or keep["account_id"] == now["account_id"]:
            problems.append("The account to keep does not exist.")
        elif not (keep["parent_id"] == bellhaven and keep["status"] == "Active" and not is_handled(keep)):
            problems.append(f"The account to keep ({keep['name']}) is not an active account under Bellhaven yet. Approve its own card first.")
        elif not same_address(keep, now["billing_street"], now["billing_zip"], abbreviations):
            problems.append(f"The account to keep ({keep['name']}) is not at the same address, so this is not a duplicate of it.")
    if "chow_current_account" in fields:
        target = by_id.get(fields["chow_current_account"])
        if not protected:
            problems.append("The change-of-ownership link is only for accounts with revenue history and money owed.")
        if now.get("chow_current_account"):
            problems.append("This account is already linked to a current owner's account.")
        if target is None or target["account_id"] == now["account_id"]:
            problems.append("The current owner's account does not exist.")
        elif target["status"] != "Active" or is_handled(target) or target["parent_id"] == now["parent_id"]:
            problems.append(f"The current owner's account ({target['name']}) must be active, unflagged and under a different parent.")
        elif not same_address(target, now["billing_street"], now["billing_zip"], abbreviations):
            problems.append(f"The current owner's account ({target['name']}) is not at the same address.")
    return problems


def _check_create(body, accounts, cfg, bellhaven_only, skip=None):
    """A create is permanent (the API has no delete), so this is the strictest check.
    bellhaven_only=True is the change-of-ownership case: the old owner's account at the address is expected,
    but a Bellhaven account there means the facility already has its new account."""
    bellhaven, abbreviations = cfg["crm"]["bellhaven_parent_id"], cfg["street_abbreviations"]
    problems = []
    if set(body) - CREATE_FIELDS:
        problems.append(f"These fields are never set on a new account: {', '.join(sorted(set(body) - CREATE_FIELDS))}.")
    missing = [k for k in ("name", "billing_street", "billing_city", "billing_state", "billing_zip") if not body.get(k)]
    if missing:
        problems.append(f"The new account is missing: {', '.join(missing)}.")
    if body.get("parent_id") != bellhaven:
        problems.append("A new account is only ever created under the Bellhaven parent.")
    if body.get("status") != "Active":
        problems.append("A new account is created Active.")
    if missing:
        return problems
    for a in accounts:
        if a["account_id"] == skip or is_handled(a) or (bellhaven_only and a["parent_id"] != bellhaven):
            continue
        if same_address(a, body["billing_street"], body["billing_zip"], abbreviations):
            problems.append(f"An account already exists at this address: {a['name']} ({a['account_id']}). Creating another would make a duplicate.")
        elif same_name_and_city(a, body["name"], body["billing_city"], body["billing_state"]):
            problems.append(f"An account named {a['name']} already exists in {a['billing_city']} ({a['account_id']}). Creating another would make a duplicate.")
    return problems
