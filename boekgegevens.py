"""
Titel en auteur van een boek opschonen.

Epubs komen binnen met rommel in de metadata: de achternaam voorop
('Coben, Harlan'), een genre als auteur ('MISDAAD'), de titel nog eens in het
auteursveld, of een bestandsnaam als titel ('Freida McFadden_2022 - De Hulp',
'Nachtboot / druk 3'). Deze module zet dat recht, vóór het boek in het
magazijn of in de bibliotheek komt.

Alleen vaste, herkenbare patronen worden aangepast; bij twijfel blijft de
waarde zoals hij was. Een auteursveld dat geen auteur bevat wordt leeg.
"""
import re
from typing import List, Optional, Tuple

from textmatch import norm, tokens

# Waarden in het auteursveld die geen auteur zijn
NOT_AN_AUTHOR = {
    "", "unknown", "onbekend", "unknown author", "anoniem", "auteur", "author",
    "roman", "misdaad", "misdaad-roman", "avontuur", "beroep", "biografie", "thriller",
    "non-fictie", "non fictie", "fictie", "literatuur", "favoriet",
}

TUSSENVOEGSELS = {"van", "de", "der", "den", "ter", "ten", "te", "la", "le", "von", "du", "di", "da", "het", "'t"}

_SEPARATORS = re.compile(r"\s*(?:;|\s/\s|\s&\s)\s*")
_BAD_IN_NAME = re.compile(r"[\[\]()\d/;&]")


def _cap_name(name: str) -> str:
    """'DAVID LAGERCRANTZ' -> 'David Lagercrantz', 'JAN VAN DIJK' -> 'Jan van Dijk'."""
    words = []
    for i, word in enumerate(name.split()):
        low = word.lower()
        if i and low in TUSSENVOEGSELS:
            words.append(low)
        elif re.fullmatch(r"([a-z]\.)+", low):
            words.append(low.upper())
        else:
            words.append("-".join(p[:1].upper() + p[1:] for p in low.split("-")))
    return " ".join(words)


def _flip(name: str) -> Optional[str]:
    """
    'Achternaam, Voornaam' -> 'Voornaam Achternaam'. None als dit geen
    omgekeerde naam is (bijvoorbeeld twee volledige namen met een komma).
    """
    if name.count(",") != 1 or _BAD_IN_NAME.search(name):
        return None
    last, first = (part.strip() for part in name.split(","))
    if not last or not first:
        return None
    first_words = first.split()
    tail = first_words[-1]
    # 'Marjolijn.' en 'van den.' verliezen hun punt, voorletters ('J.', 'Joh.') niet
    if re.fullmatch(r"[a-zà-ÿ]{2,}\.", tail) or (len(tail) > 5 and tail.count(".") == 1 and tail.endswith(".")):
        first = first[:-1]
        first_words = first.split()
    initials = re.fullmatch(r"([A-Z][a-z]{0,3}\.\s?)+([a-z' ]+)?", first) is not None
    capitals = [w for w in first_words if w[:1].isupper()]
    if len(last.split()) > 1 and not (initials or len(capitals) == 1):
        return None
    if len(capitals) > 2 and not initials:
        return None
    return re.sub(r"\s+", " ", f"{first} {last}")


def clean_author(author: str, title: str = "") -> str:
    """
    Maak van een auteursveld een nette auteur ('Voornaam Achternaam', meerdere
    auteurs gescheiden door ' & '). Geeft '' als het veld geen auteur bevat.
    """
    author = re.sub(r"\s+", " ", (author or "").replace("|", ",")).strip()
    if not author:
        return ""

    title_norm = norm(title)
    # 'Kjell Ola Dahl/Etalagemoord': de titel staat achter de auteur
    if "/" in author and title_norm:
        left, right = author.split("/", 1)
        if norm(right) == title_norm:
            author = left.strip()

    author_norm = norm(author)
    if author.lower() in NOT_AN_AUTHOR or author_norm in NOT_AN_AUTHOR:
        return ""
    if title_norm and author_norm == title_norm:
        return ""
    # '[Helen Grace 13] Door het vuur (2025)', 'Skorpio (2026)': titel of serie in het auteursveld
    if re.search(r"\[.*\]|\(\d{4}\)", author):
        return ""
    title_tokens = set(tokens(title))
    if title_tokens and len(title_tokens) >= 2 and title_tokens <= set(tokens(author)):
        return ""

    # 'Lynne HBR - 3135PS-D3 - Graham' -> 'Lynne Graham'
    match = re.fullmatch(r"(\S+) HBR - [\w-]+ - (\S+)", author)
    if match:
        author = f"{match.group(1)} {match.group(2)}"
    # 'Maria Genova 3FA818FC', 'Herman Pieter de Boer1': code achter de naam
    match = re.fullmatch(r"(.*[a-z]) ?(?:[0-9A-F]{6,}|\d)", author)
    if match and not re.search(r"\d", match.group(1)) and len(match.group(1).split()) >= 2:
        author = match.group(1).strip()

    names: List[str] = []
    for piece in _SEPARATORS.split(author):
        piece = re.sub(r"\s*\((?:Contributor|Editor|red\.?)\)", "", piece).strip().rstrip(",")
        if not piece:
            continue
        if "," in piece:
            flipped = _flip(piece)
            if flipped:
                piece = flipped
            elif all(len(p.split()) >= 2 for p in piece.split(",") if p.strip()):
                # 'Halima Bashir, Damien Lewis': twee volledige namen
                names.extend(p.strip() for p in piece.split(",") if p.strip())
                continue
        # 'Kees van Kooten en Wim de Bie'
        match = re.fullmatch(r"(.+?) en (.+)", piece)
        if (match and len(match.group(1).split()) >= 2 and len(match.group(2).split()) >= 2
                and match.group(2)[:1].isupper()):
            names.extend([match.group(1).strip(), match.group(2).strip()])
            continue
        names.append(piece)

    cleaned = []
    for name in names:
        if name.isupper() and len(name.split()) >= 2:
            name = _cap_name(name)
        # 'J.K.Rowling' -> 'J.K. Rowling'
        name = re.sub(r"\.(?=[A-Z][a-z]{2,})", ". ", name)
        cleaned.append(re.sub(r"\s+", " ", name).strip())
    return " & ".join(dict.fromkeys(n for n in cleaned if n))


def clean_title(title: str, author: str = "") -> Tuple[str, str, Optional[int]]:
    """
    Haal rommel uit een titel. `author` is de (opgeschoonde) auteur, om
    'Auteur - Titel' te herkennen.

    Returns: (titel, serie, nummer in de serie). Serie is '' en nummer None
    als de titel geen serie-aanduiding bevatte.
    """
    original = re.sub(r"\s+", " ", title or "").strip()
    text, series, index = original, "", None

    # 'Helen Fields_Connie Woolwine 02_2023 - De Kliniek', 'Sam Holland_2023 - De 20'
    match = re.fullmatch(r".+?_\s*(?:(.+?) (\d{1,2})_)?\d{4}\s*-\s*(.+)", text)
    if match:
        text = match.group(3)
        if match.group(1):
            series, index = match.group(1).strip(), int(match.group(2))
    # '[Myron Bolitar 02] - Ontwricht'
    match = re.fullmatch(r"\[(.+?) (\d{1,2})\]\s*-?\s*(.+)", text)
    if match:
        series, index, text = match.group(1).strip(), int(match.group(2)), match.group(3)
    # 'Jack Reacher [25] - De wachtpost - 2020'
    match = re.fullmatch(r"(.+?) \[(\d{1,2})\] - (.+?)(?: - \d{4})?", text)
    if match:
        series, index, text = match.group(1).strip(), int(match.group(2)), match.group(3)
    # '(Doggerland) 05 - Valwind'
    match = re.fullmatch(r"\((.+?)\) (\d{1,2}) - (.+)", text)
    if match:
        series, index, text = match.group(1).strip(), int(match.group(2)), match.group(3)

    text = re.sub(r"\s*/\s*druk (?:\d+|heruitgave)$", "", text, flags=re.I)
    text = re.sub(r"\s*\((?:NL, )?\d{4}\)$", "", text)
    text = re.sub(r"^97[89]\d{10}_", "", text)
    if "_" in text and " " not in text:
        text = text.replace("_", " ")

    # 'Karin Fossum-De nacht van vier november', 'Niewierra, Anya// De nomade'
    for name in [n.strip() for n in (author or "").split(" & ") if len(n.strip()) > 4]:
        variants = {name}
        if " " in name:
            first, last = name.rsplit(" ", 1)
            variants.add(f"{last}, {first}")
        for variant in variants:
            match = re.match(r"^" + re.escape(variant) + r"\s*(?:-|//|–|_)+\s*(\S.*)$", text, re.I)
            if match:
                text = match.group(1)
                break

    # '08 - De Koning', '1. De man zonder hond': volgnummer voor de titel
    match = re.fullmatch(r"(\d{1,3})\s*[-.]\s*([A-Z].*)", text)
    if match and index is None:
        index, text = int(match.group(1)), match.group(2)

    text = re.sub(r"\s+", " ", text).strip(" -")
    if text and text == text.lower() and re.match(r"[a-zà-ÿ]", text):
        text = text[:1].upper() + text[1:]
    if not text:
        return original, "", None
    return text, series, index


def clean(title: str, author: str) -> Tuple[str, str, str, Optional[int]]:
    """
    Schoon titel en auteur samen op.

    Returns: (titel, auteur, serie, nummer). Auteur is '' als het veld geen
    auteur bevatte.
    """
    new_author = clean_author(author, title)
    new_title, series, index = clean_title(title, new_author or author)
    return new_title, new_author, series, index
