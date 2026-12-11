import pytest

from store import Store


def prop(fp, title="Rename Testville Care", **kw):
    d = dict(fingerprint=fp, grp="testville", sort=1, klass="rename", action="update", title=title,
             account_id="ACC1", fields={"name": "Testville Care"}, before={"name": "Old"},
             evidence={"site": "Testville Care"}, rule_met=True)
    d.update(kw)
    return d


@pytest.fixture
def s():
    st = Store(":memory:")
    yield st
    st.close()


def run(s):
    return s.start_run("live")


def test_insert_then_still_pending(s):
    r1 = run(s)
    assert s.sync_proposals(r1, [prop("a"), prop("b")]) == {
        "new": 2, "already_decided": 0, "still_pending": 0, "reopened": 0, "obsolete": 0}
    r2 = run(s)
    c = s.sync_proposals(r2, [prop("a"), prop("b")])
    assert c["still_pending"] == 2 and c["new"] == 0
    rows = s.list_proposals()
    assert len(rows) == 2 and all(p["status"] == "pending" and p["last_run_id"] == r2 for p in rows)
    assert rows[0]["rule_met"] is True and rows[0]["allow_needs_review"] is False


def test_decided_never_reproposed(s):
    s.sync_proposals(run(s), [prop("a"), prop("b")])
    a, b = s.list_proposals()
    s.decide(a["id"], "approved", "ok")
    s.decide(b["id"], "rejected", "no")
    a1, b1 = s.get_proposal(a["id"]), s.get_proposal(b["id"])
    r2 = run(s)
    c = s.sync_proposals(r2, [prop("a", title="Changed"), prop("b", title="Changed")])
    assert c["already_decided"] == 2 and c["new"] == 0 and c["obsolete"] == 0
    for old in (a1, b1):
        new = s.get_proposal(old["id"])
        assert new["title"] == "Rename Testville Care"
        assert new["status"] == old["status"] and new["decided_at"] == old["decided_at"]
        assert new["decided_at"] and new["last_run_id"] == r2


def test_obsolete_then_reopened(s):
    s.sync_proposals(run(s), [prop("a"), prop("b")])
    c = s.sync_proposals(run(s), [prop("a")])
    assert c["obsolete"] == 1
    b = s.list_proposals("obsolete")[0]
    assert b["fingerprint"] == "b"
    c = s.sync_proposals(run(s), [prop("a"), prop("b")])
    assert c["reopened"] == 1 and s.get_proposal(b["id"])["status"] == "pending"


def test_stale_reopens_with_refreshed_before(s):
    s.sync_proposals(run(s), [prop("a")])
    pid = s.list_proposals()[0]["id"]
    s.decide(pid, "stale")
    s.set_error(pid, "before changed")
    c = s.sync_proposals(run(s), [prop("a", before={"name": "Newer"})])
    p = s.get_proposal(pid)
    assert c["reopened"] == 1 and p["status"] == "pending"
    assert p["before"] == {"name": "Newer"} and p["last_error"] is None


def test_decided_missing_stays_decided(s):
    s.sync_proposals(run(s), [prop("a")])
    pid = s.list_proposals()[0]["id"]
    s.decide(pid, "rejected")
    c = s.sync_proposals(run(s), [])
    assert c["obsolete"] == 0 and s.get_proposal(pid)["status"] == "rejected"


def test_duplicate_fingerprint_rolls_back(s):
    with pytest.raises(ValueError):
        s.sync_proposals(run(s), [prop("a"), prop("a")])
    assert s.list_proposals() == []


def test_alternatives_and_decide_validation(s):
    s.sync_proposals(run(s), [prop("a", alt_group="g1"), prop("b", alt_group="g1", sort=2),
                              prop("c", alt_group="g2"), prop("d", alt_group=None)])
    by = {x["fingerprint"]: x for x in s.list_proposals()}
    a, b, c, d = by["a"], by["b"], by["c"], by["d"]
    assert [p["id"] for p in s.alternatives(a["id"])] == [b["id"]]
    assert s.alternatives(c["id"]) == [] and s.alternatives(d["id"]) == []
    with pytest.raises(ValueError):
        s.decide(a["id"], "bogus")
    s.decide(a["id"], "approved")
    s.set_error(a["id"], "boom")
    s.decide(a["id"], "approved")
    assert s.get_proposal(a["id"])["last_error"] is None
    s.decide(a["id"], "pending")
    assert s.get_proposal(a["id"])["decided_at"] is None
    assert s.counts() == {"pending": 4}


def test_runs(s):
    r1 = s.start_run("live")
    assert s.latest_run() is None
    s.finish_run(r1, "ok", location_count=35, stated_count=35, slugs=["x", "y"], summary=[{"slug": "x", "n": 1}])
    r2 = s.start_run("snap.html")
    s.finish_run(r2, "stopped", message="count mismatch")
    assert s.latest_run()["id"] == r2 and s.latest_run()["status"] == "stopped"
    good = s.last_good_run()
    assert good["id"] == r1 and good["slugs"] == ["x", "y"] and good["summary"] == [{"slug": "x", "n": 1}]
    assert good["location_count"] == 35 and good["finished_at"].endswith("Z")


def test_audit(s):
    s.sync_proposals(run(s), [prop("a")])
    pid = s.list_proposals()[0]["id"]
    s.add_audit(pid, "ACC1", "PATCH", "/accounts/ACC1", {"name": "New"}, {"name": "Old"}, {"id": "ACC1"}, {"name": "New"}, True)
    s.add_audit(None, None, "POST", "/accounts", None, None, "boom", None, False, "failed")
    rows = s.list_audit()
    assert [r["method"] for r in rows] == ["PATCH", "POST"]
    assert rows[0]["ok"] is True and rows[1]["ok"] is False
    assert rows[0]["body"] == {"name": "New"} and rows[0]["before"] == {"name": "Old"}
    assert rows[0]["after"] == {"name": "New"} and rows[1]["response"] == "boom"
    assert [r["id"] for r in s.list_audit(pid)] == [rows[0]["id"]]


def test_file_backed(tmp_path):
    path = tmp_path / "sub" / "store.db"
    st = Store(path)
    st.sync_proposals(st.start_run("live"), [prop("a")])
    st.close()
    st2 = Store(path)
    assert len(st2.list_proposals()) == 1
    st2.close()
