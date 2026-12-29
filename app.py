#!/usr/bin/env python3
"""
Flask web applicatie voor Wishlist beheer.
Biedt web UI en REST API met sessie-authenticatie via Calibre-Web.
Multi-user v1.0
"""
import json
import os
import re
import threading
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, request, jsonify, session, redirect, url_for, send_from_directory, Response
from werkzeug.security import check_password_hash, generate_password_hash

import boekherkenning
import textmatch
import database as db
import calibreweb

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')

# Legacy single-user credentials (fallback als Calibre-Web niet geconfigureerd is)
LEGACY_USERNAME = os.environ.get('WEB_USERNAME', 'admin')
LEGACY_PASSWORD_HASH = generate_password_hash(os.environ.get('WEB_PASSWORD', 'wishlist'))


def get_current_user():
    """Haal huidige ingelogde user op uit sessie."""
    username = session.get('username')
    if not username:
        return None
    return db.get_user(username)


def requires_auth(f):
    """Decorator voor endpoints die authenticatie vereisen."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if session.get('username'):
            return f(*args, **kwargs)

        # Check of het een API call is
        is_api = (request.path.startswith('/api/') or
                  request.headers.get('Accept') == 'application/json' or
                  request.headers.get('X-Requested-With') == 'XMLHttpRequest')

        if is_api:
            return jsonify({'error': 'Authenticatie vereist'}), 401

        return redirect(url_for('login'))
    return decorated


def requires_admin(f):
    """Decorator voor admin-only endpoints."""
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user or user['role'] != 'admin':
            return jsonify({'error': 'Admin rechten vereist'}), 403
        return f(*args, **kwargs)
    return decorated


# ===== AUTH ROUTES =====

@app.route('/autologin', methods=['GET'])
def autologin():
    """
    Auto-login via gedeeld geheim of HMAC-signed URL.

    Twee modes:
    1. Shared key: /autologin?user=naam&key=<AUTOLOGIN_KEY>
       → Voor Calibre-Web template: {{ current_user.name }} als user
    2. HMAC token: /autologin?user=naam&token=<hmac>&ts=<timestamp>
       → Voor admin-gegenereerde links (30 dagen geldig)
    """
    import hmac
    import hashlib

    username = request.args.get('user', '')
    if not username:
        return redirect(url_for('login'))

    authenticated = False

    # Mode 1: Shared key (voor Calibre-Web template links)
    key = request.args.get('key', '')
    autologin_key = os.environ.get('AUTOLOGIN_KEY', app.config['SECRET_KEY'])
    if key and hmac.compare_digest(key, autologin_key):
        authenticated = True

    # Mode 2: HMAC token (voor admin-gegenereerde links)
    token = request.args.get('token', '')
    ts = request.args.get('ts', '')
    if not authenticated and token:
        secret = app.config['SECRET_KEY']
        expected = hmac.new(
            secret.encode(), f"{username}:{ts}".encode(), hashlib.sha256
        ).hexdigest()[:32]

        if hmac.compare_digest(token, expected):
            # Check timestamp (max 30 dagen)
            if ts:
                try:
                    from datetime import datetime
                    age = (datetime.now() - datetime.fromisoformat(ts)).days
                    authenticated = age <= 30
                except Exception:
                    authenticated = True
            else:
                authenticated = True

    if not authenticated:
        return redirect(url_for('login'))

    # Auto-registratie
    user = db.get_user(username)
    if not user:
        db.create_user(username=username)
        user = db.get_user(username)

    db.update_user_login(username)
    session['username'] = username
    session.permanent = True

    return redirect('/')


@app.route('/login', methods=['GET', 'POST'])
def login():
    """Login pagina en authenticatie."""
    if request.method == 'GET':
        if session.get('username'):
            return redirect('/')
        return send_from_directory('static', 'login.html')

    # POST: authenticeer
    data = request.get_json() if request.is_json else None
    if data:
        username = data.get('username', '').strip()
        password = data.get('password', '')
    else:
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Gebruikersnaam en wachtwoord zijn verplicht'}), 400

    # Probeer authenticatie via Calibre-Web
    authenticated = False
    auth_method = "none"
    if calibreweb.is_configured():
        authenticated = calibreweb.authenticate_user(username, password)
        auth_method = "calibreweb"
    else:
        # Fallback: legacy single-user auth
        authenticated = (username == LEGACY_USERNAME and
                        check_password_hash(LEGACY_PASSWORD_HASH, password))
        auth_method = "legacy"

    print(f"[LOGIN] user='{username}', method={auth_method}, "
          f"calibreweb_configured={calibreweb.is_configured()}, "
          f"calibreweb_url='{calibreweb.CALIBREWEB_URL}', "
          f"authenticated={authenticated}")

    if not authenticated:
        return jsonify({'error': 'Ongeldige gebruikersnaam of wachtwoord'}), 401

    # Auto-registratie: maak user aan als die nog niet bestaat
    user = db.get_user(username)
    if not user:
        db.create_user(username=username)
        user = db.get_user(username)

    db.update_user_login(username)

    session['username'] = username
    session.permanent = True

    return jsonify({'message': 'Ingelogd', 'user': {
        'username': user['username'],
        'role': user['role'],
    }})


@app.route('/logout')
def logout():
    """Uitloggen."""
    session.clear()
    return redirect(url_for('login'))


# ===== WEB UI =====

@app.route('/')
@requires_auth
def index():
    """Hoofdpagina met web interface."""
    response = send_from_directory('static', 'index.html')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


@app.route('/admin')
@requires_auth
@requires_admin
def admin_page():
    """Admin pagina voor gebruikersbeheer."""
    response = send_from_directory('static', 'admin.html')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


@app.route('/portal')
def portal():
    """Portaal pagina met links naar alle apps (geen auth vereist)."""
    response = send_from_directory('static', 'portal.html')
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response


@app.route('/favicon.ico')
def favicon():
    """Browsers vragen /favicon.ico ook zonder <link>; serveer de W."""
    response = send_from_directory('static', 'favicon.ico', mimetype='image/vnd.microsoft.icon')
    response.headers['Cache-Control'] = 'public, max-age=86400'
    return response


@app.route('/static/<path:path>')
def serve_static(path):
    """Serveer statische bestanden."""
    response = send_from_directory('static', path)
    response.headers['Cache-Control'] = 'public, max-age=3600, must-revalidate'
    return response


# ===== API: ME =====

@app.route('/api/me', methods=['GET'])
@requires_auth
def api_me():
    """Haal huidige user info op."""
    user = get_current_user()
    return jsonify({
        'username': user['username'],
        'role': user['role'],
        'email': user['email'],
        'allowed_shelves': user['allowed_shelves'],
        # Boeken herkennen uit een Instagram-link of screenshot: alleen de beheerder
        'share_enabled': user['role'] == 'admin' and boekherkenning.is_configured(),
    })


# ===== API: PERSOONLIJK TOKEN (voor de iOS-Opdracht) =====

@app.route('/api/me/token', methods=['GET'])
@requires_auth
@requires_admin
def api_get_token():
    """Of er een token is en sinds wanneer; het token zelf is niet meer op te vragen."""
    user = get_current_user()
    return jsonify({
        'has_token': bool(user.get('api_token_hash')),
        'created': user.get('api_token_created'),
    })


@app.route('/api/me/token', methods=['POST'])
@requires_auth
@requires_admin
def api_create_token():
    """Maak een nieuw token. Het wordt één keer getoond; een eerder token vervalt."""
    user = get_current_user()
    return jsonify({'token': db.create_api_token(user['id'])}), 201


@app.route('/api/me/token', methods=['DELETE'])
@requires_auth
@requires_admin
def api_revoke_token():
    user = get_current_user()
    db.revoke_api_token(user['id'])
    return jsonify({'message': 'Token ingetrokken'})


# ===== API: MAGAZIJN =====

@app.route('/api/magazijn', methods=['GET'])
@requires_auth
def api_magazijn_search():
    """
    Zoek in het magazijn (boeken uit boekenpakketten die nog niet in de
    bibliotheek staan). Zonder zoekterm: alleen of het magazijn aan staat en
    hoeveel boeken er liggen. Het bestandspad gaat niet naar de client.
    """
    import magazijn
    if not magazijn.is_configured():
        return jsonify({'enabled': False, 'total': 0, 'results': []})

    query = request.args.get('q', '').strip()
    results = magazijn.search(query, limit=50) if len(query) >= 2 else []

    return jsonify({
        'enabled': True,
        'total': db.magazijn_count(),
        'results': [{
            'id': r['id'],
            'title': r['title'],
            'author': r['author'],
            'pakket': r['pakket'],
        } for r in results],
    })


# ===== API: WISHLIST =====

@app.route('/api/wishlist', methods=['GET'])
@requires_auth
def api_get_wishlist():
    """Haal wishlist items op. Admin ziet alles, user ziet eigen items."""
    user = get_current_user()
    status = request.args.get('status')

    if user['role'] == 'admin':
        items = db.get_wishlist_items(status=status)
    else:
        items = db.get_wishlist_items(status=status, user_id=user['id'])

    # Stats over zichtbare items
    if user['role'] == 'admin':
        all_items = db.get_wishlist_items()
    else:
        all_items = db.get_wishlist_items(user_id=user['id'])

    stats = {
        'total': len(all_items),
        'pending': len([i for i in all_items if i['status'] == 'pending']),
        'searching': len([i for i in all_items if i['status'] == 'searching']),
        'found': len([i for i in all_items if i['status'] == 'found']),
        'imported': len([i for i in all_items if i['status'] == 'imported']),
        'done': len([i for i in all_items if i['status'] == 'done']),
        'shelved': len([i for i in all_items if i['status'] == 'shelved']),
        'shelf_failed': len([i for i in all_items if i['status'] == 'shelf_failed']),
        'failed': len([i for i in all_items if i['status'] == 'failed']),
        'stuck': len([i for i in all_items if i['status'] == 'stuck']),
    }

    flags = db.get_cover_flags()
    for it in items:
        f = flags.get(it['id'], {})
        it['cover_locked'] = f.get('locked', False)
        it['cover_skip'] = f.get('skip', False)

    return jsonify({
        'items': items,
        'stats': stats
    })


@app.route('/api/wishlist/<int:item_id>', methods=['GET'])
@requires_auth
def api_get_wishlist_item(item_id: int):
    """Haal enkel wishlist item op."""
    user = get_current_user()
    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404

    # Gewone user mag alleen eigen items zien
    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Geen toegang'}), 403

    logs = db.get_logs(wishlist_id=item_id)
    item['logs'] = logs

    return jsonify(item)


def _create_wish(author: str, title: str, shelf_name, user_id: int,
                 added_via: str = 'web', magazijn_entry: dict = None) -> int:
    """
    Zet een wens op de wishlist en start direct het zoeken in een achtergrondthread.
    Raises ValueError als de wens er al op staat.
    """
    item_id = db.add_wishlist_item(
        author=author,
        title=title,
        added_via=added_via,
        shelf_name=shelf_name,
        user_id=user_id
    )

    if magazijn_entry:
        db.set_magazijn_id(item_id, magazijn_entry['id'])
        db.add_log(item_id, 'info', f"Aangevraagd uit het magazijn: {magazijn_entry['path']}")

    # Direct zoeken in achtergrondthread (volledig traject)
    def _search_new_item():
        import time
        try:
            from worker import process_item, finalize_import, check_item_in_calibre
            fresh = db.get_wishlist_item(item_id)
            if not fresh or fresh['status'] != 'pending':
                return

            if check_item_in_calibre(fresh):
                return  # Stond al in Calibre-Web, geen download nodig

            process_item(fresh)

            # Als found: poll Calibre-Web tot eindstatus
            fresh = db.get_wishlist_item(item_id)
            if not fresh or fresh['status'] != 'found':
                return
            if not calibreweb.is_configured():
                return
            for _ in range(40):
                time.sleep(15)
                try:
                    book_id = calibreweb.search_book(fresh['author'], fresh['title'])
                    if book_id:
                        finalize_import(fresh, book_id)
                        return
                except Exception:
                    pass
        except Exception as e:
            db.add_log(item_id, 'error', f'Auto-zoek fout: {e}')

    threading.Thread(target=_search_new_item, daemon=True).start()
    return item_id


def _only_shelf(user):
    """
    De plank van een gebruiker die er precies één heeft, anders None.

    Wie meer planken heeft (een beheerder heeft ze allemaal) moet zelf kiezen:
    "de eerste" is dan de plank van iemand anders.
    """
    shelves = (user or {}).get('allowed_shelves') or []
    return shelves[0] if len(shelves) == 1 else None


@app.route('/api/wishlist', methods=['POST'])
@requires_auth
def api_add_wishlist():
    """Voeg nieuw item toe aan wishlist."""
    user = get_current_user()
    data = request.get_json()

    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    author = (data.get('author') or '').strip()
    title = (data.get('title') or '').strip()

    # Aanvraag uit het magazijn: titel en auteur komen uit de index, niet van de client
    magazijn_entry = None
    if data.get('magazijn_id') is not None:
        import magazijn
        try:
            magazijn_entry = db.magazijn_get(int(data['magazijn_id'])) if magazijn.is_configured() else None
        except (TypeError, ValueError):
            magazijn_entry = None
        if not magazijn_entry:
            return jsonify({'error': 'Dit boek staat niet (meer) in het magazijn'}), 404
        title = magazijn_entry['title'].strip()
        author = magazijn_entry['author'].strip() or 'Onbekend'

    if not author or not title:
        return jsonify({'error': 'Auteur en titel zijn verplicht'}), 400

    shelf_name = data.get('shelf_name')

    # Admin kan namens een andere gebruiker toevoegen
    target_user_id = user['id']
    on_behalf_of = data.get('on_behalf_of')
    if on_behalf_of and user['role'] == 'admin':
        target_user = db.get_user_by_id(on_behalf_of)
        if target_user:
            target_user_id = target_user['id']
            # Als admin geen plank kiest: de plank van de target user, als die er één heeft
            if not shelf_name:
                shelf_name = _only_shelf(target_user)

    # Aanvraag uit het magazijn zonder gekozen plank: de plank van de gebruiker
    # voor wie het boek is, zodat het ook echt op een plank komt
    if magazijn_entry and not shelf_name:
        shelf_name = _only_shelf(db.get_user_by_id(target_user_id))

    # Valideer plank-toegang voor gewone users
    if user['role'] != 'admin' and shelf_name:
        if not user['allowed_shelves'] or shelf_name not in user['allowed_shelves']:
            return jsonify({'error': 'Je hebt geen toegang tot deze boekenplank'}), 403

    # Een gebruiker zonder eigen plank mag ook wensen indienen: het boek komt
    # dan in de bibliotheek, zonder dat het op een plank wordt gezet.

    try:
        item_id = _create_wish(author, title, shelf_name, target_user_id,
                               added_via=data.get('added_via', 'web'),
                               magazijn_entry=magazijn_entry)
        item = db.get_wishlist_item(item_id)

        return jsonify({
            'message': 'Item toegevoegd, zoekactie gestart',
            'item': item
        }), 201

    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': f'Server fout: {str(e)}'}), 500


# ===== API: BOEK UIT EEN GEDEELDE POST =====

SHARE_MAX_PER_HOUR = 30   # herkenningen per gebruiker; elke aanroep kost geld bij de API
_share_calls = {}
_share_lock = threading.Lock()


def _share_user():
    """Gebruiker van een persoonlijk token (Authorization: Bearer …) of van de sessie."""
    auth = request.headers.get('Authorization', '')
    if auth[:7].lower() == 'bearer ':
        return db.get_user_by_api_token(auth[7:].strip()), True
    return get_current_user(), False


def _share_allowed(user_id: int) -> bool:
    """Houd per gebruiker bij hoeveel herkenningen het afgelopen uur zijn gedaan."""
    import time
    now = time.time()
    with _share_lock:
        calls = [t for t in _share_calls.get(user_id, []) if now - t < 3600]
        if len(calls) >= SHARE_MAX_PER_HOUR:
            _share_calls[user_id] = calls
            return False
        calls.append(now)
        _share_calls[user_id] = calls
        return True


def _book_label(book: dict) -> str:
    return f"{book['author']} - {book['title']}"


def _chosen_books(fields):
    """
    De gekozen boeken van een tweede aanroep, of None als die er niet bij zitten.
    'books' is een lijst {author, title}; 'chosen' zijn regels "Auteur - Titel",
    zoals de Opdracht ze uit 'labels' terugstuurt.
    """
    books = fields.get('books')
    chosen = fields.get('chosen')
    if books is None and chosen is None:
        return None

    result = []
    if isinstance(books, str):
        try:
            books = json.loads(books)
        except ValueError:
            books = []
    for book in books if isinstance(books, list) else []:
        if isinstance(book, dict):
            result.append((str(book.get('author') or ''), str(book.get('title') or '')))

    lines = chosen if isinstance(chosen, list) else str(chosen or '').splitlines()
    for line in lines:
        author, sep, title = str(line).partition(' - ')
        if sep:
            result.append((author, title))

    cleaned = []
    for author, title in result:
        author, title = author.strip()[:200], title.strip()[:300]
        if author and title and (author, title) not in cleaned:
            cleaned.append((author, title))
    return cleaned[:boekherkenning.MAX_BOOKS]


def _add_shared_books(books, shelf_name, user) -> tuple:
    """Zet de boeken op de wishlist. Returns (toegevoegd, overgeslagen) als labels."""
    added, skipped = [], []
    for author, title in books:
        label = _book_label({'author': author, 'title': title})
        if db.find_wishlist_item(author, title):
            skipped.append(label)
            continue
        try:
            _create_wish(author, title, shelf_name, user['id'], added_via='instagram')
            added.append(label)
        except ValueError:
            skipped.append(label)
    return added, skipped


def _added_message(added: list, skipped: list) -> str:
    parts = []
    if added:
        parts.append('Toegevoegd: ' + '; '.join(added) + '.')
    if skipped:
        parts.append('Stond al op de wishlist: ' + '; '.join(skipped) + '.')
    return ' '.join(parts) or 'Niets toegevoegd.'


@app.route('/api/wishlist/from-share', methods=['POST'])
def api_wishlist_from_share():
    """
    Boeken uit een gedeelde Instagram-link ('url') of een screenshot ('image').

    Eerste aanroep: geeft de herkende boeken terug en voegt niets toe. Tweede
    aanroep met 'books' of 'chosen': zet die boeken op de wishlist. Met confirm=1
    wordt direct toegevoegd, maar alleen als er precies één nieuw boek is herkend.
    Alleen voor de beheerder, met sessie of persoonlijk token.
    """
    user, via_token = _share_user()
    if not user:
        return jsonify({'error': 'Authenticatie vereist', 'message': 'Het token klopt niet (meer).'}), 401
    if user['role'] != 'admin':
        return jsonify({'error': 'Admin rechten vereist', 'message': 'Alleen de beheerder kan dit.'}), 403

    def fail(message: str, status: int):
        return jsonify({'error': message, 'message': message}), status

    if not boekherkenning.is_configured():
        return fail('Boeken herkennen staat uit: er is geen ANTHROPIC_API_KEY ingesteld.', 503)

    if request.is_json:
        fields = request.get_json(silent=True)
        if not isinstance(fields, dict):
            fields = {}
    else:
        fields = request.form
    confirm = str(fields.get('confirm') or '').strip().lower() in ('1', 'true', 'ja', 'yes')

    # Geen plank tenzij de aanroeper er een noemt: een beheerder heeft alle planken,
    # dus "de eerste" zou een willekeurige plank van iemand anders zijn.
    shelf_name = (fields.get('shelf_name') or '').strip() or None
    if shelf_name:
        # 'Kobo GJ' of 'GJ' is genoeg; 'Geen plank' is een geldige keuze in de Opdracht
        if textmatch.norm(shelf_name) in textmatch.NO_SHELF_WORDS:
            shelf_name = None
        else:
            wanted = shelf_name
            shelf_name = textmatch.resolve_shelf(wanted, user.get('allowed_shelves') or [])
            if not shelf_name and not via_token:
                shelf_name = wanted  # de pagina stuurt een naam uit de keuzelijst
            if not shelf_name:
                return jsonify({'error': f"Plank '{wanted}' ken ik niet",
                                'message': f"Plank '{wanted}' ken ik niet. Er is niets toegevoegd."}), 400

    # Tweede aanroep: de gekozen boeken toevoegen
    chosen = _chosen_books(fields)
    if chosen is not None:
        if not chosen:
            return fail('Geen boeken gekozen.', 400)
        added, skipped = _add_shared_books(chosen, shelf_name, user)
        return jsonify({'added': added, 'skipped': skipped,
                        'message': _added_message(added, skipped)}), 201 if added else 200

    # Eerste aanroep: herkennen
    upload = request.files.get('image')
    link = str(fields.get('url') or '').strip()
    if not upload and not link:
        return fail('Stuur een Instagram-link (url) of een screenshot (image) mee.', 400)
    if not _share_allowed(user['id']):
        return fail('Te veel herkenningen in het afgelopen uur. Probeer het later opnieuw.', 429)

    try:
        if upload:
            books = boekherkenning.books_from_image(upload.read(boekherkenning.MAX_IMAGE_BYTES + 1))
        else:
            books = boekherkenning.books_from_link(link)
    except boekherkenning.HerkenFout as e:
        return fail(str(e), e.status)

    import magazijn
    use_magazijn = magazijn.is_configured()
    for book in books:
        book['label'] = _book_label(book)
        book['on_wishlist'] = bool(db.find_wishlist_item(book['author'], book['title']))
        book['in_magazijn'] = bool(use_magazijn and magazijn.find_match(book['author'], book['title']))

    new_books = [b for b in books if not b['on_wishlist']]
    result = {
        'books': books,
        'labels': [b['label'] for b in new_books],   # voor 'Kies uit lijst' in de Opdracht
        'added': [],
        'skipped': [],
    }

    if not books:
        result['message'] = ('Geen boek herkend in deze afbeelding.' if upload else
                             'Geen boek herkend in het bijschrift of de beelden van deze post. '
                             'Is het boek wel te zien? Deel dan een screenshot.')
    elif not new_books:
        result['message'] = 'Staat al op de wishlist: ' + '; '.join(b['label'] for b in books) + '.'
    elif confirm and len(new_books) == 1:
        added, skipped = _add_shared_books(
            [(new_books[0]['author'], new_books[0]['title'])], shelf_name, user)
        result.update(added=added, skipped=skipped, labels=[],
                      message=_added_message(added, skipped))
    else:
        count = len(new_books)
        result['message'] = (f'1 boek herkend: {new_books[0]["label"]}.' if count == 1 else
                             f'{count} boeken herkend. Kies welke je wilt toevoegen.')

    return jsonify(result), 201 if result['added'] else 200


@app.route('/api/wishlist/<int:item_id>', methods=['PUT'])
@requires_auth
def api_update_wishlist(item_id: int):
    """Bewerk item (auteur, titel, plank)."""
    user = get_current_user()
    item = db.get_wishlist_item(item_id)

    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404

    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Geen toegang'}), 403

    data = request.get_json()
    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    author = data.get('author', '').strip()
    title = data.get('title', '').strip()
    shelf_name = data.get('shelf_name')

    if not author or not title:
        return jsonify({'error': 'Auteur en titel zijn verplicht'}), 400

    # Valideer plank-toegang voor gewone users
    if user['role'] != 'admin' and shelf_name:
        if not user['allowed_shelves'] or shelf_name not in user['allowed_shelves']:
            return jsonify({'error': 'Je hebt geen toegang tot deze boekenplank'}), 403

    no_cover = data.get('no_cover', False)

    try:
        # Check of auteur/titel gewijzigd is
        old_item = db.get_wishlist_item(item_id)
        title_changed = old_item and (old_item['author'] != author or old_item['title'] != title)

        db.update_wishlist_item(item_id, author=author, title=title, shelf_name=shelf_name)

        # Cover logica
        cover_key = f"cover_{item_id}"
        lock_key = f"coverlock_{item_id}"
        cover_locked = data.get('cover_locked')
        if no_cover:
            db.set_setting(cover_key, "skip")
            db.set_setting(lock_key, "")
        elif title_changed:
            # Auteur/titel gewijzigd: opnieuw zoeken, vastzetten vervalt
            db.set_setting(cover_key, "")
            db.set_setting(f"cover_rejected_{item_id}", "")  # Reset rejected lijst
            db.set_setting(lock_key, "")
        else:
            current = db.get_setting(cover_key)
            if current == "skip":
                db.set_setting(cover_key, "")  # 'Geen cover' uitgevinkt: weer zoeken
            elif cover_locked is not None:
                # Alleen een echte, gevonden cover kan als 'klopt' worden vastgezet
                db.set_setting(lock_key, "1" if (cover_locked and _is_real_cover(current)) else "")

        updated_item = db.get_wishlist_item(item_id)
        return jsonify({'message': 'Item bijgewerkt', 'item': updated_item})
    except Exception as e:
        return jsonify({'error': f'Server fout: {str(e)}'}), 500


@app.route('/api/cover/<int:item_id>/refresh', methods=['POST'])
@requires_auth
def api_refresh_cover(item_id: int):
    """Zoek een andere cover, sla de huidige over."""
    user = get_current_user()
    item = db.get_wishlist_item(item_id)

    if not item:
        return jsonify({'cover_url': None}), 404

    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Geen toegang'}), 403

    # Huidige cover onthouden als "rejected"; een vastgezette cover is dan blijkbaar toch niet goed
    cache_key = f"cover_{item_id}"
    rejected_key = f"cover_rejected_{item_id}"
    current = db.get_setting(cache_key) or ''
    db.set_setting(f"coverlock_{item_id}", "")

    rejected_raw = db.get_setting(rejected_key)
    rejected = json.loads(rejected_raw) if rejected_raw else []
    if _is_real_cover(current) and current not in rejected:
        rejected.append(current)
    db.set_setting(rejected_key, json.dumps(rejected))

    # Zoek nieuwe cover
    cover_url, transient = _find_cover(item, rejected)

    if cover_url:
        db.set_setting(cache_key, cover_url)
        return jsonify({'cover_url': _cover_proxy_url(item_id, cover_url)})

    # Geen alternatief: huidige cover laten staan (beter iets dan niets)
    if _is_real_cover(current):
        return jsonify({'cover_url': _cover_proxy_url(item_id, current), 'message': 'Geen andere cover gevonden'})

    # Niets gevonden: als 'niet gevonden' onthouden (wordt later opnieuw geprobeerd),
    # NIET als 'Geen cover' — dat is een bewuste keuze van de gebruiker.
    hours = COVER_TRANSIENT_RETRY_HOURS if transient else COVER_MISS_RETRY_HOURS
    db.set_setting(cache_key, f"miss:{(datetime.now() + timedelta(hours=hours)).isoformat()}")
    return jsonify({'cover_url': None, 'message': 'Geen andere cover gevonden'})


@app.route('/api/cover/<int:item_id>/custom', methods=['POST'])
@requires_auth
def api_custom_cover(item_id: int):
    """
    Stel zelf een cover in: als bestand (multipart 'file', ook voor plakken)
    of als link (JSON {'url': ...}). De afbeelding wordt op de NAS bewaard en
    de cover meteen vastgezet, zodat 'Covers opnieuw zoeken' hem laat staan.
    """
    user = get_current_user()
    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404
    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Geen toegang'}), 403

    if 'file' in request.files:
        data = request.files['file'].read(CUSTOM_COVER_MAX_BYTES + 1)
    else:
        url = ((request.get_json(silent=True) or {}).get('url') or '').strip()
        if not url:
            return jsonify({'error': 'Kies een afbeelding of vul een link in'}), 400
        data, error = _download_image(url)
        if error:
            return jsonify({'error': error}), 400

    if not data:
        return jsonify({'error': 'Leeg bestand'}), 400
    if len(data) > CUSTOM_COVER_MAX_BYTES:
        return jsonify({'error': f'Afbeelding is groter dan {CUSTOM_COVER_MAX_BYTES // (1024 * 1024)} MB'}), 400
    kind = _sniff_image(data)
    if not kind:
        return jsonify({'error': 'Dit is geen JPG, PNG, GIF of WebP-afbeelding'}), 400
    ext, _mime = kind

    os.makedirs(COVERS_DIR, exist_ok=True)
    _remove_custom_covers(item_id)
    name = f"{item_id}.{ext}"
    with open(_custom_cover_path(name), 'wb') as f:
        f.write(data)

    value = f"upload:{name}:{int(datetime.now().timestamp())}"  # tijdstempel → nieuwe proxy-URL, geen oude browsercache
    db.set_setting(f"cover_{item_id}", value)
    db.set_setting(f"coverlock_{item_id}", "1")
    db.add_log(item_id, "info", "Eigen cover ingesteld")
    return jsonify({'cover_url': _cover_proxy_url(item_id, value), 'message': 'Cover opgeslagen en vastgezet'})


@app.route('/api/wishlist/<int:item_id>', methods=['DELETE'])
@requires_auth
def api_delete_wishlist(item_id: int):
    """Verwijder item uit wishlist. User kan alleen eigen items verwijderen."""
    user = get_current_user()
    item = db.get_wishlist_item(item_id)

    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404

    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Je kunt alleen je eigen items verwijderen'}), 403

    deleted = db.delete_wishlist_item(item_id)

    if deleted:
        _remove_custom_covers(item_id)
        return jsonify({'message': 'Item verwijderd'}), 200
    else:
        return jsonify({'error': 'Item niet gevonden'}), 404


@app.route('/api/wishlist/bulk-delete', methods=['POST'])
@requires_auth
@requires_admin
def api_bulk_delete_wishlist():
    """Verwijder alle items met een specifieke status (admin only)."""
    data = request.get_json()

    if not data or 'status' not in data:
        return jsonify({'error': 'Status is verplicht'}), 400

    status = data['status']

    valid_statuses = ['pending', 'searching', 'found', 'imported', 'done', 'shelved', 'shelf_failed', 'failed', 'stuck']
    if status not in valid_statuses:
        return jsonify({'error': f'Ongeldige status. Gebruik: {", ".join(valid_statuses)}'}), 400

    try:
        deleted_count = db.bulk_delete_by_status(status)
        return jsonify({
            'message': f'{deleted_count} item(s) verwijderd',
            'deleted': deleted_count
        }), 200
    except Exception as e:
        return jsonify({'error': f'Server fout: {str(e)}'}), 500


@app.route('/api/wishlist/<int:item_id>/retry', methods=['POST'])
@requires_auth
def api_retry_search(item_id: int):
    """Zoek direct opnieuw naar dit item (in achtergrondthread)."""
    user = get_current_user()
    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404

    if user['role'] != 'admin' and item.get('user_id') != user['id']:
        return jsonify({'error': 'Geen toegang'}), 403

    db.update_wishlist_status(item_id, 'pending', error_message=None)
    db.add_log(item_id, 'info', 'Handmatig opnieuw zoeken gestart')

    # Volledig traject in achtergrondthread: zoek → download → poll → plank
    def _search_and_follow():
        import time
        try:
            from worker import process_item, finalize_import, check_item_in_calibre
            fresh_item = db.get_wishlist_item(item_id)
            if not fresh_item or fresh_item['status'] != 'pending':
                return

            if check_item_in_calibre(fresh_item):
                return  # Stond al in Calibre-Web, geen download nodig

            # Stap 1: zoek in Spotweb en stuur naar SABnzbd
            process_item(fresh_item)

            # Stap 2: als status nu 'found', poll Calibre-Web tot eindstatus
            item = db.get_wishlist_item(item_id)
            if not item or item['status'] != 'found':
                return  # Niet gevonden of al klaar

            if not calibreweb.is_configured():
                return

            db.add_log(item_id, 'info', 'Wachten op Calibre-Web import...')

            # Poll elke 15 sec, max 10 minuten
            for attempt in range(40):
                time.sleep(15)
                try:
                    book_id = calibreweb.search_book(item['author'], item['title'])
                    if book_id:
                        finalize_import(item, book_id)
                        return  # Eindstatus bereikt
                except Exception:
                    pass

            db.add_log(item_id, 'info', 'Import check timeout na 10 min, worker neemt het over')

        except Exception as e:
            db.add_log(item_id, 'error', f'Zoekfout: {e}')

    thread = threading.Thread(target=_search_and_follow, daemon=True)
    thread.start()

    return jsonify({'message': 'Zoekactie gestart'}), 202


# Lock om te voorkomen dat meerdere zoekacties tegelijk draaien
_search_lock = threading.Lock()
_search_running = False
_calibre_check_running = False


def _run_search_now():
    """Draai zoekactie voor alle pending items in achtergrondthread."""
    global _search_running
    try:
        from worker import process_item
        pending = db.get_wishlist_items(status='pending')
        db.add_log(None, 'info', f'Handmatige zoekactie gestart voor {len(pending)} item(s)')
        for item in pending:
            process_item(item)
    except Exception as e:
        db.add_log(None, 'error', f'Handmatige zoekactie fout: {e}')
    finally:
        _search_running = False


def _run_calibre_check_now():
    """Draai Calibre-Web existence check voor pending items in achtergrondthread."""
    global _calibre_check_running
    try:
        from worker import check_existing_in_calibre
        db.add_log(None, 'info', 'Handmatige Calibre-Web check gestart')
        check_existing_in_calibre()
        db.add_log(None, 'info', 'Handmatige Calibre-Web check voltooid')
    except Exception as e:
        db.add_log(None, 'error', f'Handmatige Calibre-Web check fout: {e}')
    finally:
        _calibre_check_running = False


@app.route('/api/search/start', methods=['POST'])
@requires_auth
def api_start_search():
    """Start direct een zoekactie voor alle pending items."""
    global _search_running

    if _search_running:
        return jsonify({'error': 'Er draait al een zoekactie'}), 409

    pending = db.get_wishlist_items(status='pending')
    if not pending:
        return jsonify({'error': 'Geen pending items om te zoeken'}), 404

    _search_running = True
    thread = threading.Thread(target=_run_search_now, daemon=True)
    thread.start()

    return jsonify({
        'message': f'Zoekactie gestart voor {len(pending)} item(s)'
    }), 202


@app.route('/api/calibre/check', methods=['POST'])
@requires_auth
def api_calibre_check():
    """Start handmatig een Calibre-Web existence check voor pending items."""
    global _calibre_check_running

    if _calibre_check_running:
        return jsonify({'error': 'Er draait al een Calibre-Web check'}), 409

    pending = db.get_wishlist_items(status='pending')
    if not pending:
        return jsonify({'error': 'Geen pending items om te checken'}), 404

    _calibre_check_running = True
    thread = threading.Thread(target=_run_calibre_check_now, daemon=True)
    thread.start()

    return jsonify({
        'message': f'Calibre-Web check gestart voor {len(pending)} item(s)'
    }), 202


@app.route('/api/wishlist/<int:item_id>/status', methods=['PUT'])
@requires_auth
@requires_admin
def api_update_status(item_id: int):
    """Update status van wishlist item (admin only)."""
    data = request.get_json()

    if not data or 'status' not in data:
        return jsonify({'error': 'Status vereist'}), 400

    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404

    db.update_wishlist_status(
        item_id=item_id,
        status=data['status'],
        nzb_url=data.get('nzb_url'),
        error_message=data.get('error_message')
    )

    return jsonify({'message': 'Status bijgewerkt'}), 200


# ===== BOEKCOVERS =====
#
# Getrapte zoekvolgorde (zie _find_cover):
#   1. Calibre-Web   — exacte cover zodra het boek geïmporteerd is
#   2. Apple Books   — iTunes Search API, Nederlandse e-bookwinkel, geen sleutel nodig;
#                      beste dekking van recente Nederlandse titels
#   3. A.W. Bruna    — zoekpagina van de uitgeverij (Grisham, Pulixi, Lapidus, ...);
#                      heeft nieuwe titels al vóór de e-bookwinkels
#   4. Google Books  — met eigen API-sleutel (GOOGLE_BOOKS_API_KEY); zonder
#                      sleutel is het gedeelde anonieme quotum vrijwel altijd op (HTTP 429)
#   5. Open Library  — alleen met strenge auteur+titel controle (kent weinig NL vertalingen)
#
# Cache (settings-tabel, key cover_<id>):
#   "<url>"            gevonden cover (externe URL of "calibre:<book_id>")
#   "skip"             gebruiker wil geen cover
#   "miss:<iso>"       niet gevonden; opnieuw proberen na dat tijdstip
#   ""/None            nog nooit gezocht

GOOGLE_BOOKS_API_KEY = os.environ.get("GOOGLE_BOOKS_API_KEY", "").strip()
COVER_MISS_RETRY_HOURS = float(os.environ.get("COVER_MISS_RETRY_HOURS", "24"))
COVER_TRANSIENT_RETRY_HOURS = 1.0
print(f"[cover] Google Books API-sleutel: {'ingesteld' if GOOGLE_BOOKS_API_KEY else 'NIET ingesteld'}", flush=True)
COVER_UA = 'Mozilla/5.0 (compatible; WishlistBot/1.0)'
BROWSER_UA = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/125.0 Safari/537.36')


def _is_real_cover(value) -> bool:
    return bool(value) and value != 'skip' and not value.startswith('miss:')


# Eigen covers (upload, plakken of link) worden op de NAS bewaard, naast de database
COVERS_DIR = os.path.join(os.path.dirname(db.DB_PATH) or '.', 'covers')
CUSTOM_COVER_MAX_BYTES = 8 * 1024 * 1024
_IMAGE_SIGNATURES = (
    (b'\xff\xd8\xff', 'jpg', 'image/jpeg'),
    (b'\x89PNG\r\n\x1a\n', 'png', 'image/png'),
    (b'GIF87a', 'gif', 'image/gif'),
    (b'GIF89a', 'gif', 'image/gif'),
)


def _sniff_image(data: bytes):
    """(extensie, mimetype) op basis van de eerste bytes, of None als het geen afbeelding is."""
    for sig, ext, mime in _IMAGE_SIGNATURES:
        if data.startswith(sig):
            return ext, mime
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'webp', 'image/webp'
    return None


def _custom_cover_path(name: str) -> str:
    """Pad van een opgeslagen eigen cover; weigert alles buiten COVERS_DIR."""
    if not re.fullmatch(r'\d+\.(jpg|png|gif|webp)', name or ''):
        raise ValueError('ongeldige covernaam')
    return os.path.join(COVERS_DIR, name)


def _remove_custom_covers(item_id: int) -> None:
    for ext in ('jpg', 'png', 'gif', 'webp'):
        try:
            os.remove(os.path.join(COVERS_DIR, f"{item_id}.{ext}"))
        except FileNotFoundError:
            pass
        except OSError as e:
            print(f"[cover] kon oude eigen cover niet verwijderen: {e}", flush=True)


def _is_public_http_url(url: str) -> bool:
    """Alleen http(s) naar publieke adressen: de server mag niet het eigen netwerk in."""
    import ipaddress
    import socket
    import urllib.parse
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80))
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


def _download_image(url: str):
    """Haal een afbeelding op van een publieke URL. Returns (bytes, None) of (None, foutmelding)."""
    import requests as req
    if not _is_public_http_url(url):
        return None, 'Alleen een gewone http(s)-link naar een afbeelding op internet werkt'
    try:
        resp = req.get(url, timeout=15, stream=True, allow_redirects=False,
                       headers={'User-Agent': BROWSER_UA, 'Accept': 'image/*'})
        if resp.status_code != 200:
            return None, f'De site gaf HTTP {resp.status_code} terug; upload of plak de afbeelding in plaats daarvan'
        data = resp.raw.read(CUSTOM_COVER_MAX_BYTES + 1, decode_content=True)
    except Exception as e:
        return None, f'Ophalen mislukt ({type(e).__name__}); upload of plak de afbeelding in plaats daarvan'
    return data, None


def _cover_proxy_url(item_id: int, cover_value: str) -> str:
    """Proxy-URL met versie-parameter, zodat de browser na 'andere cover' niet de oude cached toont."""
    import hashlib
    version = hashlib.md5(cover_value.encode('utf-8')).hexdigest()[:8]
    return f"/api/cover-image/{item_id}?v={version}"


def _word_matches(word: str, have: set) -> bool:
    """
    Woord komt voor in 'have', exact of als variant met dezelfde stam
    (consultant/consulting, eiland/eilanden). Alleen voor woorden van 5+
    letters en alleen als hooguit de laatste 3 letters verschillen, zodat
    korte woorden als 'kat'/'kater' niet ten onrechte matchen.
    """
    if word in have:
        return True
    if len(word) < 5:
        return False
    for h in have:
        if len(h) < 5:
            continue
        common = len(os.path.commonprefix([word, h]))
        if common >= 5 and common >= max(len(word), len(h)) - 3:
            return True
    return False


def _cover_matches(author: str, title: str, candidate_text: str) -> bool:
    """
    Strenge controle of een zoekresultaat écht dit boek is:
    alle betekenisvolle titelwoorden (of een variant met dezelfde stam) én
    minstens één auteurwoord moeten voorkomen.
    """
    have = set(calibreweb._match_tokens(candidate_text))
    title_tokens = calibreweb._match_tokens(title)
    author_tokens = calibreweb._match_tokens(author)
    if not title_tokens or not all(_word_matches(t, have) for t in title_tokens):
        return False
    if author_tokens and not any(a in have for a in author_tokens):
        return False
    return True


def _note(status: dict, source: str, text: str) -> None:
    """Leg vast wat een bron opleverde (voor logging en de admin-diagnose)."""
    status.setdefault('notes', []).append(f"{source}: {text}")


def _api_error_text(resp) -> str:
    """Korte foutomschrijving uit een API-response, zonder de sleutel te lekken."""
    try:
        msg = resp.json().get('error', {}).get('message', '')
    except Exception:
        msg = ''
    if GOOGLE_BOOKS_API_KEY:
        msg = msg.replace(GOOGLE_BOOKS_API_KEY, '***')
    return f"HTTP {resp.status_code}" + (f" ({msg[:160]})" if msg else "")


def _find_cover(item: dict, rejected: list = None, status: dict = None) -> tuple:
    """
    Doorloop de bronnen in volgorde.

    Returns: (cover_value, transient)
      cover_value: "calibre:<book_id>" of externe URL, of None
      transient:   True als een bron tijdelijk onbereikbaar was (quota/netwerk),
                   zodat een 'niet gevonden' niet lang gecachet wordt
    """
    rejected = rejected or []
    author, title = item['author'], item['title']
    status = status if status is not None else {}
    status.setdefault('transient', False)
    status.setdefault('notes', [])

    def done(value):
        outcome = "gevonden" if value else ("tijdelijk niet gelukt" if status['transient'] else "niet gevonden")
        print(f"[cover] item {item['id']} '{author} - {title}': {outcome} | " + " | ".join(status['notes']),
              flush=True)
        return value, (False if value else status['transient'])

    book_id = item.get('calibre_book_id')
    if not book_id:
        _note(status, "calibre", "geen gekoppeld boek")
    elif f"calibre:{book_id}" in rejected:
        _note(status, "calibre", "afgewezen")
    elif calibreweb.fetch_cover(book_id):
        _note(status, "calibre", f"cover van book_id={book_id}")
        return done(f"calibre:{book_id}")
    else:
        _note(status, "calibre", f"geen cover voor book_id={book_id}")

    for fetcher in (_fetch_apple_books_cover, _fetch_awbruna_cover, _fetch_google_books_cover, _fetch_openlibrary_cover):
        url = fetcher(author, title, rejected, status)
        if url:
            return done(url)

    return done(None)


def _parse_miss(cached: str):
    """'miss:<iso>' → datetime waarna opnieuw gezocht mag worden, of None."""
    try:
        return datetime.fromisoformat(cached.split(':', 1)[1])
    except (ValueError, IndexError):
        return None


@app.route('/api/cover/<int:item_id>', methods=['GET'])
@requires_auth
def api_get_cover(item_id: int):
    """Haal boekcover URL op (zie _find_cover voor de zoekvolgorde)."""
    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'cover_url': None}), 404

    cache_key = f"cover_{item_id}"
    cached = db.get_setting(cache_key)

    if cached == 'skip':
        return jsonify({'cover_url': None})  # Gebruiker wil geen cover
    if _is_real_cover(cached):
        # Boek inmiddels in Calibre-Web? Dan die cover verkiezen boven een externe gok.
        book_id = item.get('calibre_book_id')
        locked = db.get_setting(f"coverlock_{item_id}") == '1'
        if book_id and not locked and not cached.startswith('calibre:') and calibreweb.fetch_cover(book_id):
            cached = f"calibre:{book_id}"
            db.set_setting(cache_key, cached)
        return jsonify({'cover_url': _cover_proxy_url(item_id, cached)})
    if cached and cached.startswith('miss:'):
        retry_at = _parse_miss(cached)
        if retry_at and datetime.now() < retry_at:
            return jsonify({'cover_url': None})

    rejected_raw = db.get_setting(f"cover_rejected_{item_id}")
    rejected = json.loads(rejected_raw) if rejected_raw else []

    cover_value, transient = _find_cover(item, rejected)

    if cover_value:
        db.set_setting(cache_key, cover_value)
        return jsonify({'cover_url': _cover_proxy_url(item_id, cover_value)})

    hours = COVER_TRANSIENT_RETRY_HOURS if transient else COVER_MISS_RETRY_HOURS
    retry_at = datetime.now() + timedelta(hours=hours)
    db.set_setting(cache_key, f"miss:{retry_at.isoformat()}")
    return jsonify({'cover_url': None})


@app.route('/api/cover-image/<int:item_id>', methods=['GET'])
@requires_auth
def api_cover_image(item_id: int):
    """Proxy voor boekcover afbeeldingen — voorkomt CORS issues en verbergt Calibre-Web credentials."""
    import requests as req

    cover_value = db.get_setting(f"cover_{item_id}")
    if not _is_real_cover(cover_value):
        return Response(status=404)

    cache_headers = {'Cache-Control': 'private, max-age=86400'}  # 24h browser cache

    if cover_value.startswith('upload:'):
        try:
            path = _custom_cover_path(cover_value.split(':')[1])
            with open(path, 'rb') as f:
                content = f.read()
        except (ValueError, OSError):
            return Response(status=404)
        kind = _sniff_image(content)
        return Response(content, content_type=kind[1] if kind else 'image/jpeg', headers=cache_headers)

    if cover_value.startswith('calibre:'):
        result = calibreweb.fetch_cover(int(cover_value.split(':', 1)[1]))
        if not result:
            return Response(status=404)
        content, content_type = result
        return Response(content, content_type=content_type, headers=cache_headers)

    try:
        resp = req.get(cover_value, timeout=10, headers={'User-Agent': BROWSER_UA})
        content_type = resp.headers.get('Content-Type', 'image/jpeg')
        if resp.status_code != 200 or not content_type.startswith('image/'):
            return Response(status=resp.status_code if resp.status_code != 200 else 502)
        return Response(resp.content, content_type=content_type, headers=cache_headers)
    except Exception:
        return Response(status=502)


def _normalize_for_search(text: str) -> str:
    """Normaliseer tekst voor zoekopdrachten."""
    import unicodedata
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return text


def _fetch_apple_books_cover(author: str, title: str, rejected: list = None, status: dict = None) -> str | None:
    """
    Zoek boekcover in de Nederlandse Apple Books-winkel (iTunes Search API).

    Gratis en zonder sleutel (ca. 20 verzoeken per minuut). De artwork-URL
    is te schalen: '/100x100bb.jpg' wordt '/600x600bb.jpg' (verhouding blijft behouden).
    """
    import requests as req

    rejected = rejected or []
    status = status if status is not None else {}
    seen = 0

    for term in (f"{author} {title}", title):
        try:
            resp = req.get("https://itunes.apple.com/search",
                           params={"term": term, "country": "nl", "media": "ebook", "limit": 10},
                           timeout=8, headers={'User-Agent': COVER_UA})
            if resp.status_code in (403, 429) or resp.status_code >= 500:
                status['transient'] = True
                _note(status, "apple", f"HTTP {resp.status_code}")
                return None
            if resp.status_code != 200:
                continue

            results = resp.json().get("results", [])
            seen += len(results)
            for r in results:
                art = r.get("artworkUrl100") or r.get("artworkUrl60")
                if not art:
                    continue
                if not _cover_matches(author, title, f"{r.get('trackName', '')} {r.get('artistName', '')}"):
                    continue
                cover = re.sub(r'/\d+x\d+bb\.(jpg|png)$', r'/600x600bb.\1', art)
                if cover in rejected:
                    continue
                _note(status, "apple", f"match: {r.get('trackName')} / {r.get('artistName')}")
                return cover

        except Exception as e:
            status['transient'] = True
            _note(status, "apple", f"fout: {type(e).__name__}")
            continue

    _note(status, "apple", f"{seen} resultaten, geen match")
    return None


def _fetch_awbruna_cover(author: str, title: str, rejected: list = None, status: dict = None) -> str | None:
    """
    Zoek boekcover op de site van uitgeverij A.W. Bruna (awbruna.nl).

    De uitgeverij zet nieuwe Nederlandse vertalingen online zodra ze aangekondigd
    zijn, vaak voordat Apple of Google ze hebben. Elk zoekresultaat is een
    <article class="card card-book" data-ean=...> met alt="Titel - Auteur" en een
    thumbnail van 200px breed; dezelfde afbeelding bestaat ook op 364px.
    """
    import requests as req
    import html as html_lib
    import urllib.parse

    rejected = rejected or []
    status = status if status is not None else {}

    try:
        resp = req.get(f"https://www.awbruna.nl/boeken/?q={urllib.parse.quote(f'{author} {title}')}",
                       timeout=10, headers={'User-Agent': COVER_UA, 'Accept-Language': 'nl-NL,nl;q=0.9'})
    except Exception as e:
        status['transient'] = True
        _note(status, "awbruna", f"fout: {type(e).__name__}")
        return None
    if resp.status_code in (403, 429) or resp.status_code >= 500:
        status['transient'] = True
        _note(status, "awbruna", f"HTTP {resp.status_code}")
        return None
    if resp.status_code != 200:
        _note(status, "awbruna", f"HTTP {resp.status_code}")
        return None

    cards = re.findall(r'<article class="card card-book[^"]*"[^>]*>(.*?)</article>', resp.text, re.S)
    for card in cards:
        alt = re.search(r'<a [^>]*alt="([^"]+)"', card)
        img = re.search(r'<img [^>]*src="([^"]+)"', card)
        if not alt or not img:
            continue
        label = html_lib.unescape(alt.group(1))  # "Titel - Auteur"
        if not _cover_matches(author, title, label):
            continue
        cover = html_lib.unescape(img.group(1)).replace('-200x0-c-default.', '-364x0-c-default.')
        if cover in rejected:
            continue
        _note(status, "awbruna", f"match: {label}")
        return cover

    _note(status, "awbruna", f"{len(cards)} resultaten, geen match")
    return None


def _fetch_google_books_cover(author: str, title: str, rejected: list = None, status: dict = None) -> str | None:
    """Zoek boekcover via Google Books API met auteur+titel validatie."""
    import requests as req
    import urllib.parse

    rejected = rejected or []
    status = status if status is not None else {}

    author_parts = author.strip().split()
    author_last = author_parts[-1] if author_parts else author

    queries = [
        # Precies: titelwoorden in de titel, achternaam als auteur
        f"intitle:{urllib.parse.quote(title)}+inauthor:{urllib.parse.quote(author_last)}",
        # Los: vindt ook licht afwijkende titels (Flawless Consultant → Consulting);
        # _cover_matches bewaakt daarna of het echt hetzelfde boek is
        urllib.parse.quote(f"{author} {title}"),
    ]
    key_param = f"&key={urllib.parse.quote(GOOGLE_BOOKS_API_KEY)}" if GOOGLE_BOOKS_API_KEY else ""
    key_label = "met sleutel" if GOOGLE_BOOKS_API_KEY else "ZONDER sleutel"
    seen = with_image = 0

    for query in queries:
        try:
            # country=NL: zonder land weigert de API soms ("cannot determine user location")
            url = (f"https://www.googleapis.com/books/v1/volumes?q={query}&maxResults=10&country=NL"
                   f"&fields=items(volumeInfo){key_param}")
            resp = req.get(url, timeout=8)
            if resp.status_code == 429:
                status['transient'] = True  # quota op: niet lang als 'niet gevonden' cachen
                _note(status, "google", f"{key_label}, {_api_error_text(resp)}")
                return None
            if resp.status_code >= 500:
                # Google Books geeft regelmatig een losse 503 op één zoekopdracht;
                # de volgende zoekopdracht lukt dan vaak wel.
                status['transient'] = True
                _note(status, "google", f"{key_label}, {_api_error_text(resp)}")
                continue
            if resp.status_code != 200:
                _note(status, "google", f"{key_label}, {_api_error_text(resp)}")
                return None  # 400/403: sleutel of verzoek ongeldig, tweede query helpt niet

            data = resp.json()
            seen += len(data.get("items", []))
            for item in data.get("items", []):
                vol = item.get("volumeInfo", {})
                links = vol.get("imageLinks", {})
                cover = links.get("thumbnail") or links.get("smallThumbnail")
                if not cover:
                    continue
                with_image += 1

                candidate = f"{vol.get('title', '')} {vol.get('subtitle', '')} {' '.join(vol.get('authors', []))}"
                if not _cover_matches(author, title, candidate):
                    continue

                cover = cover.replace("http://", "https://")
                cover = cover.replace("&edge=curl", "")
                cover = cover.replace("zoom=1", "zoom=2")
                if cover in rejected:
                    continue
                _note(status, "google", f"{key_label}, match: {vol.get('title')} / {vol.get('authors')}")
                return cover

        except Exception as e:
            status['transient'] = True
            _note(status, "google", f"{key_label}, fout: {type(e).__name__}")
            continue

    _note(status, "google", f"{key_label}, {seen} resultaten, {with_image} met afbeelding, geen match")
    return None


def _fetch_openlibrary_cover(author: str, title: str, rejected: list = None, status: dict = None) -> str | None:
    """
    Zoek boekcover via Open Library Search API.

    Alleen resultaten die écht op auteur én titel matchen: Open Library kent
    weinig Nederlandse vertalingen en een losse titel-zoekopdracht gaf anders
    covers van willekeurige andere boeken met dezelfde titelwoorden.
    """
    import requests as req
    import urllib.parse

    rejected = rejected or []
    status = status if status is not None else {}

    queries = [
        f"title={urllib.parse.quote(title)}&author={urllib.parse.quote(author)}",
        f"q={urllib.parse.quote(author + ' ' + title)}",
    ]
    ol_seen = 0

    for query in queries:
        try:
            url = f"https://openlibrary.org/search.json?{query}&limit=5&fields=cover_i,title,author_name"
            resp = req.get(url, timeout=8, headers={'User-Agent': COVER_UA})
            if resp.status_code == 429 or resp.status_code >= 500:
                status['transient'] = True
                _note(status, "openlibrary", f"HTTP {resp.status_code}")
                return None
            if resp.status_code != 200:
                continue

            docs = resp.json().get("docs", [])
            ol_seen += len(docs)
            for doc in docs:
                cover_id = doc.get("cover_i")
                if not cover_id:
                    continue
                candidate = f"{doc.get('title', '')} {' '.join(doc.get('author_name', []))}"
                if not _cover_matches(author, title, candidate):
                    continue
                cover_url = f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg"
                if cover_url in rejected:
                    continue
                _note(status, "openlibrary", f"match: {doc.get('title')} / {doc.get('author_name')}")
                return cover_url

        except Exception as e:
            status['transient'] = True
            _note(status, "openlibrary", f"fout: {type(e).__name__}")
            continue

    _note(status, "openlibrary", f"{ol_seen} resultaten, geen match")
    return None


@app.route('/api/logs', methods=['GET'])
@requires_auth
def api_get_logs():
    """Haal logs op."""
    wishlist_id = request.args.get('wishlist_id', type=int)
    limit = request.args.get('limit', type=int, default=100)

    logs = db.get_logs(wishlist_id=wishlist_id, limit=limit)
    return jsonify({'logs': logs})


@app.route('/api/stats', methods=['GET'])
@requires_auth
def api_get_stats():
    """Haal statistieken op."""
    items = db.get_wishlist_items()
    logs = db.get_logs(limit=10)

    stats = {
        'total': len(items),
        'pending': len([i for i in items if i['status'] == 'pending']),
        'searching': len([i for i in items if i['status'] == 'searching']),
        'found': len([i for i in items if i['status'] == 'found']),
        'imported': len([i for i in items if i['status'] == 'imported']),
        'done': len([i for i in items if i['status'] == 'done']),
        'shelved': len([i for i in items if i['status'] == 'shelved']),
        'shelf_failed': len([i for i in items if i['status'] == 'shelf_failed']),
        'failed': len([i for i in items if i['status'] == 'failed']),
        'stuck': len([i for i in items if i['status'] == 'stuck']),
        'recent_logs': logs
    }

    return jsonify(stats)


@app.route('/api/shelves', methods=['GET'])
@requires_auth
def api_get_shelves():
    """Haal boekenplanken op. Admin ziet alles, user ziet alleen toegewezen planken."""
    if not calibreweb.is_configured():
        return jsonify({'shelves': [], 'configured': False})

    try:
        all_shelves = calibreweb.fetch_shelves()

        user = get_current_user()
        if user['role'] != 'admin':
            # Gewone users zien alleen hun toegewezen planken (zonder toewijzing: geen)
            allowed = user['allowed_shelves'] or []
            shelves = [s for s in all_shelves if s['name'] in allowed]
        else:
            shelves = all_shelves

        return jsonify({'shelves': shelves, 'configured': True})
    except Exception as e:
        return jsonify({
            'shelves': [],
            'configured': True,
            'error': f'Calibre-Web fout: {e}'
        })


@app.route('/api/settings', methods=['GET'])
@requires_auth
def api_get_settings():
    """Haal alle instellingen op."""
    settings = {
        'logging_enabled': db.get_setting('logging_enabled', 'true') == 'true',
    }
    return jsonify(settings)


@app.route('/api/settings', methods=['PUT'])
@requires_auth
@requires_admin
def api_update_settings():
    """Update instellingen (admin only)."""
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    if 'logging_enabled' in data:
        db.set_setting('logging_enabled', 'true' if data['logging_enabled'] else 'false')

    return jsonify({'message': 'Instellingen opgeslagen'})


# ===== API: ADMIN USER MANAGEMENT =====

@app.route('/api/admin/users', methods=['GET'])
@requires_auth
@requires_admin
def api_admin_get_users():
    """Haal alle users op met auto-login links (admin only)."""
    import hmac
    import hashlib
    from datetime import datetime

    users = db.get_all_users()

    # Genereer auto-login URL per user
    secret = app.config['SECRET_KEY']
    ts = datetime.now().isoformat()
    for user in users:
        token = hmac.new(
            secret.encode(), f"{user['username']}:{ts}".encode(), hashlib.sha256
        ).hexdigest()[:32]
        user['autologin_url'] = f"/autologin?user={user['username']}&token={token}&ts={ts}"

    return jsonify({'users': users})


@app.route('/api/admin/users/<int:user_id>', methods=['PUT'])
@requires_auth
@requires_admin
def api_admin_update_user(user_id: int):
    """Update user gegevens (admin only)."""
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    user = db.get_user_by_id(user_id)
    if not user:
        return jsonify({'error': 'Gebruiker niet gevonden'}), 404

    updated = db.update_user(
        user_id=user_id,
        email=data.get('email'),
        role=data.get('role'),
        allowed_shelves=data.get('allowed_shelves'),
    )

    if updated:
        return jsonify({'message': 'Gebruiker bijgewerkt'})
    else:
        return jsonify({'error': 'Geen wijzigingen'}), 400


@app.route('/api/admin/users/<int:user_id>', methods=['DELETE'])
@requires_auth
@requires_admin
def api_admin_delete_user(user_id: int):
    """Verwijder user (admin only, niet jezelf)."""
    current = get_current_user()
    if current['id'] == user_id:
        return jsonify({'error': 'Je kunt jezelf niet verwijderen'}), 400

    deleted = db.delete_user(user_id)
    if deleted:
        return jsonify({'message': 'Gebruiker verwijderd'})
    else:
        return jsonify({'error': 'Gebruiker niet gevonden'}), 404


@app.route('/api/admin/email-templates', methods=['GET'])
@requires_auth
@requires_admin
def api_admin_get_email_templates():
    """Haal e-mail templates op."""
    from email_sender import DEFAULT_FOUND_SUBJECT, DEFAULT_FOUND_BODY
    from email_sender import DEFAULT_SHELVED_SUBJECT, DEFAULT_SHELVED_BODY
    from email_sender import DEFAULT_DONE_SUBJECT, DEFAULT_DONE_BODY
    from email_sender import DEFAULT_REQUESTED_SUBJECT, DEFAULT_REQUESTED_BODY

    return jsonify({
        'found_subject': db.get_setting('email_found_subject', DEFAULT_FOUND_SUBJECT),
        'found_body': db.get_setting('email_found_body', DEFAULT_FOUND_BODY),
        'shelved_subject': db.get_setting('email_shelved_subject', DEFAULT_SHELVED_SUBJECT),
        'shelved_body': db.get_setting('email_shelved_body', DEFAULT_SHELVED_BODY),
        'done_subject': db.get_setting('email_done_subject', DEFAULT_DONE_SUBJECT),
        'done_body': db.get_setting('email_done_body', DEFAULT_DONE_BODY),
        'requested_subject': db.get_setting('email_requested_subject', DEFAULT_REQUESTED_SUBJECT),
        'requested_body': db.get_setting('email_requested_body', DEFAULT_REQUESTED_BODY),
    })


@app.route('/api/admin/email-templates', methods=['PUT'])
@requires_auth
@requires_admin
def api_admin_update_email_templates():
    """Update e-mail templates."""
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    for key in ['found_subject', 'found_body', 'shelved_subject', 'shelved_body',
                'done_subject', 'done_body', 'requested_subject', 'requested_body']:
        if key in data:
            db.set_setting(f'email_{key}', data[key])

    return jsonify({'message': 'E-mail templates opgeslagen'})


EMAIL_CHECK_MIN_SECONDS = 15  # minimale tijd tussen twee handmatige checks


def _email_check_state() -> dict:
    """Huidige status van de e-mailmonitor voor de website."""
    try:
        last = json.loads(db.get_setting('email_last_check') or 'null')
    except ValueError:
        last = None
    return {
        'configured': bool(os.environ.get('EMAIL_ADDRESS') and os.environ.get('EMAIL_PASSWORD')),
        'interval_seconds': int(os.environ.get('EMAIL_CHECK_INTERVAL', '300')),
        'pending': bool(db.get_setting('email_check_requested')),
        'last_check': last,
    }


@app.route('/api/admin/email-check', methods=['GET'])
@requires_auth
@requires_admin
def api_admin_email_check_status():
    """Wanneer was de laatste mailcheck, en staat er een handmatige check klaar?"""
    return jsonify(_email_check_state())


@app.route('/api/admin/email-check', methods=['POST'])
@requires_auth
@requires_admin
def api_admin_email_check_request():
    """
    Vraag een mailcheck aan. De e-mailmonitor (apart proces) pakt dit binnen
    ~10 seconden op, zodat er nooit twee processen tegelijk met de mailserver praten.
    """
    state = _email_check_state()
    if not state['configured']:
        return jsonify({**state, 'error': 'E-mail is niet geconfigureerd'}), 400

    last_at = (state['last_check'] or {}).get('at')
    if last_at:
        try:
            age = (datetime.now() - datetime.fromisoformat(last_at)).total_seconds()
            if 0 <= age < EMAIL_CHECK_MIN_SECONDS:
                wait = int(EMAIL_CHECK_MIN_SECONDS - age) + 1
                return jsonify({**state, 'error': f'Net gecheckt, probeer over {wait}s opnieuw'}), 429
        except ValueError:
            pass

    db.set_setting('email_check_requested', datetime.now().isoformat(timespec='seconds'))
    return jsonify({**_email_check_state(), 'message': 'Mailcheck aangevraagd'}), 202


@app.route('/api/admin/email-settings', methods=['GET'])
@requires_auth
@requires_admin
def api_admin_get_email_settings():
    """Haal e-mail monitoring instellingen op (toegestane afzenders)."""
    return jsonify({
        'allowed_senders': db.get_setting('email_allowed_senders', os.environ.get('EMAIL_ALLOWED_SENDERS', '')),
    })


@app.route('/api/admin/email-settings', methods=['PUT'])
@requires_auth
@requires_admin
def api_admin_update_email_settings():
    """Update e-mail monitoring instellingen."""
    data = request.get_json()
    if not data:
        return jsonify({'error': 'Geen data ontvangen'}), 400

    if 'allowed_senders' in data:
        db.set_setting('email_allowed_senders', data['allowed_senders'])

    return jsonify({'message': 'E-mail instellingen opgeslagen'})


@app.route('/api/admin/reset-covers', methods=['POST'])
@requires_auth
@requires_admin
def api_admin_reset_covers():
    """Zoek alle covers opnieuw. 'Geen cover'-keuzes en afgewezen covers blijven staan."""
    count = db.reset_cover_cache()
    return jsonify({'message': f'{count} cover(s) worden opnieuw gezocht'})


@app.route('/api/admin/cover-debug/<int:item_id>', methods=['GET'])
@requires_auth
@requires_admin
def api_admin_cover_debug(item_id: int):
    """Laat per bron zien wat de cover-zoektocht oplevert, zonder iets te cachen."""
    item = db.get_wishlist_item(item_id)
    if not item:
        return jsonify({'error': 'Item niet gevonden'}), 404
    status = {}
    cover_value, transient = _find_cover(item, [], status)
    return jsonify({
        'item': {'id': item_id, 'author': item['author'], 'title': item['title'],
                 'calibre_book_id': item.get('calibre_book_id')},
        'google_books_key_configured': bool(GOOGLE_BOOKS_API_KEY),
        'cached': db.get_setting(f"cover_{item_id}"),
        'result': cover_value,
        'transient': transient,
        'notes': status.get('notes', []),
    })


@app.route('/api/health', methods=['GET'])
def api_health():
    """Health check endpoint (geen auth nodig)."""
    return jsonify({
        'status': 'ok',
        'service': 'wishlist-api'
    })


@app.route('/api/update', methods=['POST'])
@requires_auth
@requires_admin
def api_update():
    """Update applicatie code via git pull (admin only)."""
    import subprocess

    try:
        result = subprocess.run(
            ['git', 'rev-parse', '--git-dir'],
            cwd='/app',
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode != 0:
            return jsonify({
                'error': 'Geen git repository gevonden in /app',
                'hint': 'Code is waarschijnlijk handmatig geüpload'
            }), 400

        result = subprocess.run(
            ['git', 'pull', 'origin', 'claude/wishlist-web-interface-80kID'],
            cwd='/app',
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode == 0:
            db.add_log(None, 'info', f'Code update: {result.stdout.strip()}')
            return jsonify({
                'message': 'Update succesvol',
                'output': result.stdout,
                'restart_required': True
            }), 200
        else:
            return jsonify({
                'error': 'Git pull mislukt',
                'output': result.stderr
            }), 500

    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Git pull timeout'}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ===== STARTUP =====

def initialize():
    """Initialiseer applicatie bij startup."""
    db.init_db()

    txt_path = os.environ.get("WISHLIST_FILE", "/data/wishlist.txt")
    if os.path.exists(txt_path):
        db.migrate_from_txt(txt_path)
        import shutil
        backup_path = txt_path + ".backup"
        shutil.copy(txt_path, backup_path)
        os.remove(txt_path)
        print(f"Wishlist.txt gemigreerd en backup gemaakt: {backup_path}")


if __name__ == '__main__':
    initialize()

    host = os.environ.get('FLASK_HOST', '0.0.0.0')
    port = int(os.environ.get('FLASK_PORT', '5000'))
    debug = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'

    print(f"Wishlist Web UI gestart op http://{host}:{port}")

    app.run(host=host, port=port, debug=debug)
