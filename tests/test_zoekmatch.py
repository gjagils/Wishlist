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
        cls.match = staticmethod(importlib.reload(worker).candidate_matches)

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


if __name__ == "__main__":
    unittest.main()
