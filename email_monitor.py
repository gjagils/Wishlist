#!/usr/bin/env python3
"""
Email monitor voor Wishlist via Gmail IMAP.
Checkt mailbox voor wishlist items en voegt ze toe aan database.

Setup Gmail:
1. Enable IMAP in Gmail settings
2. Enable 2-factor authentication
3. Create App Password: https://myaccount.google.com/apppasswords
4. Use App Password in EMAIL_PASSWORD env var
"""
import os
import time
import imaplib
import email
import json
import urllib.parse
import difflib
from datetime import datetime
from email.header import decode_header
from email.utils import parseaddr
import re
import requests
from typing import List, Tuple, Optional, Dict

import boekherkenning
import textmatch
import database as db
import email_sender
import worker

# Config
IMAP_SERVER = os.environ.get('EMAIL_IMAP_SERVER', 'imap.gmail.com')
IMAP_PORT = int(os.environ.get('EMAIL_IMAP_PORT', '993'))
EMAIL_ADDRESS = os.environ.get('EMAIL_ADDRESS', '')
EMAIL_PASSWORD = os.environ.get('EMAIL_PASSWORD', '')
CHECK_INTERVAL = int(os.environ.get('EMAIL_CHECK_INTERVAL', '300'))  # 5 minuten
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')

# Mailbox settings
GOOGLE_BOOKS_API_KEY = os.environ.get('GOOGLE_BOOKS_API_KEY', '').strip()

# Handmatige check vanaf de website: de webapp zet 'email_check_requested'
# in de settings-tabel; deze monitor kijkt elke POLL seconden of dat zo is.
# Zo praat alleen dit proces met de mailserver, ook bij een knop-druk.
REQUEST_POLL_SECONDS = 10

INBOX_FOLDER = os.environ.get('EMAIL_INBOX_FOLDER', 'INBOX')
PROCESSED_FOLDER = os.environ.get('EMAIL_PROCESSED_FOLDER', 'Archive')


def get_allowed_senders() -> List[str]:
    """
    Haal de toegestane afzenders op. Beheerbaar via het admin panel
    (opgeslagen in de settings-tabel); valt terug op EMAIL_ALLOWED_SENDERS
    als er nog niets via het admin panel is ingesteld.
    """
    raw = db.get_setting('email_allowed_senders', os.environ.get('EMAIL_ALLOWED_SENDERS', ''))
    return [s.strip() for s in (raw or '').split(',') if s.strip()]


def decode_header_value(header_value: str) -> str:
    """Decode email header met charset support."""
    if not header_value:
        return ''

    decoded_parts = decode_header(header_value)
    result = []

    for part, encoding in decoded_parts:
        if isinstance(part, bytes):
            try:
                result.append(part.decode(encoding or 'utf-8', errors='ignore'))
            except Exception:
                result.append(part.decode('utf-8', errors='ignore'))
        else:
            result.append(str(part))

    return ''.join(result)


def _clean_text(text: str) -> str:
    """
    Verwijder lone surrogates en niet-encodeerbare tekens die uit de e-mail-
    decoding kunnen komen — die breken anders bv. de JSON-body van de AI-call
    ('surrogates not allowed').
    """
    if not text:
        return text
    return text.encode('utf-8', 'ignore').decode('utf-8', 'ignore')


def _normalize_for_match(text: str) -> str:
    """Reduceer tot kale alfanumerieke tekens voor tolerante vergelijking."""
    return re.sub(r'[^a-z0-9]+', '', text.lower())


def _similar(a: str, b: str, threshold: float = 0.75) -> bool:
    """Tolerante vergelijking: substring, of voldoende gelijkend (typefouten)."""
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= threshold


def _search_variants(text: str) -> List[str]:
    """
    Volledige tekst, plus varianten met telkens \u00E9\u00E9n woord weggelaten.
    Vangt op dat een boeken-API vaak nul resultaten geeft zodra er ook maar
    \u00E9\u00E9n woord in de zoekopdracht verkeerd gespeld is \u2014 met een woord minder
    is de kans groter dat het overblijvende deel w\u00E9l treft.
    """
    words = text.split()
    variants = [text]
    if len(words) > 1:
        for i in range(len(words)):
            variant = ' '.join(w for j, w in enumerate(words) if j != i)
            if variant and variant not in variants:
                variants.append(variant)
    return variants


def _candidate_matches_guess(title: str, author: str, part_a: str, part_b: str) -> bool:
    """Check of een kandidaat (titel+auteur) overeenkomt met part_a/part_b, in beide volgordes."""
    norm_title = _normalize_for_match(title)
    norm_author = _normalize_for_match(author)
    norm_a = _normalize_for_match(part_a)
    norm_b = _normalize_for_match(part_b)

    return ((_similar(norm_a, norm_title) and _similar(norm_b, norm_author)) or
            (_similar(norm_b, norm_title) and _similar(norm_a, norm_author)))


def _search_queries(part_a: str, part_b: str) -> List[str]:
    """Zoekopdrachten om te proberen: volledige delen eerst, dan varianten met een woord weggelaten."""
    queries = [part_a, part_b]
    for text in (part_a, part_b):
        for variant in _search_variants(text):
            if variant not in queries:
                queries.append(variant)
    return queries


def _google_books_lookup(part_a: str, part_b: str) -> Optional[Dict[str, str]]:
    """
    Zoek op Google Books naar een boek dat overeenkomt met part_a/part_b
    (in beide volgordes). Geeft de canonieke titel en auteur terug (met
    correcte spelling) bij een overtuigende match, anders None. Geen API key
    nodig, maar zonder GOOGLE_BOOKS_API_KEY is het gedeelde quotum vrijwel altijd op.
    """
    key_param = f"&key={urllib.parse.quote(GOOGLE_BOOKS_API_KEY)}" if GOOGLE_BOOKS_API_KEY else ""
    for q in _search_queries(part_a, part_b):
        try:
            url = (f"https://www.googleapis.com/books/v1/volumes?q={urllib.parse.quote(q)}&maxResults=5"
                   f"&country=NL&fields=items(volumeInfo(title,authors)){key_param}")
            resp = requests.get(url, timeout=8)
            if resp.status_code != 200:
                continue

            for item in resp.json().get("items", []):
                vol = item.get("volumeInfo", {})
                result_title = vol.get("title", "")
                result_authors = vol.get("authors", [])
                if not result_title or not result_authors:
                    continue

                if _candidate_matches_guess(result_title, result_authors[0], part_a, part_b):
                    return {"title": result_title, "author": result_authors[0]}

        except Exception as e:
            print(f"   \u26A0\uFE0F Google Books lookup mislukt: {e}")

    return None


def _openlibrary_lookup(part_a: str, part_b: str) -> Optional[Dict[str, str]]:
    """
    Zoek op Open Library naar een boek dat overeenkomt met part_a/part_b
    (in beide volgordes). Geeft de canonieke titel en auteur terug bij een
    overtuigende match, anders None. Geen API key nodig \u2014 Open Library dekt
    vertaalde/Nederlandse edities vaak beter dan Google Books.
    """
    for q in _search_queries(part_a, part_b):
        try:
            url = f"https://openlibrary.org/search.json?q={urllib.parse.quote(q)}&limit=5&fields=title,author_name"
            resp = requests.get(url, timeout=5)
            if resp.status_code != 200:
                continue

            for doc in resp.json().get("docs", []):
                result_title = doc.get("title", "")
                result_authors = doc.get("author_name", [])
                if not result_title or not result_authors:
                    continue

                if _candidate_matches_guess(result_title, result_authors[0], part_a, part_b):
                    return {"title": result_title, "author": result_authors[0]}

        except requests.exceptions.Timeout:
            # Open Library traag/onbereikbaar \u2014 verdere pogingen hebben geen zin
            print("   \u26A0\uFE0F Open Library lookup time-out, overgeslagen")
            return None
        except Exception as e:
            print(f"   \u26A0\uFE0F Open Library lookup mislukt: {e}")

    return None


def _llm_normalize(part_a: str, part_b: str) -> Optional[Dict[str, str]]:
    """
    Laatste redmiddel bij zware verhaspeling: vraag Claude Haiku welke echte
    auteur en boektitel bedoeld worden. De uitkomst wordt daarna nog
    geverifieerd via Google Books/Open Library (in resolve_author_title),
    zodat een gehallucineerde suggestie nooit ongecontroleerd doorgaat.
    """
    if not ANTHROPIC_API_KEY:
        print("   \u26A0\uFE0F AI-normalisatie overgeslagen: ANTHROPIC_API_KEY niet gezet in de container")
        return None

    part_a, part_b = _clean_text(part_a), _clean_text(part_b)

    try:
        print(f"   [AI] AI-normalisatie: vraag Claude om '{part_a} - {part_b}'...")
        resp = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": "claude-haiku-4-5-20251001",
                "max_tokens": 200,
                "messages": [{
                    "role": "user",
                    "content": (
                        f'Dit e-mailonderwerp bevat de schrijver en titel van een boek, mogelijk met '
                        f'spelfouten en in willekeurige volgorde. Het betreft altijd een Nederlands boek. '
                        f'Vertaal het naar de juiste schrijver en boektitel. '
                        f'Onderwerp: "{part_a} - {part_b}". '
                        f'Antwoord uitsluitend met JSON: {{"auteur": "...", "titel": "..."}}.'
                    ),
                }],
            },
            timeout=15,
        )

        if resp.status_code != 200:
            print(f"   \u26A0\uFE0F AI-normalisatie mislukt: status={resp.status_code} body={resp.text[:200]}")
            return None

        text = resp.json()["content"][0]["text"]
        json_match = re.search(r'\{.*\}', text, re.DOTALL)
        if not json_match:
            print(f"   \u26A0\uFE0F AI-normalisatie: geen JSON in antwoord: {text[:120]}")
            return None

        data = json.loads(json_match.group(0))
        if data.get("auteur") and data.get("titel"):
            print(f"   [AI] AI-spellingcorrectie: {data['auteur']} - \"{data['titel']}\"")
            return {"author": str(data["auteur"]), "title": str(data["titel"])}

        print(f"   [AI] AI gaf geen bruikbare correctie")

    except Exception as e:
        print(f"   \u26A0\uFE0F AI-normalisatie mislukt: {e}")

    return None


def resolve_author_title(part_a: str, part_b: str) -> Tuple[str, str]:
    """
    Bepaal welk deel de auteur is en welk de titel, en corrigeer typefouten,
    eerst via Google Books en dan via Open Library (die vertaalde/Nederlandse
    edities vaak beter dekt). Beide volgordes worden gecheckt.

    Vinden die niets (bv. omdat elk woord een typefout bevat), dan corrigeert
    Claude Haiku de spelling (geen boek-identificatie \u2014 dat faalt bij recente
    titels die het model niet kent). De correctie wordt alleen overgenomen als
    hij nog voldoende op de oorspronkelijke invoer lijkt (anti-hallucinatie:
    "samel bork - dodsvogel" \u2192 Beckett/Molloy wordt zo verworpen). Voor de
    canonieke schrijfwijze wordt de gecorrigeerde tekst nog eens via de
    boeken-API's geprobeerd; kent geen enkele bron het boek (recent), dan
    wordt de spellingcorrectie zelf gebruikt.

    Als niets een overtuigende match oplevert, wordt aangenomen dat het
    eerste deel de auteur is (de gebruikelijke volgorde) \u2014 de tekst zoals
    getypt blijft dan gewoon staan.
    """
    for lookup in (_google_books_lookup, _openlibrary_lookup):
        match = lookup(part_a, part_b)
        if match:
            return match["author"], match["title"]

    llm = _llm_normalize(part_a, part_b)
    if llm and _candidate_matches_guess(llm["title"], llm["author"], part_a, part_b):
        # Probeer de canonieke schrijfwijze uit de boeken-API's met de
        # gecorrigeerde spelling; anders de correctie zelf gebruiken.
        for lookup in (_google_books_lookup, _openlibrary_lookup):
            match = lookup(llm["author"], llm["title"])
            if match and _candidate_matches_guess(match["title"], match["author"], part_a, part_b):
                print(f"   \u2713 AI-correctie + boeken-API: '{part_a} - {part_b}' "
                      f"\u2192 {match['author']} - \"{match['title']}\"")
                return match["author"], match["title"]
        print(f"   \u2713 AI-spellingcorrectie gebruikt (niet in boeken-API, bv. recent boek): "
              f"'{part_a} - {part_b}' \u2192 {llm['author']} - \"{llm['title']}\"")
        return llm["author"], llm["title"]

    if llm:
        print(f"   \u26A0\uFE0F AI-suggestie ({llm['author']} - \"{llm['title']}\") lijkt niet op de "
              f"aanvraag \u2014 genegeerd")

    print(f"   \u26A0\uFE0F Kon '{part_a}' / '{part_b}' niet bevestigen, "
          f"aanname: '{part_a}' = auteur, '{part_b}' = titel")
    return part_a, part_b


def _parse_request_line(line: str) -> Optional[Tuple[str, str, Optional[str]]]:
    """
    Parse een regel als 'deel - deel', met optioneel '> plank' erachter.
    Aanhalingstekens rond een van beide delen zijn toegestaan maar niet
    verplicht; welk deel auteur/titel is wordt later bepaald.
    """
    shelf = None
    shelf_match = re.search(r'>\s*(.+)$', line)
    if shelf_match:
        shelf = shelf_match.group(1).strip() or None
        line = line[:shelf_match.start()].strip()

    parts = re.split(r'\s+-\s+', line, maxsplit=1)
    if len(parts) != 2:
        return None

    part_a = parts[0].strip(' \t"\u201C\u201D')
    part_b = parts[1].strip(' \t"\u201C\u201D')

    if not part_a or not part_b:
        return None

    return part_a, part_b, shelf


def extract_raw_requests(subject: str, body: str) -> List[Tuple[str, str, Optional[str]]]:
    """
    Parse de ruwe 'deel - deel' regels uit onderwerp en body (optioneel gevolgd
    door '> boekenplank'). Dit is puur tekst-splitsen \u2014 GEEN netwerk-calls \u2014 zodat
    het veilig voor de afzendercheck kan draaien. Het resolven van welk deel de
    auteur/titel is (via boeken-API's + AI) gebeurt pas daarna, per item.

    Returns: List van (part_a, part_b, shelf_name) tuples
    """
    requests_out = []
    seen = set()

    lines = [subject] + body.split('\n')

    for line in lines:
        line = line.strip()

        # Skip lege regels en reply-quotes
        if not line or line.startswith('>'):
            continue

        # Verwijder prefixes
        line = re.sub(r'^(wishlist|voeg toe|add):\s*', '', line, flags=re.IGNORECASE)

        parsed = _parse_request_line(line)
        if not parsed:
            continue

        part_a, part_b, shelf = parsed
        key = (part_a.lower(), part_b.lower())
        if key in seen:
            continue
        seen.add(key)

        requests_out.append((part_a, part_b, shelf))

    return requests_out


def get_email_body(msg) -> str:
    """Haal email body op (plain text)."""
    body = ''

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            if content_type == 'text/plain':
                try:
                    charset = part.get_content_charset() or 'utf-8'
                    payload = part.get_payload(decode=True)
                    if payload:
                        body = payload.decode(charset, errors='ignore')
                        break
                except Exception as e:
                    print(f"Fout bij lezen email body: {e}")
    else:
        try:
            charset = msg.get_content_charset() or 'utf-8'
            payload = msg.get_payload(decode=True)
            if payload:
                body = payload.decode(charset, errors='ignore')
        except Exception as e:
            print(f"Fout bij lezen email body: {e}")

    return body


def is_sender_allowed(sender: str) -> bool:
    """Check of sender toegestaan is."""
    allowed_senders = get_allowed_senders()
    if not allowed_senders:
        # Geen whitelist = alle senders toegestaan
        return True

    sender_lower = sender.lower()
    for allowed in allowed_senders:
        if allowed.lower() in sender_lower:
            return True

    return False


def process_email(mail: imaplib.IMAP4_SSL, email_id: bytes) -> int:
    """
    Verwerk een enkele email voor wishlist items.
    Returns: aantal toegevoegde items
    """
    added_count = 0

    try:
        # Haal email op
        _, msg_data = mail.fetch(email_id, '(RFC822)')
        email_body = msg_data[0][1]
        msg = email.message_from_bytes(email_body)

        # Parse headers
        from_header = decode_header_value(msg.get('From', ''))
        _, sender_email = parseaddr(from_header)
        sender_email = sender_email.lower()
        subject = _clean_text(decode_header_value(msg.get('Subject', '')))
        body = _clean_text(get_email_body(msg))

        print(f"\n📧 Email van: {from_header}")
        print(f"   Subject: {subject}")

        # Een gedeelde Instagram-post van de beheerder gaat een eigen weg
        handled = handle_instagram_mail(subject, body, from_header, sender_email)
        if handled is not None:
            return handled

        # Parse de ruwe aanvraagregels — puur tekst, geen netwerk. Het dure
        # resolven (boeken-API's + AI) gebeurt pas ná de afzendercheck, zodat
        # een niet-toegestane afzender die calls niet kan triggeren.
        raw_requests = extract_raw_requests(subject, body)

        if not raw_requests:
            print("   Geen wishlist items gevonden")
            return 0

        # Check sender
        if not is_sender_allowed(from_header):
            print(f"   ⚠️ Sender niet toegestaan: {from_header} — admin geïnformeerd, niet toegevoegd")
            try:
                email_sender.notify_unauthorized_request(sender_email, raw_requests)
            except Exception as e:
                print(f"   ✗ Fout bij versturen admin-melding: {e}")
            return 0

        # Toegestane afzender: nu pas resolven (auteur/titel bepalen + corrigeren)
        seen = set()
        for part_a, part_b, shelf_name in raw_requests:
            author, title = resolve_author_title(part_a, part_b)

            key = (author.strip().lower(), title.strip().lower())
            if key in seen:
                continue
            seen.add(key)

            try:
                item_id = db.add_wishlist_item(
                    author=author,
                    title=title,
                    added_via='email',
                    shelf_name=shelf_name,
                    requester_email=sender_email
                )
                shelf_msg = f" → {shelf_name}" if shelf_name else ""
                print(f"   ✓ Toegevoegd: {author} - \"{title}\"{shelf_msg}")
                added_count += 1

                fresh_item = db.get_wishlist_item(item_id)

                # Altijd een bevestiging dat de aanvraag ontvangen is...
                try:
                    email_sender.notify_item_requested(fresh_item)
                except Exception as e:
                    print(f"   ✗ Fout bij versturen bevestiging: {e}")

                # ...en daarna meteen checken of het al in Calibre-Web staat.
                # Zo ja: finalize_import (in check_item_in_calibre) stuurt er
                # zelf nog een "beschikbaar"/"geshelved"-mail achteraan.
                try:
                    if worker.check_item_in_calibre(fresh_item):
                        print(f"   ✓ Stond al in Calibre-Web, direct afgerond")
                except Exception as e:
                    print(f"   ✗ Fout bij Calibre-Web check: {e}")

            except ValueError as e:
                # Duplicaat
                print(f"   ⊗ Al in lijst: {author} - \"{title}\"")
            except Exception as e:
                print(f"   ✗ Fout bij toevoegen: {e}")

    except Exception as e:
        print(f"Fout bij verwerken email: {e}")

    return added_count


def _admin_for_sender(sender_email: str) -> Optional[dict]:
    """De beheerder met dit e-mailadres, of None."""
    for admin in db.get_admin_users():
        if admin.get('email') and admin['email'].strip().lower() == sender_email:
            return admin
    return None


def handle_instagram_mail(subject: str, body: str, from_header: str, sender_email: str) -> Optional[int]:
    """
    Een gemailde Instagram-link van de beheerder: lees de post uit en zet alle
    herkende boeken op de wishlist. Per mail is er geen keuzemoment, dus er gaat
    één samenvattende mail terug in plaats van een bevestiging per boek.

    Returns: aantal toegevoegde boeken, of None als dit geen Instagram-mail van
    de beheerder is (dan volgt de gewone verwerking).
    """
    text = f"{subject}\n{body}"
    if not boekherkenning.has_instagram_link(text):
        return None
    if not boekherkenning.is_configured():
        print("   ⚠️ Instagram-link gevonden, maar ANTHROPIC_API_KEY is niet gezet")
        return None
    # Het adres van een beheerder is genoeg: die hoeft niet ook nog in de lijst met
    # toegestane afzenders te staan.
    admin = _admin_for_sender(sender_email)
    if not admin:
        known = ", ".join(a['email'] for a in db.get_admin_users() if a.get('email')) or "geen"
        print(f"   ⚠️ Instagram-link niet uitgelezen: {sender_email} is niet het e-mailadres "
              f"van een beheerder (bij beheerders ingevuld: {known})")
        return None

    def reply(reply_subject: str, reply_body: str) -> None:
        try:
            email_sender.send_notification(
                [sender_email], reply_subject,
                f"{reply_body}\n\nGroetjes,\nBoekjes van Gerd-Jan\nhttps://wishlist.gerdjan.nl")
        except Exception as e:
            print(f"   ✗ Fout bij versturen antwoord: {e}")

    print("   Instagram-link van de beheerder: post uitlezen...")
    try:
        books = boekherkenning.books_from_link(text)
    except boekherkenning.HerkenFout as e:
        print(f"   ✗ {e}")
        reply("Instagram-post niet gelezen", str(e))
        return 0

    if not books:
        print("   Geen boek herkend in de post")
        reply("Geen boek herkend in de Instagram-post",
              "In het bijschrift en de beelden van deze post is geen boek herkend. "
              "Is het boek wel te zien? Maak dan een screenshot en voeg die "
              "toe op de Wishlist-pagina.")
        return 0

    # Alleen een plank als de mail er een noemt ('plank: GJ' of 'Kobo GJ' in het
    # onderwerp of de tekst). Een beheerder heeft alle planken, dus raden kan niet.
    shelf_name = textmatch.shelf_in_text(text, admin.get('allowed_shelves') or [])
    if shelf_name:
        print(f"   Plank uit de mail: {shelf_name}")
    added, skipped = [], []
    for book in books:
        label = f"{book['author']} - {book['title']}"
        if db.find_wishlist_item(book['author'], book['title']):
            skipped.append(label)
            continue
        try:
            item_id = db.add_wishlist_item(
                author=book['author'], title=book['title'], added_via='instagram',
                shelf_name=shelf_name, user_id=admin['id'])
        except ValueError:
            skipped.append(label)
            continue
        added.append(label)
        print(f"   ✓ Toegevoegd: {label}")
        try:
            worker.check_item_in_calibre(db.get_wishlist_item(item_id))
        except Exception as e:
            print(f"   ✗ Fout bij Calibre-Web check: {e}")

    lines = []
    if added:
        where = f", op plank {shelf_name}" if shelf_name else " (zonder plank)"
        lines.append(f"Uit de Instagram-post op je wishlist gezet{where}:\n" + "\n".join(f"- {b}" for b in added))
    if skipped:
        lines.append("Stond al op je wishlist:\n" + "\n".join(f"- {b}" for b in skipped))
    count = len(added)
    reply(f"📚 {count} boek{'en' if count != 1 else ''} toegevoegd uit Instagram" if added
          else "Alles uit de Instagram-post stond al op je wishlist",
          "\n\n".join(lines))
    return count


_last_check = {'found': 0, 'error': None}


def check_mailbox() -> int:
    """
    Check Gmail IMAP mailbox voor nieuwe wishlist emails.
    Returns: aantal verwerkte emails
    """
    _last_check.update(found=0, error=None)

    if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
        print("⚠️ EMAIL_ADDRESS of EMAIL_PASSWORD niet ingesteld")
        _last_check['error'] = "EMAIL_ADDRESS of EMAIL_PASSWORD niet ingesteld"
        return 0

    processed_count = 0

    try:
        # Verbind met Gmail IMAP
        print(f"📬 Verbinden met {IMAP_SERVER}...")
        mail = imaplib.IMAP4_SSL(IMAP_SERVER, IMAP_PORT)
        mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
        print(f"✓ Ingelogd als {EMAIL_ADDRESS}")

        # Selecteer inbox
        status, messages = mail.select(INBOX_FOLDER)
        if status != 'OK':
            print(f"Kon {INBOX_FOLDER} niet openen")
            return 0

        # Zoek ongelezen emails met "wishlist" in subject
        # Of alle ongelezen emails
        search_criteria = '(UNSEEN)'
        # Optioneel: alleen emails met "wishlist" in subject
        # search_criteria = '(UNSEEN SUBJECT "wishlist")'

        status, messages = mail.search(None, search_criteria)
        if status != 'OK':
            print("Zoeken mislukt")
            return 0

        email_ids = messages[0].split()
        _last_check['found'] = len(email_ids)
        print(f"📨 {len(email_ids)} ongelezen email(s) gevonden")

        if not email_ids:
            return 0

        # Verwerk elke email
        moved_count = 0
        for email_id in email_ids:
            added = process_email(mail, email_id)

            # Altijd markeren als gelezen zodra verwerkt, anders wordt een
            # niet-toegestane of onherkende email bij elke check opnieuw
            # opgepakt (en stuurt bv. steeds opnieuw een admin-melding).
            mail.store(email_id, '+FLAGS', '\\Seen')

            if added > 0:
                processed_count += 1

            # Verplaats elke verwerkte email naar Archive, ongeacht uitkomst —
            # zo blijft de inbox leeg, en betekent iets dat blijft staan dat
            # de monitor het nooit heeft opgepakt.
            try:
                if PROCESSED_FOLDER and PROCESSED_FOLDER != INBOX_FOLDER:
                    mail.copy(email_id, PROCESSED_FOLDER)
                    mail.store(email_id, '+FLAGS', '\\Deleted')
                    moved_count += 1
            except Exception as e:
                print(f"   Kon niet verplaatsen naar {PROCESSED_FOLDER}: {e}")

        # Cleanup
        if moved_count > 0:
            mail.expunge()

        mail.close()
        mail.logout()

    except imaplib.IMAP4.error as e:
        print(f"❌ IMAP fout: {e}")
        print("   Check of IMAP enabled is en App Password gebruikt wordt")
        _last_check['error'] = f"IMAP fout: {e}"
    except Exception as e:
        print(f"❌ Fout bij checken mailbox: {e}")
        _last_check['error'] = f"Fout bij checken mailbox: {e}"

    return processed_count


def main():
    """Main loop voor email monitoring."""
    print("📧 Email Monitor gestart")
    print(f"   Server: {IMAP_SERVER}")
    print(f"   Account: {EMAIL_ADDRESS}")
    print(f"   Interval: {CHECK_INTERVAL}s")

    allowed_senders = get_allowed_senders()
    if allowed_senders:
        print(f"   Whitelist: {', '.join(allowed_senders)} (via admin panel of EMAIL_ALLOWED_SENDERS)")
    else:
        print("   ⚠️ Geen sender whitelist - alle emails worden geaccepteerd")

    trigger = "start"
    while True:
        try:
            processed = check_mailbox()
            if processed > 0:
                print(f"✓ {processed} email(s) verwerkt\n")
        except Exception as e:
            processed = 0
            _last_check['error'] = f"Fout in main loop: {e}"
            print(f"❌ Fout in main loop: {e}")

        _record_check(trigger, processed)

        print(f"Volgende check over {CHECK_INTERVAL}s (of eerder via de knop op de website)...")
        trigger = _wait_for_next_check()


def _record_check(trigger: str, processed: int) -> None:
    """Sla het resultaat van de laatste check op, zodat de website het kan tonen."""
    try:
        db.set_setting('email_last_check', json.dumps({
            'at': datetime.now().isoformat(timespec='seconds'),
            'trigger': trigger,
            'found': _last_check['found'],
            'processed': processed,
            'error': _last_check['error'],
        }))
    except Exception as e:
        print(f"⚠️ Kon check-resultaat niet opslaan: {e}")


def _wait_for_next_check() -> str:
    """
    Wacht tot het volgende interval, of tot iemand op de website een check
    aanvraagt. Returns: 'interval' of 'handmatig'.
    """
    deadline = time.monotonic() + CHECK_INTERVAL
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "interval"
        time.sleep(min(REQUEST_POLL_SECONDS, remaining))
        try:
            if db.get_setting('email_check_requested'):
                db.set_setting('email_check_requested', '')
                print("🔔 Handmatige check aangevraagd via de website")
                return "handmatig"
        except Exception as e:
            print(f"⚠️ Kon check-verzoek niet lezen: {e}")


if __name__ == '__main__':
    main()
