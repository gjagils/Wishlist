"""Tests voor boeken uit een gedeelde Instagram-link of screenshot (model en Instagram nagebootst)."""
import importlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
CDN = "https://instagram.fams1-1.fna.fbcdn.net/v/t51/"


class FakeResponse:
    def __init__(self, status=200, text="", payload=None, headers=None, body=b""):
        self.status_code = status
        self.text = text
        self._payload = payload
        self.headers = headers or {}
        self.raw = io.BytesIO(body)
        self.raw.read = lambda n=-1, decode_content=False, _r=self.raw.read: _r(n)

    def json(self):
        if self._payload is None:
            raise ValueError("geen JSON")
        return self._payload


def reel_page(caption):
    """Embed-pagina van een reel: één omslagbeeld en is_video."""
    media = {
        "__typename": "GraphVideo", "is_video": True,
        "edge_media_to_caption": {"edges": [{"node": {"text": caption}}]},
        "display_url": CDN + "omslag.jpg",
        "display_resources": [{"config_width": 640, "src": CDN + "omslag.jpg?w=640"}],
    }
    context = json.dumps({"gql_data": {"shortcode_media": media}})
    return '<script>x({"contextJSON":' + json.dumps(context) + "})</script>"


def embed_page(caption, image_names):
    """Embed-pagina zoals Instagram die voor een carrousel geeft: JSON in een JS-string."""
    def node(name):
        return {"display_url": CDN + name + "?w=1440", "display_resources": [
            {"config_width": 1440, "src": CDN + name + "?w=1440"},
            {"config_width": 1080, "src": CDN + name + "?w=1080"},
            {"config_width": 640, "src": CDN + name + "?w=640"},
        ]}
    media = {
        "edge_media_to_caption": {"edges": [{"node": {"text": caption}}]},
        "edge_sidecar_to_children": {"edges": [{"node": node(n)} for n in image_names]},
        **node(image_names[0]),
    }
    context = json.dumps({"gql_data": {"shortcode_media": media}})
    return '<script>x({"isSidecar":true,"contextJSON":' + json.dumps(context) + "})</script>"


def model_answer(books):
    return FakeResponse(payload={"content": [
        {"type": "tool_use", "name": "boeken_melden", "input": {"boeken": books}}]})


PULIXI = {"auteur": "Piergiorgio Pulixi", "titel": "De donkere zee"}
VERMEER = {"auteur": "Suzanne Vermeer", "titel": "Zomerzon"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ.update(
            DB_PATH=os.path.join(self.tmp.name, "data", "test.db"),
            SPOTWEB_BASE_URL="http://127.0.0.1:9", SPOTWEB_APIKEY="x",
            SAB_BASE_URL="http://127.0.0.1:9", SAB_APIKEY="x",
            WEB_USERNAME="admin", MAGAZIJN_DIR="", CALIBRE_IMPORT_DIR="",
        )
        import boekherkenning
        import database
        import magazijn
        import app as app_module
        self.db = importlib.reload(database)
        self.bh = importlib.reload(boekherkenning)
        importlib.reload(magazijn)
        self.app_module = importlib.reload(app_module)
        self.db.init_db()

        self.admin = self.db.get_user("admin")
        self.db.update_user(self.admin["id"], allowed_shelves=["Gerd-Jan"])
        self.client = self.app_module.app.test_client()

        # Sleutel aan, geen netwerk en geen zoekthread
        self.patch(self.bh, "ANTHROPIC_API_KEY", "test-key")
        # alleen de naam 'threading' in app.py: de echte threads elders blijven werken
        self.threads = self.patch(self.app_module, "threading", mock.MagicMock()).Thread
        self.get = self.patch(self.bh.requests, "get", mock.MagicMock(side_effect=self.fake_get))
        self.post = self.patch(self.bh.requests, "post", mock.MagicMock(return_value=model_answer([PULIXI])))
        self.page = embed_page("Nieuwe thrillers dit voorjaar!", ["a.jpg", "b.jpg"])

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)
        return value

    def fake_get(self, url, **kwargs):
        if "/embed/captioned/" in url:
            return FakeResponse(text=self.page)
        if url.startswith(CDN):
            return FakeResponse(body=JPEG)
        raise AssertionError(f"onverwachte aanroep: {url}")

    def token(self, user=None):
        return self.db.create_api_token((user or self.admin)["id"])

    def share(self, token=None, **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return self.client.post("/api/wishlist/from-share", headers=headers, **kwargs)

    def wishes(self):
        return self.db.get_wishlist_items()


class LinkParsingTest(Base):
    def test_gewone_links_geven_de_code_van_de_post(self):
        for link in (
            "https://www.instagram.com/p/Df4uUvKCF2H/?jplx=MTI3",
            "https://www.instagram.com/reel/Df4uUvKCF2H/?knvt=abc",
            "https://instagram.com/awbrunathrillers/p/Df4uUvKCF2H/",
            "Kijk deze post https://www.instagram.com/reels/Df4uUvKCF2H/ van A.W. Bruna",
        ):
            self.assertEqual(self.bh.find_shortcode(link), "Df4uUvKCF2H", link)
        self.get.assert_not_called()

    def test_andere_sites_worden_geweigerd(self):
        for link in (
            "https://example.com/p/Df4uUvKCF2H/",
            "https://www.instagram.com.evil.example/p/Df4uUvKCF2H/",
            "http://192.168.1.1/p/Df4uUvKCF2H/",
            "https://www.instagram.com/awbrunathrillers/",
            "geen link",
        ):
            with self.assertRaises(self.bh.HerkenFout) as ctx:
                self.bh.find_shortcode(link)
            self.assertEqual(ctx.exception.status, 400, link)
        self.get.assert_not_called()

    def test_deellink_wordt_gevolgd_zolang_hij_bij_instagram_blijft(self):
        self.get.side_effect = lambda url, **kw: FakeResponse(
            status=302, headers={"Location": "https://www.instagram.com/reel/Df4uUvKCF2H/?x=1"})
        self.assertEqual(self.bh.find_shortcode("https://www.instagram.com/share/reel/BAbc123xyz"), "Df4uUvKCF2H")
        self.assertFalse(self.get.call_args.kwargs["allow_redirects"])

        self.get.side_effect = lambda url, **kw: FakeResponse(
            status=302, headers={"Location": "http://192.168.1.1/p/Df4uUvKCF2H/"})
        with self.assertRaises(self.bh.HerkenFout):
            self.bh.find_shortcode("https://www.instagram.com/share/reel/BAbc123xyz")

    def test_carrousel_geeft_bijschrift_en_alle_dias_in_leesbare_breedte(self):
        caption, urls = self.bh.parse_embed(self.page)
        self.assertEqual(caption, "Nieuwe thrillers dit voorjaar!")
        self.assertEqual(urls, [CDN + "a.jpg?w=1080", CDN + "b.jpg?w=1080"])

    def test_enkele_foto_zonder_json_valt_terug_op_de_html(self):
        page = ('<img class="EmbeddedMediaImage" alt="x" src="' + CDN + 'c.jpg?a=1&amp;b=2">'
                '<div class="Caption"><a>bruna</a>Lees <b>De donkere zee</b>!<div class="CaptionComments">')
        caption, urls = self.bh.parse_embed(page)
        self.assertIn("De donkere zee", caption)
        self.assertEqual(urls, [CDN + "c.jpg?a=1&b=2"])

    def test_afbeelding_buiten_het_instagram_cdn_wordt_niet_opgehaald(self):
        for url in ("https://example.com/a.jpg", "http://192.168.1.1/a.jpg",
                    "http://instagram.fams1-1.fna.fbcdn.net/a.jpg", "https://fbcdn.net.evil.example/a.jpg"):
            self.assertIsNone(self.bh._download_post_image(url), url)
        self.get.assert_not_called()


class ReelTest(Base):
    LINK = "https://www.instagram.com/reel/Dhh7MEFIKrq/?knvt=abc"

    def setUp(self):
        super().setUp()
        self.page = reel_page("Welke van deze zes ga jij lezen?")
        self.frames = self.patch(self.bh, "video_frames", mock.MagicMock(
            return_value=[(JPEG, "image/jpeg")] * 3))

    def test_reel_stuurt_omslag_en_beelden_uit_de_video_naar_het_model(self):
        self.bh.books_from_link(self.LINK)
        self.frames.assert_called_once_with("Dhh7MEFIKrq")
        content = self.post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertEqual([part["type"] for part in content], ["image"] * 4 + ["text", "text"])

    def test_zonder_video_blijft_het_bij_omslag_en_bijschrift(self):
        self.frames.return_value = []
        post = self.bh.fetch_post(self.LINK)
        self.assertEqual(len(post["images"]), 1)
        self.assertTrue(post["video"])

    def test_foto_of_carrousel_haalt_geen_video_op(self):
        self.page = embed_page("Nieuwe thrillers", ["a.jpg", "b.jpg"])
        self.bh.fetch_post("https://www.instagram.com/p/Df4uUvKCF2H/")
        self.frames.assert_not_called()

    def test_beelden_worden_gelijkmatig_over_de_video_gekozen(self):
        self.assertEqual(self.bh.spread(list(range(5)), 40), [0, 1, 2, 3, 4])
        chosen = self.bh.spread(list(range(360)), 40)
        self.assertEqual(len(chosen), 40)
        self.assertEqual(chosen, sorted(set(chosen)))
        self.assertLess(chosen[0], 9)
        self.assertGreater(chosen[-1], 350)


class VideoFramesTest(Base):
    """De echte video_frames, met yt-dlp en ffmpeg nagebootst."""

    def fake_ydl(self, fail=False):
        test = self

        class FakeYDL:
            def __init__(self, options):
                test.options = options

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download):
                test.video_url = url
                if fail:
                    raise RuntimeError("login required")
                with open(test.options["outtmpl"].replace("%(ext)s", "mp4"), "wb") as handle:
                    handle.write(b"video")

        return mock.MagicMock(YoutubeDL=FakeYDL)

    def fake_ffmpeg(self, count):
        def run(command, **kwargs):
            self.command = command
            pattern = command[-1]
            for i in range(count):
                with open(pattern % (i + 1), "wb") as handle:
                    handle.write(JPEG)
        return run

    def test_video_wordt_opgehaald_en_in_beelden_geknipt(self):
        self.patch(self.bh.subprocess, "run", self.fake_ffmpeg(100))
        with mock.patch.dict(sys.modules, {"yt_dlp": self.fake_ydl()}):
            frames = self.bh.video_frames("Dhh7MEFIKrq")
        self.assertEqual(len(frames), self.bh.MAX_FRAMES)
        self.assertEqual(frames[0], (JPEG, "image/jpeg"))
        self.assertEqual(self.video_url, "https://www.instagram.com/reel/Dhh7MEFIKrq/")
        self.assertEqual(self.command[0], "ffmpeg")
        self.assertFalse(os.path.exists(os.path.dirname(self.command[-1])))  # tijdelijke map is opgeruimd

    def test_mislukt_ophalen_of_ontbrekende_ffmpeg_geeft_geen_beelden(self):
        with mock.patch.dict(sys.modules, {"yt_dlp": self.fake_ydl(fail=True)}):
            self.assertEqual(self.bh.video_frames("Dhh7MEFIKrq"), [])
        self.patch(self.bh.subprocess, "run", mock.MagicMock(side_effect=FileNotFoundError("ffmpeg")))
        with mock.patch.dict(sys.modules, {"yt_dlp": self.fake_ydl()}):
            self.assertEqual(self.bh.video_frames("Dhh7MEFIKrq"), [])
        with mock.patch.dict(sys.modules, {"yt_dlp": None}):  # pakket niet geïnstalleerd
            self.assertEqual(self.bh.video_frames("Dhh7MEFIKrq"), [])


class RecognizeTest(Base):
    def test_beelden_en_bijschrift_gaan_naar_het_model(self):
        books = self.bh.books_from_link("https://www.instagram.com/p/Df4uUvKCF2H/")
        self.assertEqual(books, [{"author": "Piergiorgio Pulixi", "title": "De donkere zee"}])
        body = self.post.call_args.kwargs["json"]
        kinds = [part["type"] for part in body["messages"][0]["content"]]
        self.assertEqual(kinds, ["image", "image", "text", "text"])
        self.assertIn("Nieuwe thrillers", body["messages"][0]["content"][2]["text"])
        self.assertEqual(body["tool_choice"], {"type": "tool", "name": "boeken_melden"})
        self.assertEqual(self.post.call_args.kwargs["headers"]["x-api-key"], "test-key")

    def test_lege_pagina_wordt_met_een_andere_clientnaam_opnieuw_geprobeerd(self):
        agents = []

        def get(url, **kwargs):
            if "/embed/captioned/" in url:
                agents.append(kwargs["headers"]["User-Agent"])
                return FakeResponse(text=self.page if len(agents) > 1 else "<html>alleen script</html>")
            return FakeResponse(body=JPEG)

        self.get.side_effect = get
        post = self.bh.fetch_post("https://www.instagram.com/p/Df4uUvKCF2H/")
        self.assertEqual(len(post["images"]), 2)
        self.assertEqual(agents, list(self.bh.USER_AGENTS))

    def test_beelden_boven_het_totaalbudget_gaan_niet_mee(self):
        self.patch(self.bh, "MAX_TOTAL_BYTES", len(JPEG) * 2)
        self.bh.recognize([(JPEG, "image/jpeg")] * 5, "bijschrift")
        content = self.post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertEqual([part["type"] for part in content], ["image", "image", "text", "text"])

    def test_rommel_van_het_model_levert_geen_boeken_op(self):
        for payload in (
            {"content": [{"type": "text", "text": "Ik zie geen boeken."}]},
            {"content": [{"type": "tool_use", "input": {"boeken": "De donkere zee"}}]},
            {"content": [{"type": "tool_use", "input": {"boeken": [
                {"auteur": "", "titel": "Zonder auteur"}, {"titel": 5}, "tekst", None]}}]},
            {"content": [{"type": "tool_use", "input": None}]},
            {},
        ):
            self.post.return_value = FakeResponse(payload=payload)
            self.assertEqual(self.bh.recognize([(JPEG, "image/jpeg")]), [], payload)
        self.post.return_value = FakeResponse(text="<html>geen json</html>")
        self.assertEqual(self.bh.recognize([(JPEG, "image/jpeg")]), [])

    def test_boek_met_twee_auteurs_wordt_een_boek(self):
        # zo meldde het model de reel van de Maand van de Scandinavische Thriller
        self.post.return_value = model_answer([
            {"auteur": "Elsa Swärd", "titel": "Roofzucht"},
            {"auteur": "Cornelia Swärd", "titel": "Roofzucht"},
            {"auteur": "Jørn Lier Horst", "titel": "De man in het raam"},
            {"auteur": "Jon-Erik Fjell", "titel": "De Man in het Raam"},
            {"auteur": "Lena Sundström en Jens Mikkelsen", "titel": "Verstoten"},
            {"auteur": "Jens Mikkelsen", "titel": "Verstoten"},
            {"auteur": "Ragnar Jónasson", "titel": "De mist"},
        ])
        self.assertEqual(self.bh.recognize([(JPEG, "image/jpeg")]), [
            {"author": "Elsa Swärd & Cornelia Swärd", "title": "Roofzucht"},
            {"author": "Jørn Lier Horst & Jon-Erik Fjell", "title": "De man in het raam"},
            {"author": "Lena Sundström & Jens Mikkelsen", "title": "Verstoten"},
            {"author": "Ragnar Jónasson", "title": "De mist"},
        ])

    def test_dubbele_boeken_en_witruimte_worden_opgeschoond(self):
        self.post.return_value = model_answer([
            {"auteur": "  Piergiorgio   Pulixi ", "titel": "De donkere zee"},
            {"auteur": "piergiorgio pulixi", "titel": "DE DONKERE ZEE"},
            VERMEER,
        ])
        self.assertEqual(self.bh.recognize([(JPEG, "image/jpeg")]), [
            {"author": "Piergiorgio Pulixi", "title": "De donkere zee"},
            {"author": "Suzanne Vermeer", "title": "Zomerzon"},
        ])

    def test_fout_van_het_model_geeft_een_nette_melding(self):
        self.post.return_value = FakeResponse(status=529, text="overloaded")
        with self.assertRaises(self.bh.HerkenFout):
            self.bh.recognize([(JPEG, "image/jpeg")])
        self.post.side_effect = self.bh.requests.Timeout()
        with self.assertRaises(self.bh.HerkenFout):
            self.bh.recognize([(JPEG, "image/jpeg")])


class EndpointTest(Base):
    LINK = {"url": "https://www.instagram.com/p/Df4uUvKCF2H/?jplx=MTI3"}

    def test_zonder_sleutel_staat_de_functie_uit(self):
        self.patch(self.bh, "ANTHROPIC_API_KEY", "")
        resp = self.share(self.token(), data=self.LINK)
        self.assertEqual(resp.status_code, 503)
        self.post.assert_not_called()

    def test_zonder_of_met_verkeerd_token_geen_toegang(self):
        self.token()
        self.assertEqual(self.share(data=self.LINK).status_code, 401)
        self.assertEqual(self.share("wl_verkeerd", data=self.LINK).status_code, 401)
        self.assertEqual(self.share("", data=self.LINK).status_code, 401)
        self.post.assert_not_called()

    def test_gewone_gebruiker_mag_dit_niet(self):
        user_id = self.db.create_user("kind", role="user")
        resp = self.share(self.token({"id": user_id}), data=self.LINK)
        self.assertEqual(resp.status_code, 403)
        self.post.assert_not_called()

    def test_eerste_aanroep_geeft_voorstellen_en_voegt_niets_toe(self):
        self.post.return_value = model_answer([PULIXI, VERMEER])
        resp = self.share(self.token(), data=self.LINK)
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["labels"], ["Piergiorgio Pulixi - De donkere zee", "Suzanne Vermeer - Zomerzon"])
        self.assertEqual([b["in_magazijn"] for b in data["books"]], [False, False])
        self.assertEqual(data["added"], [])
        self.assertEqual(self.wishes(), [])
        self.threads.assert_not_called()

    def test_tweede_aanroep_voegt_de_gekozen_boeken_toe_voor_de_tokengebruiker(self):
        resp = self.share(self.token(), data={
            "chosen": "Piergiorgio Pulixi - De donkere zee\nSuzanne Vermeer - Zomerzon - deel 2"})
        self.assertEqual(resp.status_code, 201)
        self.post.assert_not_called()
        items = {i["title"]: i for i in self.wishes()}
        self.assertEqual(set(items), {"De donkere zee", "Zomerzon - deel 2"})
        item = items["De donkere zee"]
        self.assertEqual((item["author"], item["user_id"], item["shelf_name"], item["added_via"]),
                         ("Piergiorgio Pulixi", self.admin["id"], None, "instagram"))
        self.assertEqual(self.threads.call_count, 2)  # voor elk boek start het zoeken

    SHELVES = ["Kobo Caroline (Openbaar)", "Kobo GJ (Openbaar)", "Kobo van Marijke (Openbaar)"]

    def test_opdracht_kan_een_plank_meesturen_ook_met_een_korte_naam(self):
        self.db.update_user(self.admin["id"], allowed_shelves=self.SHELVES)
        token = self.token()
        for given, title in (("Kobo GJ (Openbaar)", "Zomerzon"), ("Kobo GJ", "Winternacht"), ("gj", "Lentebloesem")):
            resp = self.share(token, data={"chosen": f"Suzanne Vermeer - {title}", "shelf_name": given})
            self.assertEqual(resp.status_code, 201, given)
        self.assertEqual({w["shelf_name"] for w in self.wishes()}, {"Kobo GJ (Openbaar)"})

    def test_opdracht_met_geen_plank_of_onbekende_plank(self):
        self.db.update_user(self.admin["id"], allowed_shelves=self.SHELVES)
        token = self.token()
        self.share(token, data={"chosen": "Suzanne Vermeer - Zomerzon", "shelf_name": "Geen plank"})
        self.assertIsNone(self.wishes()[0]["shelf_name"])
        resp = self.share(token, data={"chosen": "Suzanne Vermeer - Winternacht", "shelf_name": "Kobo Piet"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Kobo Piet", resp.get_json()["message"])
        # 'Kobo' alleen past op meer dan één plank
        self.assertEqual(self.share(token, data={"chosen": "Suzanne Vermeer - Winternacht",
                                                 "shelf_name": "Kobo"}).status_code, 400)
        self.assertEqual(len(self.wishes()), 1)

    def test_boek_met_andere_schrijfwijze_van_de_auteurs_staat_er_al_op(self):
        self.db.add_wishlist_item("Lena Sundström", "Verstoten")
        self.post.return_value = model_answer([
            {"auteur": "Lena Sundstrom & Jens Mikkelsen", "titel": "Verstoten!"}, VERMEER])
        data = self.share(self.token(), data=self.LINK).get_json()
        self.assertEqual([b["on_wishlist"] for b in data["books"]], [True, False])
        # zelfde titel van een heel andere auteur is een ander boek
        self.assertIsNone(self.db.find_wishlist_item("Karin Slaughter", "Verstoten"))

    def test_pagina_stuurt_gekozen_boeken_als_json_met_sessie(self):
        with self.client.session_transaction() as session:
            session["username"] = "admin"
        resp = self.client.post("/api/wishlist/from-share", json={
            "books": [{"author": "Suzanne Vermeer", "title": "Zomerzon"}], "shelf_name": "Thrillers"})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(self.wishes()[0]["shelf_name"], "Thrillers")

    def test_confirm_voegt_direct_toe_bij_precies_een_boek(self):
        resp = self.share(self.token(), data={**self.LINK, "confirm": "1"})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.get_json()["added"], ["Piergiorgio Pulixi - De donkere zee"])
        self.assertEqual(len(self.wishes()), 1)

    def test_confirm_bij_meerdere_boeken_vraagt_eerst_om_een_keuze(self):
        self.post.return_value = model_answer([PULIXI, VERMEER])
        resp = self.share(self.token(), data={**self.LINK, "confirm": "1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.get_json()["labels"]), 2)
        self.assertEqual(self.wishes(), [])

    def test_boek_dat_er_al_op_staat_wordt_niet_nog_eens_toegevoegd(self):
        self.db.add_wishlist_item("Piergiorgio Pulixi", "De Donkere Zee")
        data = self.share(self.token(), data={**self.LINK, "confirm": "1"}).get_json()
        self.assertTrue(data["books"][0]["on_wishlist"])
        self.assertEqual(data["labels"], [])
        resp = self.share(self.token(), data={"chosen": "piergiorgio pulixi - de donkere zee"})
        self.assertEqual(resp.get_json()["skipped"], ["piergiorgio pulixi - de donkere zee"])
        self.assertEqual(len(self.wishes()), 1)

    def test_magazijn_wordt_gemeld_bij_het_voorstel(self):
        import magazijn
        self.patch(magazijn, "is_configured", lambda: True)
        find = self.patch(magazijn, "find_match", mock.MagicMock(return_value={"id": 7, "path": "x.epub"}))
        data = self.share(self.token(), data=self.LINK).get_json()
        self.assertTrue(data["books"][0]["in_magazijn"])
        find.assert_called_once_with("Piergiorgio Pulixi", "De donkere zee")

    def test_screenshot_gaat_als_afbeelding_naar_het_model(self):
        resp = self.share(self.token(), data={"image": (io.BytesIO(JPEG), "screenshot.jpg")},
                          content_type="multipart/form-data")
        self.assertEqual(resp.get_json()["labels"], ["Piergiorgio Pulixi - De donkere zee"])
        self.get.assert_not_called()
        content = self.post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertEqual(content[0]["source"]["media_type"], "image/jpeg")

    def test_geen_afbeelding_of_te_groot_wordt_geweigerd(self):
        resp = self.share(self.token(), data={"image": (io.BytesIO(b"<html>"), "x.jpg")},
                          content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 400)
        big = JPEG + b"0" * self.bh.MAX_IMAGE_BYTES
        resp = self.share(self.token(), data={"image": (io.BytesIO(big), "x.jpg")},
                          content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 413)
        self.post.assert_not_called()

    def test_foute_link_of_onleesbare_post_geeft_een_melding(self):
        resp = self.share(self.token(), data={"url": "https://example.com/p/Df4uUvKCF2H/"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.share(self.token(), data={}).status_code, 400)

        self.page = "<html>Log in om verder te gaan</html>"
        resp = self.share(self.token(), data=self.LINK)
        self.assertEqual(resp.status_code, 502)
        self.assertIn("screenshot", resp.get_json()["message"])
        self.post.assert_not_called()

    def test_niets_herkend_wijst_op_de_screenshot(self):
        self.post.return_value = model_answer([])
        data = self.share(self.token(), data=self.LINK).get_json()
        self.assertEqual(data["books"], [])
        self.assertIn("screenshot", data["message"])

    def test_te_veel_herkenningen_per_uur_wordt_afgeremd(self):
        self.patch(self.app_module, "SHARE_MAX_PER_HOUR", 2)
        token = self.token()
        codes = [self.share(token, data=self.LINK).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.assertEqual(self.post.call_count, 2)


class StandaardPlankTest(Base):
    """Zonder gekozen plank raadt Wishlist er geen als de gebruiker er meer heeft."""

    def add(self, **body):
        with self.client.session_transaction() as session:
            session["username"] = self.admin["username"]
        return self.client.post("/api/wishlist", json=body)

    def magazijn_book(self):
        entry = {"id": 7, "title": "Moord op de informateur", "author": "Charl Schwietert", "path": "x.epub"}
        self.patch(self.db, "magazijn_get", lambda i: entry)
        import magazijn
        self.patch(magazijn, "is_configured", lambda: True)

    def test_magazijn_aanvraag_van_beheerder_met_veel_planken_krijgt_geen_plank(self):
        self.db.update_user(self.admin["id"], allowed_shelves=["Kobo Caroline", "Kobo GJ"])
        self.magazijn_book()
        self.assertEqual(self.add(magazijn_id=7).status_code, 201)
        self.assertIsNone(self.wishes()[0]["shelf_name"])

    def test_magazijn_aanvraag_met_een_plank_krijgt_die_plank(self):
        self.db.update_user(self.admin["id"], allowed_shelves=["Kobo GJ"])
        self.magazijn_book()
        self.add(magazijn_id=7)
        self.assertEqual(self.wishes()[0]["shelf_name"], "Kobo GJ")

    def test_gekozen_plank_blijft_staan(self):
        self.db.update_user(self.admin["id"], allowed_shelves=["Kobo Caroline", "Kobo GJ"])
        self.magazijn_book()
        self.add(magazijn_id=7, shelf_name="Kobo GJ")
        self.assertEqual(self.wishes()[0]["shelf_name"], "Kobo GJ")

    def test_namens_gebruiker_met_een_plank(self):
        other = self.db.create_user("marij", role="user", allowed_shelves=["Kobo van Marijke"])
        self.add(author="Kim Faber", title="Witte nacht", on_behalf_of=other)
        item = self.wishes()[0]
        self.assertEqual((item["user_id"], item["shelf_name"]), (other, "Kobo van Marijke"))


class TokenTest(Base):
    def login(self, username):
        with self.client.session_transaction() as session:
            session["username"] = username

    def test_token_maken_tonen_en_intrekken(self):
        self.login("admin")
        self.assertFalse(self.client.get("/api/me/token").get_json()["has_token"])
        token = self.client.post("/api/me/token").get_json()["token"]
        self.assertTrue(self.client.get("/api/me/token").get_json()["has_token"])
        self.assertEqual(self.db.get_user_by_api_token(token)["username"], "admin")
        self.assertNotIn(token, json.dumps(self.db.get_user("admin")))  # alleen de hash is bewaard

        newer = self.client.post("/api/me/token").get_json()["token"]
        self.assertIsNone(self.db.get_user_by_api_token(token))  # het oude token vervalt
        self.client.delete("/api/me/token")
        self.assertIsNone(self.db.get_user_by_api_token(newer))

    def test_alleen_de_beheerder_kan_een_token_maken(self):
        self.db.create_user("kind", role="user")
        self.login("kind")
        self.assertEqual(self.client.post("/api/me/token").status_code, 403)
        self.assertFalse(self.client.get("/api/me").get_json()["share_enabled"])
        self.login("admin")
        self.assertTrue(self.client.get("/api/me").get_json()["share_enabled"])

    def test_hash_gaat_niet_naar_de_beheerpagina(self):
        self.login("admin")
        self.client.post("/api/me/token")
        users = self.client.get("/api/admin/users").get_json()["users"]
        self.assertTrue(users)
        self.assertTrue(all("api_token_hash" not in u for u in users))


class MailTest(Base):
    LINK = "Kijk deze post https://www.instagram.com/p/Df4uUvKCF2H/?igsh=abc"

    def setUp(self):
        super().setUp()
        import email_monitor
        self.em = importlib.reload(email_monitor)
        self.db.update_user(self.admin["id"], email="Beheer@Example.com")
        self.sent = self.patch(self.em.email_sender, "send_notification", mock.MagicMock())
        self.calibre = self.patch(self.em.worker, "check_item_in_calibre", mock.MagicMock(return_value=False))
        self.post.return_value = model_answer([PULIXI, VERMEER])

    def handle(self, body, sender="beheer@example.com", subject=""):
        return self.em.handle_instagram_mail(subject, body, f"Iemand <{sender}>", sender)

    def test_plank_in_onderwerp_of_tekst_van_de_mail(self):
        shelves = ["Kobo Caroline (Openbaar)", "Kobo GJ (Openbaar)"]
        self.db.update_user(self.admin["id"], allowed_shelves=shelves)
        self.handle(self.LINK, subject="Kobo GJ")
        self.assertEqual({w["shelf_name"] for w in self.wishes()}, {"Kobo GJ (Openbaar)"})
        self.assertIn("op plank Kobo GJ (Openbaar)", self.sent.call_args.args[2])
        import textmatch
        self.assertEqual(textmatch.shelf_in_text("plank: gj\n" + self.LINK, shelves), "Kobo GJ (Openbaar)")
        self.assertEqual(textmatch.shelf_in_text("Fwd: voor caroline\nPlank caroline", shelves), "Kobo Caroline (Openbaar)")
        self.assertIsNone(textmatch.shelf_in_text("Test 2\n" + self.LINK, shelves))
        self.assertIsNone(textmatch.shelf_in_text("mijn kobo is stuk", shelves))

    def test_link_van_de_beheerder_zet_alle_boeken_erop_met_een_antwoordmail(self):
        self.db.add_wishlist_item("Suzanne Vermeer", "Zomerzon")
        self.assertEqual(self.handle(self.LINK), 1)
        item = [i for i in self.wishes() if i["title"] == "De donkere zee"][0]
        self.assertEqual((item["user_id"], item["shelf_name"], item["added_via"]),
                         (self.admin["id"], None, "instagram"))
        self.sent.assert_called_once()
        to, subject, body = self.sent.call_args.args
        self.assertEqual(to, ["beheer@example.com"])
        self.assertIn("1 boek toegevoegd", subject)
        self.assertIn("- Piergiorgio Pulixi - De donkere zee", body)
        self.assertIn("Stond al op je wishlist:\n- Suzanne Vermeer - Zomerzon", body)
        self.calibre.assert_called_once()

    def test_andere_afzender_wordt_niet_uitgelezen(self):
        self.db.create_user("kind", email="kind@example.com", role="user")
        for sender in ("kind@example.com", "vreemde@example.com"):
            self.assertIsNone(self.handle(self.LINK, sender=sender))
        self.get.assert_not_called()
        self.post.assert_not_called()
        self.assertEqual(self.wishes(), [])

    def test_beheerder_hoeft_niet_in_de_lijst_met_toegestane_afzenders(self):
        self.db.set_setting("email_allowed_senders", "iemand-anders@example.com")
        self.assertEqual(self.handle(self.LINK), 2)

    def test_gewone_aanvraag_of_ontbrekende_sleutel_gaat_de_oude_weg(self):
        self.assertIsNone(self.handle("Donna Tartt - De verborgen geschiedenis"))
        self.assertIsNone(self.handle("https://www.instagram.com/awbrunathrillers/"))
        self.patch(self.bh, "ANTHROPIC_API_KEY", "")
        self.assertIsNone(self.handle(self.LINK))
        self.get.assert_not_called()

    def test_niets_herkend_of_post_onleesbaar_geeft_een_antwoordmail(self):
        self.post.return_value = model_answer([])
        self.assertEqual(self.handle(self.LINK), 0)
        self.assertIn("Geen boek herkend", self.sent.call_args.args[1])

        self.page = "<html>Log in</html>"
        self.assertEqual(self.handle(self.LINK), 0)
        self.assertIn("niet gelezen", self.sent.call_args.args[1])
        self.assertEqual(self.wishes(), [])


if __name__ == "__main__":
    unittest.main()
