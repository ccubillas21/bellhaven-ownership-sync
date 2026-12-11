"""Local review app. A reviewer reads each proposal with its evidence and approves or rejects it.
Only an approval writes to the CRM (through apply.py).

  .venv/bin/python src/app.py [--live] [--port 5057]

Rehearsal (default): a copy of the CRM in memory, so nothing can reach the real CRM.
Live (--live): approving writes to the real CRM. The queue is only filled when someone presses "Run the pipeline again".
"""
import argparse
import json
import re
import secrets
from datetime import datetime, timezone

from flask import Flask, abort, flash, redirect, render_template, request

import apply
import config
import final_check
import pull
import run
import scrape
from crm import HttpCRM
from store import Store

BANNERS = {"rehearsal": "Rehearsal: a copy of the CRM in memory. Nothing here reaches the real CRM.",
           "live": "Live: approving writes to the CRM."}


SEGMENTS = (("Street", "Street"), ("Zip", "Zip"), ("Name", "Name"), ("Administrator", "Admin"), ("Phone", "Phone"))
SECTIONS = (("call", "Needs your call", "The matching rule could not settle these. Read the evidence and decide each one. Lowest points first."),
            ("money", "Billing rule applies: revenue and money owed", "These accounts have revenue history and money owed, so their parent is never changed."),
            ("met", "Rule met", "The rule settled these. Check and approve. Lowest points first."))


def present(p):
    """What a card shows, worked out from the stored proposal. Display only: nothing here changes a proposal or a decision."""
    e, f, action = p["evidence"], p["fields"], p["action"]
    to = {c["field"]: c["to"] for c in e.get("changes", [])}
    new = f.get("create") if action == "chow_create_link" else f if action == "create" else None
    if action == "create":
        effect = "Creates one new account under Bellhaven. A new account cannot be deleted afterwards."
    elif action == "chow_create_link":
        effect = "Creates a new account under Bellhaven, then links the old account to it. Nothing else on the old account changes."
    elif "duplicate_of_account" in f:
        effect = f"Marks this account as a duplicate of {to.get('duplicate_of_account', 'the account that is kept')} and sets it Inactive."
        effect += " Adds a note naming the contact still on it." if "note" in f else ""
    elif "chow_current_account" in f:
        effect = f"Links this account to {to.get('chow_current_account', 'the current owner')} as the current owner's account. Nothing else changes and nothing is created."
    elif f.get("status") == "Needs Review":
        effect = "Sets the status to Needs Review and adds a note. The parent stays as it is."
    else:
        parts = (["moves the account under Bellhaven"] if "parent_id" in f else []) \
            + ([f"renames it to “{f['name']}”"] if "name" in f else []) \
            + ([f"overwrites the street with “{f['billing_street']}”"] if "billing_street" in f else []) \
            + ([f"changes the zip to {f['billing_zip']}"] if "billing_zip" in f else []) \
            + ([f"sets the care type to {f['care_type']}"] if "care_type" in f else []) \
            + (["updates the phone"] if "phone" in f else []) \
            + (["adds a note and leaves every other field as it is"] if "note" in f else [])
        effect = ", ".join(parts) or p["title"]
        effect = effect[0].upper() + effect[1:] + "."
    strip = None
    if e.get("score"):
        rows = {r["signal"]: r for r in e["score"]["rows"]}
        segs = [{"name": name, "label": short, "max": rows[name]["max"], "hit": bool(rows[name]["match"]),
                 "site": rows[name]["site"], "crm": rows[name]["crm"]} for name, short in SEGMENTS if name in rows]
        strip = {"total": e["score"]["total"], "address": [g for g in segs if g["name"] in ("Street", "Zip")],
                 "more": [g for g in segs if g["name"] not in ("Street", "Zip")],
                 "extras": [r for r in e["score"]["rows"] if r["signal"] not in dict(SEGMENTS)]}
    kept = e["others"][0] if e.get("others") else None
    rule = (e.get("rule") or {}).get("text") or ""
    if "duplicate_of_account" in f and strip and kept and kept.get("score") is not None:
        why = (f"Lower points than the account that is kept: {strip['total']} against {kept['score']}." if kept["score"] > strip["total"]
               else f"Same points as the account that is kept: {strip['total']} each. Which one to keep was your decision.")
    elif rule:
        why = re.sub(r"^Rule (not )?met( for a new account)?: ", "", rule)
    else:
        why = (e.get("reasons") or [""])[0]
    billing = e.get("billing") or {}
    reasons = [r for r in e.get("reasons", []) if r != rule]  # the verdict line already says the rule
    status = "Your call." if not p["rule_met"] else "Duplicate." if "duplicate_of_account" in f else "Rule met."
    return {"status": status, "reasons": reasons, "money_text": (billing.get("text") or "").partition(". ")[2],
            "effect": effect, "strip": strip, "why": why[:1].upper() + why[1:], "new": new, "to": to,
            "money": billing if billing.get("protected") else None,
            "suggested": (e.get("suggestion") or "").startswith("Suggested"),
            "open": not p["rule_met"] or bool(billing.get("protected"))}


def bundle(cards):
    """Cards of one location in order, with two pending alternatives for the same account joined into one choice."""
    out, seen = [], set()
    for p in cards:
        mates = [q for q in cards if p["alt_group"] and q["alt_group"] == p["alt_group"] and q["status"] == "pending"]
        if p["id"] in seen:
            continue
        group = mates if len(mates) > 1 and p["status"] == "pending" else [p]
        seen.update(q["id"] for q in group)
        out.append(group)
    return out


def create_app(store, crm, cfg, mode, refresh, baseline, site_dir=None):
    app = Flask(__name__)
    app.secret_key = secrets.token_hex(16)
    state = {"site_dir": site_dir}  # the site folder of the last pipeline run in this process

    @app.before_request
    def own_pages_only():
        """A page on another website must not be able to approve a write. A decision has to be posted
        from this app's own pages, to this machine's own address."""
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if request.host.split(":")[0] not in ("127.0.0.1", "localhost") or (origin and origin != f"http://{request.host}"):
                abort(403)

    @app.template_filter("pretty")
    def pretty(value):
        return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False)

    @app.template_filter("money")
    def money(value):
        return "—" if value is None else f"${value:,.0f}"

    @app.template_filter("when")
    def when(value):
        """Stored times are UTC; show this computer's local time."""
        try:
            local = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone()
            return local.strftime("%b %d, %I:%M %p").replace(" 0", " ")
        except (TypeError, ValueError):
            return value or "—"

    @app.template_filter("plain")
    def plain(value, field=""):
        """'Cedar Trail Communities' for 'Cedar Trail Communities (Parent Account) (001FW...)'. Ids stay on account links."""
        value = str(value or "").replace(" (Parent Account)", "")
        return re.sub(r" \([0-9A-Z]{18}\)$", "", value) if field == "parent_id" else value

    app.jinja_env.globals.update(present=present)

    @app.template_filter("anchor")
    def anchor(grp):
        return "g-" + str(grp).replace(":", "-")

    @app.context_processor
    def common():
        return {"mode": mode, "banner": BANNERS[mode]}

    def decide(fn, pid):
        result = fn(request.form.get("note", "").strip())
        flash(result["message"], "ok" if result["ok"] else "problem")
        p = store.get_proposal(pid)
        return redirect("/#" + (p and anchor(p["grp"]) or ""))

    @app.get("/")
    def queue():
        cards = store.list_proposals(["pending", "stale"])
        groups = {}
        for p in cards:
            groups.setdefault(p["grp"], []).append(p)
        def doubt(group):
            """Least certain first: a group with a choice to make, then the lowest score. Cards without a score go last."""
            scores = [p["evidence"]["score"]["total"] for p in group[1] if p["evidence"].get("score")]
            return (not any(p["alt_group"] for p in group[1]), min(scores) if scores else 101, group[0])
        def billing(group):
            """A card that touches an account with revenue history and money owed: the billing rule decides it."""
            return any((p["evidence"].get("billing") or {}).get("protected") for p in group[1])
        calls = sorted((g for g in groups.items() if any(not p["rule_met"] for p in g[1])), key=doubt)
        settled = [g for g in groups.items() if all(p["rule_met"] for p in g[1])]
        money = sorted((g for g in settled if billing(g)), key=doubt)
        met = sorted((g for g in settled if not billing(g)), key=doubt)
        audit = store.list_audit()
        found = {"call": calls, "money": money, "met": met}
        sections = [(key, title, blurb, [(grp, bundle(cs)) for grp, cs in found[key]]) for key, title, blurb in SECTIONS]
        counts = store.counts()
        decided = sum(counts.get(k, 0) for k in ("approved", "rejected", "needs_review", "superseded"))
        return render_template("queue.html", sections=sections, run=store.latest_run(), counts=counts, decided=decided,
                               total=decided + len(cards), waiting={key: sum(len(cs) for _, cs in found[key]) for key in found},
                               bad_write=bool(audit) and not audit[-1]["ok"])

    @app.post("/proposals/<int:pid>/approve")
    def approve(pid):
        return decide(lambda note: apply.approve(store, crm, cfg, pid, note), pid)

    @app.post("/proposals/<int:pid>/reject")
    def reject(pid):
        return decide(lambda note: apply.reject(store, pid, note), pid)

    @app.post("/proposals/<int:pid>/reject-for/<int:instead>")
    def reject_for(pid, instead):
        """Two options for one account are one decision: reject this option and approve the other one."""
        no, yes = store.get_proposal(pid), store.get_proposal(instead)
        if not (no and yes and no["alt_group"] and no["alt_group"] == yes["alt_group"]
                and no["status"] == "pending" and yes["status"] == "pending"):
            flash("These two options are no longer both waiting. Nothing was written.", "problem")
            return redirect("/")
        note = request.form.get("note", "").strip()
        apply.reject(store, pid, note)
        result = apply.approve(store, crm, cfg, instead, note)
        done = f"Rejected: {no['title']}. " + ("Approved instead: " if result["ok"] else "The other option was not written. ")
        flash(done + (yes["title"] + ". " if result["ok"] else "") + result["message"], "ok" if result["ok"] else "problem")
        return redirect("/#" + anchor(yes["grp"]))

    @app.post("/proposals/<int:pid>/needs-review")
    def needs_review(pid):
        return decide(lambda note: apply.set_needs_review(store, crm, cfg, pid, note), pid)

    @app.post("/run")
    def run_again():
        try:
            state["site_dir"] = refresh()
            result = run.run_pipeline(store, crm, state["site_dir"], cfg, source=mode)
            flash(result["message"], "ok" if result["ok"] else "problem")
        except Exception as e:  # a failed pull must show on the page, not as a server error
            flash(f"The pipeline did not run: {e}", "problem")
        return redirect("/")

    @app.get("/decided")
    def decided():
        rows = store.list_proposals(["approved", "rejected", "needs_review", "superseded", "obsolete"])
        rows.sort(key=lambda p: (p["decided_at"] or p["updated_at"] or "", p["id"]), reverse=True)
        messages = {p["id"]: [a["message"] for a in store.list_audit(p["id"])] for p in rows}
        return render_template("decided.html", rows=rows, messages=messages)

    @app.get("/locations")
    def locations():
        last = store.last_good_run()
        rows = (last or {}).get("summary") or []
        by_slug = {}
        for p in store.list_proposals():
            by_slug.setdefault(p["grp"], []).append(p["status"])
        classes = {}
        for r in rows:
            classes[r["klass"]] = classes.get(r["klass"], 0) + 1
        return render_template("locations.html", run=last, rows=rows, by_slug=by_slug, classes=sorted(classes.items()))

    @app.get("/audit")
    def audit():
        return render_template("audit.html", rows=list(reversed(store.list_audit())))

    @app.get("/check")
    def check():
        folder = state["site_dir"] or pull.snapshots()[-1] / "site"
        parsed = scrape.parse_site(folder)
        results = final_check.final_check(parsed["locations"], parsed["stated_count"], crm.list_accounts(), baseline, cfg,
                                          pending=store.counts().get("pending", 0))
        return render_template("check.html", results=results)

    return app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--port", type=int, default=5057)
    args = ap.parse_args()
    cfg = config.load()
    if args.live:
        crm = HttpCRM.from_env(live=True)
        store = Store(config.ROOT / "state" / "sync.db")
        baseline = json.loads((pull.snapshots()[0] / "crm_accounts.json").read_text(encoding="utf-8"))
        refresh, site_dir = (lambda: pull.snapshot(crm, crm.base) / "site"), None
    else:
        site_dir, crm = run.load_snapshot("latest")
        for suffix in ("", "-wal", "-shm"):
            (config.ROOT / "state" / f"rehearsal.db{suffix}").unlink(missing_ok=True)
        store = Store(config.ROOT / "state" / "rehearsal.db")
        baseline = crm.list_accounts()
        run.run_pipeline(store, crm, site_dir, cfg, source="rehearsal")
        refresh = lambda: site_dir
    app = create_app(store, crm, cfg, "live" if args.live else "rehearsal", refresh, baseline, site_dir)
    print(f"Review app: http://127.0.0.1:{args.port}  ({'LIVE' if args.live else 'rehearsal'})")
    app.run(host="127.0.0.1", port=args.port, debug=False)


if __name__ == "__main__":
    main()
