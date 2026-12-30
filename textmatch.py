"""Tekst normaliseren en opdelen in woorden, voor het matchen van auteurs en titels."""
import re
import unicodedata
from typing import List, Set

# Stopwoorden voor matching
STOPWORDS: Set[str] = {
    "de", "het", "een", "van", "en", "der", "den", "te", "in", "op", "voor", "met", "aan", "bij", "uit",
    "the", "a", "an", "of", "and", "to", "in", "on", "for", "with",
}

# Letters die NFKD niet opsplitst in basisletter + accent
LETTER_FOLD = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d", "ð": "d", "þ": "th"})


def norm(s: str) -> str:
    """Normaliseer string voor matching (Grøndahl en Gröndahl matchen Grondahl)."""
    s = (s or "").lower().translate(LETTER_FOLD)
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"[^a-z0-9\s-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def tokens(s: str) -> List[str]:
    """Maak tokens van string (zonder stopwords)."""
    parts = norm(s).replace("-", " ").split()
    return [w for w in parts if w and w not in STOPWORDS and len(w) > 1]


# ===== Planken herkennen in vrije tekst =====

NO_SHELF_WORDS = {"geen", "geen plank", "none", "nee", "-"}


def _shelf_base(shelf: str) -> str:
    """'Kobo GJ (Openbaar)' -> 'kobo gj'."""
    return norm(re.sub(r"\([^)]*\)", " ", shelf or ""))


def resolve_shelf(name: str, shelves: List[str]):
    """
    Zoek de plank die met `name` bedoeld is: de exacte naam, de naam zonder
    toevoeging tussen haakjes ('Kobo GJ'), of een deel dat maar bij één plank
    past ('GJ'). Returns de volledige planknaam, of None als er geen of meer
    dan één plank past.
    """
    want = norm(name)
    if not want:
        return None
    for shelf in shelves:
        if want in (norm(shelf), _shelf_base(shelf)):
            return shelf
    want_tokens = set(want.split())
    hits = [s for s in shelves if want_tokens <= set(_shelf_base(s).split())]
    return hits[0] if len(hits) == 1 else None


def shelf_in_text(text: str, shelves: List[str]):
    """
    Haal een plank uit vrije tekst (onderwerp of tekst van een mail): een regel
    'plank: GJ', of de naam van een plank zonder toevoeging ('Kobo GJ') ergens
    in de tekst. Returns de volledige planknaam of None.
    """
    for line in (text or "").splitlines():
        m = re.search(r"\bplank\b\s*[:=]?\s*(.+)", line, re.IGNORECASE)
        if m:
            shelf = resolve_shelf(m.group(1), shelves)
            if shelf:
                return shelf
    haystack = f" {norm(text)} "
    hits = [s for s in shelves if _shelf_base(s) and f" {_shelf_base(s)} " in haystack]
    hits.sort(key=lambda s: len(_shelf_base(s)), reverse=True)
    return hits[0] if hits else None
