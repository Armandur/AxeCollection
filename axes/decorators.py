"""Åtkomstkontroll för vyer: inloggning för AJAX och inställningsstyrd publik åtkomst."""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse

from .models import Settings

# Inställningar som styr om en uppgiftstyp får visas för anonyma besökare.
PUBLIC_SETTING_FIELDS = {
    "contacts": "show_contacts_public",
    "prices": "show_prices_public",
    "platforms": "show_platforms_public",
}


def ajax_login_required(view_func):
    """Kräv inloggning. Anonyma får 401 med JSON i stället för en omdirigering."""

    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse(
                {"success": False, "error": "Du måste vara inloggad."}, status=401
            )
        return view_func(request, *args, **kwargs)

    return wrapper


def public_if_enabled(*kinds):
    """Släpp igenom anonyma bara när alla angivna inställningar är på.

    `kinds` är nycklar ur PUBLIC_SETTING_FIELDS ("contacts", "prices",
    "platforms"). Inloggade kommer alltid in. Andra anonyma omdirigeras till
    inloggningen. Kontrollen läser inställningen i vyn, inte i mallen.
    """
    fields = [PUBLIC_SETTING_FIELDS[kind] for kind in kinds]

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                site_settings = Settings.get_settings()
                if not all(getattr(site_settings, field) for field in fields):
                    return redirect_to_login(request.get_full_path())
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
