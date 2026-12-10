"""Data explorer: one local HTML page to READ the raw data side by side. Evidence only, no decisions, no writes.

For each website location it lists every CRM account that shares its zip or street number, or that has a contact
with the exact administrator name, and shows which of those signals agree. Then: Bellhaven accounts no website
location points to, and every account in one searchable table.
Run:  .venv/bin/python tools/explore.py   ->  explore.html
"""
import glob, html, json, re
from pathlib import Path

from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parent.parent
RAW = Path(sorted(glob.glob(str(ROOT / "data" / "raw" / "*/")))[-1])
BELLHAVEN = "0015QAPLGS3FVYEEEM"
e = lambda v: html.escape(str(v if v is not None else ""))

SUFFIX = {"street": "st", "road": "rd", "avenue": "ave", "drive": "dr", "lane": "ln", "boulevard": "blvd", "pike": "pk", "court": "ct",
          "west": "w", "east": "e", "north": "n", "south": "s", "northwest": "nw", "northeast": "ne"}


def norm_street(s):
    words = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower()).split()
    return " ".join(SUFFIX.get(w, w) for w in words)


def lines(path):
    t = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", " ", path.read_text(encoding="utf-8"))
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return [l.strip() for l in t.split("\n") if l.strip()]


def after(L, label, stop=("Care Offerings", "Administrator", "Phone", "← Back to all communities")):
    if label not in L:
        return []
    i, out = L.index(label) + 1, []
    while i < len(L) and L[i] not in stop:
        out.append(L[i]); i += 1
    return out


site = []
for f in sorted(RAW.glob("site/*.html")):
    if f.name.startswith("_"):
        continue
    L = lines(f)
    addr = after(L, "Address")
    m = re.match(r"(.+),\s*([A-Z]{2})\s+(\d{5})", addr[1] if len(addr) > 1 else "")
    site.append({"slug": f.stem, "name": L[L.index("Address") - 1], "street": addr[0] if addr else "",
                 "city": m[1] if m else "", "state": m[2] if m else "", "zip": m[3] if m else "",
                 "care": after(L, "Care Offerings"), "admin": " ".join(after(L, "Administrator")), "phone": " ".join(after(L, "Phone"))})

acc = json.loads((RAW / "crm_accounts.json").read_text())
con = json.loads((RAW / "crm_contacts.json").read_text())
by_id = {a["account_id"]: a for a in acc}
contacts_of = {}
for c in con:
    contacts_of.setdefault(c["account_id"], []).append(c)

num = lambda s: (re.match(r"\s*(\d+)", s or "") or [None, None])[1]
PARENTS = {a["parent_id"] for a in acc if a["parent_id"]}
# Name similarity is shown as EVIDENCE only (fuzzy). "Bellhaven" and filler words are dropped so it compares the distinctive part.
FILLER = {"bellhaven", "the", "of", "at", "and", "senior", "living", "care", "center", "centre", "healthcare", "health"}
norm_name = lambda n: " ".join(w for w in re.sub(r"[^a-z0-9 ]", " ", (n or "").lower()).split() if w not in FILLER)
pointed = set()


def money(a):
    rev, ar = a.get("lifetime_revenue") or 0, a.get("outstanding_ar") or 0
    tag = ' <b class="chow">REV+AR</b>' if rev > 0 and ar > 0 else ""
    return f"rev ${rev:,.0f} · AR ${ar:,.0f}{tag}"


def contacts_html(a, admin=None):
    out = []
    for c in contacts_of.get(a["account_id"], []):
        hit = ' class="ok"' if admin and c["name"] == admin else ""
        out.append(f'<span{hit}>{e(c["name"])} ({e(c["title"])}{"" if c.get("is_active", True) else ", inactive"})</span>')
    return "<br>".join(out) or "<i>none</i>"


# Every account by cleaned street + zip, so an account's "neighbours at the same address" can be shown.
addr_index = {}
for a in acc:
    if a["billing_street"]:
        addr_index.setdefault((norm_street(a["billing_street"]), a["billing_zip"]), []).append(a)


def same_address(a):
    others = [b for b in addr_index.get((norm_street(a["billing_street"]), a["billing_zip"]), []) if b is not a]
    return "<br>".join(f"<b>{e(b['name'])}</b> · {e(b['parent_name'] or 'no parent')} · {money(b)}" for b in others) or "<i>none</i>"


def paragraphs(path):
    """Whole paragraphs and notice boxes of a site page, as plain text."""
    raw = path.read_text(encoding="utf-8")
    blocks = re.findall(r"(?s)<p[^>]*>(.*?)</p>", raw) + re.findall(r'(?s)<div class="notice">(.*?)</div>', raw)
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", b))).strip() for b in blocks]


# What the website says about itself (home and about pages): ownership history and its own location count.
facts = []
for page_file in ("_page_home.html", "_page_about.html"):
    if (RAW / "site" / page_file).exists():
        facts += [p for p in paragraphs(RAW / "site" / page_file) if re.search(r"proudly serve|welcome", p, re.I)]

cards = []
for s in site:
    cands = {}
    for a in acc:
        why = []
        if a["billing_zip"] == s["zip"]:
            why.append("zip")
        if num(a["billing_street"]) and num(a["billing_street"]) == num(s["street"]):
            why.append("street #")
        if s["admin"] and any(c["name"] == s["admin"] for c in contacts_of.get(a["account_id"], [])):
            why.append("administrator")
        score = fuzz.token_set_ratio(norm_name(a["name"]), norm_name(s["name"]))
        if score >= 85 and a["account_id"] not in PARENTS:
            why.append(f"name ~{score:.0f}%")
        if why:
            cands[a["account_id"]] = why
    rows = []
    for aid, why in sorted(cands.items(), key=lambda kv: -len(kv[1])):
        a = by_id[aid]
        if len(why) >= 2:
            pointed.add(aid)
        same_street = norm_street(a["billing_street"]) == norm_street(s["street"])
        rows.append(f"""<tr><td>{e(a['name'])}<div class="id">{e(aid)}</div></td><td>{e(a['parent_name'] or '— no parent —')}</td>
<td>{e(a['billing_street'])}<br>{e(a['billing_city'])} {e(a['billing_state'])} {e(a['billing_zip'])}
<div class="{'ok' if same_street else 'warn'}">street {'same' if same_street else 'differs'} after cleanup</div></td>
<td>{e(a['care_type'])}<br>{e(a['phone'])}{' <span class="ok">phone same</span>' if a['phone'] == s['phone'] else ''}</td>
<td>{e(a['status'])}<br>{money(a)}</td><td>{contacts_html(a, s['admin'])}</td><td>{', '.join(why)}</td></tr>""")
    flag = "" if rows else ' <span class="warn">no CRM account shares zip, street # or administrator</span>'
    cards.append(f"""<section class="card" data-text="{e((s['name'] + ' ' + s['city']).lower())}"><h3>{e(s['name'])}{flag}</h3>
<p class="site">Website: {e(s['street'])}, {e(s['city'])}, {e(s['state'])} {e(s['zip'])} · {e(', '.join(s['care']))} · Administrator <b>{e(s['admin'])}</b> · {e(s['phone'])} · <code>/communities/{e(s['slug'])}</code></p>
{'<table><tr><th>CRM account</th><th>Parent</th><th>Address</th><th>Care / phone</th><th>Status / money</th><th>Contacts (green = same name as site administrator)</th><th>Shares</th></tr>' + ''.join(rows) + '</table>' if rows else ''}</section>""")

orphans = [a for a in acc if a["parent_id"] == BELLHAVEN and a["account_id"] not in pointed]
orph_rows = "".join(f"<tr><td>{e(a['name'])}<div class='id'>{e(a['account_id'])}</div></td><td>{e(a['billing_street'])}, {e(a['billing_city'])} {e(a['billing_zip'])}</td><td>{e(a['status'])}</td><td>{money(a)}</td><td>{contacts_html(a)}</td><td>{same_address(a)}</td></tr>" for a in orphans)
all_rows = "".join(f"<tr data-text='{e((a['name'] + ' ' + (a['parent_name'] or '') + ' ' + (a['billing_city'] or '')).lower())}'><td>{e(a['name'])}<div class='id'>{e(a['account_id'])}</div></td><td>{e(a['parent_name'] or '—')}</td><td>{e(a['billing_street'])}, {e(a['billing_city'])} {e(a['billing_state'])} {e(a['billing_zip'])}</td><td>{e(a['care_type'])}</td><td>{e(a['status'])}</td><td>{money(a)}</td><td>{len(contacts_of.get(a['account_id'], []))}</td></tr>" for a in sorted(acc, key=lambda a: (a['parent_name'] or 'zzz', a['name'])))

page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Bellhaven data explorer</title><style>
body{{font:14px/1.45 system-ui,Segoe UI,sans-serif;margin:24px;color:#1d2433;background:#f7f8fa}} h1{{margin:0 0 4px}} .sub{{color:#5b6475;margin:0 0 16px}}
nav button{{font:inherit;padding:6px 12px;margin-right:6px;border:1px solid #c9ced8;background:#fff;border-radius:6px;cursor:pointer}} nav button.on{{background:#1d2433;color:#fff}}
input{{font:inherit;padding:6px 10px;width:320px;margin:12px 0;border:1px solid #c9ced8;border-radius:6px}}
.card{{background:#fff;border:1px solid #e2e5eb;border-radius:8px;padding:12px 16px;margin:12px 0}} .card h3{{margin:0 0 4px}} .site{{margin:0 0 8px;color:#38404f}}
table{{border-collapse:collapse;width:100%;background:#fff}} th,td{{border-top:1px solid #eceef2;padding:6px 8px;text-align:left;vertical-align:top}} th{{background:#f1f3f6;font-weight:600}}
.id{{color:#8a92a3;font-size:12px}} .ok{{color:#0a7a45;font-weight:600}} .warn{{color:#b45309;font-weight:600}} .chow{{color:#fff;background:#b42318;padding:0 4px;border-radius:3px}}
@media (max-width:760px){{body{{margin:12px}} table{{display:block;overflow-x:auto;white-space:normal}} th,td{{min-width:120px}} input{{width:100%;box-sizing:border-box}} nav button{{margin:0 4px 6px 0}}}}
.tab{{display:none}} .tab.on{{display:block}} code{{font-size:12px;color:#5b6475}}</style></head><body>
<h1>Bellhaven data explorer</h1><p class="sub">Raw snapshot {e(RAW.name)} · {len(site)} website locations · {len(acc)} CRM accounts · {len(con)} contacts. <b>Evidence only.</b> Nothing here decides or writes anything.</p>
<section class="card"><b>What the website says about itself</b> (home and about pages)<ul>{''.join(f'<li>{e(f)}</li>' for f in facts)}</ul></section>
<nav><button class="on" data-t="t1">Website → CRM ({len(site)})</button><button data-t="t2">Bellhaven accounts with no strong link ({len(orphans)})</button><button data-t="t3">All accounts ({len(acc)})</button></nav>
<input id="q" placeholder="Filter by name, city or parent…">
<div id="t1" class="tab on">{''.join(cards)}</div>
<div id="t2" class="tab"><p>CRM accounts under the Bellhaven parent that no website location reaches with two or more shared signals.</p><table><tr><th>Account</th><th>Address</th><th>Status</th><th>Money</th><th>Contacts</th><th>Other CRM accounts at the same address</th></tr>{orph_rows}</table></div>
<div id="t3" class="tab"><table><tr><th>Account</th><th>Parent</th><th>Address</th><th>Care</th><th>Status</th><th>Money</th><th>Contacts</th></tr>{all_rows}</table></div>
<script>
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{{document.querySelectorAll('nav button,.tab').forEach(x=>x.classList.remove('on'));b.classList.add('on');document.getElementById(b.dataset.t).classList.add('on')}});
document.getElementById('q').oninput=ev=>{{const q=ev.target.value.toLowerCase();document.querySelectorAll('[data-text]').forEach(el=>el.style.display=el.dataset.text.includes(q)?'':'none')}};
</script></body></html>"""
(ROOT / "explore.html").write_text(page, encoding="utf-8")
# Body-only copy for publishing as a private artifact (the artifact adds its own document skeleton).
(ROOT / "explore_artifact.html").write_text(re.sub(r"(?s)^.*?<head>|</head><body>|</body></html>$", "", page), encoding="utf-8")
print(f"explore.html: {len(site)} locations, {sum(1 for c in cards if 'no CRM account shares' in c)} with no candidate, {len(orphans)} Bellhaven accounts with no strong link")
