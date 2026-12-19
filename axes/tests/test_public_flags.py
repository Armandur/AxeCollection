"""TASK-4926: pris-, kontakt- och plattformsdata till anonyma följer Settings.

Proven anropar routerna som anonym och som inloggad och söker i HELA svaret
(HTML, data-attribut, JSON i sidan, filterlistor) efter markörer som bara kan
komma från uppgifterna. Varje markör är unik för sin uppgiftstyp.
"""

import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from axes.models import AxeStamp, Settings
from axes.tests.factories import (
    make_axe,
    make_contact,
    make_manufacturer,
    make_platform,
    make_stamp,
    make_transaction,
)

# Markörerna är sökmönster. Priserna är valda så att de inte kan förekomma av
# en slump: 7313 (köp), 4242 (köpfrakt), 9871 (sälj), 1750 (säljfrakt) och
# 2558 (vinsten 9871 - 7313, som yxlistan lägger i data-order).
MARKORER = {
    "contacts": re.compile(
        r"KONTAKTSPION|ALIASSPION|kontakt@spion\.example|070-5551234"
    ),
    "platforms": re.compile(r"PLATTFORMSPION"),
    "prices": re.compile(r"7\D?313|4\D?242|9\D?871|1\D?750|2\D?558"),
}

TYPER = ("contacts", "prices", "platforms")


class PublikaFlaggorBas(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("admin", password="pw")
        self.tillverkare = make_manufacturer(name="Tillverkare Spion")
        self.kontakt = make_contact(
            name="KONTAKTSPION",
            alias="ALIASSPION",
            email="kontakt@spion.example",
            phone="070-5551234",
        )
        self.plattform = make_platform(name="PLATTFORMSPION")
        self.axe = make_axe(self.tillverkare, status="MOTTAGEN", model="Modell Spion")
        make_transaction(
            self.axe,
            type="KÖP",
            price=Decimal("7313"),
            shipping_cost=Decimal("4242"),
            contact=self.kontakt,
            platform=self.plattform,
        )
        make_transaction(
            self.axe,
            type="SÄLJ",
            price=Decimal("9871"),
            shipping_cost=Decimal("1750"),
            contact=self.kontakt,
            platform=self.plattform,
        )
        self.stampel = make_stamp(self.tillverkare)
        AxeStamp.objects.create(axe=self.axe, stamp=self.stampel)

    def satt_flaggor(self, contacts=False, prices=False, platforms=False):
        site = Settings.get_settings()
        site.show_contacts_public = contacts
        site.show_prices_public = prices
        site.show_platforms_public = platforms
        site.save()

    def hamta(self, url, inloggad=False):
        if inloggad:
            self.client.force_login(self.user)
        else:
            self.client.logout()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.content.decode("utf-8")

    def funna_typer(self, body):
        return {typ for typ, monster in MARKORER.items() if monster.search(body)}


class FyraVyerTest(PublikaFlaggorBas):
    """De fyra vyerna som uppgiften namnger."""

    def urler(self):
        return {
            "axe_detail": reverse("axe_detail", args=[self.axe.pk]),
            "statistics_dashboard": reverse("statistics_dashboard"),
            "axe_list": reverse("axe_list"),
            "transaction_list": reverse("transaction_list"),
        }

    def test_anonym_ser_ingenting_nar_alla_flaggor_ar_av(self):
        self.satt_flaggor(False, False, False)
        for namn, url in self.urler().items():
            with self.subTest(vy=namn):
                self.assertEqual(self.funna_typer(self.hamta(url)), set())

    def test_anonym_ser_bara_den_uppgiftstyp_vars_flagga_ar_pa(self):
        for typ in TYPER:
            self.satt_flaggor(**{typ: True})
            for namn, url in self.urler().items():
                with self.subTest(flagga=typ, vy=namn):
                    self.assertLessEqual(self.funna_typer(self.hamta(url)), {typ})

    def test_uppgiften_finns_i_svaret_nar_flaggan_ar_pa(self):
        forvantat = {
            "axe_detail": {"contacts", "prices", "platforms"},
            "statistics_dashboard": {"prices", "platforms"},
            "axe_list": {"prices", "platforms"},
            "transaction_list": {"contacts", "prices", "platforms"},
        }
        for typ in TYPER:
            self.satt_flaggor(**{typ: True})
            for namn, url in self.urler().items():
                with self.subTest(flagga=typ, vy=namn):
                    funna = self.funna_typer(self.hamta(url))
                    if typ in forvantat[namn]:
                        self.assertEqual(funna, {typ})

    def test_inloggad_ser_allt_oavsett_flagga(self):
        self.satt_flaggor(False, False, False)
        forvantat = {
            "axe_detail": {"contacts", "prices", "platforms"},
            "statistics_dashboard": {"contacts", "prices", "platforms"},  # topplistan
            "axe_list": {"prices", "platforms"},
            "transaction_list": {"contacts", "prices", "platforms"},
        }
        for namn, url in self.urler().items():
            with self.subTest(vy=namn):
                funna = self.funna_typer(self.hamta(url, inloggad=True))
                self.assertEqual(funna, forvantat[namn])

    def test_borttagningsrutan_finns_bara_for_inloggad(self):
        self.satt_flaggor(False, False, False)
        url = reverse("axe_detail", args=[self.axe.pk])
        self.assertNotIn("deleteAxeModal", self.hamta(url))
        self.assertIn("deleteAxeModal", self.hamta(url, inloggad=True))
        self.assertIn("KONTAKTSPION", self.hamta(url, inloggad=True))


class SidkanalerTest(PublikaFlaggorBas):
    """Filter via URL och data i sidan, inte bara synlig text."""

    def test_plattformsfiltret_i_yxlistan_ignoreras_nar_flaggan_ar_av(self):
        annan = make_axe(self.tillverkare, model="Utan plattform")
        self.satt_flaggor(platforms=False)
        url = reverse("axe_list") + f"?platform={self.plattform.pk}"
        body = self.hamta(url)
        self.assertIn(f"/yxor/{annan.pk}/", body)
        self.assertNotIn("PLATTFORMSPION", body)

    def test_plattformsfiltret_i_yxlistan_galler_nar_flaggan_ar_pa(self):
        annan = make_axe(self.tillverkare, model="Utan plattform")
        self.satt_flaggor(platforms=True)
        url = reverse("axe_list") + f"?platform={self.plattform.pk}"
        body = self.hamta(url)
        self.assertIn(f"/yxor/{self.axe.pk}/", body)
        self.assertNotIn(f"/yxor/{annan.pk}/", body)

    def test_filter_i_transaktionslistan_ignoreras_nar_flaggorna_ar_av(self):
        annan_axe = make_axe(self.tillverkare, model="Annan rad")
        make_transaction(annan_axe, price=Decimal("5"))
        self.satt_flaggor(contacts=False, platforms=False)
        for fraga in (
            f"?platform={self.plattform.pk}",
            "?contact=with_contact",
            "?contact=without_contact",
        ):
            with self.subTest(fraga=fraga):
                body = self.hamta(reverse("transaction_list") + fraga)
                self.assertIn(f"/yxor/{annan_axe.pk}/", body)
                self.assertIn(f"/yxor/{self.axe.pk}/", body)
                self.assertNotIn("Visar 1 transaktioner", body)
                self.assertNotIn("med kontakt", body)
                self.assertNotIn("utan kontakt", body)

    def test_filtrena_galler_nar_flaggorna_ar_pa(self):
        annan_axe = make_axe(self.tillverkare, model="Annan rad")
        make_transaction(annan_axe, price=Decimal("5"))
        self.satt_flaggor(contacts=True, platforms=True)
        body = self.hamta(reverse("transaction_list") + "?contact=without_contact")
        self.assertIn(f"/yxor/{annan_axe.pk}/", body)
        self.assertNotIn(f"/yxor/{self.axe.pk}/", body)

    def test_filterlistorna_i_transaktionslistan_saknas_nar_flaggorna_ar_av(self):
        self.satt_flaggor(contacts=False, platforms=False)
        body = self.hamta(reverse("transaction_list"))
        self.assertNotIn('id="platform"', body)
        self.assertNotIn('id="contact"', body)
        self.satt_flaggor(contacts=True, platforms=True)
        body = self.hamta(reverse("transaction_list"))
        self.assertIn('id="platform"', body)
        self.assertIn('id="contact"', body)

    def test_ekonomikolumnens_sorteringsvarde_ar_noll_utan_prisflagga(self):
        self.satt_flaggor(prices=False)
        body = self.hamta(reverse("axe_list"))
        self.assertIn('data-order="0"', body)
        self.assertNotRegex(body, r'data-order="2558')
        self.satt_flaggor(prices=True)
        self.assertRegex(self.hamta(reverse("axe_list")), r'data-order="2558')

    def test_statistikens_diagramdata_saknar_priser_utan_prisflagga(self):
        self.satt_flaggor(prices=False)
        body = self.hamta(reverse("statistics_dashboard"))
        self.assertNotIn("financialOverTimeChart", body)
        self.assertNotIn("Köpvärde per månad", body)
        self.satt_flaggor(prices=True)
        body = self.hamta(reverse("statistics_dashboard"))
        self.assertIn("Köpvärde per månad", body)


class AllaPubliknaVyerTest(PublikaFlaggorBas):
    """Sökning efter fler läckor: varje publik GET-route och JSON-svar."""

    def publika_urler(self):
        return [
            reverse("axe_list"),
            reverse("axe_detail", args=[self.axe.pk]),
            reverse("axe_gallery"),
            reverse("axe_gallery_detail", args=[self.axe.pk]),
            reverse("statistics_dashboard"),
            reverse("manufacturer_list"),
            reverse("manufacturer_detail", args=[self.tillverkare.pk]),
            reverse("transaction_list"),
            reverse("stamp_list"),
            reverse("stamp_detail", args=[self.stampel.pk]),
            reverse("stamp_statistics"),
            reverse("stamp_search"),
            reverse("global_search") + "?q=KONTAKTSPION",
            reverse("global_search") + "?q=PLATTFORMSPION",
            reverse("global_search") + "?q=Spion",
        ]

    def test_ingen_publik_route_lacker_nar_alla_flaggor_ar_av(self):
        self.satt_flaggor(False, False, False)
        for url in self.publika_urler():
            with self.subTest(url=url):
                self.assertEqual(self.funna_typer(self.hamta(url)), set())

    def test_ingen_publik_route_visar_andra_typer_an_flaggan_tillater(self):
        for typ in TYPER:
            self.satt_flaggor(**{typ: True})
            for url in self.publika_urler():
                with self.subTest(flagga=typ, url=url):
                    self.assertLessEqual(self.funna_typer(self.hamta(url)), {typ})

    def test_inloggad_far_sokresultat_med_kontakt_och_plattform(self):
        self.satt_flaggor(False, False, False)
        body = self.hamta(reverse("global_search") + "?q=PLATTFORMSPION", inloggad=True)
        self.assertIn("PLATTFORMSPION", body)


class KontrollenArIVynTest(PublikaFlaggorBas):
    """Datan som når mallen saknar uppgifterna, oavsett vad mallen gör."""

    def kontext(self, url, inloggad=False):
        if inloggad:
            self.client.force_login(self.user)
        else:
            self.client.logout()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.context

    def kontrollera_transaktioner(self, transaktioner, dolda):
        self.assertTrue(list(transaktioner))
        for t in transaktioner:
            self.assertEqual(t.price is None, dolda["prices"])
            self.assertEqual(t.shipping_cost is None, dolda["prices"])
            self.assertEqual(t.contact is None, dolda["contacts"])
            self.assertEqual(t.platform is None, dolda["platforms"])

    def vyer_med_transaktioner(self):
        return {
            "axe_detail": (reverse("axe_detail", args=[self.axe.pk]), "transactions"),
            "axe_gallery": (
                reverse("axe_gallery_detail", args=[self.axe.pk]),
                "transactions",
            ),
            "transaction_list": (reverse("transaction_list"), "transactions"),
            "manufacturer_detail": (
                reverse("manufacturer_detail", args=[self.tillverkare.pk]),
                "transactions",
            ),
        }

    def test_transaktionerna_i_mallens_data_ar_tomda_for_anonym(self):
        self.satt_flaggor(False, False, False)
        alla_dolda = {"prices": True, "contacts": True, "platforms": True}
        for namn, (url, nyckel) in self.vyer_med_transaktioner().items():
            with self.subTest(vy=namn):
                self.kontrollera_transaktioner(self.kontext(url)[nyckel], alla_dolda)

    def test_transaktionerna_behaller_uppgifterna_for_inloggad(self):
        self.satt_flaggor(False, False, False)
        inga_dolda = {"prices": False, "contacts": False, "platforms": False}
        for namn, (url, nyckel) in self.vyer_med_transaktioner().items():
            with self.subTest(vy=namn):
                self.kontrollera_transaktioner(
                    self.kontext(url, inloggad=True)[nyckel], inga_dolda
                )

    def test_summorna_ar_noll_for_anonym_utan_prisflagga(self):
        self.satt_flaggor(False, False, False)
        for namn in ("axe_detail", "axe_gallery"):
            url = self.vyer_med_transaktioner()[namn][0]
            ctx = self.kontext(url)
            with self.subTest(vy=namn):
                for nyckel in ("total_cost", "total_revenue", "profit_loss"):
                    self.assertEqual(ctx[nyckel], 0, nyckel)
        ctx = self.kontext(reverse("transaction_list"))
        self.assertEqual(ctx["total_buy_value"], 0)
        self.assertEqual(ctx["total_sale_value"], 0)
        ctx = self.kontext(reverse("manufacturer_detail", args=[self.tillverkare.pk]))
        for nyckel in ("total_buy_value", "total_buy_value_including_sub"):
            self.assertEqual(ctx[nyckel], 0, nyckel)
        for tillverkare in self.kontext(reverse("manufacturer_list"))["manufacturers"]:
            self.assertEqual(tillverkare.total_buy_value_incl_sub, 0)
            self.assertEqual(tillverkare.net_value_incl_sub, 0)

    def test_summorna_finns_for_inloggad_och_nar_flaggan_ar_pa(self):
        self.satt_flaggor(False, False, False)
        ctx = self.kontext(reverse("axe_gallery_detail", args=[self.axe.pk]), True)
        self.assertEqual(ctx["total_cost"], Decimal("7313"))
        self.satt_flaggor(prices=True)
        ctx = self.kontext(reverse("manufacturer_detail", args=[self.tillverkare.pk]))
        self.assertEqual(ctx["total_buy_value"], Decimal("7313"))

    def test_kontaktlistan_pa_tillverkarsidan_ar_tom_for_anonym(self):
        self.satt_flaggor(True, True, True)
        url = reverse("manufacturer_detail", args=[self.tillverkare.pk])
        self.assertEqual(self.kontext(url)["unique_contacts"], set())
        self.assertEqual(len(self.kontext(url, inloggad=True)["unique_contacts"]), 1)


class KontaktvyerBlandadeFlaggorTest(PublikaFlaggorBas):
    """Kontakter på, men priser och/eller plattformar av (TASK-4926 försök 2)."""

    def test_kontaktlistan_utan_prisflagga_har_inga_belopp_eller_ekonomikolumn(self):
        self.satt_flaggor(contacts=True, prices=False, platforms=False)
        body = self.hamta(reverse("contact_list"))
        self.assertIn("KONTAKTSPION", body)
        self.assertNotIn("Ekonomi", body)
        self.assertNotIn("prices", self.funna_typer(body))
        self.assertNotIn("2558", body)

    def test_kontaktlistan_med_prisflagga_visar_ekonomi(self):
        self.satt_flaggor(contacts=True, prices=True, platforms=False)
        body = self.hamta(reverse("contact_list"))
        self.assertIn("Ekonomi", body)
        self.assertIn("prices", self.funna_typer(body))

    def test_kontaktlistan_inloggad_ser_ekonomi_med_flaggor_av(self):
        self.satt_flaggor()
        body = self.hamta(reverse("contact_list"), inloggad=True)
        self.assertIn("Ekonomi", body)
        self.assertIn("prices", self.funna_typer(body))

    def test_kontaktdetaljen_utan_plattformsflagga_ar_lika_oavsett_plattform(self):
        self.satt_flaggor(contacts=True, prices=True, platforms=False)
        make_transaction(
            self.axe,
            type="KÖP",
            price=Decimal("100"),
            contact=self.kontakt,
            platform=None,
        )
        body = self.hamta(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertNotIn("PLATTFORMSPION", body)
        self.assertEqual(body.count("***"), 3)

    def test_kontaktdetaljen_med_plattformsflagga_visar_plattform(self):
        self.satt_flaggor(contacts=True, prices=True, platforms=True)
        body = self.hamta(reverse("contact_detail", args=[self.kontakt.pk]))
        self.assertIn("PLATTFORMSPION", body)

    def test_kontaktdetaljen_inloggad_ser_plattform_med_flaggor_av(self):
        self.satt_flaggor()
        body = self.hamta(
            reverse("contact_detail", args=[self.kontakt.pk]), inloggad=True
        )
        self.assertIn("PLATTFORMSPION", body)
