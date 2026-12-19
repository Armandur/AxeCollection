"""Behörighetsprov per route (säkerhetsfix F1, F1b, F2 och T3).

Provet i `RouteAccessTest` går igenom alla routes i urlpatterns och kräver att
en anonym besökare avvisas, utom för de routes som står i PUBLIC_VIEWS.
Lägger någon till en publik route eller tar bort skyddet från en vy faller
provet. Prov som skriver filer använder en egen tillfällig MEDIA_ROOT.
"""

import io
import os
import tempfile
import zipfile
from decimal import Decimal

from django.apps import apps
from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import get_resolver, reverse
from django.urls.resolvers import RoutePattern, URLPattern, URLResolver
from django.utils import timezone

from axes.models import Contact, Platform, Settings, Transaction
from axes.tests.factories import (
    make_axe,
    make_contact,
    make_manufacturer,
    make_platform,
    make_stamp,
    make_transaction,
)

# Routes som anonyma besökare ska nå. Nyckeln är "modul.vy". Allt annat
# kräver inloggning och ska ge omdirigering till /login/ eller 401/403.
PUBLIC_VIEWS = {
    # Katalogen: yxor, tillverkare, stämplar, statistik. axe_list, axe_detail
    # och statistics_dashboard döljer pris-, kontakt- och plattformsdata i vyn
    # (axes/visibility.py), se axes/tests/test_public_flags.py.
    "views_axe.axe_list",
    "views_axe.axe_detail",
    "views_axe.axe_image_detail",
    "views_axe.axe_gallery",
    "views_axe.statistics_dashboard",
    "views_manufacturer.manufacturer_list",
    "views_manufacturer.manufacturer_detail",
    "views_stamp.stamp_list",
    "views_stamp.stamp_detail",
    "views_stamp.stamp_search",
    "views_stamp.stamp_statistics",
    "views_stamp.stamp_transcriptions",
    "views_stamp.stamp_symbols_api",
    # Sökning som själv filtrerar efter publika inställningar
    "views.global_search",
    # Transaktionslistan är publik. Vyn tar själv bort priser, kontakter och
    # plattformar (och ignorerar plattforms- och kontaktfiltren) för anonyma
    # när flaggan är av, via axes/visibility.py. Route-walk fångar inte det,
    # så axes/tests/test_public_flags.py anropar routen med flaggorna av/på.
    "views_transaction.transaction_list",
    # Inloggning, utloggning och besökarkommentarer (modereras)
    "views.view",
    "views_comment.submit_axe_comment",
    "views_comment.submit_manufacturer_comment",
    "views_comment.submit_stamp_comment",
    "views_comment.submit_axe_image_comment",
    # Styrs av Settings-flaggor, se FlaggstyrdaVyerTest
    "views_contact.contact_list",
    "views_contact.contact_detail",
}

# Publika routes som med avsikt tar emot POST från anonyma. Inloggning och
# utloggning sköts av Djangos auth-vyer, kommentarerna modereras. Alla andra
# publika routes får inte skriva något vid anonym POST (TASK-4929).
PUBLIKA_POST_TILLATNA = {
    "views.view",
    "views_comment.submit_axe_comment",
    "views_comment.submit_manufacturer_comment",
    "views_comment.submit_stamp_comment",
    "views_comment.submit_axe_image_comment",
}

# Vyer som säkerhetsfixen skyddade. Provet kräver att de inte är publika.
SKYDDADE_VYER = {
    # F1
    "views_axe.delete_unlinked_image",
    "views_axe.download_unlinked_images",
    "views_axe.bulk_move_axe_images_to_unlinked",
    "views_axe.bulk_download_axe_images",
    # F1b
    "views_manufacturer.edit_manufacturer_information",
    "views_manufacturer.edit_manufacturer_name",
    "views_manufacturer.edit_manufacturer_image",
    "views_manufacturer.delete_manufacturer_image",
    "views_manufacturer.bulk_delete_manufacturer_images",
    "views_manufacturer.bulk_move_manufacturer_images_to_unlinked",
    "views_manufacturer.bulk_download_manufacturer_images",
    "views_manufacturer.add_manufacturer_image",
    "views_manufacturer.reorder_manufacturer_images",
    "views_manufacturer.edit_manufacturer_link",
    "views_manufacturer.delete_manufacturer_link",
    "views_manufacturer.add_manufacturer_link",
    "views_manufacturer.reorder_manufacturer_links",
    "views_transaction.api_transaction_update",
    "views_transaction.api_transaction_delete",
    "views_axe.delete_latest_axe",
    # F2
    "views_transaction.api_transaction_detail",
    "views.search_contacts",
    "views.search_platforms",
}


def _view_key(callback):
    return f"{callback.__module__.rsplit('.', 1)[-1]}.{callback.__name__}"


def _all_routes():
    """Ge (url-mall, vynyckel) för varje route utom adminsidorna."""

    def walk(patterns, prefix=""):
        for p in patterns:
            if not isinstance(p.pattern, RoutePattern):
                continue  # static()/media-routes, inte appens vyer
            route = prefix + str(p.pattern)
            if isinstance(p, URLResolver):
                if route.startswith("admin/"):
                    continue  # Djangos admin sköter sin egen inloggning
                yield from walk(p.url_patterns, route)
            elif isinstance(p, URLPattern):
                yield route, _view_key(p.callback)

    return list(walk(get_resolver().url_patterns))


def _concrete_url(route):
    parts = []
    for segment in route.split("/"):
        if segment.startswith("<") and segment.endswith(">"):
            converter = segment[1:-1].split(":")[0]
            parts.append("1" if converter == "int" else "x")
        else:
            parts.append(segment)
    return "/" + "/".join(parts)


def _is_rejected(response):
    if response.status_code in (401, 403):
        return True
    return response.status_code == 302 and "/login/" in response["Location"]


class RouteAccessTest(TestCase):
    def test_routes_hittades(self):
        self.assertGreater(len(_all_routes()), 100)

    def test_listorna_har_inga_gamla_namn(self):
        finns = {key for _, key in _all_routes()}
        self.assertEqual(PUBLIC_VIEWS - finns, set())
        self.assertEqual(SKYDDADE_VYER - finns, set())

    def test_skyddade_vyer_ar_inte_publika(self):
        self.assertEqual(PUBLIC_VIEWS & SKYDDADE_VYER, set())

    def test_anonyma_avvisas_pa_alla_icke_publika_routes(self):
        client = Client()
        misslyckade = []
        skyddade_testade = set()
        for route, key in _all_routes():
            if key in PUBLIC_VIEWS:
                continue
            url = _concrete_url(route)
            for metod in ("get", "post"):
                response = getattr(client, metod)(url)
                if not _is_rejected(response):
                    misslyckade.append(
                        f"{metod.upper()} {url} ({key}): {response.status_code}"
                    )
            skyddade_testade.add(key)
        self.assertEqual(misslyckade, [], "Routes som anonyma når utan inloggning")
        # Provet ska ha prövat varje vy som säkerhetsfixen skyddade
        self.assertEqual(SKYDDADE_VYER - skyddade_testade, set())


class _MediaTestCase(TestCase):
    """Ger varje prov en egen tillfällig MEDIA_ROOT."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        override = override_settings(MEDIA_ROOT=self._tmp.name)
        override.enable()
        self.addCleanup(override.disable)
        self.media = self._tmp.name
        self.user = User.objects.create_user("admin", password="pw")

    def _skriv(self, *delar, text=b"data"):
        path = os.path.join(self.media, *delar)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text)
        return path


class OkopplatBildSokvagTest(_MediaTestCase):
    """F1: filnamn måste vara rena basnamn under okopplade-bilder."""

    def setUp(self):
        super().setUp()
        self.url_delete = reverse("delete_unlinked_image")
        self.url_zip = reverse("download_unlinked_images")
        self.bild = self._skriv("unlinked_images", "axes", "ok.jpg", text=b"bild")
        self.webp = self._skriv("unlinked_images", "axes", "ok.webp", text=b"webp")
        self.utanfor = self._skriv("axe_images", "offer.jpg", text=b"offer")
        self.hemlig = self._skriv("hemlig.txt", text=b"hemlig")

    def test_anonym_kan_inte_radera(self):
        r = self.client.post(self.url_delete, {"filename": "ok.jpg", "type": "axe"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["success"], False)
        self.assertTrue(os.path.exists(self.bild))

    def test_anonym_kan_inte_ladda_ner(self):
        r = self.client.post(
            self.url_zip, {"selected_files": ["ok.jpg"], "selected_types": ["axe"]}
        )
        self.assertEqual(r.status_code, 401)

    def test_inloggad_raderar_vanlig_bild_och_webp(self):
        self.client.force_login(self.user)
        r = self.client.post(self.url_delete, {"filename": "ok.jpg", "type": "axe"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"success": True})
        self.assertFalse(os.path.exists(self.bild))
        self.assertFalse(os.path.exists(self.webp))

    def test_inloggad_kan_inte_radera_med_dotdot(self):
        self.client.force_login(self.user)
        for namn in (
            "../../axe_images/offer.jpg",
            "../ok.jpg",
            "/etc/passwd",
            self.utanfor,
            "..",
            "ok.jpg\x00.png",
            "..\\..\\offer.jpg",
        ):
            r = self.client.post(self.url_delete, {"filename": namn, "type": "axe"})
            self.assertEqual(r.status_code, 400, namn)
            self.assertEqual(r.json()["error"], "Ogiltigt filnamn")
        self.assertTrue(os.path.exists(self.utanfor))
        self.assertTrue(os.path.exists(self.bild))

    def test_symlank_ut_ur_mappen_avvisas(self):
        lank = os.path.join(self.media, "unlinked_images", "axes", "lank.jpg")
        os.symlink(self.utanfor, lank)
        self.client.force_login(self.user)
        r = self.client.post(self.url_delete, {"filename": "lank.jpg", "type": "axe"})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(self.utanfor))

    def test_nedladdning_med_dotdot_avvisas(self):
        self.client.force_login(self.user)
        r = self.client.post(
            self.url_zip,
            {
                "selected_files": ["ok.jpg", "../../hemlig.txt"],
                "selected_types": ["axe", "axe"],
            },
        )
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r["Content-Type"], "application/json")
        self.assertNotIn(b"hemlig", r.content)

    def test_nedladdning_av_giltig_fil_ger_zip(self):
        self.client.force_login(self.user)
        r = self.client.post(
            self.url_zip, {"selected_files": ["ok.jpg"], "selected_types": ["axe"]}
        )
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ["axes/ok.jpg"])

    def test_nedladdning_av_alla_hoppar_over_symlank_utanfor(self):
        lank = os.path.join(self.media, "unlinked_images", "axes", "s.txt")
        os.symlink(self.hemlig, lank)
        self.client.force_login(self.user)
        r = self.client.post(self.url_zip)
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ["axes/ok.jpg"])


class AnonymSkrivningTest(_MediaTestCase):
    """F1b: anonym POST mot varje skrivvy ändrar inget och ger 401."""

    def setUp(self):
        super().setUp()
        self.tillverkare = make_manufacturer(name="Orginal")
        self.axe = make_axe(manufacturer=self.tillverkare)
        self.transaktion = make_transaction(axe=self.axe, price=Decimal("100"))

    def _urls(self):
        pk = self.tillverkare.pk
        tpk = self.transaktion.pk
        return {
            "edit_manufacturer_information": reverse(
                "edit_manufacturer_information", args=[pk]
            ),
            "edit_manufacturer_name": reverse("edit_manufacturer_name", args=[pk]),
            "edit_manufacturer_image": reverse("edit_manufacturer_image", args=[1]),
            "delete_manufacturer_image": reverse("delete_manufacturer_image", args=[1]),
            "bulk_delete_manufacturer_images": reverse(
                "bulk_delete_manufacturer_images"
            ),
            "bulk_move_manufacturer_images_to_unlinked": reverse(
                "bulk_move_manufacturer_images_to_unlinked"
            ),
            "bulk_download_manufacturer_images": reverse(
                "bulk_download_manufacturer_images"
            ),
            "add_manufacturer_image": reverse("add_manufacturer_image"),
            "reorder_manufacturer_images": reverse("reorder_manufacturer_images"),
            "edit_manufacturer_link": reverse("edit_manufacturer_link", args=[1]),
            "delete_manufacturer_link": reverse("delete_manufacturer_link", args=[1]),
            "add_manufacturer_link": reverse("add_manufacturer_link"),
            "reorder_manufacturer_links": reverse("reorder_manufacturer_links"),
            "api_transaction_update": reverse("api_transaction_update", args=[tpk]),
            "api_transaction_delete": reverse("api_transaction_delete", args=[tpk]),
            "delete_latest_axe": reverse("delete_latest_axe"),
            "bulk_move_axe_images_to_unlinked": reverse(
                "bulk_move_axe_images_to_unlinked"
            ),
            "bulk_download_axe_images": reverse("bulk_download_axe_images"),
            "delete_unlinked_image": reverse("delete_unlinked_image"),
            "download_unlinked_images": reverse("download_unlinked_images"),
        }

    def test_anonym_post_mot_varje_skrivvy_ger_401_och_andrar_inget(self):
        urls = self._urls()
        self.assertEqual(len(urls), 20)
        for namn, url in urls.items():
            r = self.client.post(
                url,
                {
                    "name": "Hackad",
                    "price": "1",
                    "shipping_cost": "0",
                    "axe_id": self.axe.pk,
                },
            )
            self.assertEqual(r.status_code, 401, namn)
            self.assertEqual(r.json()["success"], False, namn)
        self.tillverkare.refresh_from_db()
        self.assertEqual(self.tillverkare.name, "Orginal")
        self.assertEqual(Transaction.objects.get().price, Decimal("100"))
        self.assertTrue(type(self.axe).objects.filter(pk=self.axe.pk).exists())

    def test_anonym_json_post_mot_tillverkarnamn_ger_401(self):
        r = self.client.post(
            reverse("edit_manufacturer_name", args=[self.tillverkare.pk]),
            data='{"name": "Hackad"}',
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 401)
        self.tillverkare.refresh_from_db()
        self.assertEqual(self.tillverkare.name, "Orginal")


class CsrfKravsTest(_MediaTestCase):
    """@csrf_exempt är borta: inloggad POST utan token nekas, med token går igenom."""

    def setUp(self):
        super().setUp()
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)
        self.tillverkare = make_manufacturer(name="Orginal")
        self.axe = make_axe(manufacturer=self.tillverkare)
        self.transaktion = make_transaction(axe=self.axe, price=Decimal("100"))

    def _token(self):
        self.client.get(reverse("manufacturer_detail", args=[self.tillverkare.pk]))
        return self.client.cookies["csrftoken"].value

    def test_utan_token_ger_403(self):
        mal = [
            (
                reverse("edit_manufacturer_name", args=[self.tillverkare.pk]),
                '{"name": "Nytt"}',
                "application/json",
            ),
            (
                reverse("edit_manufacturer_information", args=[self.tillverkare.pk]),
                '{"information": "x"}',
                "application/json",
            ),
            (
                reverse("api_transaction_update", args=[self.transaktion.pk]),
                {"price": "1", "shipping_cost": "0"},
                None,
            ),
            (reverse("api_transaction_delete", args=[self.transaktion.pk]), {}, None),
        ]
        for url, data, ctype in mal:
            kwargs = {"content_type": ctype} if ctype else {}
            r = self.client.post(url, data, **kwargs)
            self.assertEqual(r.status_code, 403, url)
        self.tillverkare.refresh_from_db()
        self.assertEqual(self.tillverkare.name, "Orginal")
        self.assertEqual(Transaction.objects.get().price, Decimal("100"))

    def test_med_token_i_header_fungerar_redigeringen(self):
        token = self._token()
        r = self.client.post(
            reverse("edit_manufacturer_name", args=[self.tillverkare.pk]),
            data='{"name": "Nytt namn"}',
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.tillverkare.refresh_from_db()
        self.assertEqual(self.tillverkare.name, "Nytt namn")

        r = self.client.post(
            reverse("api_transaction_update", args=[self.transaktion.pk]),
            {"price": "5", "shipping_cost": "0", "transaction_date": "2024-01-02"},
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Transaction.objects.get().price, Decimal("5"))

        r = self.client.post(
            reverse("api_transaction_delete", args=[self.transaktion.pk]),
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(Transaction.objects.exists())

    def test_mallarnas_js_skickar_token(self):
        """Mallarna skickar X-CSRFToken i de fyra anrop som förut var undantagna."""
        base = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "templates", "axes"
        )
        with open(os.path.join(base, "axe_detail.html"), encoding="utf-8") as f:
            axe_detail = f.read()
        with open(
            os.path.join(base, "manufacturer_detail.html"), encoding="utf-8"
        ) as f:
            tillverkare = f.read()
        self.assertEqual(axe_detail.count("'X-CSRFToken': '{{ csrf_token }}'"), 2)
        for url_namn in ("redigera-namn", "edit_manufacturer_information"):
            self.assertIn(url_namn, tillverkare)
        start = tillverkare.index('fetch(\'{% url "edit_manufacturer_information"')
        self.assertIn("X-CSRFToken", tillverkare[start : start + 300])
        start = tillverkare.index("'redigera-namn')")
        self.assertIn("X-CSRFToken", tillverkare[start : start + 300])


class FlaggstyrdaVyerTest(TestCase):
    """F2: kontakt-, pris- och plattformsdata för anonyma följer Settings."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pw")
        self.kontakt = make_contact(
            name="Hemlig Kontakt", email="hemlig@example.com", phone="070-1234567"
        )
        self.plattform = make_platform(name="Hemlig Plattform")
        self.axe = make_axe()
        self.transaktion = make_transaction(
            axe=self.axe,
            contact=self.kontakt,
            platform=self.plattform,
            price=Decimal("1234"),
            transaction_date=timezone.now().date(),
        )
        self.site = Settings.get_settings()

    def _flaggor(self, contacts=False, prices=True, platforms=True):
        self.site.show_contacts_public = contacts
        self.site.show_prices_public = prices
        self.site.show_platforms_public = platforms
        self.site.save()

    def test_kontaktlista_med_flagga_av_omdirigerar_anonym(self):
        self._flaggor(contacts=False)
        r = self.client.get(reverse("contact_list"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])
        self.assertNotIn(b"hemlig@example.com", r.content)

    def test_kontaktsida_med_flagga_av_omdirigerar_anonym(self):
        self._flaggor(contacts=False)
        r = self.client.get(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_kontaktlista_med_flagga_pa_visas_for_anonym(self):
        self._flaggor(contacts=True)
        r = self.client.get(reverse("contact_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Hemlig Kontakt")

    def test_kontaktsida_med_flagga_pa_visas_for_anonym(self):
        self._flaggor(contacts=True, prices=True)
        r = self.client.get(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Hemlig Kontakt")

    def test_kontaktsida_kraver_inloggning_nar_prisflaggan_ar_av(self):
        self._flaggor(contacts=True, prices=False)
        r = self.client.get(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_inloggad_ser_kontakter_oavsett_flagga(self):
        self._flaggor(contacts=False, prices=False)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("contact_list")).status_code, 200)
        r = self.client.get(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertEqual(r.status_code, 200)

    def test_transaktions_api_lacker_inte_till_anonym_med_nagon_flagga(self):
        url = reverse("api_transaction_detail", args=[self.transaktion.pk])
        for contacts in (False, True):
            for prices in (False, True):
                for platforms in (False, True):
                    self._flaggor(contacts, prices, platforms)
                    r = self.client.get(url)
                    self.assertEqual(r.status_code, 401)
                    self.assertNotIn(b"hemlig@example.com", r.content)
                    self.assertNotIn(b"1234", r.content)

    def test_transaktions_api_ger_data_till_inloggad(self):
        self._flaggor(contacts=False, prices=False, platforms=False)
        self.client.force_login(self.user)
        r = self.client.get(
            reverse("api_transaction_detail", args=[self.transaktion.pk])
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["contact_email"], "hemlig@example.com")
        self.assertEqual(r.json()["price"], 1234.0)

    def test_kontakt_och_plattformssok_kraver_inloggning(self):
        for namn in ("search_contacts", "search_platforms"):
            r = self.client.get(reverse(namn), {"q": "Hemlig"})
            self.assertEqual(r.status_code, 401, namn)
            self.assertNotIn(b"hemlig@example.com", r.content)
        self.client.force_login(self.user)
        r = self.client.get(reverse("search_contacts"), {"q": "Hemlig"})
        self.assertEqual(r.json()["results"][0]["name"], "Hemlig Kontakt")


def _radantal():
    """Antal rader per modell i appen. Frågar katalogen, ingen namnlista."""
    return {
        m.__name__: m.objects.count() for m in apps.get_app_config("axes").get_models()
    }


class PubliktPostTest(TestCase):
    """TASK-4929: anonym POST mot en publik route skriver inget i databasen."""

    def setUp(self):
        self.user = User.objects.create_user("admin", password="pw")
        # Singletonen skapas vid första läsningen, inte av POST:en
        Settings.get_settings()
        # pk 1 matchar _concrete_url, annars svarar routerna 404 före skrivlogiken
        self.tillverkare = make_manufacturer(pk=1)
        self.axe = make_axe(manufacturer=self.tillverkare, pk=1)
        make_stamp(manufacturer=self.tillverkare, pk=1)
        self.url = reverse("axe_detail", args=[self.axe.pk])
        self.post = {
            "form_id": "addTransactionForm",
            "transaction_date": "2024-05-01",
            "price": "150.00",
            "shipping_cost": "15.00",
            "comment": "Angrepp",
            "contact_name": "Angripare",
            "contact_email": "angripare@example.com",
            "platform_search": "Angriparplattform",
        }

    def test_tillatna_lista_ar_publika_routes(self):
        self.assertEqual(PUBLIKA_POST_TILLATNA - PUBLIC_VIEWS, set())

    def test_anonym_post_mot_publika_routes_skriver_inget(self):
        testade = set()
        for route, key in _all_routes():
            if key not in PUBLIC_VIEWS or key in PUBLIKA_POST_TILLATNA:
                continue
            url = _concrete_url(route)
            fore = _radantal()
            response = self.client.post(url, self.post)
            self.assertLess(response.status_code, 500, f"POST {url} ({key})")
            efter = _radantal()
            andrade = {n: (fore[n], efter[n]) for n in fore if fore[n] != efter[n]}
            self.assertEqual(andrade, {}, f"POST {url} ({key}) skrev data")
            testade.add(key)
        # axe_detail är den vy som läckte, den ska ingå i prövningen
        self.assertIn("views_axe.axe_detail", testade)

    def test_anonym_post_mot_axe_detail_omdirigerar_till_inloggning(self):
        response = self.client.post(self.url, self.post)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/"))
        self.assertEqual(Transaction.objects.count(), 0)
        self.assertEqual(Contact.objects.count(), 0)
        self.assertEqual(Platform.objects.count(), 0)

    def test_anonym_post_med_valt_kontakt_och_plattforms_id_skriver_inget(self):
        kontakt = make_contact(name="Befintlig")
        plattform = make_platform(name="Befintlig plattform")
        data = {
            **self.post,
            "selected_contact_id": kontakt.pk,
            "selected_platform_id": plattform.pk,
        }
        response = self.client.post(self.url, data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_inloggad_post_mot_axe_detail_skapar_transaktion(self):
        self.client.force_login(self.user)
        response = self.client.post(self.url, self.post)
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        transaktion = Transaction.objects.get(axe=self.axe)
        self.assertEqual(transaktion.price, Decimal("150.00"))
        self.assertEqual(transaktion.contact.name, "Angripare")
        self.assertEqual(transaktion.platform.name, "Angriparplattform")

    def test_modalen_renderas_bara_for_inloggade(self):
        anonym = self.client.get(self.url)
        self.assertEqual(anonym.status_code, 200)
        # Skriptet nämner id:na som strängar, så prova själva elementen
        self.assertNotContains(anonym, 'id="addTransactionModal"')
        self.assertNotContains(anonym, 'id="addTransactionForm"')
        self.assertNotContains(anonym, 'name="contact_name"')
        self.assertNotContains(anonym, 'name="platform_search"')
        self.client.force_login(self.user)
        inloggad = self.client.get(self.url)
        self.assertContains(inloggad, 'id="addTransactionModal"')
        self.assertContains(inloggad, 'id="addTransactionForm"')
