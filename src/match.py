"""Matching and proposals. Pure functions: no network, no database, no clock (the date is passed in).

In:  website locations, CRM accounts, CRM contacts, the config.
Out: one summary row per website location, and the proposals for the review queue.

The rule: a match needs the exact full address (cleaned street + zip) plus one more exact signal
(name, administrator or phone). When the rule is not met, the proposal still carries the suggested fix,
flagged for the reviewer's call. Nothing fuzzy decides anything.
"""
import hashlib
import json
import re
from collections import defaultdict

import rules
from normalize import clean_street, clean_text, digits, is_po_box, zip5

SIGNALS = ("street", "zip", "name", "administrator", "phone")
SIGNAL_LABEL = {"street": "Street", "zip": "Zip", "name": "Name", "administrator": "Administrator", "phone": "Phone"}
FIELD_LABEL = {"name": "Name", "parent_id": "Parent", "billing_street": "Street", "billing_city": "City",
               "billing_state": "State", "billing_zip": "Zip", "care_type": "Care type", "phone": "Phone",
               "status": "Status", "note": "Note", "duplicate_of_account": "Duplicate of",
               "chow_current_account": "Linked to the current owner's account"}
# The classes, in the brief's words.
CONFIDENT, FIX, NEW = "Confident match", "Match that needs a fix", "No CRM account yet"
GONE, DUPLICATE, CHOW, TIE = "No longer on the website", "Duplicate", "Change of ownership", "Tie: pick the account to keep"
NOT_ACTIVE = "Matched account is not active"


class Stop(Exception):
    """The data looks wrong. Propose nothing and say why."""


class Context:
    def __init__(self, accounts, contacts, cfg, today):
        self.cfg, self.today = cfg, today
        self.bellhaven = cfg["crm"]["bellhaven_parent_id"]
        self.abbreviations = cfg["street_abbreviations"]
        self.by_id = {a["account_id"]: a for a in accounts}
        parent_accounts = {a["parent_id"] for a in accounts if a["parent_id"]} | {self.bellhaven}
        self.people = defaultdict(list)
        for c in contacts:
            if c.get("is_active", True):
                self.people[c["account_id"]].append(c)
        # Facilities in play: not a parent account, and not already flagged as a duplicate or a CHOW.
        self.facilities = [a for a in accounts if a["account_id"] not in parent_accounts and not rules.is_handled(a)]
        self.at = defaultdict(list)  # full address -> the facilities there
        for a in self.facilities:
            if a["billing_street"]:
                self.at[self.address(a["billing_street"], a["billing_zip"])].append(a)

    def address(self, street, zip_code):
        return (clean_street(street, self.abbreviations), zip5(zip_code))

    def label(self, account_id):
        a = self.by_id.get(account_id)
        return f"{a['name']} ({account_id})" if a else "none"

    def note(self, existing, text):
        """Notes are added with the date and the source, and never overwrite an existing note."""
        return (existing + "\n" if existing else "") + f"[{self.today} ownership sync] {text}"


def parent_of(a):
    """'Cedar Trail Communities' rather than 'Cedar Trail Communities (Parent Account)'; 'no parent' when empty."""
    return (a.get("parent_name") or "").replace(" (Parent Account)", "") or "no parent"


def score(loc, a, ctx):
    """Points out of 100 for 'this account is this website location', with the breakdown."""
    weights = ctx.cfg["score"]
    people = ctx.people[a["account_id"]]
    admin = next((c for c in people if loc["administrator"] and clean_text(c["name"]) == clean_text(loc["administrator"])), None)
    hit = {
        "street": bool(loc["street"]) and clean_street(loc["street"], ctx.abbreviations) == clean_street(a["billing_street"], ctx.abbreviations),
        "zip": bool(zip5(loc["zip"])) and zip5(loc["zip"]) == zip5(a["billing_zip"]),
        "name": bool(loc["name"]) and clean_text(loc["name"]) == clean_text(a["name"]),
        "administrator": admin is not None,
        "phone": bool(digits(loc["phone"])) and digits(loc["phone"]) == digits(a["phone"]),
    }
    crm_people = ", ".join(f"{c['name']} ({c['title']})" for c in people) or "no contacts"
    shown = {"street": (loc["street"], a["billing_street"]), "zip": (loc["zip"], a["billing_zip"]), "name": (loc["name"], a["name"]),
             "administrator": (loc["administrator"], f"{admin['name']} ({admin['title']})" if admin else crm_people),
             "phone": (loc["phone"], a["phone"])}
    rows = [{"signal": SIGNAL_LABEL[s], "site": shown[s][0], "crm": shown[s][1], "match": hit[s],
             "points": weights[s] if hit[s] else 0, "max": weights[s]} for s in SIGNALS]
    total = sum(r["points"] for r in rows)
    sharing = len(ctx.at[ctx.address(a["billing_street"], a["billing_zip"])]) if hit["street"] and hit["zip"] else 1
    if sharing > 1:
        rows.append({"signal": "Shared address", "site": "", "crm": f"{sharing} CRM accounts at this address", "match": None,
                     "points": -weights["shared_address_penalty"], "max": 0})
        total -= weights["shared_address_penalty"]
    other_state = clean_text(loc["state"]) != clean_text(a["billing_state"])
    if other_state:
        rows.append({"signal": "Different state", "site": loc["state"], "crm": a["billing_state"], "match": False,
                     "points": -total, "max": 0})
        total = 0
    seconds = [s for s in ctx.cfg["match"]["second_signals"] if hit[s]]
    return {"total": max(total, 0), "rows": rows, "hit": hit, "seconds": seconds, "other_state": other_state,
            "rule_met": hit["street"] and hit["zip"] and bool(seconds) and not other_state}


def rule_text(sc, loc, a):
    if sc["rule_met"]:
        return "Rule met: exact full address plus exact " + " and ".join(SIGNAL_LABEL[s].lower() for s in sc["seconds"]) + "."
    if sc["hit"]["street"] and sc["hit"]["zip"]:
        return "Rule not met: the address matches, but no exact name, administrator or phone backs it up."
    if sc["hit"]["street"]:
        return f"Rule not met: same street, but the zip differs ({a['billing_zip']} in the CRM, {loc['zip']} on the website)."
    if is_po_box(a["billing_street"]):
        return "Rule not met: the CRM street is a PO Box, so the address cannot match."
    return "Rule not met: the address does not match."


def propose(locations, accounts, contacts, cfg, today):
    """-> (summary rows, proposals). Raises Stop when the data should not be trusted."""
    ctx = Context(accounts, contacts, cfg, today)
    unknown = sorted({o for loc in locations for o in loc["care_offerings"] if o not in cfg["care_types"]})
    if unknown:
        raise Stop(f"Care offering not in config.toml [care_types]: {', '.join(unknown)}. Add it, then run again.")
    summary, proposals, claimed = [], [], {}
    for loc in sorted(locations, key=lambda x: x["slug"]):
        row, made, used = _location(loc, ctx)
        for account_id in used:
            if account_id in claimed:
                raise Stop(f"CRM account {ctx.label(account_id)} matched two website locations "
                           f"({claimed[account_id]} and {loc['slug']}). Proposing nothing.")
            claimed[account_id] = loc["slug"]
        summary.append(row)
        proposals += made
    return summary, proposals + _off_website(ctx, claimed, locations)


def _location(loc, ctx):
    """One website location -> its summary row, its proposals, and the account ids tied to it."""
    scores = {a["account_id"]: score(loc, a, ctx) for a in ctx.facilities}
    row = {"slug": loc["slug"], "name": loc["name"], "city": loc["city"], "state": loc["state"], "klass": "",
           "needs_call": False, "score": None, "account_id": None, "account_name": "", "detail": ""}
    cluster = ctx.at.get(ctx.address(loc["street"], loc["zip"]), [])
    tie_note = ""
    if cluster:  # one or more accounts at the exact full address: the highest score is kept
        best = max(scores[a["account_id"]]["total"] for a in cluster)
        tied = [a for a in cluster if scores[a["account_id"]]["total"] == best]
        keep = tied[0]
        if len(tied) > 1:  # a tie comes to a person; their answer lives in config.toml
            pick = ctx.cfg["survivor_overrides"].get(loc["slug"])
            keep = next((a for a in tied if a["account_id"] == pick), None)
            if keep is None:
                row.update(klass=TIE, needs_call=True, score=best,
                           detail=f"{len(tied)} accounts at this address tie on {best} points. Add the one to keep "
                                  f"under [survivor_overrides] in config.toml, then run again.")
                return row, [], [a["account_id"] for a in cluster]
            tie_note = (f"{len(tied)} accounts at this address tie on {best} points, so the data cannot pick one. "
                        f"{keep['name']} is kept because that is the choice a person saved for this tie.")
    else:  # nobody at that address: is there a possible match by name and city?
        same = [a for a in ctx.facilities if rules.same_name_and_city(a, loc["name"], loc["city"], loc["state"])]
        if not same:
            new = _create(loc, ctx, scores)
            row.update(klass=NEW, needs_call=not new["rule_met"], detail="No account at this address, and none with this name in this city.")
            return row, [new], []
        if len(same) > 1:
            row.update(klass=TIE, needs_call=True, detail="Several accounts share this name and city, none at the website's address.")
            return row, [], [a["account_id"] for a in same]
        keep = same[0]
    sc = scores[keep["account_id"]]
    if keep["status"] != "Active":  # reactivating an account is a person's decision, and duplicates need a live account to point at
        row.update(klass=NOT_ACTIVE, needs_call=True, score=sc["total"], account_id=keep["account_id"], account_name=keep["name"],
                   detail=f"The best-matching account is {keep['status']}, not Active. Nothing is proposed for this location until a person decides.")
        return row, [], [keep["account_id"]] + [a["account_id"] for a in cluster if a is not keep]
    met = sc["rule_met"] and not tie_note
    why = [rule_text(sc, loc, keep)] + ([tie_note] if tie_note else [])
    if not cluster:
        why.append("No account sits at the website's address, but this one has the same name in the same city. "
                   "So it is treated as the same facility with a wrong address, and no new account is proposed.")
    move = rules.parent_move(keep, ctx.bellhaven)
    made = _kept(loc, keep, sc, met, why, move, ctx, scores, cluster)
    row.update(score=sc["total"], account_id=keep["account_id"], account_name=keep["name"], needs_call=not met,
               klass=made[0]["klass"] if made else CONFIDENT, detail=" ".join(why))
    for other in cluster:
        if other is not keep and move != "chow":  # on a CHOW the new account does not exist yet; the next run pairs the extras with it
            made.append(_extra(loc, other, keep, scores, met, tie_note, ctx))
    return row, made, [keep["account_id"]] + [a["account_id"] for a in cluster if a is not keep]


def _kept(loc, a, sc, met, why, move, ctx, scores, cluster):
    """Proposals for the account that is kept for this location."""
    common = dict(grp=loc["slug"], loc=loc, account=a, sc=sc, met=met, rule=why[0], billing=_billing(a, move),
                  others=_lookalikes(loc, ctx, scores, skip=[a["account_id"]]))
    if move == "chow":
        body = _new_account(loc, ctx, f"Created from Bellhaven's website ({loc['url']}). Change of ownership: billing history "
                                      f"stays on account {a['account_id']} ({parent_of(a)}).")
        return [_proposal(ctx, sort=0, klass=CHOW, action="chow_create_link", fields={"create": body},
                          title=f"{a['name']}: create a new account under Bellhaven and link the old one to it",
                          reasons=why + [_wrong_parent(a), common["billing"]["text"],
                                         "The old account is left exactly as it is. It only gets the link to the new account."],
                          **common)]
    changes = {"parent_id": ctx.bellhaven} if move == "reparent" else {}
    changes.update(_fixes(loc, a, ctx))
    if not changes:
        return []
    reasons = list(why)
    if move == "reparent":
        reasons += [_wrong_parent(a), common["billing"]["text"]]
    if "name" in changes:
        reasons.append(f"The website calls this facility “{loc['name']}”. The CRM says “{a['name']}”.")
    if "billing_zip" in changes and "zip differs" not in why[0]:
        reasons.append(f"The zip differs: {a['billing_zip']} in the CRM, {loc['zip']} on the website.")
    if "care_type" in changes:
        reasons.append(f"The CRM care type ({a['care_type'] or 'empty'}) is none of the website's offerings ({', '.join(loc['care_offerings'])}).")
    if "billing_street" in changes and is_po_box(a["billing_street"]):
        return _po_box(loc, a, changes, reasons, ctx, common)
    if "billing_street" in changes:
        reasons.append(f"The street differs: “{a['billing_street']}” in the CRM, “{loc['street']}” on the website.")
    return [_proposal(ctx, sort=0, klass=FIX, action="update", fields=changes, title=f"{a['name']}: {_title(changes, a, ctx)}",
                      reasons=reasons, **common)]


def _po_box(loc, a, changes, reasons, ctx, common):
    """The CRM holds a PO Box and the website a street address: offer both choices. Keeping the PO Box is the suggestion."""
    group = f"po-box:{a['account_id']}"
    keep_fields = {k: v for k, v in changes.items() if k != "billing_street"}
    if clean_text(loc["street"]) not in clean_text(a["note"]):
        keep_fields["note"] = ctx.note(a["note"], f"Building address per Bellhaven's website: {loc['street']}, {loc['city']}, "
                                                  f"{loc['state']} {loc['zip']}. Billing address ({a['billing_street']}) kept on purpose.")
    made = []
    if keep_fields:
        made.append(_proposal(ctx, sort=1, klass=FIX, action="update", fields=keep_fields, alt_group=group,
                              title=f"{a['name']}: keep the PO Box, add the building's address to the note",
                              suggestion="Suggested. The CRM's only address is the billing address, and a PO Box is a normal billing address.",
                              reasons=reasons + [f"The CRM street is “{a['billing_street']}”. The website shows the building at “{loc['street']}”."],
                              **common))
    made.append(_proposal(ctx, sort=0, klass=FIX, action="update", fields=changes, alt_group=group, key=("billing_street",),
                          title=f"{a['name']}: replace the PO Box with the website's street address",
                          suggestion="Not the suggested choice. It overwrites the billing address with the building's address. The suggested choice is the next card.",
                          reasons=reasons + [f"The CRM street is “{a['billing_street']}”. The website shows the building at “{loc['street']}”."],
                          **common))
    return sorted(made, key=lambda p: p["sort"])  # the replacement first, so it is decided before the suggested choice


def _extra(loc, other, keep, scores, met, tie_note, ctx):
    """Another account at the same address as the one that is kept."""
    sc, kept_sc = scores[other["account_id"]], scores[keep["account_id"]]
    kept_name = loc["name"] if "name" in ctx.cfg["sync"]["fields"] else keep["name"]
    kept_label = keep["name"] if clean_text(keep["name"]) == clean_text(kept_name) else f"{keep['name']} (to be renamed {kept_name})"
    who = other["name"]
    if clean_text(other["name"]) == clean_text(keep["name"]):  # two copies with one name: tell them apart by id
        who, kept_label = f"{other['name']} ({other['account_id']})", f"the copy that is kept ({keep['account_id']})"
    common = dict(grp=loc["slug"], loc=loc, account=other, sc=sc, billing=_billing(other, "none"),
                  rule="The account that is kept meets the rule." if met else "The account that is kept does not meet the rule on its own, so this comes to you with it.",
                  others=[_other_row(keep, kept_sc, "the account that is kept")])
    why = [f"Same address as {keep['name']}, which scores {kept_sc['total']} against the website. This account scores {sc['total']}.",
           "The highest score is kept. The others are marked as duplicates and set Inactive."]
    if tie_note:
        why = [tie_note, "The other accounts at the address are marked as duplicates of it and set Inactive."]
    if rules.is_protected(other):  # billing needs it preserved: never a duplicate; a person decides
        if other["parent_id"] == ctx.bellhaven:  # same owner, so not a change of ownership either: flag it
            text = (f"Same address as {kept_name} ({keep['account_id']}), the account that is kept. This one has revenue history and "
                    f"money owed, so it was not marked as a duplicate. Billing has to decide.")
            return _proposal(ctx, sort=10, klass=DUPLICATE, action="update", met=False,
                             fields={"status": "Needs Review", "note": ctx.note(other["note"], text)},
                             title=f"{who}: set Needs Review (a second account for this facility, with billing history)",
                             reasons=why[:1] + [common["billing"]["text"], "So it is not marked as a duplicate. The suggested fix only flags it."],
                             **common)
        return _proposal(ctx, sort=10, klass=CHOW, action="update", met=False, fields={"chow_current_account": keep["account_id"]},
                         title=f"{who}: link to {kept_label} as the current owner's account",
                         reasons=why[:1] + [common["billing"]["text"], "So it is not marked as a duplicate. The suggested fix only links it to the account that is kept."],
                         **common)
    fields = {"duplicate_of_account": keep["account_id"], "status": "Inactive"}
    people = ctx.people[other["account_id"]]
    if people:
        names = ", ".join(f"{c['name']} ({c['title']})" for c in people)
        fields["note"] = ctx.note(other["note"], f"Duplicate of {kept_name} ({keep['account_id']}), the account that was kept. "
                                                 f"Contact still on this record: {names}.")
        why.append(f"It still holds a contact ({names}). Contacts are not moved, so the note names them and the account that was kept.")
    return _proposal(ctx, sort=10, klass=DUPLICATE, action="update", met=met, fields=fields,
                     title=f"{who}: mark as a duplicate of {kept_label}, set Inactive",
                     reasons=why + ["No revenue history with money owed, so billing has nothing to preserve on it."], **common)


def _create(loc, ctx, scores):
    body = _new_account(loc, ctx, f"Created from Bellhaven's website ({loc['url']}).")
    # A create is permanent. An account that shares the street or the phone may be this facility under another name
    # with a bad zip, so the card then goes to the reviewer instead of saying "rule met".
    close = [a["name"] for a in ctx.facilities if not scores[a["account_id"]]["other_state"]
             and (scores[a["account_id"]]["hit"]["street"] or scores[a["account_id"]]["hit"]["phone"])]
    careful = [f"Careful: {', '.join(close)} shares this location's street or phone. Check that it is not the same facility "
               f"under another name before creating."] if close else []
    return _proposal(ctx, grp=loc["slug"], sort=0, klass=NEW, action="create", fields=body, loc=loc, account=None, sc=None, met=not close,
                     title=f"{loc['name']}: create a new account under Bellhaven", billing=None,
                     rule="Rule met for a new account: nothing at this address, and no account with this name in this city." if not close
                     else "Rule not met for a new account: an existing account shares this street or phone.",
                     others=_lookalikes(loc, ctx, scores, skip=[]),
                     reasons=["On the website, and no CRM account sits at this address.",
                              "No account has this name in this city either, so this is not an existing facility with a bad address.",
                              "The closest look-alikes are listed below with their scores." if _lookalikes(loc, ctx, scores, skip=[])
                              else "No account shares a street, zip, name, administrator or phone with it."] + careful)


def _off_website(ctx, claimed, locations):
    """Active accounts under Bellhaven that no website location points to."""
    made = []
    for a in sorted(ctx.facilities, key=lambda x: x["name"]):
        if a["parent_id"] != ctx.bellhaven or a["account_id"] in claimed or a["status"] != "Active":
            continue
        ranked = sorted(((score(loc, a, ctx)["total"], loc) for loc in locations), key=lambda t: -t[0])[:2]
        nearest = [{"name": loc["name"], "city": loc["city"], "state": loc["state"], "score": total} for total, loc in ranked if total > 0]
        here = ctx.at.get(ctx.address(a["billing_street"], a["billing_zip"]), []) if a["billing_street"] else []
        buyers = [b for b in here if b is not a and b["parent_id"] != ctx.bellhaven and b["status"] == "Active"]
        gone = f"Under Bellhaven in the CRM, but not among the {len(locations)} locations on Bellhaven's website."
        common = dict(grp=f"account:{a['account_id']}", sort=0, action="update", loc=None, account=a, sc=None, nearest=nearest,
                      billing=_billing(a, "none"), others=[_other_row(b, None, "at the same address") for b in buyers])
        if len(buyers) == 1 and rules.is_protected(a):  # sold, with billing history: link only
            b = buyers[0]
            made.append(_proposal(ctx, klass=CHOW, met=True, fields={"chow_current_account": b["account_id"]},
                                  title=f"{a['name']}: link to {b['name']} as the current owner's account",
                                  reasons=[gone, f"Another operator's account sits at the same address: {b['name']}, under {parent_of(b)}. That reads as a sale.",
                                           common["billing"]["text"],
                                           "So this account is left exactly as it is and only gets the link. Nothing is created, because the buyer's account already exists."],
                                  **common))
            continue
        if buyers:  # sold, but no billing history (or several candidates): a person decides
            names = "; ".join(f"{b['name']} under {parent_of(b)} ({b['account_id']})" for b in buyers)
            text = f"Not on Bellhaven's website as of this date. Another account sits at this address: {names}. Likely sold. Verify ownership before outreach."
            reasons, met = [gone, f"Another account sits at the same address: {names}.", "No billing history forces a rule here, so this one is your call."], False
        else:
            text = "Not on Bellhaven's website as of this date, and no buyer's account found at this address. Verify ownership before outreach."
            reasons, met = [gone, "No other account sits at this address, so sold and closed cannot be told apart.",
                            "Someone has to check. The parent is left as it is."], True
        made.append(_proposal(ctx, klass=GONE, met=met, fields={"status": "Needs Review", "note": ctx.note(a["note"], text)},
                              title=f"{a['name']}: set Needs Review with a note", reasons=reasons, **common))
    return made


def _wrong_parent(a):
    where = f"sits under {parent_of(a)}" if a.get("parent_id") else "has no parent"
    return f"The account {where}, and the website lists the facility as Bellhaven's."


def _fixes(loc, a, ctx):
    """Field fixes the website supports. Cosmetic differences (Rd vs Road, case, spacing) are never proposed."""
    want, out = ctx.cfg["sync"]["fields"], {}
    if "name" in want and clean_text(loc["name"]) != clean_text(a["name"]):
        out["name"] = loc["name"]
    if "street" in want and clean_street(loc["street"], ctx.abbreviations) != clean_street(a["billing_street"], ctx.abbreviations):
        out["billing_street"] = loc["street"]
    if "zip" in want and zip5(loc["zip"]) != zip5(a["billing_zip"]):
        out["billing_zip"] = loc["zip"]
    if "care_type" in want:
        offered = [ctx.cfg["care_types"][o] for o in loc["care_offerings"]]
        if offered and a["care_type"] not in offered:
            out["care_type"] = offered[0]
    if "phone" in want and digits(loc["phone"]) != digits(a["phone"]):
        out["phone"] = loc["phone"]
    return out


def _new_account(loc, ctx, why):
    """The body of a new account. Revenue and money owed are never part of it."""
    return {"name": loc["name"], "parent_id": ctx.bellhaven, "billing_street": loc["street"], "billing_city": loc["city"],
            "billing_state": loc["state"], "billing_zip": loc["zip"],
            "care_type": ctx.cfg["care_types"][loc["care_offerings"][0]] if loc["care_offerings"] else "",
            "phone": loc["phone"], "status": "Active", "note": ctx.note("", why)}


def _billing(a, move):
    revenue, owed = a.get("lifetime_revenue") or 0, a.get("outstanding_ar") or 0
    money = f"revenue ${revenue:,.0f}, owed ${owed:,.0f}"
    if move == "chow":
        text = f"Billing rule: {money}. Both are above zero, so the parent must not change."
    elif move == "reparent":
        text = f"Billing rule: {money}. Not both above zero, so the parent can change directly."
    elif rules.is_protected(a):
        text = f"Billing rule: {money}. Both are above zero, so billing needs this account preserved."
    else:
        text = f"Billing: {money}."
    return {"lifetime_revenue": revenue, "outstanding_ar": owed, "protected": rules.is_protected(a), "text": text}


def _other_row(a, sc, why):
    return {"account_id": a["account_id"], "name": a["name"], "parent_name": a["parent_name"] or "no parent",
            "address": f"{a['billing_street']}, {a['billing_city']}, {a['billing_state']} {a['billing_zip']}",
            "score": sc["total"] if sc else None, "why": why}


def _lookalikes(loc, ctx, scores, skip):
    """Other accounts that share any signal with the location, best first. Shown as evidence, never acted on."""
    rows = []
    for a in ctx.facilities:
        sc = scores[a["account_id"]]
        hits = [SIGNAL_LABEL[s].lower() for s in SIGNALS if sc["hit"][s]]
        if hits and a["account_id"] not in skip:
            why = "same " + ", ".join(hits) + ("; different state, so the score is 0" if sc["other_state"] else "")
            rows.append((sc["total"], len(hits), _other_row(a, sc, why)))
    return [r for _, _, r in sorted(rows, key=lambda t: (-t[0], -t[1], t[2]["name"]))[:4]]


def _title(changes, a, ctx):
    parts = []
    if "parent_id" in changes:
        parts.append("move under Bellhaven")
    if "name" in changes:
        parts.append(f"rename to “{changes['name']}”")
    if "billing_street" in changes:
        parts.append("replace the street address")
    if "billing_zip" in changes:
        parts.append(f"fix the zip ({a['billing_zip']} → {changes['billing_zip']})")
    if "care_type" in changes:
        parts.append(f"care type → {changes['care_type']}")
    if "phone" in changes:
        parts.append("update the phone")
    return ", ".join(parts)


def _shown(ctx, field, value):
    if field in ("parent_id", "duplicate_of_account", "chow_current_account"):
        return ctx.label(value) if value else "none"
    return value


def _proposal(ctx, *, grp, sort, klass, action, title, fields, loc, account, sc, met, reasons, billing, others,
              rule="", alt_group=None, suggestion="", nearest=None, key=None):
    api = "/api/v1/accounts"
    new = fields["create"] if action == "chow_create_link" else fields if action == "create" else None
    changes = [{"field": k, "label": ("New account: " if action == "chow_create_link" else "") + FIELD_LABEL[k],
                "from": "", "to": _shown(ctx, k, v)} for k, v in (new or {}).items()]
    writes = [{"method": "POST", "path": api, "body": new}] if new else []
    if action == "chow_create_link":
        changes.append({"field": "chow_current_account", "label": "Old account: " + FIELD_LABEL["chow_current_account"],
                        "from": "none", "to": "the new account (its id is known once it is created)"})
        writes.append({"method": "PATCH", "path": f"{api}/{account['account_id']}", "body": {"chow_current_account": "<id of the new account>"}})
    if action == "update":
        changes = [{"field": k, "label": FIELD_LABEL[k], "from": _shown(ctx, k, account.get(k)), "to": _shown(ctx, k, v)} for k, v in fields.items()]
        writes = [{"method": "PATCH", "path": f"{api}/{account['account_id']}", "body": fields}]
    people = [{"name": c["name"], "title": c["title"]} for c in ctx.people[account["account_id"]]] if account else []
    evidence = {"location": loc, "score": {"total": sc["total"], "rows": sc["rows"]} if sc else None,
                "rule": {"met": met, "text": rule}, "billing": billing,
                "account": dict(account, contacts=people) if account else None, "others": list(others), "nearest": nearest or [],
                "changes": changes, "writes": writes, "reasons": [r for r in reasons if r], "suggestion": suggestion}
    # The fingerprint is the proposal plus the evidence it rests on, without the date. Same fingerprint = already decided.
    basis = {"action": action, "klass": klass, "account": account["account_id"] if account else None,
             "slug": loc["slug"] if loc else None, "to": {k: fields[k] for k in key} if key else fields,
             "from": {k: account.get(k) for k in (key or fields)} if account and action == "update" else None,
             "signals": sorted(s for s in SIGNALS if sc["hit"][s]) if sc else None}
    raw = re.sub(r"\[\d{4}-\d{2}-\d{2} ownership sync\]", "[ownership sync]", json.dumps(basis, sort_keys=True))
    return {"fingerprint": hashlib.sha1(raw.encode()).hexdigest()[:16], "grp": grp, "sort": sort, "klass": klass, "action": action,
            "title": title, "account_id": account["account_id"] if account else None, "fields": fields, "before": account,
            "evidence": evidence, "rule_met": met, "alt_group": alt_group,
            "allow_needs_review": action == "update" and not met and "status" not in fields}
