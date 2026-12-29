"""Tests voor het koppelen van een wens aan een Spotweb-post."""
import importlib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class ZoekMatchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ.update(
            DB_PATH=os.path.join(cls.tmp.name, "data", "test.db"),
            SPOTWEB_BASE_URL="http://127.0.0.1:9", SPOTWEB_APIKEY="x",
            SAB_BASE_URL="http://127.0.0.1:9", SAB_APIKEY="x",
        )
        import worker
        cls.worker = importlib.reload(worker)
        cls.match = staticmethod(cls.worker.candidate_matches)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_een_gedeeld_woord_is_niet_genoeg(self):
        self.assertFalse(self.match("arlidge", "laatste adem", "M.J. Arlidge & Steph Broadribb - De Laatste Steen (NL ebook)"))
        self.assertFalse(self.match("arlidge", "haar laatste adem", "M.J. Arlidge - Haar laatste fout"))

    def test_juiste_boek_matcht(self):
        self.assertTrue(self.match("arlidge", "laatste adem", "M.J. Arlidge & Alex Khan - Haar laatste adem (NL ebook)"))
        self.assertTrue(self.match("Jo Nesbø", "De Sneeuwman", "Nesbo, Jo - Harry Hole 7 - De sneeuwman"))
        self.assertTrue(self.match("Michael Berg", "Finale", "Michael Berg - Finale (2026)"))

    def test_andere_auteur_matcht_niet(self):
        self.assertFalse(self.match("arlidge", "laatste adem", "Ellen Barksdale - De laatste adem"))

    def test_lange_titel_mag_een_woord_missen(self):
        post = "Lucinda Riley - De zeven zussen 7 - De zevende zus (NL ebook)"
        self.assertFalse(self.match("Lucinda Riley", "De zevende zus het verhaal van Pa Salt", post))
        self.assertTrue(self.match("Rick Riordan", "Percy Jackson en de bliksemdief", "Rick Riordan - Percy Jackson 1 - De Bliksemdief"))
        self.assertTrue(self.match("Rick Riordan", "Percy Jackson bliksemdief olympiers", "Rick Riordan - Percy Jackson 1 - De Bliksemdief"))

    def test_reeks_ebooks_volgt_alleen_de_wekelijkse_posts(self):
        bronnen = {b["naam"]: b for b in self.worker.pakket_bronnen()}
        reeks = bronnen["E-Books"]["matches"]
        self.assertTrue(reeks("E-Books 28-012-2026"))
        self.assertTrue(reeks("E-Books 07-12-2026"))
        self.assertFalse(reeks("78 E-books van Agatha Christie"))
        self.assertFalse(reeks("Bret Easton Ellis 9 E-books EN-NL"))
        self.assertTrue(bronnen["boekenpakket"]["matches"]("Nederlandse Boekenpakket 2026 Week 52 Deel 2"))
        self.assertNotEqual(bronnen["E-Books"]["seen_key"], bronnen["boekenpakket"]["seen_key"])

    def test_nieuwe_reeks_slaat_bestaande_posts_over(self):
        w = self.worker
        w.db.init_db()
        posts = [{"guid": "g2", "title": "E-Books 28-012-2026", "url": "u2"},
                 {"guid": "g1", "title": "E-Books 21-012-2026", "url": "u1"},
                 {"guid": "x", "title": "78 E-books van Agatha Christie", "url": "ux"}]
        toegevoegd = []
        w.spotweb_releases = lambda query, limit=50: list(posts)
        w.sab_addurl = lambda url, name, category=None: toegevoegd.append(name) or True
        bron = [b for b in w.pakket_bronnen() if b["naam"] == "E-Books"][0]

        self.assertEqual(w._check_pakket_bron(bron), 0)   # eerste keer: alleen markeren
        posts.insert(0, {"guid": "g3", "title": "E-Books 04-01-2027", "url": "u3"})
        self.assertEqual(w._check_pakket_bron(bron), 1)
        self.assertEqual(toegevoegd, ["E-Books 04-01-2027"])
        self.assertEqual(w._check_pakket_bron(bron), 0)


if __name__ == "__main__":
    unittest.main()
