#!/usr/bin/env python3
"""
Database module voor wishlist applicatie.
SQLite database met wishlist items en logs.
"""
import hashlib
import json
import secrets
import sqlite3
import os
from datetime import datetime
from typing import List, Optional, Dict, Any
from contextlib import contextmanager

import textmatch

DB_PATH = os.environ.get("DB_PATH", "/data/wishlist.db")


@contextmanager
def get_db():
    """Context manager voor database connectie."""
    import sys

    try:
        # Gebruik timeout van 30 seconden voor locked database
        conn = sqlite3.connect(DB_PATH, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row

        # Enable Write-Ahead Logging voor betere concurrency
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")

        try:
            yield conn
            conn.commit()
        except sqlite3.OperationalError as e:
            print(f"[DB ERROR] SQLite error: {e}", file=sys.stderr)
            conn.rollback()
            raise
        except Exception as e:
            print(f"[DB ERROR] {type(e).__name__}: {e}", file=sys.stderr)
            conn.rollback()
            raise
    except sqlite3.OperationalError as e:
        print(f"[DB ERROR] Cannot connect: {e}", file=sys.stderr)
        raise
    finally:
        try:
            conn.close()
        except:
            pass


def init_db() -> None:
    """Initialiseer database schema."""
    # Zorg dat data directory bestaat met juiste permissions
    data_dir = os.path.dirname(DB_PATH)
    os.makedirs(data_dir, exist_ok=True)

    # Set permissions op data directory
    try:
        os.chmod(data_dir, 0o777)
    except Exception as e:
        print(f"Waarschuwing: Kon permissions niet zetten op {data_dir}: {e}")

    with get_db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS wishlist (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author TEXT NOT NULL,
                title TEXT NOT NULL,
                raw_line TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                added_date TEXT DEFAULT CURRENT_TIMESTAMP,
                added_via TEXT DEFAULT 'manual',
                last_search TEXT,
                nzb_url TEXT,
                error_message TEXT
            );

            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                wishlist_id INTEGER,
                timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
                level TEXT,
                message TEXT,
                FOREIGN KEY (wishlist_id) REFERENCES wishlist(id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_wishlist_status ON wishlist(status);
            CREATE INDEX IF NOT EXISTS idx_logs_wishlist ON logs(wishlist_id);
            CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON logs(timestamp);
        """)

        # Migratie: voeg shelf kolommen toe indien nog niet aanwezig
        try:
            conn.execute("SELECT shelf_name FROM wishlist LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE wishlist ADD COLUMN shelf_name TEXT")
            print("Database migratie: shelf_name kolom toegevoegd")

        # Migratie: users tabel
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT,
                role TEXT DEFAULT 'user',
                allowed_shelves TEXT,
                created_date TEXT DEFAULT CURRENT_TIMESTAMP,
                last_login TEXT
            )
        """)

        # Migratie: voeg user_id toe aan wishlist
        try:
            conn.execute("SELECT user_id FROM wishlist LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE wishlist ADD COLUMN user_id INTEGER REFERENCES users(id)")
            print("Database migratie: user_id kolom toegevoegd")

        # Migratie: voeg requester_email toe (afzender van e-mail aanvragen zonder account)
        try:
            conn.execute("SELECT requester_email FROM wishlist LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE wishlist ADD COLUMN requester_email TEXT")
            print("Database migratie: requester_email kolom toegevoegd")

        # Migratie: calibre_book_id (gekoppeld boek in Calibre-Web, o.a. voor de cover)
        try:
            conn.execute("SELECT calibre_book_id FROM wishlist LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE wishlist ADD COLUMN calibre_book_id INTEGER")
            print("Database migratie: calibre_book_id kolom toegevoegd")

        # Magazijn: index van epubs uit boekenpakketten die (nog) niet in Calibre staan
        conn.execute("""
            CREATE TABLE IF NOT EXISTS magazijn (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                path TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                author TEXT NOT NULL DEFAULT '',
                pakket TEXT NOT NULL DEFAULT '',
                size INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0,
                search_text TEXT NOT NULL DEFAULT '',
                added_date TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Migratie: magazijn_id (aanvraag voor precies dit bestand uit het magazijn)
        try:
            conn.execute("SELECT magazijn_id FROM wishlist LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE wishlist ADD COLUMN magazijn_id INTEGER")
            print("Database migratie: magazijn_id kolom toegevoegd")

        # Migratie: persoonlijk token per gebruiker (voor de iOS-Opdracht).
        # Alleen de hash wordt bewaard; het token zelf is na het aanmaken niet meer op te vragen.
        try:
            conn.execute("SELECT api_token_hash FROM users LIMIT 1")
        except sqlite3.OperationalError:
            conn.execute("ALTER TABLE users ADD COLUMN api_token_hash TEXT")
            conn.execute("ALTER TABLE users ADD COLUMN api_token_created TEXT")
            print("Database migratie: api_token kolommen toegevoegd")

        # Seed admin user als users tabel leeg is
        admin_username = os.environ.get('WEB_USERNAME', 'admin')
        existing_admin = conn.execute(
            "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
        ).fetchone()
        if not existing_admin:
            conn.execute(
                """INSERT OR IGNORE INTO users (username, role)
                   VALUES (?, 'admin')""",
                (admin_username,)
            )
            print(f"Admin user aangemaakt: {admin_username}")

        # Migratie: oude 'importing' status hernoemd naar 'found'
        # (found is nu altijd de wachtstatus, ongeacht boekenplank)
        conn.execute("UPDATE wishlist SET status = 'found' WHERE status = 'importing'")

    # Set permissions op database file en WAL files
    try:
        if os.path.exists(DB_PATH):
            os.chmod(DB_PATH, 0o666)
        if os.path.exists(DB_PATH + "-wal"):
            os.chmod(DB_PATH + "-wal", 0o666)
        if os.path.exists(DB_PATH + "-shm"):
            os.chmod(DB_PATH + "-shm", 0o666)
    except Exception as e:
        print(f"Waarschuwing: Kon permissions niet zetten op database files: {e}")

    print(f"Database geïnitialiseerd: {DB_PATH}")


def migrate_from_txt(txt_path: str) -> int:
    """Migreer items van wishlist.txt naar database."""
    if not os.path.exists(txt_path):
        print(f"Geen {txt_path} gevonden, skip migratie")
        return 0

    with open(txt_path, "r", encoding="utf-8") as f:
        lines = [
            line.strip()
            for line in f
            if line.strip() and not line.strip().startswith("#")
        ]

    if not lines:
        print("Wishlist.txt is leeg, skip migratie")
        return 0

    migrated = 0
    with get_db() as conn:
        for line in lines:
            # Parse: auteur - "titel"
            import re
            m = re.match(r'^(.*?)\s*-\s*"(.+)"\s*$', line)
            if not m:
                print(f"Skip ongeldige regel: {line}")
                continue

            author = m.group(1).strip()
            title = m.group(2).strip()

            # Check of al bestaat
            existing = conn.execute(
                "SELECT id FROM wishlist WHERE author = ? AND title = ?",
                (author, title)
            ).fetchone()

            if existing:
                print(f"Item al in database: {line}")
                continue

            conn.execute(
                """INSERT INTO wishlist (author, title, raw_line, added_via)
                   VALUES (?, ?, ?, 'migration')""",
                (author, title, line)
            )
            migrated += 1
            print(f"Gemigreerd: {line}")

    print(f"✓ {migrated} items gemigreerd van {txt_path}")
    return migrated


# ===== WISHLIST CRUD =====

def add_wishlist_item(author: str, title: str, added_via: str = "web",
                     shelf_name: Optional[str] = None,
                     user_id: Optional[int] = None,
                     requester_email: Optional[str] = None) -> int:
    """Voeg nieuw item toe aan wishlist."""
    raw_line = f'{author} - "{title}"'

    with get_db() as conn:
        # Check duplicaat
        existing = conn.execute(
            "SELECT id FROM wishlist WHERE author = ? AND title = ?",
            (author, title)
        ).fetchone()

        if existing:
            raise ValueError(f"Item bestaat al: {raw_line}")

        cursor = conn.execute(
            """INSERT INTO wishlist (author, title, raw_line, added_via, shelf_name, user_id, requester_email)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (author, title, raw_line, added_via, shelf_name, user_id, requester_email)
        )
        item_id = cursor.lastrowid

        if is_logging_enabled():
            conn.execute(
                """INSERT INTO logs (wishlist_id, level, message)
                   VALUES (?, ?, ?)""",
                (item_id, "info", f"Item toegevoegd via {added_via}")
            )

        return item_id


def get_wishlist_items(status: Optional[str] = None,
                      user_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Haal wishlist items op, optioneel gefilterd op status en/of user_id."""
    with get_db() as conn:
        conditions = []
        params = []

        if status:
            conditions.append("w.status = ?")
            params.append(status)
        if user_id is not None:
            conditions.append("w.user_id = ?")
            params.append(user_id)

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        rows = conn.execute(
            f"""SELECT w.*, u.username AS added_by
                FROM wishlist w
                LEFT JOIN users u ON w.user_id = u.id
                {where}
                ORDER BY w.added_date DESC""",
            params
        ).fetchall()

        return [dict(row) for row in rows]


def get_wishlist_item(item_id: int) -> Optional[Dict[str, Any]]:
    """Haal enkel item op."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM wishlist WHERE id = ?",
            (item_id,)
        ).fetchone()
        return dict(row) if row else None


def update_wishlist_status(
    item_id: int,
    status: str,
    nzb_url: Optional[str] = None,
    error_message: Optional[str] = None
) -> None:
    """Update status van wishlist item."""
    with get_db() as conn:
        now = datetime.now().isoformat()

        conn.execute(
            """UPDATE wishlist
               SET status = ?, last_search = ?, nzb_url = ?, error_message = ?
               WHERE id = ?""",
            (status, now, nzb_url, error_message, item_id)
        )

        if is_logging_enabled():
            log_msg = f"Status: {status}"
            if error_message:
                log_msg += f" - {error_message}"

            conn.execute(
                """INSERT INTO logs (wishlist_id, level, message)
                   VALUES (?, ?, ?)""",
                (item_id, "info", log_msg)
            )


def set_calibre_book_id(item_id: int, book_id: Optional[int]) -> None:
    """Koppel (of ontkoppel met None) het Calibre-Web book_id aan een wishlist item."""
    with get_db() as conn:
        conn.execute(
            "UPDATE wishlist SET calibre_book_id = ? WHERE id = ?",
            (book_id, item_id)
        )


def update_wishlist_item(item_id: int, author: Optional[str] = None,
                        title: Optional[str] = None,
                        shelf_name: Optional[str] = None) -> bool:
    """Update auteur, titel en/of plank van een wishlist item."""
    with get_db() as conn:
        updates = []
        params = []

        if author is not None:
            updates.append("author = ?")
            params.append(author)
        if title is not None:
            updates.append("title = ?")
            params.append(title)
        if shelf_name is not None:
            updates.append("shelf_name = ?")
            params.append(shelf_name if shelf_name else None)

        if not updates:
            return False

        # Update ook raw_line
        if author is not None or title is not None:
            # Haal huidige waarden op voor raw_line
            item = get_wishlist_item(item_id)
            if item:
                new_author = author if author is not None else item['author']
                new_title = title if title is not None else item['title']
                updates.append("raw_line = ?")
                params.append(f'{new_author} - "{new_title}"')

        params.append(item_id)
        cursor = conn.execute(
            f"UPDATE wishlist SET {', '.join(updates)} WHERE id = ?",
            params
        )

        if cursor.rowcount > 0 and is_logging_enabled():
            conn.execute(
                """INSERT INTO logs (wishlist_id, level, message)
                   VALUES (?, ?, ?)""",
                (item_id, "info", "Item bewerkt")
            )

        return cursor.rowcount > 0


def delete_wishlist_item(item_id: int) -> bool:
    """Verwijder item uit wishlist."""
    with get_db() as conn:
        cursor = conn.execute("DELETE FROM wishlist WHERE id = ?", (item_id,))
        deleted = cursor.rowcount > 0

        if deleted:
            # Ook logs verwijderen
            conn.execute("DELETE FROM logs WHERE wishlist_id = ?", (item_id,))

        return deleted


def bulk_delete_by_status(status: str) -> int:
    """Verwijder alle items met een specifieke status."""
    with get_db() as conn:
        # Haal eerst alle IDs op
        cursor = conn.execute("SELECT id FROM wishlist WHERE status = ?", (status,))
        item_ids = [row[0] for row in cursor.fetchall()]

        if not item_ids:
            return 0

        # Verwijder logs voor deze items
        placeholders = ','.join('?' * len(item_ids))
        conn.execute(f"DELETE FROM logs WHERE wishlist_id IN ({placeholders})", item_ids)

        # Verwijder de items zelf
        cursor = conn.execute("DELETE FROM wishlist WHERE status = ?", (status,))
        return cursor.rowcount


# ===== LOGS =====

def is_logging_enabled() -> bool:
    """Check of logging is ingeschakeld."""
    return get_setting('logging_enabled', 'true') == 'true'


def reset_stale_searches(max_age_seconds: int) -> List[int]:
    """
    Zet wensen terug op 'pending' die al te lang op 'searching' staan.

    Een zoekactie zet de wens eerst op 'searching'. Wordt de app in die tijd
    herstart (bijvoorbeeld door een uitrol), dan blijft die status staan en
    pakt niemand de wens meer op: de worker zoekt alleen 'pending' wensen.
    Geeft de id's terug van de wensen die zijn teruggezet.
    """
    now = datetime.now()
    reset = []
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, last_search FROM wishlist WHERE status = 'searching'"
        ).fetchall()
        for row in rows:
            item_id, last_search = row[0], row[1]
            try:
                age = (now - datetime.fromisoformat(last_search)).total_seconds()
            except (TypeError, ValueError):
                age = max_age_seconds  # geen bruikbaar tijdstip: niet eeuwig laten hangen
            if age < max_age_seconds:
                continue
            # last_search blijft staan: dat is het tijdstip van de afgebroken zoekactie
            conn.execute(
                "UPDATE wishlist SET status = 'pending', error_message = ? "
                "WHERE id = ? AND status = 'searching'",
                ("Zoekactie afgebroken, wordt opnieuw geprobeerd", item_id)
            )
            conn.execute(
                "INSERT INTO logs (wishlist_id, level, message) VALUES (?, ?, ?)",
                (item_id, "warning",
                 "Zoekactie was afgebroken (herstart?), teruggezet op pending")
            )
            reset.append(item_id)
    return reset


def add_log(
    wishlist_id: Optional[int],
    level: str,
    message: str
) -> None:
    """Voeg log entry toe. Respecteert logging instelling (errors altijd)."""
    if level != 'error' and not is_logging_enabled():
        return

    with get_db() as conn:
        conn.execute(
            """INSERT INTO logs (wishlist_id, level, message)
               VALUES (?, ?, ?)""",
            (wishlist_id, level, message)
        )


def get_logs(
    wishlist_id: Optional[int] = None,
    limit: int = 100
) -> List[Dict[str, Any]]:
    """Haal logs op, optioneel gefilterd op wishlist_id."""
    with get_db() as conn:
        if wishlist_id is not None:
            rows = conn.execute(
                """SELECT * FROM logs
                   WHERE wishlist_id = ?
                   ORDER BY timestamp DESC
                   LIMIT ?""",
                (wishlist_id, limit)
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT l.*, w.author, w.title
                   FROM logs l
                   LEFT JOIN wishlist w ON l.wishlist_id = w.id
                   ORDER BY l.timestamp DESC
                   LIMIT ?""",
                (limit,)
            ).fetchall()

        return [dict(row) for row in rows]


# ===== SETTINGS =====

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    """Haal setting op."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (key,)
        ).fetchone()
        return row["value"] if row else default


def delete_settings_by_prefix(prefix: str) -> int:
    """Verwijder alle settings met een bepaald prefix."""
    with get_db() as conn:
        cursor = conn.execute(
            "DELETE FROM settings WHERE key LIKE ?",
            (f"{prefix}%",)
        )
        return cursor.rowcount


def reset_cover_cache() -> int:
    """
    Wis gevonden en niet-gevonden covers zodat ze opnieuw gezocht worden.
    Laat bewuste keuzes van gebruikers staan: 'skip' (geen cover), de
    lijsten met afgewezen covers (cover_rejected_*) en covers die als
    'klopt' zijn vastgezet (coverlock_<id> = '1').
    """
    with get_db() as conn:
        cursor = conn.execute(
            """DELETE FROM settings
               WHERE key LIKE 'cover!_%' ESCAPE '!'
                 AND key NOT LIKE 'cover!_rejected!_%' ESCAPE '!'
                 AND COALESCE(value, '') != 'skip'
                 AND NOT EXISTS (
                     SELECT 1 FROM settings lock
                     WHERE lock.key = 'coverlock_' || substr(settings.key, 7)
                       AND lock.value = '1'
                 )"""
        )
        return cursor.rowcount


def get_cover_flags() -> Dict[int, Dict[str, bool]]:
    """Per item-id: is de cover vastgezet ('locked') en/of uitgezet ('skip')?"""
    flags: Dict[int, Dict[str, bool]] = {}
    with get_db() as conn:
        rows = conn.execute(
            """SELECT key, value FROM settings
               WHERE (key LIKE 'coverlock!_%' ESCAPE '!' AND value = '1')
                  OR (key LIKE 'cover!_%' ESCAPE '!' AND value = 'skip')"""
        ).fetchall()
    for row in rows:
        key = row['key']
        prefix, _, item_id = key.rpartition('_')
        if not item_id.isdigit():
            continue
        entry = flags.setdefault(int(item_id), {'locked': False, 'skip': False})
        if prefix == 'coverlock':
            entry['locked'] = True
        elif prefix == 'cover':
            entry['skip'] = True
    return flags


def set_setting(key: str, value: str) -> None:
    """Sla setting op."""
    with get_db() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO settings (key, value)
               VALUES (?, ?)""",
            (key, value)
        )


# ===== USERS =====

def create_user(username: str, email: Optional[str] = None,
                role: str = "user",
                allowed_shelves: Optional[List[str]] = None) -> int:
    """Maak nieuwe user aan of update bestaande."""
    shelves_json = json.dumps(allowed_shelves) if allowed_shelves else None
    with get_db() as conn:
        cursor = conn.execute(
            """INSERT INTO users (username, email, role, allowed_shelves)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(username) DO UPDATE SET
                   email = COALESCE(excluded.email, users.email),
                   role = excluded.role,
                   allowed_shelves = COALESCE(excluded.allowed_shelves, users.allowed_shelves)""",
            (username, email, role, shelves_json)
        )
        # Haal id op (werkt voor zowel insert als update)
        row = conn.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        return row["id"]


def get_user(username: str) -> Optional[Dict[str, Any]]:
    """Haal user op via username."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            return None
        user = dict(row)
        user["allowed_shelves"] = json.loads(user["allowed_shelves"]) if user["allowed_shelves"] else []
        return user


def get_user_by_id(user_id: int) -> Optional[Dict[str, Any]]:
    """Haal user op via id."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            return None
        user = dict(row)
        user["allowed_shelves"] = json.loads(user["allowed_shelves"]) if user["allowed_shelves"] else []
        return user


def get_all_users() -> List[Dict[str, Any]]:
    """Haal alle users op."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_date").fetchall()
        users = []
        for row in rows:
            user = dict(row)
            user["allowed_shelves"] = json.loads(user["allowed_shelves"]) if user["allowed_shelves"] else []
            user.pop("api_token_hash", None)  # de hash verlaat de database niet
            users.append(user)
        return users


def update_user(user_id: int, email: Optional[str] = None,
                role: Optional[str] = None,
                allowed_shelves: Optional[List[str]] = None) -> bool:
    """Update user gegevens."""
    with get_db() as conn:
        updates = []
        params = []

        if email is not None:
            updates.append("email = ?")
            params.append(email)
        if role is not None:
            updates.append("role = ?")
            params.append(role)
        if allowed_shelves is not None:
            updates.append("allowed_shelves = ?")
            params.append(json.dumps(allowed_shelves))

        if not updates:
            return False

        params.append(user_id)
        cursor = conn.execute(
            f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
            params
        )
        return cursor.rowcount > 0


def update_user_login(username: str) -> None:
    """Update last_login timestamp."""
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET last_login = ? WHERE username = ?",
            (datetime.now().isoformat(), username)
        )


def hash_api_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_api_token(user_id: int) -> str:
    """Maak een nieuw persoonlijk token; een eerder token van deze gebruiker vervalt."""
    token = "wl_" + secrets.token_urlsafe(32)
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET api_token_hash = ?, api_token_created = ? WHERE id = ?",
            (hash_api_token(token), datetime.now().isoformat(), user_id)
        )
    return token


def revoke_api_token(user_id: int) -> None:
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET api_token_hash = NULL, api_token_created = NULL WHERE id = ?",
            (user_id,)
        )


def get_user_by_api_token(token: str) -> Optional[Dict[str, Any]]:
    """Haal de gebruiker bij een persoonlijk token op; None als het token niet bestaat."""
    if not token:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE api_token_hash = ?", (hash_api_token(token),)
        ).fetchone()
        if not row:
            return None
        user = dict(row)
        user["allowed_shelves"] = json.loads(user["allowed_shelves"]) if user["allowed_shelves"] else []
        return user


def find_wishlist_item(author: str, title: str) -> Optional[Dict[str, Any]]:
    """
    Zoek een wens die hetzelfde boek is: dezelfde titel (zonder op hoofdletters,
    accenten en leestekens te letten) en minstens één gedeeld woord in de auteur.
    Zo telt 'Lena Sundström - Verstoten' als hetzelfde boek als
    'Lena Sundström & Jens Mikkelsen - Verstoten'.
    """
    want_title = textmatch.norm(title)
    want_author = set(textmatch.tokens(author))
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM wishlist").fetchall()
    for row in rows:
        if textmatch.norm(row["title"]) != want_title:
            continue
        have_author = set(textmatch.tokens(row["author"]))
        if want_author & have_author or not want_author or not have_author:
            return dict(row)
    return None


def delete_user(user_id: int) -> bool:
    """Verwijder user."""
    with get_db() as conn:
        cursor = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return cursor.rowcount > 0


def get_admin_users() -> List[Dict[str, Any]]:
    """Haal alle admin users op."""
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM users WHERE role = 'admin'").fetchall()
        users = []
        for row in rows:
            user = dict(row)
            user["allowed_shelves"] = json.loads(user["allowed_shelves"]) if user["allowed_shelves"] else []
            user.pop("api_token_hash", None)  # de hash verlaat de database niet
            users.append(user)
        return users


if __name__ == "__main__":
    # Test database
    init_db()
    print("Database test OK")


# ===== MAGAZIJN =====

def magazijn_files() -> Dict[str, Dict[str, Any]]:
    """Alle geïndexeerde bestanden: {pad: {'id', 'size', 'mtime'}}."""
    with get_db() as conn:
        rows = conn.execute("SELECT id, path, size, mtime FROM magazijn").fetchall()
        return {row["path"]: dict(row) for row in rows}


def magazijn_all() -> List[Dict[str, Any]]:
    """Alle bestanden in de index met titel en auteur (voor het ontdubbelen)."""
    with get_db() as conn:
        rows = conn.execute("SELECT id, path, title, author FROM magazijn").fetchall()
        return [dict(row) for row in rows]


def magazijn_upsert(path: str, title: str, author: str, pakket: str,
                    size: int, mtime: float, search_text: str) -> None:
    """Voeg een bestand toe aan de index, of werk het bij als het pad al bestaat."""
    with get_db() as conn:
        conn.execute(
            """INSERT INTO magazijn (path, title, author, pakket, size, mtime, search_text)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(path) DO UPDATE SET
                   title = excluded.title, author = excluded.author, pakket = excluded.pakket,
                   size = excluded.size, mtime = excluded.mtime, search_text = excluded.search_text""",
            (path, title, author, pakket, size, mtime, search_text)
        )


def magazijn_delete(ids: List[int]) -> None:
    """Verwijder bestanden uit de index (het bestand zelf blijft ongemoeid)."""
    with get_db() as conn:
        conn.executemany("DELETE FROM magazijn WHERE id = ?", [(i,) for i in ids])


def magazijn_get(entry_id: int) -> Optional[Dict[str, Any]]:
    """Haal één bestand uit de index op."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM magazijn WHERE id = ?", (entry_id,)).fetchone()
        return dict(row) if row else None


def magazijn_count() -> int:
    """Aantal boeken in het magazijn."""
    with get_db() as conn:
        return conn.execute("SELECT COUNT(*) FROM magazijn").fetchone()[0]


def magazijn_search(words: List[str], limit: int = 50) -> List[Dict[str, Any]]:
    """Zoek bestanden waarvan de zoektekst alle woorden bevat (nieuwste eerst)."""
    if not words:
        return []
    like = " AND ".join("search_text LIKE ? ESCAPE '\\'" for _ in words)
    params = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in words]
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT * FROM magazijn WHERE {like} ORDER BY added_date DESC, id DESC LIMIT ?",
            params + [limit]
        ).fetchall()
        return [dict(row) for row in rows]


def set_magazijn_id(item_id: int, entry_id: Optional[int]) -> None:
    """Koppel (of ontkoppel met None) een magazijnbestand aan een wishlist item."""
    with get_db() as conn:
        conn.execute("UPDATE wishlist SET magazijn_id = ? WHERE id = ?", (entry_id, item_id))
