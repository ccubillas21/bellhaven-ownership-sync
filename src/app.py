"""Local review app. A reviewer reads each proposal with its evidence and approves or rejects it.
Only an approval writes to the CRM (through apply.py).

  .venv/bin/python src/app.py [--live] [--port 5057]

Rehearsal (default): a copy of the CRM in memory, so nothing can reach the real CRM.
Live (--live): approving writes to the real CRM. The queue is only filled when someone presses "Run the pipeline again".
"""
import argparse
import json
import secrets
from datetime import datetime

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
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").strftime("%b %d, %H:%M UTC")
        except (TypeError, ValueError):
            return value or "—"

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
        return render_template("queue.html", sections=[("Needs your call", calls), ("Billing rule applies: revenue and money owed", money), ("Rule met", met)],
                               run=store.latest_run(), counts=store.counts(),
                               bad_write=bool(audit) and not audit[-1]["ok"])

    @app.post("/proposals/<int:pid>/approve")
    def approve(pid):
        return decide(lambda note: apply.approve(store, crm, cfg, pid, note), pid)

    @app.post("/proposals/<int:pid>/reject")
    def reject(pid):
        return decide(lambda note: apply.reject(store, pid, note), pid)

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
