"""A small made-up website and CRM for the tests. Every name, address, person and phone here is invented.

Each website location exercises one case:
  alpha    dirty address (Road West vs Rd W), everything matches      -> confident match, nothing to write
  bravo    zip typo in the CRM                                        -> fix the zip, never a create
  charlie  same name exists in another state                          -> create; the look-alike scores 0
  delta    three accounts at the address, one clear winner            -> two duplicates (one still holds a contact)
  echo     three accounts at the address, all tied                    -> comes to a person (config override)
  foxtrot  wrong parent, revenue AND money owed                       -> CHOW: new account + link
  golf     wrong parent, revenue but nothing owed                     -> re-parent directly
  hotel    the CRM holds a PO Box                                     -> two choices
  india    address matches but no name, administrator or phone        -> rename, flagged for the reviewer
Bellhaven accounts that are not on the website:
  sierra   revenue AND money owed, buyer's account at the address     -> CHOW out: link only
  tango    nothing at the address                                     -> Needs Review + note
  uniform  buyer's account at the address, no billing history         -> flagged for the reviewer
"""
import copy

import config

BELL, OLD, BUY = "P-BELL", "P-OLD", "P-BUY"
SNF = "Short-Term Rehabilitation & Nursing"


def cfg(**overrides):
    c = copy.deepcopy(config.load())
    c["crm"]["bellhaven_parent_id"] = BELL
    c["survivor_overrides"] = dict(overrides)
    return c


def _loc(slug, name, street, city, state, zip_code, care, admin, phone):
    return {"slug": slug, "url": "/communities/" + slug, "name": name, "street": street, "city": city, "state": state,
            "zip": zip_code, "care_offerings": care, "administrator": admin, "phone": phone}


def locations():
    return [
        _loc("alpha", "Bellhaven of Alpha", "100 Oak Road West", "Alphaville", "OH", "40001", [SNF], "Ann Able", "(555) 100-0001"),
        _loc("bravo", "Bellhaven of Bravo", "200 Pine St", "Bravo", "OH", "40002", ["Assisted Living"], "Bo Baker", "(555) 100-0002"),
        _loc("charlie", "Charlie Manor", "300 Elm St", "Charlieton", "OH", "40003", ["Assisted Living"], "Cy Cole", "(555) 100-0003"),
        _loc("delta", "Bellhaven of Delta", "400 Maple Ave", "Delta", "MI", "40004", ["Assisted Living", "Memory Support"], "Dan Dell", "(555) 100-0004"),
        _loc("echo", "Bellhaven of Echo", "500 Birch Pike", "Echo", "OH", "40005", [SNF], "Eve Eads", "(555) 100-0005"),
        _loc("foxtrot", "Bellhaven of Foxtrot", "600 Cedar Dr", "Foxtrot", "OH", "40006", [SNF], "Flo Finn", "(555) 100-0006"),
        _loc("golf", "Bellhaven of Golf", "700 Walnut Ln", "Golf", "OH", "40007", ["Memory Support"], "Gus Gray", "(555) 100-0007"),
        _loc("hotel", "Bellhaven of Hotel", "800 Spruce Ct", "Hotel", "PA", "40008", [SNF], "Hal Hart", "(555) 100-0008"),
        _loc("india", "Bellhaven at India Ridge", "900 Ridge Rd", "India", "OH", "40009", ["Assisted Living"], "Ida Ives", "(555) 100-0009"),
    ]


def _acct(account_id, name, parent, street, city, state, zip_code, care, phone, revenue=0, owed=0, status="Active"):
    parents = {BELL: "Bellhaven Senior Living (Parent Account)", OLD: "Oldcastle Care (Parent Account)", BUY: "Buyer Health (Parent Account)"}
    return {"account_id": account_id, "name": name, "parent_id": parent, "parent_name": parents.get(parent, ""),
            "billing_street": street, "billing_city": city, "billing_state": state, "billing_zip": zip_code, "care_type": care,
            "status": status, "phone": phone, "lifetime_revenue": revenue, "outstanding_ar": owed, "chow_current_account": "",
            "duplicate_of_account": "", "note": "", "created_by_candidate": False, "updated_at": "2026-01-01 00:00:00Z"}


def accounts():
    return [
        _acct(BELL, "Bellhaven Senior Living (Parent Account)", "", "", "", "", "", "", "(555) 000-0001"),
        _acct(OLD, "Oldcastle Care (Parent Account)", "", "", "", "", "", "", "(555) 000-0002"),
        _acct(BUY, "Buyer Health (Parent Account)", "", "", "", "", "", "", "(555) 000-0003"),
        _acct("A1", "Bellhaven of Alpha", BELL, "100 Oak Rd W", "Alphaville", "OH", "40001", "Skilled Nursing", "(555) 100-0001"),
        _acct("B1", "Bellhaven of Bravo", BELL, "200 Pine St", "Bravo", "OH", "40020", "Assisted Living", "(555) 100-0002"),
        _acct("C1", "Charlie Manor", BUY, "77 Summit Ave", "Charlieton", "CO", "80003", "Assisted Living", "(555) 200-0003"),
        _acct("D1", "Bellhaven of Delta", BELL, "400 Maple Ave", "Delta", "MI", "40004", "Assisted Living", "(555) 100-0004"),
        _acct("D2", "Oldcastle of Delta", OLD, "400 Maple Avenue", "Delta", "MI", "40004", "Assisted Living", "(555) 200-0004"),
        _acct("D3", "Bellhaven of Delta", BELL, "400 Maple Ave", "Delta", "MI", "40004", "Assisted Living", "(555) 200-0044"),
        _acct("E1", "Echo Care Centre", OLD, "500 Birch Pike", "Echo", "OH", "40005", "Skilled Nursing", "(555) 200-0005"),
        _acct("E2", "Echo Nursing", "", "500 Birch Pike", "Echo", "OH", "40005", "Skilled Nursing", "(555) 200-0055"),
        _acct("E3", "Echo Campus", BUY, "500 Birch Pk", "Echo", "OH", "40005", "Skilled Nursing", "(555) 200-0555"),
        _acct("F1", "Bellhaven of Foxtrot", OLD, "600 Cedar Drive", "Foxtrot", "OH", "40006", "Skilled Nursing", "(555) 200-0006", 50000, 2000),
        _acct("G1", "Bellhaven of Golf", OLD, "700 Walnut Ln", "Golf", "OH", "40007", "Memory Care", "(555) 200-0007", 30000, 0),
        _acct("H1", "Bellhaven of Hotel", BELL, "PO Box 9", "Hotel", "PA", "40008", "Skilled Nursing", "(555) 100-0008"),
        _acct("I1", "Bellhaven of India Ridge", BELL, "900 Ridge Rd", "India", "OH", "40009", "Assisted Living", "(555) 200-0009"),
        _acct("S1", "Bellhaven of Sierra", BELL, "1000 Lake St", "Sierra", "OH", "40010", "Skilled Nursing", "(555) 100-0010", 90000, 4000),
        _acct("S2", "Buyer Care of Sierra", BUY, "1000 Lake St", "Sierra", "OH", "40010", "Skilled Nursing", "(555) 200-0010"),
        _acct("T1", "Bellhaven of Tango", BELL, "1100 Hill St", "Tango", "MI", "40011", "Assisted Living", "(555) 100-0011"),
        _acct("U1", "Bellhaven of Uniform", BELL, "1200 Mill St", "Uniform", "OH", "40012", "Assisted Living", "(555) 100-0012"),
        _acct("U2", "Buyer Care of Uniform", BUY, "1200 Mill St", "Uniform", "OH", "40012", "Assisted Living", "(555) 200-0012"),
        _acct("X1", "Other Place", OLD, "1 Far Rd", "Elsewhere", "IN", "49999", "Skilled Nursing", "(555) 300-0001", 70000, 5000),
    ]


def contacts():
    person = lambda n, account_id, name, title: {"contact_id": f"K{n}", "account_id": account_id, "name": name, "title": title,
                                                 "email": "", "phone": "", "is_active": True}
    return [person(1, "A1", "Ann Able", "Administrator"), person(2, "B1", "Bo Baker", "Administrator"),
            person(3, "D1", "Dan Dell", "Executive Director"), person(4, "D3", "Tia Lind", "Admissions Director"),
            person(5, "H1", "Hal Hart", "Administrator"), person(6, "I1", "Ivy Ives", "Administrator")]


def write_site(folder, locs, stated=None):
    """Save the locations as website pages, the way src/pull.py leaves them on disk."""
    folder.mkdir(parents=True, exist_ok=True)
    links = "".join(f'<a href="/communities/{loc["slug"]}">{loc["name"]}</a>' for loc in locs)
    (folder / "_page_home.html").write_text(f"<p>Today we proudly serve {len(locs) if stated is None else stated} communities.</p>")
    (folder / "_list_page_1.html").write_text(links)
    for loc in locs:
        badges = "".join(f'<span class="badge">{o}</span>' for o in loc["care_offerings"])
        (folder / f"{loc['slug']}.html").write_text(
            f"<h1>{loc['name']}</h1><dl><dt>Address</dt><dd>{loc['street']}<br>{loc['city']}, {loc['state']} {loc['zip']}</dd>"
            f"<dt>Care Offerings</dt><dd>{badges}</dd><dt>Administrator</dt><dd>{loc['administrator']}</dd>"
            f"<dt>Phone</dt><dd>{loc['phone']}</dd></dl>")
    return folder
