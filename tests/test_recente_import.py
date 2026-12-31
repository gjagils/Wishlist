"""Tests voor het herkennen van een net geïmporteerd boek met foute metadata."""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for key in ("SPOTWEB_BASE_URL", "SPOTWEB_APIKEY", "SAB_BASE_URL", "SAB_APIKEY"):
    os.environ.setdefault(key, "http://test" if key.endswith("URL") else "x")

import worker  # noqa: E402


def utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


class RecenteImportTest(unittest.TestCase):
    def setUp(self):
        self.sent = datetime.now().replace(microsecond=0) - timedelta(hours=1)
        self.item = {"id": 1, "author": "T.M. Payne", "title": "Een waardig einde",
                     "status": "found", "last_search": self.sent.isoformat()}

    def match(self, books, item=None, spellings=None):
        with mock.patch.object(worker.calibreweb, "get_recent_books", return_value=books), \
             mock.patch.object(worker.calibreweb, "author_spellings", return_value=spellings or {}), \
             mock.patch.object(worker.calibreweb, "update_book_author", return_value=True) as author, \
             mock.patch.object(worker.calibreweb, "update_book_title", return_value=True), \
             mock.patch.object(worker.db, "add_log"):
            return worker.match_recent_import(item or self.item), author

    def book(self, title, author, minutes=10, book_id=7):
        return {"book_id": book_id, "title": title, "author": author,
                "added": utc(self.sent + timedelta(minutes=minutes))}

    def test_auteur_krijgt_de_hoofdletters_die_calibre_al_kent(self):
        book_id, author = self.match([self.book("Een waardig einde", "Een waardig einde (2026)")],
                                     spellings={"T.M. PAYNE": 4})
        self.assertEqual(book_id, 7)
        author.assert_called_once_with(7, "T.M. PAYNE")

    def test_titel_herhaald_in_auteursveld(self):
        book_id, author = self.match([self.book("Een waardig einde", "Een waardig einde (2026)")])
        self.assertEqual(book_id, 7)
        author.assert_called_once_with(7, "T.M. Payne")

    def test_titel_in_auteursveld_ook_zonder_download(self):
        item = dict(self.item, status="pending")
        book_id, _ = self.match([self.book("De schaduwzus", "De schaduwzus", minutes=-600)],
                                dict(item, title="De schaduwzus", author="Tina N. Martin"))
        self.assertEqual(book_id, 7)

    def test_onzin_auteur_bij_boek_van_na_de_download(self):
        item = dict(self.item, title="Begraaf je verleden")
        book_id, author = self.match([self.book("Begraaf je verleden", "MISDAAD")], item)
        self.assertEqual(book_id, 7)
        author.assert_called_once_with(7, "T.M. Payne")

    def test_andere_auteur_van_voor_de_download_telt_niet(self):
        item = dict(self.item, title="Begraaf je verleden")
        book_id, author = self.match([self.book("Begraaf je verleden", "MISDAAD", minutes=-30)], item)
        self.assertIsNone(book_id)
        author.assert_not_called()

    def test_andere_auteur_telt_niet_als_er_niets_is_gedownload(self):
        item = dict(self.item, title="Begraaf je verleden", status="pending")
        book_id, _ = self.match([self.book("Begraaf je verleden", "Iemand Anders")], item)
        self.assertIsNone(book_id)

    def test_zonder_tijd_geen_gok(self):
        item = dict(self.item, title="Begraaf je verleden")
        book = dict(self.book("Begraaf je verleden", "MISDAAD"), added="")
        self.assertIsNone(self.match([book], item)[0])

    def test_langere_titel_met_echte_auteur_blijft_ongemoeid(self):
        item = dict(self.item, title="Johan Cruijff", author="Auke Kok")
        with mock.patch.object(worker.calibreweb, "get_recent_books",
                               return_value=[self.book("Johan Cruijff: mijn verhaal", "Johan Cruijff")]), \
             mock.patch.object(worker.calibreweb, "update_book_author") as author, \
             mock.patch.object(worker.calibreweb, "update_book_title") as title, \
             mock.patch.object(worker.db, "add_log"):
            self.assertIsNone(worker.match_recent_import(item))
        author.assert_not_called()
        title.assert_not_called()

    def test_andere_titel_telt_nooit(self):
        book_id, _ = self.match([self.book("Spel van vuur", "MISDAAD")])
        self.assertIsNone(book_id)


if __name__ == "__main__":
    unittest.main()
