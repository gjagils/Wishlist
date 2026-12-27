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

import database as db
from textmatch import norm, tokens

MAGAZIJN_DIR = os.environ.get("MAGAZIJN_DIR", "").strip()
IMPORT_DIR = os.environ.get("CALIBRE_IMPORT_DIR", "").strip()

# Bestanden die korter geleden zijn gewijzigd worden mogelijk nog geschreven
MIN_AGE_SECONDS = 60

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
    return title, author


def scan() -> Dict[str, int]:
    """
    Werk de index bij: nieuwe en gewijzigde epubs erbij, verdwenen bestanden eruit.

    Returns: {'added': n, 'removed': n, 'total': n}
    """
    if not is_configured():
        return {"added": 0, "removed": 0, "total": 0}

    known = db.magazijn_files()
    seen = set()
    added = 0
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
            pakket = rel_path.split(os.sep)[0] if os.sep in rel_path else ""
            search_text = " ".join(tokens(f"{author} {title} {os.path.splitext(name)[0]}"))
            db.magazijn_upsert(rel_path, title, author, pakket, stat.st_size, stat.st_mtime, search_text)
            if not old:
                added += 1

    gone = [entry["id"] for path, entry in known.items() if path not in seen]
    if gone:
        db.magazijn_delete(gone)

    return {"added": added, "removed": len(gone), "total": db.magazijn_count()}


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


def deliver(entry: dict) -> bool:
    """
    Lever een boek aan Calibre: kopieer het naar de importmap.

    Het bestand blijft in het magazijn staan. De kopie krijgt pas op het eind
    de naam '*.epub', zodat Calibre geen half bestand oppakt.

    Returns: True als de kopie in de importmap staat.
    """
    if not is_configured():
        return False

    source = full_path(entry)
    if not source:
        return False

    label = f"{entry.get('author') or ''} - {entry.get('title') or ''}".strip(" -")
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", label)
    safe = re.sub(r"\s+", " ", safe).strip()[:150] or "boek"
    target = os.path.join(IMPORT_DIR, f"{safe}.epub")
    partial = os.path.join(IMPORT_DIR, f".{safe}.{os.getpid()}.part")

    try:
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
