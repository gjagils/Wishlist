"""
Magazijn: epubs uit boekenpakketten die niet direct in Calibre worden gezet.

De boekenpakketten komen via SABnzbd in MAGAZIJN_DIR terecht. Deze module
houdt een index bij (titel en auteur per bestand) en levert een boek pas aan
Calibre als iemand erom vraagt: het bestand wordt dan naar de importmap van
Calibre (CALIBRE_IMPORT_DIR) gekopieerd.

Staat uit zolang MAGAZIJN_DIR of CALIBRE_IMPORT_DIR niet is ingesteld.
"""
import os
import re
import shutil
import time
import zipfile
from typing import Dict, List, Optional, Tuple

from lxml import etree

import boekgegevens
import database as db
from textmatch import STOPWORDS, norm, tokens

MAGAZIJN_DIR = os.environ.get("MAGAZIJN_DIR", "").strip()
IMPORT_DIR = os.environ.get("CALIBRE_IMPORT_DIR", "").strip()

# Bestanden die korter geleden zijn gewijzigd worden mogelijk nog geschreven
MIN_AGE_SECONDS = 60
# Nieuwe bestanden die al in het magazijn of de bibliotheek staan weggooien (0 = uit)
DEDUPE = os.environ.get("MAGAZIJN_ONTDUBBELEN", "1") != "0"

DC = "{http://purl.org/dc/elements/1.1/}"
CONTAINER_NS = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}

# Mappen die niet bij het magazijn horen: werkmappen van SABnzbd (nog aan het
# uitpakken, of mislukt) en systeemmappen van Synology
SKIP_DIR_PREFIXES = ("_UNPACK_", "_FAILED_", "@", "#", ".")

# Waarden die in epub-metadata staan als de auteur niet is ingevuld
GENERIC_AUTHORS = {"", "unknown", "onbekend", "unknown author", "anoniem", "diversen"}


def is_configured() -> bool:
    """True als het magazijn en de importmap van Calibre beide beschikbaar zijn."""
    return bool(MAGAZIJN_DIR and IMPORT_DIR
                and os.path.isdir(MAGAZIJN_DIR) and os.path.isdir(IMPORT_DIR))


def read_epub_metadata(path: str) -> Tuple[str, str]:
    """
    Lees titel en auteur uit de metadata van een epub.

    Returns: (titel, auteur); lege strings als het bestand niet te lezen is.
    """
    try:
        parser = etree.XMLParser(recover=True, resolve_entities=False, no_network=True)
        with zipfile.ZipFile(path) as z:
            container = etree.fromstring(z.read("META-INF/container.xml"), parser)
            rootfile = container.find(".//c:rootfile", CONTAINER_NS)
            if rootfile is None:
                return "", ""
            opf = etree.fromstring(z.read(rootfile.get("full-path")), parser)
        title = (opf.findtext(f".//{DC}title") or "").strip()
        author = (opf.findtext(f".//{DC}creator") or "").strip()
        return title, author
    except Exception:
        return "", ""


def parse_filename(filename: str) -> Tuple[str, str]:
    """
    Haal titel en auteur uit een bestandsnaam als 'Auteur - Titel.epub'.

    Returns: (titel, auteur); zonder ' - ' is de hele naam de titel.
    """
    stem = os.path.splitext(filename)[0].replace("_", " ").strip()
    # Een export uit Calibre heet '<nummer> - Auteur - Titel': het nummer is geen auteur
    stem = re.sub(r"^\d+ - (?=.* - )", "", stem)
    if " - " in stem:
        author, title = stem.split(" - ", 1)
        return title.strip(), author.strip()
    return stem, ""


def _describe(full_path: str) -> Tuple[str, str]:
    """Titel en auteur van een bestand: eerst de metadata, anders de bestandsnaam."""
    title, author = read_epub_metadata(full_path)
    name_title, name_author = parse_filename(os.path.basename(full_path))
    if not title:
        title = name_title
    if norm(author) in GENERIC_AUTHORS:
        author = "" if norm(name_author) in GENERIC_AUTHORS else name_author
    # Rommel eruit ('Coben, Harlan', 'MISDAAD', 'Nachtboot / druk 3'); zegt de
    # metadata niets bruikbaars over de auteur, dan telt de bestandsnaam
    clean_title, clean_author, _, _ = boekgegevens.clean(title, author)
    if not clean_author and name_author:
        clean_author = boekgegevens.clean_author(name_author, clean_title)
    return clean_title, clean_author


# Wat de laatste scan als dubbel heeft weggegooid: [(pad, "magazijn" of "bibliotheek")]
last_duplicates: List[tuple] = []


def title_key(title: str) -> str:
    """
    Sleutel waarop een titel als 'dezelfde' telt: zonder jaartal, taalcode,
    hoofdletters, leestekens en lidwoorden. Alleen de titel uit de metadata telt;
    delen van de bestandsnaam ('... - Thriller') zijn te onbetrouwbaar om op weg te gooien.
    """
    cleaned = norm(re.sub(r"\(\d{4}\)|\[[^\]]*\]|\bNL\b", " ", title or "")).replace("-", " ")
    # Losse cijfers en letters blijven staan: 'Deel 3' is een ander boek dan 'Deel 8'
    return " ".join(w for w in cleaned.split() if w not in STOPWORDS)


# Woorden die geen auteur aanduiden ('Diverse auteurs', 'Onbekend')
_NO_AUTHOR = {"unknown", "onbekend", "anoniem", "diversen", "diverse", "auteur", "auteurs", "author", "authors", "various"}


def author_keys(author: str) -> set:
    """Naamdelen van een auteur; leeg bij 'Onbekend', 'Diverse auteurs' en dergelijke."""
    return {t for t in tokens(author) if len(t) > 2 and not t.isdigit() and t not in _NO_AUTHOR}


def _is_duplicate(title: str, author: str, index: Dict[str, list], library_lookup) -> Optional[str]:
    """
    Staat dit boek al in het magazijn of in de bibliotheek? Geeft terug waar, anders None.

    Hetzelfde boek = dezelfde titel én een gedeeld naamdeel van de auteur, allebei
    uit de metadata van het bestand. Ontbreekt een van de twee, dan blijft het boek.
    """
    key = title_key(title)
    authors = author_keys(author)
    if not key or not authors:
        return None

    if any(other & authors for other in index.get(key, [])):
        return "magazijn"

    if library_lookup:
        try:
            hits = library_lookup(title)
        except Exception:
            hits = []  # bibliotheek onbereikbaar: niet weggooien
        for hit_title, hit_author in hits:
            if title_key(hit_title) == key and author_keys(hit_author) & authors:
                return "bibliotheek"
    return None


def scan(library_lookup=None) -> Dict[str, int]:
    """
    Werk de index bij: nieuwe en gewijzigde epubs erbij, verdwenen bestanden eruit.

    Een nieuw bestand dat al in het magazijn of (via library_lookup) in de
    bibliotheek staat wordt weggegooid in plaats van toegevoegd. Staat het
    ontdubbelen uit (MAGAZIJN_ONTDUBBELEN=0) of mag er niet in de map
    geschreven worden, dan komt alles gewoon in de index.

    Returns: {'added': n, 'removed': n, 'duplicates': n, 'total': n}
    """
    if not is_configured():
        return {"added": 0, "removed": 0, "duplicates": 0, "total": 0}

    known = db.magazijn_files()
    seen = set()
    added = 0
    duplicates = 0
    del last_duplicates[:]
    dedupe = DEDUPE and os.access(MAGAZIJN_DIR, os.W_OK)
    index = None  # titelsleutel -> auteurs van wat er al ligt; pas opbouwen als er iets nieuws is
    now = time.time()

    for root, dirs, files in os.walk(MAGAZIJN_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(SKIP_DIR_PREFIXES)]
        for name in files:
            if not name.lower().endswith(".epub") or name.startswith("."):
                continue
            full_path = os.path.join(root, name)
            rel_path = os.path.relpath(full_path, MAGAZIJN_DIR)
            try:
                stat = os.stat(full_path)
            except OSError:
                continue
            if rel_path in known:
                # Ook een bestand dat nog geschreven wordt blijft in de index staan
                seen.add(rel_path)
            if now - stat.st_mtime < MIN_AGE_SECONDS:
                continue
            seen.add(rel_path)

            old = known.get(rel_path)
            if old and old["size"] == stat.st_size and abs(old["mtime"] - stat.st_mtime) < 1:
                continue

            title, author = _describe(full_path)

            if dedupe and not old:
                if index is None:
                    index = {}
                    for entry in db.magazijn_all():
                        # Alleen wat er nog echt ligt: een verplaatst bestand mag niet
                        # tegen zijn eigen oude regel wegvallen
                        if os.path.isfile(os.path.join(MAGAZIJN_DIR, entry["path"])):
                            index.setdefault(title_key(entry["title"]), []).append(
                                author_keys(entry["author"]))
                # Voor weggooien telt alleen wat in het bestand zelf staat, niet de bestandsnaam
                meta_title, meta_author = read_epub_metadata(full_path)
                # De index bevat opgeschoonde titels, dus ook hier opschonen. Een
                # volgnummer dat daarbij van de titel af gaat blijft meetellen:
                # '1. X' en '2. X' zijn verschillende boeken.
                meta_title, meta_author, _, number = boekgegevens.clean(meta_title, meta_author)
                if number is not None and meta_title:
                    meta_title = f"{meta_title} deel {number}"
                where = _is_duplicate(meta_title, meta_author, index, library_lookup)
                if where:
                    try:
                        os.remove(full_path)
                        seen.discard(rel_path)
                        duplicates += 1
                        last_duplicates.append((rel_path, where))
                        continue
                    except OSError:
                        pass  # niet weg te gooien: dan gewoon opnemen
                index.setdefault(title_key(title), []).append(author_keys(author))

            pakket = rel_path.split(os.sep)[0] if os.sep in rel_path else ""
            search_text = " ".join(tokens(f"{author} {title} {os.path.splitext(name)[0]}"))
            db.magazijn_upsert(rel_path, title, author, pakket, stat.st_size, stat.st_mtime, search_text)
            if not old:
                added += 1

    gone = [entry["id"] for path, entry in known.items() if path not in seen]
    if gone:
        db.magazijn_delete(gone)

    return {"added": added, "removed": len(gone), "duplicates": duplicates, "total": db.magazijn_count()}


def search(query: str, limit: int = 50) -> List[dict]:
    """Zoek in het magazijn op woorden uit titel, auteur of bestandsnaam."""
    return db.magazijn_search(tokens(query), limit)


def find_match(author: str, title: str) -> Optional[dict]:
    """
    Zoek het boek van een wishlist item in het magazijn.

    Streng, want een match wordt zonder tussenkomst aan Calibre geleverd:
    alle titelwoorden moeten in de titel staan en minstens één auteurwoord in
    de auteur. Bij meerdere kandidaten wint de titel met de minste extra woorden.
    """
    want_title = tokens(title)
    want_author = tokens(author)
    if not want_title or not want_author:
        return None

    best = None
    best_extra = None
    for entry in db.magazijn_search(want_title, limit=200):
        name_title, name_author = parse_filename(os.path.basename(entry["path"]))
        have_title = set(tokens(entry["title"])) or set(tokens(name_title))
        have_author = set(tokens(entry["author"])) | set(tokens(name_author))
        if not all(t in have_title for t in want_title):
            continue
        if not any(a in have_author for a in want_author):
            continue
        extra = len(have_title - set(want_title))
        if best is None or extra < best_extra:
            best, best_extra = entry, extra

    return best


def full_path(entry: dict) -> Optional[str]:
    """Volledig pad van een magazijnbestand; None als het buiten het magazijn valt of weg is."""
    base = os.path.realpath(MAGAZIJN_DIR)
    path = os.path.realpath(os.path.join(base, entry["path"]))
    if os.path.commonpath([base, path]) != base or not os.path.isfile(path):
        return None
    return path


def write_epub_metadata(source: str, target: str, title: str, author: str,
                        series: str = "", index: Optional[int] = None) -> bool:
    """
    Schrijf een kopie van een epub met titel en auteur(s) vervangen in de
    metadata. De rest van het bestand blijft byte voor byte gelijk.

    Returns: False als het bestand niet te lezen of te schrijven is; `target`
    bestaat dan niet.
    """
    try:
        # Streng inlezen: een kapotte OPF mag niet half teruggeschreven worden
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        with zipfile.ZipFile(source) as src:
            container = etree.fromstring(src.read("META-INF/container.xml"), parser)
            rootfile = container.find(".//c:rootfile", CONTAINER_NS)
            if rootfile is None:
                return False
            opf_name = rootfile.get("full-path")
            opf = etree.fromstring(src.read(opf_name), parser)
            metadata = opf.find(".//{*}metadata")
            if metadata is None:
                return False

            if title:
                node = metadata.find(f"{DC}title")
                if node is None:
                    node = etree.SubElement(metadata, f"{DC}title")
                node.text = title
            names = [n.strip() for n in (author or "").split(" & ") if n.strip()]
            if names:
                for node in metadata.findall(f"{DC}creator"):
                    metadata.remove(node)
                for name in names:
                    etree.SubElement(metadata, f"{DC}creator").text = name
            if series:
                for node in metadata.findall("{*}meta"):
                    if node.get("name") in ("calibre:series", "calibre:series_index"):
                        metadata.remove(node)
                namespace = etree.QName(metadata).namespace
                meta_tag = f"{{{namespace}}}meta" if namespace else "meta"
                etree.SubElement(metadata, meta_tag, name="calibre:series", content=series)
                if index is not None:
                    etree.SubElement(metadata, meta_tag, name="calibre:series_index", content=str(index))

            new_opf = etree.tostring(opf, xml_declaration=True, encoding="utf-8")
            with zipfile.ZipFile(target, "w") as dst:
                for info in src.infolist():
                    data = new_opf if info.filename == opf_name else src.read(info.filename)
                    # 'mimetype' moet onverpakt blijven; de rest houdt zijn eigen compressie
                    dst.writestr(info, data, compress_type=info.compress_type)
        return True
    except Exception:
        try:
            os.remove(target)
        except OSError:
            pass
        return False


def deliver(entry: dict, author_hint: str = "") -> bool:
    """
    Lever een boek aan Calibre: kopieer het naar de importmap, met
    opgeschoonde titel en auteur in de metadata zodat Calibre het goed inleest.
    Zegt het bestand niets bruikbaars over de auteur, dan telt `author_hint`
    (de auteur van de wens waarvoor het boek wordt opgehaald).

    Het bestand blijft in het magazijn staan. De kopie krijgt pas op het eind
    de naam '*.epub', zodat Calibre geen half bestand oppakt.

    Returns: True als de kopie in de importmap staat.
    """
    if not is_configured():
        return False

    source = full_path(entry)
    if not source:
        return False

    title, author, series, index = boekgegevens.clean(entry.get('title') or '', entry.get('author') or '')
    if not author:
        author = boekgegevens.clean_author(author_hint)

    label = f"{author} - {title}".strip(" -")
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", label)
    safe = re.sub(r"\s+", " ", safe).strip()[:150] or "boek"
    target = os.path.join(IMPORT_DIR, f"{safe}.epub")
    partial = os.path.join(IMPORT_DIR, f".{safe}.{os.getpid()}.part")

    try:
        if not write_epub_metadata(source, partial, title, author, series, index):
            # Metadata niet aan te passen: het boek gaat dan zoals het is
            shutil.copyfile(source, partial)
        # Calibre draait onder een andere gebruiker en moet het bestand kunnen
        # lezen en na de import weghalen: zelfde eigenaar als de importmap.
        os.chmod(partial, 0o666)
        try:
            owner = os.stat(IMPORT_DIR)
            os.chown(partial, owner.st_uid, owner.st_gid)
        except OSError:
            pass
        os.replace(partial, target)
        return True
    except OSError:
        try:
            os.remove(partial)
        except OSError:
            pass
        return False
