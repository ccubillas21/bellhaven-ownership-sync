"""Turn saved Bellhaven website pages into structured location records (no network)."""
import re
from pathlib import Path

from bs4 import BeautifulSoup

LINK_RE = re.compile(r"^(?:https?://[^/]+)?/communities/([^/?#]+)/?(?:[?#].*)?$")
CITY_RE = re.compile(r"^(.*?),\s*([A-Za-z]{2})\s+(\d{5})(?:-?\d{4})?$")
COUNT_RE = re.compile(r"serve\s+(\d+)\s+communities", re.I)


def _clean(text):
    """Collapse runs of whitespace and strip."""
    return " ".join((text or "").split())


def parse_community(html, slug):
    """One community page -> a location dict; missing pieces become empty values."""
    soup = BeautifulSoup(html or "", "html.parser")
    loc = {"slug": slug, "url": "/communities/" + slug, "name": "", "street": "", "city": "",
           "state": "", "zip": "", "care_offerings": [], "administrator": "", "phone": ""}
    h1 = soup.find("h1")
    loc["name"] = _clean(h1.get_text()) if h1 else ""
    fields = {}
    for dt in soup.find_all("dt"):
        dd = dt.find_next_sibling("dd")
        if dd is not None:
            fields.setdefault(_clean(dt.get_text()).lower(), dd)
    if "address" in fields:
        lines = [_clean(x) for x in fields["address"].get_text("\n").split("\n") if _clean(x)]
        if lines:
            m = CITY_RE.match(lines[-1])
            if m:
                loc["city"], loc["state"], loc["zip"] = _clean(m.group(1)), m.group(2), m.group(3)
                lines = lines[:-1]
            loc["street"] = ", ".join(lines)
    if "care offerings" in fields:
        dd = fields["care offerings"]
        badges = [_clean(b.get_text()) for b in dd.select("span.badge")]
        loc["care_offerings"] = [b for b in badges if b] or [
            _clean(p) for p in dd.get_text().split(",") if _clean(p)]
    for key, label in (("administrator", "administrator"), ("phone", "phone")):
        if label in fields:
            loc[key] = _clean(fields[label].get_text())
    return loc


def stated_count(home_html):
    """The number of communities the home page states about itself, or None."""
    m = COUNT_RE.search(BeautifulSoup(home_html or "", "html.parser").get_text(" "))
    return int(m.group(1)) if m else None


def community_links(html):
    """Slugs of every /communities/<slug> link, in order, de-duplicated."""
    slugs = []
    for a in BeautifulSoup(html or "", "html.parser").find_all("a", href=True):
        m = LINK_RE.match(a["href"].strip())
        if m and m.group(1) not in slugs:
            slugs.append(m.group(1))
    return slugs


def parse_site(site_dir):
    """Read a saved-site directory into locations, stated count, linked slugs and problems."""
    site = Path(site_dir)
    problems, linked, locations = [], set(), []
    home = site / "_page_home.html"
    count = None
    if home.exists():
        count = stated_count(home.read_text(encoding="utf-8", errors="replace"))
    else:
        problems.append("no _page_home.html saved")
    for f in sorted(site.glob("_*.html")):
        if f.name == "_page_home.html" or f.name == "_page_about.html" or f.name.startswith("_list_page_"):
            linked.update(community_links(f.read_text(encoding="utf-8", errors="replace")))
    saved = {f.stem for f in site.glob("*.html") if not f.name.startswith("_")}
    for slug in sorted(saved):
        loc = parse_community(
            (site / (slug + ".html")).read_text(encoding="utf-8", errors="replace"), slug)
        locations.append(loc)
        missing = [k for k in ("name", "street", "city", "state", "zip") if not loc[k]]
        if missing:
            problems.append(f"{slug}: page is missing {', '.join(missing)}")
        if slug not in linked:
            problems.append(f"{slug}: saved page is not linked from any home, about or list page")
    for slug in sorted(linked - saved):
        problems.append(f"{slug}: linked but no saved page")
    return {"locations": locations, "stated_count": count,
            "linked_slugs": sorted(linked), "problems": problems}
