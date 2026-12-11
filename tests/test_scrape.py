from pathlib import Path

import scrape

FIX = Path(__file__).parent / "fixtures" / "site"


def page(addr="12 Sample Rd<br>Testville, OH 43000", badges=("Assisted Living",), order=None):
    rows = {
        "Address": f"<dd>{addr}</dd>",
        "Care Offerings": "<dd>" + "".join(f'<span class="badge">{b}</span>' for b in badges) + "</dd>",
        "Administrator": "<dd>Pat Example</dd>",
        "Phone": "<dd>(555) 010-0101</dd>",
    }
    keys = order or list(rows)
    body = "".join(f"<dt>{k}</dt>{rows[k]}" for k in keys)
    return f'<div class="wrap"><h1>Bellhaven of Testville</h1><dl class="detail">{body}</dl></div>'


def test_normal_page():
    loc = scrape.parse_community(page(), "testville")
    assert loc == {"slug": "testville", "url": "/communities/testville",
                   "name": "Bellhaven of Testville", "street": "12 Sample Rd", "city": "Testville",
                   "state": "OH", "zip": "43000", "care_offerings": ["Assisted Living"],
                   "administrator": "Pat Example", "phone": "(555) 010-0101"}


def test_two_offerings_and_zip9():
    loc = scrape.parse_community(
        page(addr=" 12  Sample Rd <br> Testville,  OH  43000-1234 ",
             badges=("Assisted Living", "Memory Support")), "t")
    assert loc["care_offerings"] == ["Assisted Living", "Memory Support"]
    assert (loc["street"], loc["city"], loc["zip"]) == ("12 Sample Rd", "Testville", "43000")


def test_shuffled_dt_order():
    loc = scrape.parse_community(page(order=["Phone", "Administrator", "Care Offerings", "Address"]), "t")
    assert loc["phone"] == "(555) 010-0101" and loc["city"] == "Testville"


def test_malformed_page_does_not_raise():
    loc = scrape.parse_community("<h1>Only a name</h1>", "x")
    assert loc["name"] == "Only a name" and loc["street"] == "" and loc["care_offerings"] == []
    assert scrape.parse_community("", "x")["name"] == ""


def test_stated_count():
    assert scrape.stated_count("<p>Today we proudly serve 35 communities and growing.</p>") == 35
    assert scrape.stated_count("<p>Welcome home.</p>") is None


def test_community_links_dedupe_and_ignore_query():
    html = ('<a href="/communities/a">A</a><a href="/communities/b?x=1">B</a>'
            '<a href="/communities/a#top">A</a><a href="/communities">All</a>'
            '<a href="/communities?page=2">Next</a>')
    assert scrape.community_links(html) == ["a", "b"]


def test_parse_site():
    r = scrape.parse_site(FIX)
    assert [l["slug"] for l in r["locations"]] == ["orphan", "sampleton", "testville"]
    assert r["stated_count"] == 3
    assert r["linked_slugs"] == ["ghostville", "sampleton", "testville"]
    assert sorted(r["problems"]) == [
        "ghostville: linked but no saved page",
        "orphan: saved page is not linked from any home, about or list page",
    ]


def test_parse_site_reports_missing_home_and_fields(tmp_path):
    (tmp_path / "bad.html").write_text("<h1>Bad</h1>")
    r = scrape.parse_site(tmp_path)
    assert r["stated_count"] is None
    assert any("_page_home.html" in p for p in r["problems"])
    assert any("bad: page is missing street, city, state, zip" in p for p in r["problems"])
