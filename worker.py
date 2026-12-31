#!/usr/bin/env python3
"""
Worker proces voor Wishlist applicatie.
Leest pending items uit database, zoekt in Spotweb, en voegt toe aan SABnzbd.
"""
import os
import re
import json
import time
import requests
from datetime import datetime, timezone
from urllib.parse import urlencode
from lxml import etree
from typing import List, Optional

import database as db
import calibreweb
import email_sender
import magazijn
import boekgegevens
from textmatch import norm as _norm, tokens as _tokens

# Config via environment
SPOTWEB_BASE_URL = os.environ["SPOTWEB_BASE_URL"].rstrip("/")
SPOTWEB_APIKEY = os.environ["SPOTWEB_APIKEY"]
SAB_BASE_URL = os.environ["SAB_BASE_URL"].rstrip("/")
SAB_APIKEY = os.environ["SAB_APIKEY"]

INTERVAL_SECONDS = int(os.environ.get("INTERVAL_SECONDS", "900"))  # 15 min
IMPORT_CHECK_SECONDS = int(os.environ.get("IMPORT_CHECK_SECONDS", "120"))  # 2 min
IMPORT_TIMEOUT_HOURS = float(os.environ.get("IMPORT_TIMEOUT_HOURS", "6"))
SPOTWEB_CAT = os.environ.get("SPOTWEB_CAT", "7020")  # Ebook
# Spotweb doet soms tientallen seconden over een zoekvraag; te krap afkappen
# betekent dat een ronde (12 uur) wordt overgeslagen.
SPOTWEB_TIMEOUT = int(os.environ.get("SPOTWEB_TIMEOUT", "120"))
SAB_CATEGORY = os.environ.get("SAB_CATEGORY", "books")

# Boekenpakketten: nieuwe Spotweb-posts met deze zoekterm in de titel worden
# in zijn geheel gedownload. Leeg = uitgeschakeld.
BOEKENPAKKET_QUERY = os.environ.get("BOEKENPAKKET_QUERY", "boekenpakket").strip()
BOEKENPAKKET_SAB_CATEGORY = os.environ.get("BOEKENPAKKET_SAB_CATEGORY") or SAB_CATEGORY
# Na een nieuw pakket: zo lang wachten en dan pending items tegen Calibre-Web checken
BOEKENPAKKET_CALIBRE_DELAY = int(os.environ.get("BOEKENPAKKET_CALIBRE_DELAY", "3600"))  # 1 uur
BOEKENPAKKET_SEEN_KEY = "boekenpakket_seen"
# Een wens die langer dan dit op 'searching' staat, is blijven hangen (de app is
# midden in de zoekactie herstart) en gaat terug naar 'pending'. Ruim boven de
# duur van een echte zoekactie: een paar zoekvarianten van elk SPOTWEB_TIMEOUT.
SEARCH_STALE_SECONDS = int(os.environ.get("SEARCH_STALE_SECONDS", "1800"))
# Extra reeksen pakketten, gescheiden door ';', elk als 'zoekterm::regex'. De regex
# moet op de hele titel passen: 'E-Books' alleen zou ook 'Agatha Christie 78 E-books'
# binnenhalen, 'E-Books 28-012-2026' is de wekelijkse reeks.
BOEKENPAKKET_SERIES = os.environ.get("BOEKENPAKKET_SERIES", r"E-Books::E-Books \d\d-\d+-\d\d\d\d").strip()


def candidate_matches(author: str, title: str, candidate_title: str) -> bool:
    """
    Check of een Spotweb-post bij de gevraagde auteur en titel hoort.

    Logica:
    - Minimaal 1 woord van de auteur moet in de post staan
    - Alle woorden van de titel moeten in de post staan; bij een titel van
      vier of meer woorden mag er één ontbreken (tikfout, ondertitel)

    Eén gedeeld woord is niet genoeg: 'laatste adem' hoort niet bij
    'De Laatste Steen' van dezelfde auteur.
    """
    author_tokens = _tokens(author)
    title_tokens = list(dict.fromkeys(_tokens(title)))
    candidate_tokens = set(_tokens(candidate_title))

    if not title_tokens or not any(a in candidate_tokens for a in author_tokens):
        return False

    missing = sum(1 for t in title_tokens if t not in candidate_tokens)
    return missing <= (1 if len(title_tokens) >= 4 else 0)


# Waarden die Calibre-Web toont als er geen auteur is ingevuld
GENERIC_FIELDS = {"", "unknown", "onbekend", "unknown author", "anoniem", "diversen"}


def _is_generic(field: str) -> bool:
    """True als het veld leeg is of een 'onbekend'-placeholder bevat."""
    return _norm(field) in GENERIC_FIELDS


def _title_tokens_present(want_title: str, field: str) -> bool:
    """Alle betekenisvolle titelwoorden van want_title komen voor in field (sterke titel-match)."""
    want = _tokens(want_title)
    if not want:
        return False
    have = set(_tokens(field))
    return all(t in have for t in want)


def _author_tokens_present(want_author: str, field: str) -> bool:
    """Minimaal 1 auteurwoord van want_author komt voor in field."""
    want = _tokens(want_author)
    if not want:
        return True
    have = set(_tokens(field))
    return any(a in have for a in want)


def search_variants(author: str, title: str) -> List[str]:
    """
    Maak zoek varianten voor betere Spotweb matches.

    Returns: Lijst van zoekstrings om te proberen
    """
    variants = []

    variants.append(f"{author} {title}")
    variants.append(f"{title} {author}")
    variants.append(title)
    variants.append(author)

    title_words = title.split()
    if len(title_words) > 1:
        variants.append(title_words[-1])

    author_words = author.split()
    if len(author_words) > 1:
        variants.append(f"{author_words[-1]} {title}")

    seen = set()
    unique_variants = []
    for v in variants:
        v_lower = v.lower().strip()
        if v_lower and v_lower not in seen:
            unique_variants.append(v)
            seen.add(v_lower)

    return unique_variants


def spotweb_search(author: str, title: str) -> Optional[str]:
    """
    Zoek in Spotweb naar item.

    Returns: NZB URL als gevonden, anders None
    """
    parser = etree.XMLParser(recover=True)

    for query in search_variants(author, title):
        params = {
            "apikey": SPOTWEB_APIKEY,
            "t": "search",
            "extended": "1",
            "q": query,
            "cat": SPOTWEB_CAT,
            "limit": "25",
        }

        url = f"{SPOTWEB_BASE_URL}/api?{urlencode(params)}"

        try:
            r = requests.get(url, timeout=SPOTWEB_TIMEOUT)
            r.raise_for_status()

            root = etree.fromstring(r.content, parser)
            channel = root.find("channel")

            if channel is None:
                continue

            results = channel.findall("item")

            for item in results:
                title_el = item.find("title")
                if title_el is None:
                    continue

                candidate_title = title_el.text or ""

                if candidate_matches(author, title, candidate_title):
                    enc = item.find("enclosure")
                    if enc is not None and "url" in enc.attrib:
                        return enc.attrib["url"]

        except Exception:
            continue

    return None


def sab_addurl(nzb_url: str, nzbname: str, category: Optional[str] = None) -> bool:
    """
    Voeg NZB URL toe aan SABnzbd (in `category`, standaard SAB_CATEGORY).

    Returns: True als succesvol, anders False
    """
    params = {
        "mode": "addurl",
        "name": nzb_url,
        "nzbname": nzbname,
        "apikey": SAB_APIKEY,
        "output": "json",
    }

    category = SAB_CATEGORY if category is None else category
    if category:
        params["cat"] = category

    url = f"{SAB_BASE_URL}/api?{urlencode(params)}"

    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()

        data = r.json()
        success = bool(data.get("status")) or bool(data.get("nzo_ids"))

        if not success:
            db.add_log(None, "error", f"SABnzbd weigerde NZB: {data.get('error', data)}")

        return success

    except Exception as e:
        db.add_log(None, "error", f"SABnzbd fout: {e}")
        return False


def spotweb_releases(query: str, limit: int = 50) -> List[dict]:
    """
    Haal de nieuwste Spotweb-posts op voor een zoekterm (nieuwste eerst).

    Returns: lijst van {'guid', 'title', 'url'}; gooit een exception als
    Spotweb niet bereikbaar is (zodat dat niet als 'geen posts' telt).
    """
    params = {
        "apikey": SPOTWEB_APIKEY,
        "t": "search",
        "extended": "1",
        "q": query,
        "cat": SPOTWEB_CAT,
        "limit": str(limit),
    }
    r = requests.get(f"{SPOTWEB_BASE_URL}/api?{urlencode(params)}", timeout=SPOTWEB_TIMEOUT)
    r.raise_for_status()

    root = etree.fromstring(r.content, etree.XMLParser(recover=True))
    channel = root.find("channel") if root is not None else None
    if channel is None:
        raise ValueError("Onverwacht antwoord van Spotweb (geen channel)")

    releases = []
    for item in channel.findall("item"):
        title = (item.findtext("title") or "").strip()
        guid = (item.findtext("guid") or "").strip()
        enc = item.find("enclosure")
        if not title or not guid or enc is None or "url" not in enc.attrib:
            continue
        releases.append({"guid": guid, "title": title, "url": enc.attrib["url"]})
    return releases


def pakket_bronnen() -> List[dict]:
    """
    De reeksen pakketten die gevolgd worden.

    Returns: lijst van {'query', 'matches' (functie op de titel), 'seen_key', 'naam'}
    """
    bronnen = []
    if BOEKENPAKKET_QUERY:
        needle = _norm(BOEKENPAKKET_QUERY)
        bronnen.append({
            "query": BOEKENPAKKET_QUERY,
            "matches": lambda title, needle=needle: needle in _norm(title),
            "seen_key": BOEKENPAKKET_SEEN_KEY,
            "naam": BOEKENPAKKET_QUERY,
        })
    for part in BOEKENPAKKET_SERIES.split(";"):
        query, sep, pattern = part.strip().partition("::")
        query, pattern = query.strip(), pattern.strip()
        if not query or not sep or not pattern:
            continue
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error:
            continue
        bronnen.append({
            "query": query,
            "matches": lambda title, regex=regex: bool(regex.fullmatch(title.strip())),
            "seen_key": f"{BOEKENPAKKET_SEEN_KEY}:{_norm(query)}",
            "naam": query,
        })
    return bronnen


def check_boekenpakketten() -> int:
    """
    Download nieuwe pakketten van elke gevolgde reeks in hun geheel via SABnzbd.
    Welke posts al gezien zijn staat per reeks in de settings; bij de allereerste
    run van een reeks worden de bestaande posts alleen als gezien gemarkeerd,
    zodat niet de hele historie alsnog binnenkomt.

    Returns: aantal pakketten dat aan SABnzbd is toegevoegd
    """
    queued = 0
    for bron in pakket_bronnen():
        queued += _check_pakket_bron(bron)
    return queued


def _check_pakket_bron(bron: dict) -> int:
    try:
        releases = spotweb_releases(bron["query"])
    except Exception as e:
        db.add_log(None, "warning", f"Boekenpakketten ophalen uit Spotweb mislukt: {e}")
        return 0

    releases = [r for r in releases if bron["matches"](r["title"])]

    raw_seen = db.get_setting(bron["seen_key"])
    if raw_seen is None:
        if releases:
            db.set_setting(bron["seen_key"], json.dumps([r["guid"] for r in releases]))
            db.add_log(None, "info",
                       f"Pakketten '{bron['naam']}' volgen gestart: {len(releases)} bestaande overgeslagen, "
                       f"nieuwe posts worden voortaan automatisch gedownload")
        return 0

    seen = json.loads(raw_seen)
    queued = 0

    # Oudste eerst, zodat de volgorde in SABnzbd die van de posts volgt
    for release in reversed(releases):
        if release["guid"] in seen:
            continue
        # Mislukt toevoegen → niet als gezien markeren, volgende ronde opnieuw
        if sab_addurl(release["url"], release["title"], category=BOEKENPAKKET_SAB_CATEGORY):
            seen.append(release["guid"])
            queued += 1
            db.add_log(None, "info", f"✓ Boekenpakket toegevoegd aan SABnzbd: {release['title']}")

    if queued:
        db.set_setting(bron["seen_key"], json.dumps(seen[-500:]))

    return queued


def deliver_from_magazijn(item: dict) -> bool:
    """
    Lever het boek uit het magazijn aan Calibre als het daar ligt.

    Een aanvraag voor een specifiek magazijnbestand (magazijn_id) krijgt precies
    dat bestand; anders wordt op auteur en titel gezocht. Daarna loopt het item
    het gewone traject af: 'found' tot Calibre-Web het boek heeft geïmporteerd.

    Returns: True als het boek is afgeleverd.
    """
    if not magazijn.is_configured():
        return False

    item_id = item['id']
    entry = None
    if item.get('magazijn_id'):
        entry = db.magazijn_get(item['magazijn_id'])
    if not entry or not magazijn.full_path(entry):
        entry = magazijn.find_match(item['author'], item['title'])
    if not entry:
        return False

    if not magazijn.deliver(entry, author_hint=item.get('author') or ''):
        db.add_log(item_id, "warning",
                   f"Gevonden in het magazijn, maar kopiëren naar Calibre mislukt: {entry['path']}")
        return False

    if calibreweb.is_configured():
        db.update_wishlist_status(item_id, "found")
        db.add_log(item_id, "info",
                   f"✓ Uit het magazijn gehaald ({entry['path']}), wachten op Calibre-Web import")
    else:
        db.update_wishlist_status(item_id, "done")
        db.add_log(item_id, "info", f"✓ Uit het magazijn gehaald ({entry['path']})")

    try:
        email_sender.notify_item_found(item)
    except Exception as e:
        db.add_log(item_id, "warning", f"E-mail notificatie mislukt: {e}")

    return True


def library_lookup(query: str) -> List[tuple]:
    """Boeken in de bibliotheek voor een zoekterm, als (titel, auteur); leeg als er niets is."""
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    found = []
    for entry in calibreweb._opds_search(query) or []:
        book_id, title, author = calibreweb._parse_opds_entry(entry, ns)
        if book_id is not None:
            found.append((title or "", author or ""))
    return found


def scan_magazijn() -> None:
    """
    Werk de index van het magazijn bij (nieuwe boekenpakketten, verdwenen bestanden).

    Zijn er boeken bijgekomen, dan worden de openstaande wensen er meteen
    tegenaan gehouden, zodat die niet op de volgende zoekronde wachten.
    """
    if not magazijn.is_configured():
        return
    try:
        result = magazijn.scan(library_lookup=library_lookup if calibreweb.is_configured() else None)
    except Exception as e:
        db.add_log(None, "warning", f"Magazijn indexeren mislukt: {e}")
        return

    for path, where in magazijn.last_duplicates:
        db.add_log(None, "info", f"Dubbel weggegooid (staat al in {where}): {path}")

    if result["added"] or result["removed"] or result.get("duplicates"):
        dubbel = f", {result['duplicates']} dubbele weggegooid" if result.get("duplicates") else ""
        db.add_log(None, "info",
                   f"Magazijn bijgewerkt: {result['added']} erbij, {result['removed']} eraf{dubbel}, "
                   f"{result['total']} boeken totaal")

    if result["added"]:
        for item in db.get_wishlist_items(status='pending'):
            deliver_from_magazijn(item)


def process_item(item: dict) -> None:
    """
    Verwerk een enkel wishlist item.

    Kijkt eerst in het magazijn; ligt het boek daar niet, dan wordt in Spotweb
    gezocht en het resultaat aan SABnzbd toegevoegd.
    """
    item_id = item['id']
    author = item['author']
    title = item['title']

    db.add_log(item_id, "info", "Zoeken gestart")
    db.update_wishlist_status(item_id, "searching")

    try:
        if deliver_from_magazijn(item):
            return

        nzb_url = spotweb_search(author, title)

        if not nzb_url:
            db.update_wishlist_status(
                item_id,
                "pending",
                error_message="Niet gevonden in Spotweb"
            )
            return

        nzbname = f"{author} - {title}"
        success = sab_addurl(nzb_url, nzbname)

        if success:
            if calibreweb.is_configured():
                db.update_wishlist_status(item_id, "found", nzb_url=nzb_url)
                db.add_log(item_id, "info", "✓ Toegevoegd aan SABnzbd, wachten op Calibre-Web import")
            else:
                # Geen Calibre-Web integratie: niets om op te wachten of te bevestigen
                db.update_wishlist_status(item_id, "done", nzb_url=nzb_url)
                db.add_log(item_id, "info", "✓ Toegevoegd aan SABnzbd")

            # E-mail notificatie
            try:
                email_sender.notify_item_found(item)
            except Exception as e:
                db.add_log(item_id, "warning", f"E-mail notificatie mislukt: {e}")

        else:
            db.update_wishlist_status(
                item_id,
                "failed",
                nzb_url=nzb_url,
                error_message="SABnzbd toevoegen mislukt"
            )

    except Exception as e:
        db.update_wishlist_status(
            item_id,
            "failed",
            error_message=str(e)
        )
        db.add_log(item_id, "error", f"Fout: {e}")


def safe_author(cleaned: str, current: str) -> Optional[str]:
    """
    De opgeschoonde auteur, maar nooit met andere hoofdletters dan Calibre al
    kent. Calibre-Web ziet 'Stuart MacBride' en 'Stuart Macbride' als dezelfde
    auteur, hernoemt hem dan voor ál zijn boeken en verplaatst alle mappen; dat
    liep in de praktijk vast en maakte die boeken onvindbaar. Daarom wint de
    schrijfwijze die er al staat. None = de auteur beter niet aanraken.
    """
    current_parts = [p.strip() for p in current.split(" & ") if p.strip()]
    result = []
    for part in [p.strip() for p in cleaned.split(" & ") if p.strip()]:
        own = [c for c in current_parts if c.lower() == part.lower()]
        if own:
            result.append(own[0])
            continue
        spellings = calibreweb.author_spellings(part)
        if spellings is None:
            return None
        others = {name: n for name, n in spellings.items() if name != part}
        if not others:
            result.append(part)
        elif part in spellings:
            return None
        else:
            result.append(max(others, key=others.get))
    return " & ".join(result) or None


def tidy_calibre_book(item: dict, book_id: int) -> None:
    """
    Schoon titel en auteur van een net geïmporteerd boek op in Calibre-Web
    ('Coben, Harlan' -> 'Harlan Coben', 'Nachtboot / druk 3' -> 'Nachtboot').
    Een download uit SABnzbd komt rechtstreeks bij Calibre binnen, dus dit kan
    pas na de import. Mislukt het, dan blijft het boek zoals het is.
    """
    item_id = item['id']
    try:
        current = calibreweb.book_metadata(book_id, item['title'])
        if not current:
            return
        title, author, _, _ = boekgegevens.clean(current['title'], current['authors'])
        changes = []
        if title and title != current['title'] and calibreweb.update_book_title(book_id, title):
            changes.append(f"titel '{current['title']}' -> '{title}'")
        if author and author != current['authors']:
            author = safe_author(author, current['authors'])
        if author and author != current['authors'] and calibreweb.update_book_author(book_id, author):
            changes.append(f"auteur '{current['authors']}' -> '{author}'")
        if changes:
            db.add_log(item_id, "info", "Gegevens in Calibre-Web opgeschoond: " + "; ".join(changes))
    except Exception as e:
        db.add_log(item_id, "warning", f"Gegevens opschonen in Calibre-Web mislukt: {e}")


def finalize_import(item: dict, book_id: int) -> None:
    """
    Verwerk een bevestigde match in Calibre-Web ('imported').

    Zonder boekenplank is het item meteen 'done'. Met boekenplank wordt
    geprobeerd te shelven: gelukt → 'shelved', mislukt → 'shelf_failed'
    (blijft zichtbaar als foutstatus, net als 'failed' en 'stuck').
    """
    item_id = item['id']
    shelf_name = item.get('shelf_name')
    nzb_url = item.get('nzb_url')

    db.update_wishlist_status(item_id, "imported", nzb_url=nzb_url)
    db.set_calibre_book_id(item_id, book_id)
    db.add_log(item_id, "info", f"✓ Geïmporteerd in Calibre-Web (book_id={book_id})")
    tidy_calibre_book(item, book_id)

    if not shelf_name:
        db.update_wishlist_status(item_id, "done", nzb_url=nzb_url)
        try:
            email_sender.notify_item_done(item)
        except Exception as e:
            db.add_log(item_id, "warning", f"E-mail notificatie mislukt: {e}")
        return

    success = calibreweb.add_book_to_shelf(shelf_name, book_id)

    if success:
        db.update_wishlist_status(item_id, "shelved", nzb_url=nzb_url)
        db.add_log(item_id, "info", f"✓ Op boekenplank gezet: {shelf_name} (book_id={book_id})")

        try:
            email_sender.notify_item_shelved(item)
        except Exception as e:
            db.add_log(item_id, "warning", f"E-mail notificatie mislukt: {e}")
    else:
        db.update_wishlist_status(
            item_id,
            "shelf_failed",
            nzb_url=nzb_url,
            error_message=f"Plank '{shelf_name}' toevoegen mislukt"
        )
        db.add_log(item_id, "warning",
                   f"Boek geïmporteerd (book_id={book_id}) maar plank toevoegen mislukt: {shelf_name}")


def _added_after_download(item: dict, book: dict) -> bool:
    """
    True als dit boek in Calibre-Web is toegevoegd nadat wij het item naar
    SABnzbd stuurden. Alleen voor items die op hun import wachten ('found');
    zonder bruikbare tijden altijd False.
    """
    if item.get('status') != 'found':
        return False
    sent, added = item.get('last_search'), book.get('added')
    if not sent or not added:
        return False
    try:
        sent_at = datetime.fromisoformat(sent)
        added_at = datetime.fromisoformat(added.replace("Z", "+00:00"))
    except ValueError:
        return False
    # last_search is lokale tijd zonder zone; Calibre-Web geeft UTC
    sent_at = sent_at.astimezone(timezone.utc)
    if added_at.tzinfo is None:
        added_at = added_at.replace(tzinfo=timezone.utc)
    return added_at >= sent_at


def match_recent_import(item: dict) -> Optional[int]:
    """
    Fallback voor als search_book() geen match vindt: kijk of het boek
    tussen de meest recent toegevoegde boeken in Calibre-Web zit, ook als de
    metadata bij de import onvolledig/verkeerd is gezet. Herkent:
      - juiste titel maar ontbrekende/'Unknown' auteur,
      - titel en auteur die per ongeluk omgedraaid in de metadata staan,
      - juiste titel met onzin in het auteursveld: de titel nog een keer
        ("Een waardig einde (2026)"), of iets anders ("MISDAAD") bij een boek
        dat is toegevoegd nadat wij het naar SABnzbd stuurden.

    De titelwoorden moeten wél echt voorkomen (sterke titel-match als anker);
    de auteur wordt getolereerd als dat veld leeg/'Unknown' is. Bij een match
    worden titel én auteur in Calibre-Web gecorrigeerd naar de wishlist-waarden.

    Returns: book_id als er een aannemelijke recente match is, anders None
    """
    item_id = item['id']
    author = item['author']
    title = item['title']

    recent_books = calibreweb.get_recent_books(limit=50)

    for book in recent_books:
        c_title = book['title']
        c_author = book['author']

        # Normaal: titel in titelveld, auteur in auteurveld (of auteur onbekend)
        normal = (_title_tokens_present(title, c_title) and
                  (_author_tokens_present(author, c_author) or _is_generic(c_author)))
        # Omgedraaid: titel in auteurveld, auteur in titelveld (of dat veld onbekend)
        swapped = (_title_tokens_present(title, c_author) and
                   (_author_tokens_present(author, c_title) or _is_generic(c_title)))

        # Auteursveld onbruikbaar: de titel staat er nog eens in, of het boek
        # kwam binnen na onze eigen download van precies deze titel
        # Zonder auteur als houvast moet de titel precies kloppen, niet alleen
        # voorkomen in een langere titel
        wrong_author = (bool(_tokens(title)) and
                        set(_tokens(c_title)) == set(_tokens(title)) and
                        (_title_tokens_present(title, c_author) or
                         _added_after_download(item, book)))

        if not (normal or swapped or wrong_author):
            continue

        book_id = book['book_id']
        if normal:
            orientation = "normaal"
        elif swapped:
            orientation = "omgedraaid"
        else:
            orientation = "auteur fout"

        # Metadata corrigeren naar de canonieke wishlist-waarden
        if _norm(c_title) != _norm(title):
            if not calibreweb.update_book_title(book_id, title):
                db.add_log(item_id, "warning",
                           f"Metadata-titel bijwerken mislukt (book_id={book_id}), "
                           f"controleer Edit-rechten van de Calibre-Web integratie-account")
        # Nooit een auteur terugschrijven met andere hoofdletters dan Calibre al kent
        safe = safe_author(author, c_author) if _norm(c_author) != _norm(author) else None
        if _norm(c_author) != _norm(author) and not safe:
            db.add_log(item_id, "warning",
                       f"Auteur niet aangepast (book_id={book_id}): '{author}' staat in Calibre "
                       f"met andere hoofdletters of was niet op te zoeken")
        elif safe and safe != c_author:
            if not calibreweb.update_book_author(book_id, safe):
                db.add_log(item_id, "warning",
                           f"Metadata-auteur bijwerken mislukt (book_id={book_id}), "
                           f"controleer Edit-rechten van de Calibre-Web integratie-account")

        db.add_log(item_id, "info",
                   f"✓ Herkend tussen recente imports ({orientation}, book_id={book_id}); "
                   f"metadata gecorrigeerd naar '{author} - {title}'")
        return book_id

    return None


def check_found_items() -> None:
    """
    Check items met status 'found': zoek in Calibre-Web en rond af als
    het boek gevonden wordt (zie finalize_import).

    Items die langer dan IMPORT_TIMEOUT_HOURS niet gematcht kunnen worden
    (bv. omdat de import in Calibre-Web nooit gebeurt of titel/auteur niet
    matchen) worden op 'stuck' gezet zodat ze niet stil voor altijd blijven
    hangen op 'found'.
    """
    if not calibreweb.is_configured():
        return

    found_items = db.get_wishlist_items(status='found')
    if not found_items:
        return

    for item in found_items:
        item_id = item['id']
        author = item['author']
        title = item['title']

        try:
            book_id = calibreweb.search_book(author, title)

            if not book_id:
                book_id = match_recent_import(item)
                if book_id:
                    db.add_log(item_id, "info",
                               f"✓ Match gevonden via 'recent toegevoegd' (book_id={book_id}), "
                               f"metadata gecontroleerd/gecorrigeerd")

            if not book_id:
                found_since = item.get('last_search')
                elapsed_hours = None
                if found_since:
                    try:
                        elapsed_hours = (datetime.now() - datetime.fromisoformat(found_since)).total_seconds() / 3600
                    except ValueError:
                        elapsed_hours = None

                if elapsed_hours is not None and elapsed_hours >= IMPORT_TIMEOUT_HOURS:
                    db.update_wishlist_status(
                        item_id,
                        "stuck",
                        nzb_url=item.get('nzb_url'),
                        error_message=f"Niet gevonden in Calibre-Web na {IMPORT_TIMEOUT_HOURS:.0f} uur wachten"
                    )
                    db.add_log(item_id, "warning",
                               f"Vastgelopen: boek na {elapsed_hours:.1f} uur nog niet gematcht in Calibre-Web "
                               f"(auteur='{author}', titel='{title}') — controleer of het boek is geïmporteerd "
                               f"en of titel/auteur overeenkomen")

                continue

            finalize_import(item, book_id)

        except Exception as e:
            db.add_log(item_id, "error", f"Calibre-Web fout: {e}")

        time.sleep(2)


CALIBRE_CHECK_SECONDS = int(os.environ.get("CALIBRE_CHECK_SECONDS", "86400"))  # 24 uur


def check_item_in_calibre(item: dict) -> bool:
    """
    Check of een enkel item al in Calibre-Web bestaat. Rondt bij een match
    meteen af via finalize_import — voorkomt een onnodige Spotweb-zoekactie
    en download voor een boek dat er al staat.

    Returns: True als het al bestond (en dus afgerond is), anders False.
    """
    if not calibreweb.is_configured():
        return False

    item_id = item['id']
    author = item['author']
    title = item['title']

    try:
        book_id = calibreweb.search_book(author, title)
        via = "titel + auteur"

        if not book_id:
            # Fallback: herken het boek tussen recente imports, ook bij
            # ontbrekende/'Unknown' of omgedraaide metadata (en corrigeer die).
            book_id = match_recent_import(item)
            via = "recente import"

        if not book_id:
            return False

        db.add_log(item_id, "info", f"✓ Boek bestond al in Calibre-Web (via {via}, book_id={book_id})")
        finalize_import(item, book_id)
        return True

    except Exception as e:
        db.add_log(item_id, "error", f"Calibre-Web check fout: {e}")
        return False


def check_existing_in_calibre() -> None:
    """
    Dagelijkse check of pending items al in Calibre-Web bestaan
    (vangnet voor items die nog niet meteen bij toevoegen gecheckt zijn).
    """
    if not calibreweb.is_configured():
        return

    pending = db.get_wishlist_items(status='pending')
    if not pending:
        return

    for item in pending:
        check_item_in_calibre(item)
        time.sleep(2)


def worker_loop() -> None:
    """Main worker loop."""
    print("Worker gestart")

    last_search_time = 0
    next_calibre_check = 0

    while True:
        try:
            now = time.time()

            for item_id in db.reset_stale_searches(SEARCH_STALE_SECONDS):
                print(f"Wens {item_id} stond vast op 'searching', teruggezet op pending")

            scan_magazijn()

            # Dagelijkse check: bestaan pending items al in Calibre-Web?
            if now >= next_calibre_check:
                check_existing_in_calibre()
                next_calibre_check = time.time() + CALIBRE_CHECK_SECONDS

            if now - last_search_time >= INTERVAL_SECONDS:
                # Nieuw boekenpakket binnen? Dan na de import eerder checken
                # of er pending items in zaten.
                if check_boekenpakketten():
                    next_calibre_check = min(next_calibre_check, time.time() + BOEKENPAKKET_CALIBRE_DELAY)

                pending_items = db.get_wishlist_items(status='pending')

                if pending_items:
                    for item in pending_items:
                        process_item(item)
                        time.sleep(2)

                last_search_time = time.time()

            check_found_items()

        except Exception as e:
            db.add_log(None, "error", f"Worker fout: {e}")

        time.sleep(IMPORT_CHECK_SECONDS)


def main():
    """Main entry point."""
    db.init_db()
    worker_loop()


if __name__ == "__main__":
    main()
