"""Decide one proposal. This is the only code path that can write to the CRM.

approve:  fetch the CRM again -> stale check -> guards -> write -> read back and compare -> audit -> record the decision.
A refusal, a stale proposal or a read-back mismatch stops right there and shows on the card.

Canary from the terminal (one proposal, with the real CRM):  .venv/bin/python src/apply.py <proposal id> --live
"""
import sys
import threading
from datetime import date

import rules

IGNORED = ("updated_at",)  # the CRM stamps this on every write
ONE_AT_A_TIME = threading.Lock()  # a double click on Approve must never become two writes


class WriteProblem(Exception):
    pass


def _changed(before, now):
    """Field names that differ between two copies of an account."""
    return sorted(k for k in set(before) | set(now) if k not in IGNORED and k != "contacts" and before.get(k) != now.get(k))


def _fresh(store, crm, pid):
    """The pending proposal and the CRM as it is now, or a result that says why not."""
    p = store.get_proposal(pid)
    if p is None or p["status"] != "pending":
        return None, None, {"ok": False, "message": "This proposal is not pending."}
    accounts = crm.list_accounts()
    if p["account_id"]:
        now = next((a for a in accounts if a["account_id"] == p["account_id"]), None)
        changed = ["the account no longer exists"] if now is None else _changed(p["before"], now)
        if changed:  # the proposal was made on evidence that is no longer true
            message = "Stale: the account changed in the CRM since this was proposed (" + ", ".join(changed) + "). Nothing was written. Run the pipeline again."
            store.decide(pid, "stale", message)
            return None, None, {"ok": False, "stale": True, "message": message}
    return p, accounts, None


def _refuse(store, pid, problems):
    message = "Refused, nothing was written. " + " ".join(problems)
    store.set_error(pid, message)
    return {"ok": False, "refused": True, "message": message}


def _update(store, crm, pid, account_id, fields, before):
    """PATCH, then read the account back: every field written must hold, and no other field may have moved."""
    path = f"/api/v1/accounts/{account_id}"
    try:
        response = crm.update_account(account_id, fields)
        after = crm.get_account(account_id)
    except Exception as e:
        store.add_audit(pid, account_id, "PATCH", path, fields, before, str(e), None, False, "The write or the read-back failed.")
        raise WriteProblem(f"The update of {account_id} failed: {e}")
    not_applied = sorted(k for k, v in fields.items() if after.get(k) != v)
    moved = [k for k in _changed(before, after) if k not in fields and not (k == "parent_name" and "parent_id" in fields)]
    ok = not not_applied and not moved
    message = "Written and verified." if ok else f"Read-back mismatch. Not applied: {not_applied or 'none'}. Changed unexpectedly: {moved or 'none'}."
    store.add_audit(pid, account_id, "PATCH", path, fields, before, response, after, ok, message)
    if not ok:
        raise WriteProblem(f"{message} Account {account_id}. Stop and look at it before any other write.")
    return after


def _create(store, crm, p, body, known_ids):
    """POST a new account once, remember its id straight away, then read it back and compare.
    A retry never posts again: it re-checks the account the first attempt made."""
    path, new_id, response = "/api/v1/accounts", p.get("created_account_id"), "retry: no new request"
    retry = bool(new_id)
    if not retry:
        try:
            response = crm.create_account(body)
        except Exception as e:
            store.add_audit(p["id"], None, "POST", path, body, None, str(e), None, False, "The create failed.")
            raise WriteProblem(f"The create failed: {e}")
        new_id = response.get("account_id") if isinstance(response, dict) else None
        if not new_id:  # the API's create response is undocumented: find the one account that was not there before
            fresh = [a["account_id"] for a in crm.list_accounts() if a["account_id"] not in known_ids and a["name"] == body["name"]]
            new_id = fresh[0] if len(fresh) == 1 else None
        if not new_id:
            store.add_audit(p["id"], None, "POST", path, body, None, response, None, False, "The create returned no account id.")
            raise WriteProblem("The create returned no account id. An account may exist now: look in the CRM before doing anything else.")
        store.set_created_account(p["id"], new_id)
    after = crm.get_account(new_id)
    not_applied = sorted(k for k, v in body.items() if after.get(k) != v and not (retry and k == "note"))
    extra = [k for k in ("lifetime_revenue", "outstanding_ar", "chow_current_account", "duplicate_of_account") if after.get(k)]
    ok = not not_applied and not extra
    message = "Created and verified." if ok else f"Read-back mismatch on the new account. Not applied: {not_applied or 'none'}. Unexpected values: {extra or 'none'}."
    store.add_audit(p["id"], new_id, "POST", path, body, None, response, after, ok, message)
    if not ok:
        raise WriteProblem(f"{message} Account {new_id}. Stop and look at it before any other write.")
    return new_id


def approve(store, crm, cfg, pid, note=""):
    with ONE_AT_A_TIME:  # the second click waits, then finds the proposal already decided
        return _approve(store, crm, cfg, pid, note)


def _approve(store, crm, cfg, pid, note):
    p, accounts, problem = _fresh(store, crm, pid)
    if problem:
        return problem
    refusals = rules.check_guards(p, accounts, cfg)
    if refusals:
        return _refuse(store, pid, refusals)
    known_ids = {a["account_id"] for a in accounts}
    try:
        if p["action"] == "update":
            _update(store, crm, pid, p["account_id"], p["fields"], p["before"])
            message = "Written to the CRM and verified by reading it back."
        elif p["action"] == "create":
            new_id = _create(store, crm, p, p["fields"], known_ids)
            message = f"New account {new_id} created and verified by reading it back."
        else:  # chow_create_link: the new account first, then the link on the old one, and nothing else on the old one
            new_id = _create(store, crm, p, p["fields"]["create"], known_ids)
            _update(store, crm, pid, p["account_id"], {"chow_current_account": new_id}, p["before"])
            message = f"New account {new_id} created; the old account now links to it. Both verified by reading them back."
    except WriteProblem as e:
        store.set_error(pid, str(e))
        return {"ok": False, "failed": True, "message": str(e)}
    store.decide(pid, "approved", note)
    _supersede(store, pid, "approved")
    return {"ok": True, "message": message}


def reject(store, pid, note=""):
    """Record a rejection. Nothing is written to the CRM, and a re-run will not propose it again."""
    p = store.get_proposal(pid)
    if p is None or p["status"] != "pending":
        return {"ok": False, "message": "This proposal is not pending."}
    store.decide(pid, "rejected", note)
    return {"ok": True, "message": "Rejected. Nothing was written, and it will not be proposed again unless the evidence changes."}


def set_needs_review(store, crm, cfg, pid, note="", today=None):
    """Instead of the proposed fix, flag the account for someone to investigate: status Needs Review plus a note."""
    with ONE_AT_A_TIME:
        return _set_needs_review(store, crm, cfg, pid, note, today)


def _set_needs_review(store, crm, cfg, pid, note, today):
    p, accounts, problem = _fresh(store, crm, pid)
    if problem:
        return problem
    if not p["allow_needs_review"]:
        return _refuse(store, pid, ["Needs Review is only offered on cards where the matching rule is not met."])
    before = p["before"]
    text = f"[{today or date.today().isoformat()} ownership sync] Set to Needs Review in the review queue instead of: {p['title']}." + (f" {note}" if note else "")
    fields = {"status": "Needs Review", "note": (before.get("note") + "\n" if before.get("note") else "") + text}
    refusals = rules.check_guards({"action": "update", "account_id": p["account_id"], "fields": fields}, accounts, cfg)
    if refusals:
        return _refuse(store, pid, refusals)
    try:
        _update(store, crm, pid, p["account_id"], fields, before)
    except WriteProblem as e:
        store.set_error(pid, str(e))
        return {"ok": False, "failed": True, "message": str(e)}
    store.decide(pid, "needs_review", note)
    _supersede(store, pid, "set to Needs Review")
    return {"ok": True, "message": "Account set to Needs Review with a note, verified by reading it back."}


def _supersede(store, pid, what):
    """Alternatives exclude each other: once one is decided with a write, the others leave the queue."""
    for other in store.alternatives(pid):
        if other["status"] in ("pending", "stale"):
            store.decide(other["id"], "superseded", f"The alternative (#{pid}) was {what}.")


if __name__ == "__main__":
    import config
    from crm import HttpCRM
    from store import Store
    if len(sys.argv) < 2 or not sys.argv[1].isdigit():
        sys.exit("usage: apply.py <proposal id> [--live]")
    live_store = Store(config.ROOT / "state" / "sync.db")
    result = approve(live_store, HttpCRM.from_env(live="--live" in sys.argv), config.load(), int(sys.argv[1]), "canary from the terminal")
    print(result["message"])
    for row in live_store.list_audit(int(sys.argv[1])):
        print(f"  {row['at']} {row['method']} {row['path']} ok={row['ok']} {row['message']}")
    sys.exit(0 if result["ok"] else 1)
