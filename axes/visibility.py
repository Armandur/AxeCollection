"""Vad en besökare får se av kontakt-, pris- och plattformsdata.

Vyerna frågar `visible_kinds(request)` och tar bort uppgifterna ur datan som
skickas till mallen. Mallarnas `{% if %}` är kvar som andra spärr, men
uppgifterna ska inte nå mallen när flaggan är av. Inloggade ser alltid allt.
"""

from dataclasses import dataclass

from .decorators import PUBLIC_SETTING_FIELDS
from .models import Settings


@dataclass(frozen=True)
class Visible:
    contacts: bool
    prices: bool
    platforms: bool


def visible_kinds(request):
    """Ge vilka uppgiftstyper besökaren får se. Läser Settings bara för anonyma."""
    if request.user.is_authenticated:
        return Visible(contacts=True, prices=True, platforms=True)
    site_settings = Settings.get_settings()
    return Visible(
        **{
            kind: bool(getattr(site_settings, field))
            for kind, field in PUBLIC_SETTING_FIELDS.items()
        }
    )


def redact_transactions(transactions, visible):
    """Töm kontakt-, plattforms- och prisfält på transaktioner i minnet.

    Ändrar bara objekten som mallen får, aldrig databasen. Anropa efter att
    summor och filter är beräknade, eftersom prisfälten blir None.
    """
    for transaction in transactions:
        if not visible.contacts:
            transaction.contact = None
        if not visible.platforms:
            transaction.platform = None
        if not visible.prices:
            transaction.price = None
            transaction.shipping_cost = None
    return transactions
