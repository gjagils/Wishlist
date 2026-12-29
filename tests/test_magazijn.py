"""Tests voor het magazijn: indexeren, zoeken, matchen en leveren aan Calibre."""
import importlib
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""

OPF = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    {creator}
  </metadata>
</package>"""


def make_epub(path, title, author=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    creator = f"<dc:creator>{author}</dc:creator>" if author is not None else ""
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", OPF.format(title=title, creator=creator))
    old = os.path.getmtime(path) - 3600  # niet meer 'wordt nog geschreven'
    os.utime(path, (old, old))


class MagazijnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = os.path.join(self.tmp.name, "magazijn")
        self.inbox = os.path.join(self.tmp.name, "import")
        os.makedirs(self.store)
        os.makedirs(self.inbox)
        os.environ["DB_PATH"] = os.path.join(self.tmp.name, "data", "test.db")
        os.environ["MAGAZIJN_DIR"] = self.store
        os.environ["CALIBRE_IMPORT_DIR"] = self.inbox

        import database
        import magazijn
        self.db = importlib.reload(database)
        self.magazijn = importlib.reload(magazijn)
        self.db.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, rel_path, title, author=None):
        make_epub(os.path.join(self.store, rel_path), title, author)

    def test_scan_leest_metadata_en_valt_terug_op_bestandsnaam(self):
        self.add("Week 50 Deel 1/een.epub", "Het Gouden Ei", "Tim Krabbé")
        self.add("Week 50 Deel 1/Jo Nesbø - De Sneeuwman.epub", "", "Unknown")
        with open(os.path.join(self.store, "Week 50 Deel 1", "info.nfo"), "w") as f:
            f.write("geen boek")

        result = self.magazijn.scan()

        self.assertEqual(result, {"added": 2, "removed": 0, "duplicates": 0, "total": 2})
        ei = self.magazijn.search("gouden ei")[0]
        self.assertEqual((ei["title"], ei["author"], ei["pakket"]),
                         ("Het Gouden Ei", "Tim Krabbé", "Week 50 Deel 1"))
        sneeuw = self.magazijn.search("nesbo")[0]
        self.assertEqual((sneeuw["title"], sneeuw["author"]), ("De Sneeuwman", "Jo Nesbø"))

    def test_scan_is_incrementeel_en_ruimt_verdwenen_bestanden_op(self):
        self.add("p/een.epub", "Een", "A Auteur")
        self.add("p/twee.epub", "Twee", "B Auteur")
        self.magazijn.scan()

        os.remove(os.path.join(self.store, "p", "een.epub"))
        self.add("p/drie.epub", "Drie", "C Auteur")
        result = self.magazijn.scan()

        self.assertEqual(result, {"added": 1, "removed": 1, "duplicates": 0, "total": 2})
        self.assertEqual(self.magazijn.scan(), {"added": 0, "removed": 0, "duplicates": 0, "total": 2})

    def test_scan_slaat_bestand_over_dat_nog_geschreven_wordt(self):
        self.add("p/vers.epub", "Vers", "A Auteur")
        os.utime(os.path.join(self.store, "p", "vers.epub"))  # nu

        self.assertEqual(self.magazijn.scan()["total"], 0)

    def test_scan_slaat_werkmappen_van_sabnzbd_over(self):
        self.add("Week 50/goed.epub", "Goed", "A Auteur")
        self.add("_UNPACK_Week 51/half.epub", "Half", "B Auteur")
        self.add("_FAILED_Week 52/stuk.epub", "Stuk", "C Auteur")
        self.add("@eaDir/x.epub", "Systeem", "D Auteur")

        self.assertEqual(self.magazijn.scan()["total"], 1)

    def test_find_match_is_streng(self):
        self.add("p/a.epub", "Finale", "Michael Berg")
        self.add("p/b.epub", "De grote finale van het seizoen", "Michael Berg")
        self.add("p/c.epub", "Finale", "Iemand Anders")
        self.magazijn.scan()

        match = self.magazijn.find_match("Michael berg", "Finale")
        self.assertEqual(match["path"], os.path.join("p", "a.epub"))  # minste extra woorden
        self.assertIsNone(self.magazijn.find_match("Michael Berg", "Halve finale"))
        self.assertIsNone(self.magazijn.find_match("Saskia Noort", "Finale"))
        self.assertIsNone(self.magazijn.find_match("", "Finale"))

    def test_deliver_kopieert_naar_importmap_en_laat_origineel_staan(self):
        self.add("p/a.epub", "Finale: deel 1/2", "Michael Berg")
        self.magazijn.scan()
        entry = self.magazijn.search("finale")[0]

        self.assertTrue(self.magazijn.deliver(entry))

        self.assertEqual(os.listdir(self.inbox), ["Michael Berg - Finale deel 1 2.epub"])
        self.assertTrue(os.path.isfile(os.path.join(self.store, "p", "a.epub")))
        self.assertTrue(zipfile.is_zipfile(os.path.join(self.inbox, os.listdir(self.inbox)[0])))

    def test_deliver_weigert_pad_buiten_het_magazijn(self):
        outside = os.path.join(self.tmp.name, "geheim.epub")
        make_epub(outside, "Geheim", "X")

        self.assertFalse(self.magazijn.deliver(
            {"path": os.path.join("..", "geheim.epub"), "title": "Geheim", "author": "X"}))
        self.assertEqual(os.listdir(self.inbox), [])

    def test_bestandsnaam_uit_calibre_export(self):
        pf = self.magazijn.parse_filename
        self.assertEqual(pf("1456 - Onbekend - Chimaera.epub"), ("Chimaera", "Onbekend"))
        self.assertEqual(pf("10000 - Laura Scott - Kerstgeheim - Thriller.epub"), ("Kerstgeheim - Thriller", "Laura Scott"))
        self.assertEqual(pf("1984 - George Orwell.epub"), ("George Orwell", "1984"))
        self.assertEqual(pf("Tim Krabbé - De Grot.epub"), ("De Grot", "Tim Krabbé"))

    def test_onbekende_auteur_wordt_geen_nummer(self):
        self.add("Uit Calibre/1456 - Onbekend - Chimaera.epub", "Chimaera", "Onbekend")
        self.magazijn.scan()
        entry = self.magazijn.search("chimaera")[0]
        self.assertEqual((entry["title"], entry["author"]), ("Chimaera", ""))

    def test_dubbel_boek_in_nieuw_pakket_wordt_weggegooid(self):
        self.add("Uit Calibre/701 - Dan Ames - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
        self.assertEqual(self.magazijn.scan()["added"], 1)

        self.add("E-Books 28/Ames, Dan - Jack Reacher cases 22 - Hinderlaag (2026).epub", "Hinderlaag", "Dan Ames")
        self.add("E-Books 28/Backman, Fredrik - Mijn vrienden (2026).epub", "Mijn vrienden", "Fredrik Backman")
        self.add("E-Books 28/Ander, Iemand - Hinderlaag (2026).epub", "Hinderlaag", "Iemand Ander")
        result = self.magazijn.scan()

        self.assertEqual((result["added"], result["duplicates"], result["total"]), (2, 1, 3))
        self.assertFalse(os.path.exists(os.path.join(self.store, "E-Books 28", "Ames, Dan - Jack Reacher cases 22 - Hinderlaag (2026).epub")))
        self.assertTrue(os.path.exists(os.path.join(self.store, "Uit Calibre", "701 - Dan Ames - Hinderlaag.epub")))
        self.assertTrue(os.path.exists(os.path.join(self.store, "E-Books 28", "Ander, Iemand - Hinderlaag (2026).epub")))

    def test_boek_dat_al_in_de_bibliotheek_staat_wordt_weggegooid(self):
        self.add("Pakket/McGowan, Claire - Ik weet wie je bent (2026).epub", "Ik weet wie je bent", "Claire McGowan")
        self.add("Pakket/McGowan, Claire - Ik weet het (2026).epub", "Ik weet het", "Claire McGowan")
        vragen = []

        def bibliotheek(query):
            vragen.append(query)
            return [("Ik weet wie je bent", "Claire McGowan"), ("Ik weet wie je bent", "Iemand Anders")]

        result = self.magazijn.scan(library_lookup=bibliotheek)

        self.assertEqual((result["added"], result["duplicates"]), (1, 1))
        self.assertEqual(self.magazijn.search("mcgowan")[0]["title"], "Ik weet het")

    def test_bibliotheek_onbereikbaar_gooit_niets_weg(self):
        self.add("Pakket/McGowan, Claire - Ik weet wie je bent (2026).epub", "Ik weet wie je bent", "Claire McGowan")

        def kapot(query):
            raise RuntimeError("geen verbinding")

        self.assertEqual(self.magazijn.scan(library_lookup=kapot)["added"], 1)

    def test_verplaatst_bestand_blijft_bestaan(self):
        self.add("Oud/Dan Ames - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
        self.magazijn.scan()
        os.makedirs(os.path.join(self.store, "Nieuw"))
        os.rename(os.path.join(self.store, "Oud", "Dan Ames - Hinderlaag.epub"),
                  os.path.join(self.store, "Nieuw", "Dan Ames - Hinderlaag.epub"))

        result = self.magazijn.scan()

        self.assertEqual((result["duplicates"], result["total"]), (0, 1))
        self.assertTrue(os.path.exists(os.path.join(self.store, "Nieuw", "Dan Ames - Hinderlaag.epub")))

    def test_onbekende_auteurs_zijn_geen_dubbelen(self):
        self.add("A/een.epub", "Untitled", "Onbekend")
        self.add("B/twee.epub", "Untitled", "Unknown")
        self.add("C/Verhalen - Jan Jansen.epub", "Verhalen", "Diverse auteurs")
        self.add("D/Verhalen - Piet Pieters.epub", "Verhalen", "Diverse Auteurs")

        result = self.magazijn.scan()

        self.assertEqual((result["added"], result["duplicates"]), (4, 0))

    def test_dubbelen_worden_per_bestand_bijgehouden(self):
        self.add("A/Dan Ames - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
        self.magazijn.scan()
        self.add("B/Ames, Dan - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
        self.magazijn.scan()
        self.assertEqual(self.magazijn.last_duplicates, [(os.path.join("B", "Ames, Dan - Hinderlaag.epub"), "magazijn")])

    def test_delen_van_een_reeks_zijn_geen_dubbelen(self):
        self.add("A/een.epub", "The Alpha Plague 3 (Nederlandse editie)", "Michael Robertson")
        self.add("A/twee.epub", "The Alpha Plague 8 (Nederlandse editie)", "Michael Robertson")
        self.add("A/drie.epub", "125 Coachoefeningen, deel 1", "Annelies Vermeulen")
        self.add("A/vier.epub", "125 Coachoefeningen, deel 2", "Annelies Vermeulen")
        self.add("A/vijf.epub", "Kronieken I", "Jan Jansen")
        self.add("A/zes.epub", "Kronieken V", "Jan Jansen")

        result = self.magazijn.scan()

        self.assertEqual((result["added"], result["duplicates"]), (6, 0))

    def test_ontdubbelen_uit(self):
        os.environ["MAGAZIJN_ONTDUBBELEN"] = "0"
        self.magazijn = importlib.reload(self.magazijn)
        try:
            self.add("A/Dan Ames - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
            self.add("B/Ames, Dan - Hinderlaag.epub", "Hinderlaag", "Dan Ames")
            self.assertEqual(self.magazijn.scan()["added"], 2)
        finally:
            del os.environ["MAGAZIJN_ONTDUBBELEN"]

    def test_uit_zonder_instellingen(self):
        os.environ["MAGAZIJN_DIR"] = ""
        self.magazijn = importlib.reload(self.magazijn)

        self.assertFalse(self.magazijn.is_configured())
        self.assertEqual(self.magazijn.scan(), {"added": 0, "removed": 0, "duplicates": 0, "total": 0})


if __name__ == "__main__":
    unittest.main()
