"""Local SQLite store for the review pipeline (standard library only).

Three tables:
  runs       - one row per pipeline run (status, counts, slugs, summary).
  proposals  - every suggested CRM fix, keyed by fingerprint, with its decision.
               Decided proposals are never re-proposed by later runs.
  audit      - append-only log of every CRM write attempt (before/after/response).
"""
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

DECIDED = ("approved", "rejected", "needs_review", "superseded")
OPEN = ("pending", "stale", "obsolete")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, message TEXT, location_count INTEGER, stated_count INTEGER,
  slugs TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT UNIQUE NOT NULL,
  grp TEXT, sort INTEGER, klass TEXT, action TEXT, title TEXT, account_id TEXT,
  fields TEXT, before TEXT, evidence TEXT, rule_met INTEGER, alt_group TEXT,
  allow_needs_review INTEGER, status TEXT NOT NULL, decided_at TEXT, decided_note TEXT,
  created_account_id TEXT, last_error TEXT, first_run_id INTEGER, last_run_id INTEGER,
  created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, proposal_id INTEGER, account_id TEXT,
  method TEXT, path TEXT, body TEXT, before TEXT, response TEXT, after TEXT,
  ok INTEGER, message TEXT);
"""
_CONTENT = ("grp", "sort", "klass", "action", "title", "account_id", "fields", "before",
            "evidence", "rule_met", "alt_group", "allow_needs_review")
_JSON = {"fields", "before", "evidence", "slugs", "summary", "body", "response", "after"}
_BOOL = {"rule_met", "allow_needs_review", "ok"}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row(row):
    """Convert a sqlite Row to a dict, decoding JSON and boolean columns."""
    if row is None:
        return None
    out = {}
    for k in row.keys():
        v = row[k]
        if k in _JSON and v is not None:
            v = json.loads(v)
        elif k in _BOOL and v is not None:
            v = bool(v)
        out[k] = v
    return out


def _content(p):
    """Content column values of an input proposal, encoded for storage."""
    vals = {k: p.get(k) for k in _CONTENT}
    vals["alt_group"] = p.get("alt_group")
    vals["allow_needs_review"] = int(bool(p.get("allow_needs_review", False)))
    vals["rule_met"] = int(bool(p["rule_met"]))
    for k in ("fields", "before", "evidence"):
        vals[k] = json.dumps(vals[k], sort_keys=True)
    return vals


class Store:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if str(path) != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA)
        self.lock = threading.Lock()

    def close(self):
        self.db.close()

    def _write(self, sql, args=()):
        with self.lock, self.db:
            return self.db.execute(sql, args).lastrowid

    def _all(self, sql, args=()):
        with self.lock:
            return [_row(r) for r in self.db.execute(sql, args).fetchall()]

    # --- runs ---
    def start_run(self, source):
        """Insert a run with status 'running' and return its id."""
        return self._write("INSERT INTO runs (source, started_at, status) VALUES (?,?,'running')",
                           (source, _now()))

    def finish_run(self, run_id, status, message="", location_count=None, stated_count=None,
                   slugs=None, summary=None):
        """Close a run as 'ok' or 'stopped'."""
        self._write("UPDATE runs SET finished_at=?, status=?, message=?, location_count=?, "
                    "stated_count=?, slugs=?, summary=? WHERE id=?",
                    (_now(), status, message, location_count, stated_count,
                     json.dumps(slugs, sort_keys=True), json.dumps(summary, sort_keys=True), run_id))

    def latest_run(self):
        """Most recent finished run (ok or stopped)."""
        rows = self._all("SELECT * FROM runs WHERE status IN ('ok','stopped') ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

    def last_good_run(self):
        """Most recent run with status 'ok'."""
        rows = self._all("SELECT * FROM runs WHERE status='ok' ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

    # --- proposals ---
    def sync_proposals(self, run_id, proposals):
        """Reconcile a run's proposals with the store in one transaction; return counts.
        Pending or stale proposals this run no longer produces become obsolete."""
        fps = [p["fingerprint"] for p in proposals]
        if len(set(fps)) != len(fps):
            raise ValueError("duplicate fingerprint in proposals")
        counts = dict.fromkeys(("new", "already_decided", "still_pending", "reopened", "obsolete"), 0)
        now = _now()
        with self.lock, self.db:
            for p in proposals:
                v = _content(p)
                cur = self.db.execute("SELECT id, status FROM proposals WHERE fingerprint=?",
                                      (p["fingerprint"],)).fetchone()
                if cur is None:
                    cols = ["fingerprint", "status", "first_run_id", "last_run_id", "created_at", "updated_at"] + list(v)
                    args = [p["fingerprint"], "pending", run_id, run_id, now, now] + list(v.values())
                    self.db.execute(f"INSERT INTO proposals ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", args)
                    counts["new"] += 1
                elif cur["status"] in DECIDED:
                    self.db.execute("UPDATE proposals SET last_run_id=? WHERE id=?", (run_id, cur["id"]))
                    counts["already_decided"] += 1
                else:
                    reopen = cur["status"] != "pending"
                    sets = ", ".join(f"{k}=?" for k in v)
                    extra = ", status='pending', last_error=NULL" if reopen else ""
                    self.db.execute(f"UPDATE proposals SET {sets}, last_run_id=?, updated_at=?{extra} WHERE id=?",
                                    list(v.values()) + [run_id, now, cur["id"]])
                    counts["reopened" if reopen else "still_pending"] += 1
            marks = ",".join("?" * len(fps))
            cur = self.db.execute("UPDATE proposals SET status='obsolete', updated_at=? WHERE status IN ('pending','stale')"
                                  + (f" AND fingerprint NOT IN ({marks})" if fps else ""), [now] + fps)
            counts["obsolete"] = cur.rowcount
        return counts

    def get_proposal(self, pid):
        """One proposal by id, or None."""
        rows = self._all("SELECT * FROM proposals WHERE id=?", (pid,))
        return rows[0] if rows else None

    def list_proposals(self, status=None):
        """Proposals ordered by grp, sort, id; optionally filtered by one or several statuses."""
        if status is None:
            return self._all("SELECT * FROM proposals ORDER BY grp, sort, id")
        sts = [status] if isinstance(status, str) else list(status)
        return self._all(f"SELECT * FROM proposals WHERE status IN ({','.join('?' * len(sts))}) "
                         "ORDER BY grp, sort, id", sts)

    def alternatives(self, pid):
        """Other proposals sharing this one's non-empty alt_group."""
        p = self.get_proposal(pid)
        if not p or not p["alt_group"]:
            return []
        return self._all("SELECT * FROM proposals WHERE alt_group=? AND id!=? ORDER BY grp, sort, id",
                         (p["alt_group"], pid))

    def decide(self, pid, status, note=""):
        """Set a proposal's status (DECIDED or OPEN) and note."""
        if status not in DECIDED and status not in OPEN:
            raise ValueError(f"unknown status: {status}")
        decided = _now() if status in DECIDED else None
        err = ", last_error=NULL" if status in DECIDED else ""
        self._write(f"UPDATE proposals SET status=?, decided_note=?, decided_at=?, updated_at=?{err} WHERE id=?",
                    (status, note, decided, _now(), pid))

    def set_error(self, pid, message):
        """Store last_error; status unchanged."""
        self._write("UPDATE proposals SET last_error=?, updated_at=? WHERE id=?", (message, _now(), pid))

    def set_created_account(self, pid, account_id):
        """Remember the CRM account created for a 'create' proposal."""
        self._write("UPDATE proposals SET created_account_id=?, updated_at=? WHERE id=?",
                    (account_id, _now(), pid))

    def counts(self):
        """{status: number of proposals}."""
        return {r["status"]: r["n"] for r in
                self._all("SELECT status, COUNT(*) AS n FROM proposals GROUP BY status")}

    # --- audit ---
    def add_audit(self, proposal_id, account_id, method, path, body, before, response, after, ok, message=""):
        """Append one CRM write attempt to the audit log; return its id."""
        j = lambda x: json.dumps(x, sort_keys=True)
        return self._write("INSERT INTO audit (at, proposal_id, account_id, method, path, body, before, "
                           "response, after, ok, message) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (_now(), proposal_id, account_id, method, path, j(body), j(before),
                            j(response), j(after), int(bool(ok)), message))

    def list_audit(self, proposal_id=None):
        """Audit rows, oldest first; optionally for one proposal."""
        if proposal_id is None:
            return self._all("SELECT * FROM audit ORDER BY id")
        return self._all("SELECT * FROM audit WHERE proposal_id=? ORDER BY id", (proposal_id,))
