"""Tests voor wensen die op 'searching' blijven hangen na een herstart."""
import importlib
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class VastgelopenZoekactieTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DB_PATH"] = os.path.join(self.tmp.name, "data", "test.db")
        import database
        self.db = importlib.reload(database)
        self.db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def wens(self, status, minuten_geleden):
        with self.db.get_db() as conn:
            cur = conn.execute(
                "INSERT INTO wishlist (author, title, raw_line, status, last_search) "
                "VALUES ('Auteur', 'Titel', 'Auteur - \"Titel\"', ?, ?)",
                (status, (datetime.now() - timedelta(minutes=minuten_geleden)).isoformat()),
            )
            return cur.lastrowid

    def status(self, item_id):
        with self.db.get_db() as conn:
            return conn.execute(
                "SELECT status, last_search FROM wishlist WHERE id = ?", (item_id,)
            ).fetchone()

    def test_oude_zoekactie_gaat_terug_naar_pending(self):
        item = self.wens("searching", 45)
        voor = self.status(item)[1]
        self.assertEqual(self.db.reset_stale_searches(1800), [item])
        status, last_search = self.status(item)
        self.assertEqual(status, "pending")
        self.assertEqual(last_search, voor)  # tijdstip van de afgebroken zoekactie blijft

    def test_lopende_zoekactie_blijft_staan(self):
        item = self.wens("searching", 2)
        self.assertEqual(self.db.reset_stale_searches(1800), [])
        self.assertEqual(self.status(item)[0], "searching")

    def test_andere_statussen_blijven_staan(self):
        items = [self.wens(s, 600) for s in ("pending", "found", "done", "stuck")]
        self.assertEqual(self.db.reset_stale_searches(1800), [])
        self.assertEqual([self.status(i)[0] for i in items], ["pending", "found", "done", "stuck"])

    def test_zonder_tijdstip_wordt_ook_teruggezet(self):
        item = self.wens("searching", 0)
        with self.db.get_db() as conn:
            conn.execute("UPDATE wishlist SET last_search = NULL WHERE id = ?", (item,))
        self.assertEqual(self.db.reset_stale_searches(1800), [item])

    def test_terugzetten_komt_in_het_logboek(self):
        item = self.wens("searching", 45)
        self.db.reset_stale_searches(1800)
        with self.db.get_db() as conn:
            rows = conn.execute("SELECT message FROM logs WHERE wishlist_id = ?", (item,)).fetchall()
        self.assertTrue(any("afgebroken" in r[0] for r in rows))


if __name__ == "__main__":
    unittest.main()
