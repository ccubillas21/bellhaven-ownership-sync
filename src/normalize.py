"""Cleanup used only to COMPARE values. Nothing cleaned here is ever written to the CRM."""
import re


def clean_street(street, abbreviations):
    """'12 Oak Road West' and '12 Oak Rd W' become the same text. Lower case, no punctuation, known words shortened."""
    words = re.sub(r"[^a-z0-9 ]", " ", (street or "").lower()).split()
    return " ".join(abbreviations.get(w, w) for w in words)


def is_po_box(street):
    return bool(re.match(r"\s*p\.?\s*o\.?\s*box\b", street or "", re.I))


def zip5(value):
    return re.sub(r"\D", "", value or "")[:5]


def clean_text(value):
    """Exact comparison for names: only case and spacing are ignored. 'Ida Ives' is not 'Ivy Ives'."""
    return " ".join((value or "").casefold().split())


def digits(phone):
    d = re.sub(r"\D", "", phone or "")
    return d[-10:] if len(d) >= 10 else ""
