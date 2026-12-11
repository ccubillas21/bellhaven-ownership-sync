"""Two CRM clients with the same five methods.

HttpCRM  the real API. Reads always work. Writes raise unless it was built with live=True.
FakeCRM  an in-memory copy for tests and for rehearsal mode. It has no network code, so it cannot touch the real CRM.
"""
import copy
import os
from datetime import datetime, timezone

import requests


class WritesDisabled(Exception):
    pass


class HttpCRM:
    def __init__(self, base, token, live=False):
        self.base = base.rstrip("/")
        self.api = self.base + "/api/v1"
        self.live = live
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"

    @classmethod
    def from_env(cls, live=False):
        """Reads BASE and CRM_TOKEN from .env. The token is never printed or logged."""
        from dotenv import load_dotenv
        from config import ROOT
        load_dotenv(ROOT / ".env")
        return cls(os.environ["BASE"], os.environ["CRM_TOKEN"], live=live)

    def _call(self, method, path, **kw):
        r = self.session.request(method, self.api + path, timeout=30, **kw)
        if not r.ok:
            raise RuntimeError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}")
        return r.json()

    def _list(self, path):
        rows, page = [], 1
        while True:
            d = self._call("GET", path, params={"page": page, "page_size": 100})
            rows += d["data"]
            if len(rows) >= d["total"] or not d["data"]:
                return rows
            page += 1

    def list_accounts(self):
        return self._list("/accounts")

    def list_contacts(self):
        return self._list("/contacts")

    def get_account(self, account_id):
        return self._call("GET", f"/accounts/{account_id}")

    def create_account(self, fields):
        if not self.live:
            raise WritesDisabled("This client is read-only. Start the app with --live to write to the CRM.")
        return self._call("POST", "/accounts", json=fields)

    def update_account(self, account_id, fields):
        if not self.live:
            raise WritesDisabled("This client is read-only. Start the app with --live to write to the CRM.")
        return self._call("PATCH", f"/accounts/{account_id}", json=fields)


class FakeCRM:
    """Behaves like the API as far as it is known. `drop` names fields the fake silently ignores on a write,
    to test that the read-back check catches a write that did not stick."""
    live = False

    def __init__(self, accounts, contacts=(), drop=()):
        self.accounts = {a["account_id"]: copy.deepcopy(a) for a in accounts}
        self.contacts = copy.deepcopy(list(contacts))
        self.drop = set(drop)
        self.writes = []  # (method, account_id, fields) in order
        self._next = 1

    def _stamp(self, account):
        parent = self.accounts.get(account.get("parent_id") or "")
        account["parent_name"] = parent["name"] if parent else ""
        account["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")

    def list_accounts(self):
        return copy.deepcopy(list(self.accounts.values()))

    def list_contacts(self):
        return copy.deepcopy(self.contacts)

    def get_account(self, account_id):
        if account_id not in self.accounts:
            raise RuntimeError(f"GET /accounts/{account_id} -> HTTP 404: Account not found")
        return copy.deepcopy(self.accounts[account_id])

    def create_account(self, fields):
        account = {"account_id": f"FAKE{self._next:06d}", "name": "", "parent_id": "", "parent_name": "", "billing_street": "",
                   "billing_city": "", "billing_state": "", "billing_zip": "", "care_type": "", "status": "Active", "phone": "",
                   "lifetime_revenue": 0, "outstanding_ar": 0, "chow_current_account": "", "duplicate_of_account": "", "note": "",
                   "created_by_candidate": True}
        self._next += 1
        account.update({k: v for k, v in fields.items() if k not in self.drop})
        self._stamp(account)
        self.accounts[account["account_id"]] = account
        self.writes.append(("POST", account["account_id"], dict(fields)))
        return copy.deepcopy(account)

    def update_account(self, account_id, fields):
        account = self.accounts[account_id]
        account.update({k: v for k, v in fields.items() if k not in self.drop})
        self._stamp(account)
        self.writes.append(("PATCH", account_id, dict(fields)))
        return copy.deepcopy(account)
