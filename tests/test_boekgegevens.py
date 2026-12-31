"""Tests voor het opschonen van titel en auteur (voorbeelden uit de echte bibliotheek)."""
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

for key in ("SPOTWEB_BASE_URL", "SPOTWEB_APIKEY", "SAB_BASE_URL", "SAB_APIKEY"):
    os.environ.setdefault(key, "http://test" if key.endswith("URL") else "x")

import boekgegevens as bg  # noqa: E402
import magazijn  # noqa: E402
import worker  # noqa: E402

AUTHORS = [
    ("Coben, Harlan", "", "Harlan Coben"),
    ("Coben| Harlan", "", "Harlan Coben"),
    ("Jonge, Hella de", "", "Hella de Jonge"),
    ("Baantjer, A.C.", "", "A.C. Baantjer"),
    ("Kievit, C.Joh.", "", "C. Joh. Kievit"),
    ("Wallis de Vries, Mel", "", "Mel Wallis de Vries"),
    ("Oord, Steffie van den.", "", "Steffie van den Oord"),
    ("Costello, Matthew & Richards, Neil", "", "Matthew Costello & Neil Richards"),
    ("Gladwell, Malcolm.; Stoltenkamp, Marjolijn.", "", "Malcolm Gladwell & Marjolijn Stoltenkamp"),
    ("Halima Bashir, Damien Lewis", "", "Halima Bashir & Damien Lewis"),
    ("Kim Faber / Janni Pedersen", "", "Kim Faber & Janni Pedersen"),
    ("Kees van Kooten en Wim de Bie", "", "Kees van Kooten & Wim de Bie"),
    ("Keith Richards; James Fox (Contributor)", "", "Keith Richards & James Fox"),
    ("Kjell Ola Dahl/Etalagemoord", "Etalagemoord", "Kjell Ola Dahl"),
    ("Lynne HBR - 3135PS-D3 - Graham", "", "Lynne Graham"),
    ("Maria Genova 3FA818FC", "", "Maria Genova"),
    ("DAVID LAGERCRANTZ", "", "David Lagercrantz"),
    ("J.K.Rowling", "", "J.K. Rowling"),
    # Geen auteur: genre, titel of serie in het auteursveld
    ("MISDAAD", "Begraaf je verleden", ""),
    ("Roman", "Mijn vrienden", ""),
    ("De schaduwzus", "De schaduwzus", ""),
    ("Een waardig einde (2026)", "Een waardig einde", ""),
    ("[Helen Grace 13] Door het vuur (2025)", "Door het vuur", ""),
    # Blijft zoals het is
    ("T.M. Payne", "Een waardig einde", "T.M. Payne"),
    ("A.F.Th. van der Heijden", "", "A.F.Th. van der Heijden"),
    ("Youp van 't Hek", "", "Youp van 't Hek"),
    ("Kluun", "Haantjes", "Kluun"),
    ("Carry Tefsen", "Carry", "Carry Tefsen"),
    ("A.C. Baantjer en de Waal", "", "A.C. Baantjer en de Waal"),
    ("Peter Mohlin & Peter Nyström", "De juiste man", "Peter Mohlin & Peter Nyström"),
]

TITLES = [
    ("Nachtboot / druk 3", "Michael Robotham", ("Nachtboot", "", None)),
    ("Suikerdood / druk Heruitgave", "", ("Suikerdood", "", None)),
    ("Parels in het paradijs (NL, 2005)", "", ("Parels in het paradijs", "", None)),
    ("Freida McFadden_2022 - De Hulp", "Freida McFadden", ("De Hulp", "", None)),
    ("Helen Fields_Connie Woolwine 02_2023 - De Kliniek", "Helen Fields", ("De Kliniek", "Connie Woolwine", 2)),
    ("[Myron Bolitar 04] - Ontwricht", "Harlan Coben", ("Ontwricht", "Myron Bolitar", 4)),
    ("Jack Reacher [25] - De wachtpost - 2020", "Lee Child", ("De wachtpost", "Jack Reacher", 25)),
    ("(Doggerland) 05 - Valwind", "Maria Adolfsson", ("Valwind", "Doggerland", 5)),
    ("9798341545687_Dood door Jaloezie", "Jaden Skye", ("Dood door Jaloezie", "", None)),
    ("Dochters_van_de_kust", "Lynn Austin", ("Dochters van de kust", "", None)),
    ("Karin Fossum-De nacht van vier november", "Karin Fossum", ("De nacht van vier november", "", None)),
    ("Niewierra, Anya// De nomade", "Anya Niewierra", ("De nomade", "", None)),
    ("08 - De Koning", "Steven James", ("De Koning", "", 8)),
    ("zoon uit spanje", "Tessa de Loo", ("Zoon uit spanje", "", None)),
    # Blijft zoals het is
    ("59 minuten", "Holly Seddon", ("59 minuten", "", None)),
    ("9/11", "Alan Gratz", ("9/11", "", None)),
    ("4-love", "G. Huizing", ("4-love", "", None)),
    ("Rita Atria: een Siciliaanse rebel", "Rita Atria", ("Rita Atria: een Siciliaanse rebel", "", None)),
    ("De Belofte / De Laatste Dag", "", ("De Belofte / De Laatste Dag", "", None)),
    ("Witte nacht - Juncker & Kristiansen deel 6", "Kim Faber", ("Witte nacht - Juncker & Kristiansen deel 6", "", None)),
]


class OpschonenTest(unittest.TestCase):
    def test_auteurs(self):
        for author, title, expected in AUTHORS:
            with self.subTest(author=author):
                self.assertEqual(bg.clean_author(author, title), expected)

    def test_titels(self):
        for title, author, expected in TITLES:
            with self.subTest(title=title):
                self.assertEqual(bg.clean_title(title, author), expected)

    def test_nog_een_keer_opschonen_verandert_niets(self):
        for author, title, _ in AUTHORS:
            once = bg.clean_author(author, title)
            self.assertEqual(bg.clean_author(once, title), once, author)
        for title, author, _ in TITLES:
            once = bg.clean_title(title, author)[0]
            self.assertEqual(bg.clean_title(once, author)[0], once, title)

    def test_titel_en_auteur_samen(self):
        self.assertEqual(bg.clean("Levenslijn / druk 1", "Coben, H."), ("Levenslijn", "H. Coben", "", None))
        self.assertEqual(bg.clean("Begraaf je verleden", "MISDAAD"), ("Begraaf je verleden", "", "", None))


OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>%s</dc:title>
    <dc:creator>%s</dc:creator>
    <dc:language>nl</dc:language>
  </metadata>
</package>"""
CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def make_epub(path, title, author):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", OPF % (escape(title), escape(author)), compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/tekst.html", "<html><body>Hoofdstuk 1</body></html>", compress_type=zipfile.ZIP_DEFLATED)


class EpubTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.magazijn = os.path.join(self.tmp.name, "magazijn")
        self.imports = os.path.join(self.tmp.name, "import")
        os.makedirs(self.magazijn)
        os.makedirs(self.imports)
        for name, value in (("MAGAZIJN_DIR", self.magazijn), ("IMPORT_DIR", self.imports)):
            patcher = mock.patch.object(magazijn, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def epub(self, name, title, author):
        path = os.path.join(self.magazijn, name)
        make_epub(path, title, author)
        return path

    def test_beschrijving_voor_het_magazijn_is_opgeschoond(self):
        path = self.epub("x.epub", "Levenslijn / druk 1", "Coben, Harlan")
        self.assertEqual(magazijn._describe(path), ("Levenslijn", "Harlan Coben"))

    def test_auteur_uit_de_bestandsnaam_als_de_metadata_onzin_bevat(self):
        path = self.epub("T.M. Payne - Begraaf je verleden.epub", "Begraaf je verleden", "MISDAAD")
        self.assertEqual(magazijn._describe(path), ("Begraaf je verleden", "T.M. Payne"))

    def test_genre_in_bestandsnaam_wordt_geen_auteur(self):
        path = self.epub("10856 - MISDAAD - Begraaf je verleden.epub", "Begraaf je verleden", "MISDAAD")
        self.assertEqual(magazijn._describe(path), ("Begraaf je verleden", ""))

    def test_afleveren_schrijft_nette_metadata_in_de_kopie(self):
        source = self.epub("boek.epub", "Een waardig einde", "Een waardig einde (2026)")
        entry = {"path": "boek.epub", "title": "Een waardig einde", "author": "Een waardig einde (2026)"}
        self.assertTrue(magazijn.deliver(entry, author_hint="T.M. Payne"))

        delivered = [f for f in os.listdir(self.imports) if f.endswith(".epub")]
        self.assertEqual(delivered, ["T.M. Payne - Een waardig einde.epub"])
        copy = os.path.join(self.imports, delivered[0])
        self.assertEqual(magazijn.read_epub_metadata(copy), ("Een waardig einde", "T.M. Payne"))
        with zipfile.ZipFile(copy) as z:
            self.assertEqual(z.infolist()[0].filename, "mimetype")
            self.assertEqual(z.infolist()[0].compress_type, zipfile.ZIP_STORED)
            self.assertIn(b"Hoofdstuk 1", z.read("OEBPS/tekst.html"))
            self.assertIsNone(z.testzip())
        # Het origineel in het magazijn blijft ongemoeid
        self.assertEqual(magazijn.read_epub_metadata(source), ("Een waardig einde", "Een waardig einde (2026)"))

    def test_afleveren_zet_serie_en_meerdere_auteurs(self):
        self.epub("b.epub", "[Cherringham 15] Een Fatale Val", "Costello, Matthew & Richards, Neil")
        entry = {"path": "b.epub", "title": "[Cherringham 15] Een Fatale Val",
                 "author": "Costello, Matthew & Richards, Neil"}
        self.assertTrue(magazijn.deliver(entry))
        copy = os.path.join(self.imports, os.listdir(self.imports)[0])
        with zipfile.ZipFile(copy) as z:
            opf = z.read("OEBPS/content.opf").decode()
        self.assertIn(">Een Fatale Val<", opf)
        self.assertIn(">Matthew Costello<", opf)
        self.assertIn(">Neil Richards<", opf)
        self.assertIn('name="calibre:series" content="Cherringham"', opf)
        self.assertIn('name="calibre:series_index" content="15"', opf)

    def test_serie_staat_in_de_naamruimte_van_de_opf(self):
        self.epub("b.epub", "[Cherringham 15] Een Fatale Val", "Matthew Costello")
        self.assertTrue(magazijn.deliver({"path": "b.epub", "title": "[Cherringham 15] Een Fatale Val",
                                          "author": "Matthew Costello"}))
        copy = os.path.join(self.imports, os.listdir(self.imports)[0])
        with zipfile.ZipFile(copy) as z:
            opf = z.read("OEBPS/content.opf").decode()
        self.assertNotIn('xmlns=""', opf)

    def test_kapotte_opf_gaat_ongewijzigd_mee(self):
        path = os.path.join(self.magazijn, "half.epub")
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", CONTAINER)
            z.writestr("OEBPS/content.opf", "<package><metadata><dc:title>Half")
        with open(path, "rb") as f:
            original = f.read()
        self.assertTrue(magazijn.deliver({"path": "half.epub", "title": "Half", "author": "Iemand Anders"}))
        with open(os.path.join(self.imports, "Iemand Anders - Half.epub"), "rb") as f:
            self.assertEqual(f.read(), original)

    def test_dubbel_boek_met_druk_in_de_titel_wordt_herkend(self):
        index = {magazijn.title_key("Levenslijn"): [magazijn.author_keys("Harlan Coben")]}
        title, author, _, number = bg.clean("Levenslijn / druk 1", "Coben, Harlan")
        self.assertIsNone(number)
        self.assertEqual(magazijn._is_duplicate(title, author, index, None), "magazijn")

    def test_genummerde_delen_zijn_geen_dubbelen(self):
        index = {magazijn.title_key("De Koning"): [magazijn.author_keys("Steven James")]}
        title, author, _, number = bg.clean("08 - De Koning", "Steven James")
        self.assertEqual(number, 8)
        self.assertIsNone(magazijn._is_duplicate(f"{title} deel {number}", author, index, None))

    def test_kapot_bestand_gaat_ongewijzigd_mee(self):
        path = os.path.join(self.magazijn, "kapot.epub")
        with open(path, "wb") as f:
            f.write(b"geen zip")
        self.assertTrue(magazijn.deliver({"path": "kapot.epub", "title": "Kapot", "author": "Iemand Anders"}))
        with open(os.path.join(self.imports, "Iemand Anders - Kapot.epub"), "rb") as f:
            self.assertEqual(f.read(), b"geen zip")


class NaImportTest(unittest.TestCase):
    def tidy(self, current, spellings=None):
        item = {"id": 1, "title": "Levenslijn", "author": "Harlan Coben"}
        lookup = (lambda name: spellings.get(name.lower())) if spellings is not None else (lambda name: {})
        with mock.patch.object(worker.calibreweb, "book_metadata", return_value=current), \
             mock.patch.object(worker.calibreweb, "author_spellings", side_effect=lookup), \
             mock.patch.object(worker.calibreweb, "update_book_title", return_value=True) as title, \
             mock.patch.object(worker.calibreweb, "update_book_author", return_value=True) as author, \
             mock.patch.object(worker.db, "add_log"):
            worker.tidy_calibre_book(item, 42)
        return title, author

    def test_rommel_wordt_na_de_import_rechtgezet(self):
        title, author = self.tidy({"title": "Levenslijn / druk 1", "authors": "Coben, Harlan"})
        title.assert_called_once_with(42, "Levenslijn")
        author.assert_called_once_with(42, "Harlan Coben")

    def test_nette_gegevens_blijven_ongemoeid(self):
        title, author = self.tidy({"title": "Levenslijn", "authors": "Harlan Coben & Iemand Anders"})
        title.assert_not_called()
        author.assert_not_called()

    def test_onbruikbare_auteur_wordt_niet_leeggemaakt(self):
        title, author = self.tidy({"title": "Levenslijn", "authors": "MISDAAD"})
        author.assert_not_called()

    def test_bestaande_hoofdletters_van_een_auteur_winnen(self):
        # 'MacBride, Stuart' wordt 'Stuart MacBride', maar Calibre kent hem al als 'Stuart Macbride'
        title, author = self.tidy({"title": "Levenslijn", "authors": "MacBride, Stuart"},
                                  {"stuart macbride": {"Stuart Macbride": 8}})
        author.assert_called_once_with(42, "Stuart Macbride")

    def test_alleen_andere_hoofdletters_blijft_staan(self):
        title, author = self.tidy({"title": "Levenslijn", "authors": "DAVID LAGERCRANTZ"},
                                  {"david lagercrantz": {"DAVID LAGERCRANTZ": 3, "David Lagercrantz": 1}})
        author.assert_not_called()

    def test_twee_schrijfwijzen_naast_elkaar_blijft_staan(self):
        title, author = self.tidy({"title": "Levenslijn", "authors": "Lagercrantz, David"},
                                  {"david lagercrantz": {"DAVID LAGERCRANTZ": 3, "David Lagercrantz": 1}})
        author.assert_not_called()

    def test_auteur_blijft_staan_als_opzoeken_mislukt(self):
        title, author = self.tidy({"title": "Levenslijn / druk 1", "authors": "Coben, Harlan"}, {})
        title.assert_called_once_with(42, "Levenslijn")
        author.assert_not_called()

    def test_medeauteur_houdt_eigen_schrijfwijze(self):
        title, author = self.tidy({"title": "Levenslijn", "authors": "Coben, Harlan & STUART MACBRIDE"},
                                  {"harlan coben": {"Harlan Coben": 40}})
        author.assert_called_once_with(42, "Harlan Coben & STUART MACBRIDE")

    def test_onbekend_boek_doet_niets(self):
        title, author = self.tidy(None)
        title.assert_not_called()
        author.assert_not_called()


if __name__ == "__main__":
    unittest.main()
