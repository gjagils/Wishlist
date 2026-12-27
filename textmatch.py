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
