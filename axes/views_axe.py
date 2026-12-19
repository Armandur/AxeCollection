from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from .decorators import ajax_login_required
from .visibility import redact_transactions, visible_kinds
from .models import (
    Axe,
    AxeImage,
    Measurement,
    NextAxeID,
    MeasurementTemplate,
    Transaction,
    Contact,
    Platform,
    Manufacturer,
    ManufacturerImage,
    ManufacturerLink,
    MeasurementType,
    MeasurementTemplateItem,
    Stamp,
    StampTranscription,
    StampTag,
    StampImage,
    AxeStamp,
    StampVariant,
    StampUncertaintyGroup,
)
from .forms import AxeForm, MeasurementForm, TransactionForm
from .services.comments import build_comment_tree
from .utils.safe_paths import resolve_file_in_dir
from django.db.models import Sum, Count, Max
from django.utils import timezone
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.http import require_POST, require_http_methods
import requests
import uuid
import os
import shutil
from urllib.parse import urlparse
from django.contrib import messages
from django.views.decorators.csrf import csrf_exempt
from django.http import HttpResponse
from django.db.models import Q, Count, Sum, Avg, Max, Min
from django.db import transaction
from django.core.paginator import Paginator
from django.template.loader import render_to_string
from django.core.exceptions import ValidationError
from django.db.models.functions import Coalesce
from decimal import Decimal
import json
import re
from datetime import datetime, timedelta
from collections import defaultdict
import logging

logger = logging.getLogger(__name__)


def move_images_to_unlinked_folder(axe_images, delete_images=False):
    """
    Flyttar yxbilder till en 'okopplade bilder'-mapp med yx-ID och a-b-c-namngivning.

    Args:
        axe_images: QuerySet av AxeImage-objekt
        delete_images: Om True, ta bort bilderna istället för att flytta dem

    Returns:
        dict: Information om vad som hände med bilderna
    """
    if not axe_images.exists():
        return {"moved": 0, "deleted": 0, "errors": 0}

    if delete_images:
        # Ta bort alla bilder
        deleted_count = 0
        error_count = 0
        for image in axe_images:
            try:
                image.delete()
                deleted_count += 1
            except Exception as e:
                error_count += 1
        return {"moved": 0, "deleted": deleted_count, "errors": error_count}

    # Skapa timestamp för borttagning
    timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")

    # Skapa mapp för okopplade yxbilder
    unlinked_folder = os.path.join(settings.MEDIA_ROOT, "unlinked_images", "axes")
    os.makedirs(unlinked_folder, exist_ok=True)

    moved_count = 0
    error_count = 0

    # Gruppera bilder efter yxa för att få rätt namngivning
    axes_with_images = {}
    for axe_image in axe_images.select_related("axe").order_by("axe__id", "order"):
        axe_id = axe_image.axe.id
        if axe_id not in axes_with_images:
            axes_with_images[axe_id] = []
        axes_with_images[axe_id].append(axe_image)

    for axe_id, images in axes_with_images.items():
        for index, axe_image in enumerate(images):
            try:
                if axe_image.image and axe_image.image.name:
                    letter = chr(97 + index)
                    original_ext = os.path.splitext(axe_image.image.name)[1]
                    new_filename = f"yxa-{axe_id}-{timestamp}-{letter}{original_ext}"
                    new_path = os.path.join(unlinked_folder, new_filename)
                    if os.path.exists(axe_image.image.path):
                        shutil.copy2(axe_image.image.path, new_path)
                        webp_path = os.path.splitext(axe_image.image.path)[0] + ".webp"
                        if os.path.exists(webp_path):
                            webp_new_path = os.path.join(
                                unlinked_folder,
                                f"yxa-{axe_id}-{timestamp}-{letter}.webp",
                            )
                            shutil.copy2(webp_path, webp_new_path)
                        moved_count += 1
                    axe_image.delete()
            except Exception as e:
                error_count += 1
                pass

    return {
        "moved": moved_count,
        "deleted": 0,
        "errors": error_count,
        "timestamp": timestamp,
        "folder_path": unlinked_folder,
    }


# --- Yx-relaterade vyer ---


def axe_list(request):
    visible = visible_kinds(request)

    # Hämta filter från URL-parametrar
    status_filter = request.GET.get("status", "")
    manufacturer_filter = request.GET.get("manufacturer", "")
    # Plattformsfiltret ger bara svar när plattformar är synliga. Annars kan
    # en anonym besökare läsa ut vilka yxor som hör till en plattform.
    platform_filter = request.GET.get("platform", "") if visible.platforms else ""
    measurements_filter = request.GET.get("measurements", "")

    # Starta med alla yxor
    axes = (
        Axe.objects.all()
        .select_related("manufacturer")
        .prefetch_related("measurements", "images", "transactions__platform")
    )

    # Applicera publik filtrering om användaren inte är inloggad
    if not request.user.is_authenticated:
        from .models import Settings

        try:
            settings = Settings.get_settings()
            if settings.show_only_received_axes_public:
                axes = axes.filter(status="MOTTAGEN")
        except Exception:
            # Fallback om Settings-modellen inte finns ännu
            pass

    # Applicera filter
    if status_filter:
        axes = axes.filter(status=status_filter)

    # Hämta alla tillverkare en gång och bygg en parent_id -> barn-karta.
    # Både undertillverkar-uppslaget för filtret nedan och den hierarkiska
    # dropdown-sorteringen jobbar sedan helt in-memory via parent_id, utan
    # en DB-query per .parent-access (all_manufacturers hämtas utan
    # select_related, så varje .parent/.hierarchy_level/.all_sub_manufacturers
    # annars vore en egen query).
    all_manufacturers = list(Manufacturer.objects.all().order_by("name"))
    children_by_parent_id = {}
    for m in all_manufacturers:
        children_by_parent_id.setdefault(m.parent_id, []).append(m)

    def get_descendant_ids(manufacturer_id):
        """Alla underliggande tillverkar-ID:n (rekursivt), i minnet"""
        ids = []
        for child in children_by_parent_id.get(manufacturer_id, []):
            ids.append(child.id)
            ids.extend(get_descendant_ids(child.id))
        return ids

    def sort_hierarchically(manufacturers):
        """Sorterar tillverkare hierarkiskt: huvudtillverkare först, sedan undertillverkare i korrekt ordning"""
        for children in children_by_parent_id.values():
            children.sort(key=lambda x: x.name)  # Sortera barn alfabetiskt

        def build(parent_id):
            result = []
            for child in children_by_parent_id.get(parent_id, []):
                result.append(child)
                # Lägg till alla barn till detta barn rekursivt
                result.extend(build(child.id))
            return result

        return build(None)

    if manufacturer_filter:
        # Filtrera på både huvud- och undertillverkare
        try:
            manufacturer_filter_id = int(manufacturer_filter)
        except (TypeError, ValueError):
            manufacturer_filter_id = None
        manufacturer = (
            next((m for m in all_manufacturers if m.id == manufacturer_filter_id), None)
            if manufacturer_filter_id is not None
            else None
        )
        if manufacturer:
            # Om det är en huvudtillverkare, inkludera alla undertillverkare
            if manufacturer.parent_id is None:
                sub_manufacturer_ids = get_descendant_ids(manufacturer.id)
                sub_manufacturer_ids.append(manufacturer.id)
                axes = axes.filter(manufacturer_id__in=sub_manufacturer_ids)
            else:
                # Om det är en undertillverkare, visa endast den
                axes = axes.filter(manufacturer_id=manufacturer_filter)

    if platform_filter:
        axes = axes.filter(transactions__platform_id=platform_filter).distinct()

    if measurements_filter == "with":
        axes = axes.filter(measurements__isnull=False).distinct()
    elif measurements_filter == "without":
        axes = axes.filter(measurements__isnull=True)

    # Sortera efter ID (senaste först)
    axes = axes.order_by("-id")

    manufacturers = sort_hierarchically(all_manufacturers)

    # Hämta alla plattformar för filter-dropdown
    platforms = (
        Platform.objects.all().order_by("name")
        if visible.platforms
        else Platform.objects.none()
    )

    # Statistik för filtrerade yxor
    filtered_axe_ids = list(axes.values_list("id", flat=True))
    filtered_transactions = Transaction.objects.filter(axe_id__in=filtered_axe_ids)

    total_buys = filtered_transactions.filter(type="KÖP").count()
    total_sales = filtered_transactions.filter(type="SÄLJ").count()
    total_buy_value = (
        filtered_transactions.filter(type="KÖP").aggregate(total=Sum("price"))["total"]
        or 0
    )
    total_sale_value = (
        filtered_transactions.filter(type="SÄLJ").aggregate(total=Sum("price"))["total"]
        or 0
    )
    total_buy_shipping = (
        filtered_transactions.filter(type="KÖP").aggregate(total=Sum("shipping_cost"))[
            "total"
        ]
        or 0
    )
    total_sale_shipping = (
        filtered_transactions.filter(type="SÄLJ").aggregate(total=Sum("shipping_cost"))[
            "total"
        ]
        or 0
    )
    total_profit = total_sale_value - total_buy_value
    total_profit_with_shipping = (total_sale_value + total_sale_shipping) - (
        total_buy_value + total_buy_shipping
    )
    if not visible.prices:
        total_buy_value = total_sale_value = 0
        total_buy_shipping = total_sale_shipping = 0
        total_profit = total_profit_with_shipping = 0

    # Hitta sålda yxor bland filtrerade yxor (de som har minst en SÄLJ-transaktion)
    sold_axe_ids = set(
        filtered_transactions.filter(type="SÄLJ").values_list("axe_id", flat=True)
    )

    # Statistik för filtrerade yxor
    filtered_count = axes.count()
    bought_count = axes.filter(status="KÖPT").count()
    received_count = axes.filter(status="MOTTAGEN").count()

    # Hämta inställningar för DataTables
    from .models import Settings

    settings = Settings.get_settings()
    if request.user.is_authenticated:
        default_page_length = int(settings.default_axes_rows_private)
    else:
        default_page_length = int(settings.default_axes_rows_public)

    # Sorteringsvärdet för ekonomikolumnen räknas här och ligger kvar som 0
    # när priser är dolda. Transaktionerna rensas efter att värdet räknats.
    axe_rows = list(axes)
    for axe in axe_rows:
        axe.sort_value = axe.net_value if visible.prices else 0
        redact_transactions(axe.transactions.all(), visible)

    return render(
        request,
        "axes/axe_list.html",
        {
            "axes": axe_rows,
            "manufacturers": manufacturers,
            "platforms": platforms,
            "status_filter": status_filter,
            "manufacturer_filter": manufacturer_filter,
            "platform_filter": platform_filter,
            "measurements_filter": measurements_filter,
            "filtered_count": filtered_count,
            "bought_count": bought_count,
            "received_count": received_count,
            "total_buys": total_buys,
            "total_sales": total_sales,
            "total_buy_value": total_buy_value,
            "total_sale_value": total_sale_value,
            "total_buy_shipping": total_buy_shipping,
            "total_sale_shipping": total_sale_shipping,
            "total_profit": total_profit,
            "total_profit_with_shipping": total_profit_with_shipping,
            "sold_axe_ids": sold_axe_ids,
            "default_page_length": default_page_length,
        },
    )


def _build_og_context(request, axe):
    """Bygg Open Graph/Twitter Card-data för yxdetaljsidan.

    Följer samma publik/privat-logik som resten av appen (Settings +
    show_only_received_axes_public): en icke-inloggad besökare ser bara
    yxor med status MOTTAGEN i publika listor om inställningen är satt.
    Om en yxa inte räknas som publik för en icke-inloggad besökare visar
    vi ett generiskt kort utan yxans namn/bild, så inget läcker via
    länkdelning.
    """
    from .models import Settings

    site_settings_obj = Settings.get_settings()
    axe_is_public = request.user.is_authenticated or not (
        site_settings_obj.show_only_received_axes_public and axe.status != "MOTTAGEN"
    )

    og_url = request.build_absolute_uri()

    if not axe_is_public:
        return {
            "title": site_settings_obj.site_title or "Yxsamling",
            "description": site_settings_obj.site_description or "",
            "image": None,
            "url": og_url,
        }

    description_parts = [axe.manufacturer.name]

    # Använd prefetch-cachen (axe.measurements.all().first() skulle göra en
    # extra fråga eftersom Measurement saknar Meta.ordering)
    measurements = list(axe.measurements.all())
    first_measurement = measurements[0] if measurements else None
    if first_measurement:
        value_str = f"{first_measurement.value:.2f}".rstrip("0").rstrip(".")
        description_parts.append(
            f"{first_measurement.name}: {value_str} {first_measurement.unit}"
        )

    description_parts.append("I samlingen" if axe.status == "MOTTAGEN" else "Köpt")

    image_url = None
    image_width = None
    image_height = None
    first_image = axe.images.all().first()
    if first_image and first_image.image:
        try:
            image_url = request.build_absolute_uri(first_image.image.url)
            # Läs bilddimensioner så unfurlers renderar stor bild, inte miniatyr.
            # og:image är originalet och roteras av unfurlern via EXIF, så måtten
            # måste matcha den VISADE orienteringen (swappa vid liggande EXIF).
            from PIL import Image

            with Image.open(first_image.image.path) as im:
                width, height = im.size
                if im.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                    width, height = height, width
                image_width, image_height = width, height
        except Exception:
            pass  # Saknas bilden på disk hoppar vi bara dimensionerna

    return {
        "title": str(axe),  # "Tillverkare - Modell", se Axe.__str__
        "description": " · ".join(description_parts),
        "image": image_url,
        "image_width": image_width,
        "image_height": image_height,
        "url": og_url,
    }


def _visible_comment_count(is_staff):
    """Count-annotering för galleriets kommentarsbadge.

    Måste följa samma synlighetsregel som build_comment_tree, annars räknar
    badgen kommentarer besökaren inte får se: en anonym besökare skulle se
    "3" i galleriet, hitta en enda kommentar på bildsidan, och därmed få veta
    att det finns två omodererade (kanske skräppost) bakom siffran.
    """
    visible_statuses = ["APPROVED", "PENDING"] if is_staff else ["APPROVED"]
    return Count(
        "comments",
        filter=Q(comments__status__in=visible_statuses, comments__is_removed=False),
    )


def axe_detail(request, pk):
    from django.db.models import Prefetch

    # Vyn är publik för GET, men POST skapar transaktion, kontakt och
    # plattform och kräver inloggning. Kontrollen står före all annan logik.
    if request.method == "POST" and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())

    axe = get_object_or_404(
        Axe.objects.select_related("manufacturer")
        .prefetch_related(
            Prefetch(
                "images",
                # order_by måste stå explicit: annotate() med ett aggregat lägger
                # till GROUP BY och tappar Meta.ordering, så galleriet hamnade i
                # pk-ordning i stället för bildernas order-fält.
                queryset=AxeImage.objects.annotate(
                    comment_count=_visible_comment_count(request.user.is_authenticated)
                ).order_by("order"),
            ),
            "images__stamp_markings__stamp__manufacturer",
        )
        .prefetch_related(
            "measurements",
            "stamps__stamp__manufacturer",
            "stamps__stamp__transcriptions",
            "stamps__stamp__images",
        ),
        pk=pk,
    )
    visible = visible_kinds(request)
    # Hämta transaktioner för denna yxa
    transactions = (
        Transaction.objects.filter(axe=axe)
        .select_related("contact", "platform")
        .order_by("-transaction_date")
    )
    # Beräkna totala kostnader och intäkter
    total_cost = (
        transactions.filter(type="KÖP").aggregate(total=Sum("price"))["total"] or 0
    )
    total_shipping_cost = (
        transactions.filter(type="KÖP").aggregate(total=Sum("shipping_cost"))["total"]
        or 0
    )
    total_revenue = (
        transactions.filter(type="SÄLJ").aggregate(total=Sum("price"))["total"] or 0
    )
    total_shipping_revenue = (
        transactions.filter(type="SÄLJ").aggregate(total=Sum("shipping_cost"))["total"]
        or 0
    )
    # Beräkna vinst/förlust
    total_investment = total_cost + total_shipping_cost
    total_income = total_revenue + total_shipping_revenue
    profit_loss = total_income - total_investment
    if not visible.prices:
        total_cost = total_shipping_cost = total_revenue = 0
        total_shipping_revenue = total_investment = total_income = profit_loss = 0
    if request.method == "POST" and "addTransactionForm" in request.POST.get(
        "form_id", "addTransactionForm"
    ):
        transaction_form = TransactionForm(request.POST)
        if transaction_form.is_valid():
            transaction = transaction_form.save(commit=False)
            transaction.axe = axe
            selected_contact_id = request.POST.get("selected_contact_id")
            if selected_contact_id:
                try:
                    transaction.contact = Contact.objects.get(id=selected_contact_id)
                except Contact.DoesNotExist:
                    pass
            else:
                contact_name = request.POST.get("contact_name")
                if contact_name:
                    contact, created = Contact.objects.get_or_create(
                        name=contact_name,
                        defaults={
                            "alias": request.POST.get("contact_alias", ""),
                            "email": request.POST.get("contact_email", ""),
                            "phone": request.POST.get("contact_phone", ""),
                            "comment": request.POST.get("contact_comment", ""),
                            "is_naj_member": request.POST.get("is_naj_member") == "on",
                        },
                    )
                    transaction.contact = contact
            selected_platform_id = request.POST.get("selected_platform_id")
            if selected_platform_id:
                try:
                    transaction.platform = Platform.objects.get(id=selected_platform_id)
                except Platform.DoesNotExist:
                    pass
            else:
                platform_search = request.POST.get("platform_search")
                if platform_search and platform_search.strip():
                    platform, created = Platform.objects.get_or_create(
                        name=platform_search.strip()
                    )
                    transaction.platform = platform
            if transaction.price < 0 or transaction.shipping_cost < 0:
                transaction.type = "KÖP"
                transaction.price = abs(transaction.price)
                transaction.shipping_cost = abs(transaction.shipping_cost)
            else:
                transaction.type = "SÄLJ"
                transaction.shipping_cost = abs(transaction.shipping_cost)
            transaction.save()
            return redirect("axe_detail", pk=axe.pk)
    else:
        # Formuläret hör bara till inloggade, mallen visar inte modalen annars.
        transaction_form = TransactionForm() if request.user.is_authenticated else None

    # Hämta alla StampImage för denna yxa och skapa kort för varje
    stamp_images = (
        StampImage.objects.filter(axe_image__axe=axe, image_type="axe_mark")
        .select_related("stamp__manufacturer", "axe_image")
        .prefetch_related("stamp__transcriptions")
        .order_by("-uploaded_at")
    )

    # För varje StampImage, hitta motsvarande AxeStamp för att få position, uncertainty_level, etc.
    for stamp_image in stamp_images:
        # Hitta motsvarande AxeStamp (ta första om flera finns)
        try:
            axe_stamp = axe.stamps.filter(stamp=stamp_image.stamp).first()
            if axe_stamp:
                # Kopiera AxeStamp-data till StampImage-objektet
                stamp_image.axe_stamp_id = axe_stamp.id
                stamp_image.position = axe_stamp.position
                stamp_image.uncertainty_level = axe_stamp.uncertainty_level
                stamp_image.axe_stamp_comment = axe_stamp.comment
            else:
                # Om ingen AxeStamp finns, sätt standardvärden
                stamp_image.axe_stamp_id = None
                stamp_image.position = ""
                stamp_image.uncertainty_level = "certain"
                stamp_image.axe_stamp_comment = ""
        except Exception:
            # Fallback om något går fel
            stamp_image.axe_stamp_id = None
            stamp_image.position = ""
            stamp_image.uncertainty_level = "certain"
            stamp_image.axe_stamp_comment = ""

    from .models import Settings

    comment_settings = Settings.get_settings()

    # Mallen får transaktionerna utan uppgifter som besökaren inte får se.
    # Formuläret ovan använder frågan, inte den här listan.
    transactions = redact_transactions(list(transactions), visible)
    # Rutan för att ta bort yxan hör bara till inloggade. Kontaktnamnet i den
    # hämtas här och inte i mallen, så anonyma aldrig får det.
    delete_axe_info = None
    if request.user.is_authenticated and axe.is_latest:
        first_transaction = axe.transactions.select_related("contact").first()
        delete_axe_info = {
            "contact": first_transaction.contact if first_transaction else None
        }

    context = {
        "axe": axe,
        "transactions": transactions,
        "delete_axe_info": delete_axe_info,
        "axe_stamps": stamp_images,  # Använd stamp_images istället för axe_image_stamps
        "total_cost": total_cost,
        "total_shipping_cost": total_shipping_cost,
        "total_revenue": total_revenue,
        "total_shipping_revenue": total_shipping_revenue,
        "total_investment": total_investment,
        "total_income": total_income,
        "profit_loss": profit_loss,
        "transaction_form": transaction_form,
        "og": _build_og_context(request, axe),
        "breadcrumbs": [
            {"text": "Yxsamling", "url": "/yxor/"},
            {
                "text": axe.manufacturer.name,
                "url": f"/tillverkare/{axe.manufacturer.id}/",
            },
            {"text": f"{axe.display_id} - {axe.model}"},
        ],
        "comment_tree": build_comment_tree(axe, request.user.is_authenticated),
        "is_staff": request.user.is_authenticated,
        "comment_submit_url": reverse("submit_axe_comment", args=[axe.pk]),
        "comments_enabled": comment_settings.comments_enabled_public,
    }
    return render(request, "axes/axe_detail.html", context)


def axe_image_detail(request, pk, image_pk):
    """Egen sida för en enskild yxbild, med kommentarer knutna till bilden."""
    axe_image = get_object_or_404(AxeImage, pk=image_pk, axe_id=pk)
    axe = axe_image.axe

    axe_images = list(axe.images.all())
    index = next((i for i, img in enumerate(axe_images) if img.pk == axe_image.pk), 0)
    prev_image = axe_images[index - 1] if index > 0 else None
    next_image = axe_images[index + 1] if index < len(axe_images) - 1 else None

    from .models import Settings

    comment_settings = Settings.get_settings()

    context = {
        "axe": axe,
        "image": axe_image,
        "image_index": index + 1,
        "image_count": len(axe_images),
        "prev_image": prev_image,
        "next_image": next_image,
        "breadcrumbs": [
            {"text": "Yxsamling", "url": "/yxor/"},
            {
                "text": axe.manufacturer.name,
                "url": f"/tillverkare/{axe.manufacturer.id}/",
            },
            {"text": f"{axe.display_id} - {axe.model}", "url": f"/yxor/{axe.pk}/"},
            {"text": f"Bild {index + 1} av {len(axe_images)}"},
        ],
        "comment_tree": build_comment_tree(axe_image, request.user.is_authenticated),
        "is_staff": request.user.is_authenticated,
        "comment_submit_url": reverse(
            "submit_axe_image_comment", args=[axe.pk, axe_image.pk]
        ),
        "comments_enabled": comment_settings.comments_enabled_public,
    }
    return render(request, "axes/axe_image_detail.html", context)


def _create_axe_from_form(form, user):
    """Skapa yxa från formulärdata"""
    axe = form.save(commit=False)
    axe.created_by = user
    axe.save()
    return axe


def _handle_uploaded_images(axe, request):
    """Hantera uppladdade bilder från formulär"""
    if "images" in request.FILES:
        for image_file in request.FILES.getlist("images"):
            try:
                axe_image = AxeImage(axe=axe, image=image_file)
                axe_image.save()
            except Exception as e:
                logger.exception(
                    "Fel vid bilduppladdning för yxa %s (filnamn: %s)",
                    getattr(axe, "id", "okänd"),
                    getattr(image_file, "name", "okänt"),
                )


def _handle_url_images(axe, request):
    """Hantera bilder från URL:er"""
    if "image_urls" in request.POST:
        for image_url in request.POST.getlist("image_urls"):
            if image_url and image_url.startswith("http"):
                try:
                    response = requests.get(image_url, timeout=10)
                    if response.status_code == 200:
                        file_extension = (
                            os.path.splitext(urlparse(image_url).path)[1] or ".jpg"
                        )
                        filename = f"{axe.id}_{uuid.uuid4().hex[:8]}{file_extension}"
                        image_file = ContentFile(response.content, name=filename)
                        axe_image = AxeImage(axe=axe, image=image_file)
                        axe_image.save()
                    else:
                        logger.error(
                            "Kunde inte hämta bild från URL (status %s) för yxa %s: %s",
                            response.status_code,
                            getattr(axe, "id", "okänd"),
                            image_url,
                        )
                except Exception as e:
                    logger.exception(
                        "Fel vid hämtning/sparning av URL-bild för yxa %s: %s",
                        getattr(axe, "id", "okänd"),
                        image_url,
                    )


def _rename_axe_images(axe):
    """Omnumrera och döp om alla bilder enligt standard"""
    remaining_images = list(axe.images.all().order_by("order", "id"))
    if not remaining_images:
        return

    from django.core.files.storage import default_storage

    temp_paths = []
    temp_webps = []

    # Steg 1: Döp om till temporära namn
    for idx, image in enumerate(remaining_images, 1):
        old_path = image.image.name
        file_ext = os.path.splitext(old_path)[1]
        temp_filename = f"{axe.id}_tmp_{idx}{file_ext}"
        temp_path = f"axe_images/{temp_filename}"
        # Temporärt namn för .webp
        old_webp = os.path.splitext(old_path)[0] + ".webp"
        temp_webp = f"axe_images/{axe.id}_tmp_{idx}.webp"
        # Döp om originalfilen
        if old_path != temp_path and default_storage.exists(old_path):
            with default_storage.open(old_path, "rb") as old_file:
                default_storage.save(temp_path, old_file)
            default_storage.delete(old_path)
        temp_paths.append((image, temp_path, file_ext))
        # Döp om .webp om den finns
        if default_storage.exists(old_webp):
            try:
                with default_storage.open(old_webp, "rb") as old_webp_file:
                    default_storage.save(temp_webp, old_webp_file)
                default_storage.delete(old_webp)
            except Exception:
                pass
        temp_webps.append(temp_webp)

    # Steg 2: Döp om till slutgiltiga namn
    for idx, (image, temp_path, file_ext) in enumerate(temp_paths, 1):
        final_filename = f"{axe.id}{chr(96 + idx)}{file_ext}"
        final_path = f"axe_images/{final_filename}"
        # Döp om originalfilen
        if temp_path != final_path and default_storage.exists(temp_path):
            with default_storage.open(temp_path, "rb") as temp_file:
                default_storage.save(final_path, temp_file)
            default_storage.delete(temp_path)
        # Döp om .webp om den finns
        temp_webp = temp_webps[idx - 1]
        final_webp = f"axe_images/{axe.id}{chr(96 + idx)}.webp"
        if default_storage.exists(temp_webp):
            try:
                with default_storage.open(temp_webp, "rb") as temp_webp_file:
                    default_storage.save(final_webp, temp_webp_file)
                default_storage.delete(temp_webp)
            except Exception:
                pass
        # Uppdatera databasen
        image.image = final_path
        image.order = idx
        image.description = (
            f"Bild {chr(96 + idx).upper()} av {axe.manufacturer.name} {axe.model}"
        )
        image.save()


def _handle_contact_creation(axe, form):
    """Hantera kontakt-skapande/sökning"""
    contact = None
    contact_search = form.cleaned_data.get("contact_search", "").strip()
    if not contact_search:
        return contact

    # Försök hitta befintlig kontakt
    try:
        contact = Contact.objects.get(name__iexact=contact_search)
    except Contact.DoesNotExist:
        # Skapa ny kontakt
        contact_name = form.cleaned_data.get("contact_name", "").strip()
        if contact_name:
            contact, created = Contact.objects.get_or_create(
                name=contact_name,
                defaults={
                    "alias": form.cleaned_data.get("contact_alias", ""),
                    "email": form.cleaned_data.get("contact_email", ""),
                    "phone": form.cleaned_data.get("contact_phone", ""),
                    "street": form.cleaned_data.get("contact_street", ""),
                    "postal_code": form.cleaned_data.get("contact_postal_code", ""),
                    "city": form.cleaned_data.get("contact_city", ""),
                    "country": form.cleaned_data.get("contact_country", ""),
                    "comment": form.cleaned_data.get("contact_comment", ""),
                    "is_naj_member": form.cleaned_data.get("is_naj_member", False),
                },
            )
        else:
            # Använd sökvärdet som namn
            contact, created = Contact.objects.get_or_create(
                name=contact_search,
                defaults={
                    "alias": form.cleaned_data.get("contact_alias", ""),
                    "email": form.cleaned_data.get("contact_email", ""),
                    "phone": form.cleaned_data.get("contact_phone", ""),
                    "street": form.cleaned_data.get("contact_street", ""),
                    "postal_code": form.cleaned_data.get("contact_postal_code", ""),
                    "city": form.cleaned_data.get("contact_city", ""),
                    "country": form.cleaned_data.get("contact_country", ""),
                    "comment": form.cleaned_data.get("contact_comment", ""),
                    "is_naj_member": form.cleaned_data.get("is_naj_member", False),
                },
            )
    return contact


def _handle_platform_creation(axe, form):
    """Hantera plattform-skapande/sökning"""
    platform = None
    platform_name = form.cleaned_data.get("platform_name", "").strip()
    platform_search = form.cleaned_data.get("platform_search", "").strip()

    if platform_name:
        # Skapa ny plattform med endast namn (url och comment finns ej i modellen)
        platform, created = Platform.objects.get_or_create(name=platform_name)
    elif platform_search:
        try:
            platform = Platform.objects.get(name=platform_search)
        except Platform.DoesNotExist:
            platform = None

    return platform


def _handle_transaction_creation(axe, form, contact, platform):
    """Hantera transaktionsskapande"""
    transaction_price = form.cleaned_data.get("transaction_price")
    transaction_shipping = form.cleaned_data.get("transaction_shipping")
    transaction_date = form.cleaned_data.get("transaction_date")
    transaction_comment = form.cleaned_data.get("transaction_comment", "")

    if (
        transaction_price is not None
        or transaction_shipping is not None
        or transaction_date
    ):
        # Skapa transaktion
        if transaction_price is None:
            transaction_price = 0
        if transaction_shipping is None:
            transaction_shipping = 0
        if not transaction_date:
            transaction_date = timezone.now().date()

        # Bestäm transaktionstyp baserat på tecken
        if transaction_price < 0 or transaction_shipping < 0:
            transaction_type = "KÖP"
            transaction_price = abs(transaction_price)
            transaction_shipping = abs(transaction_shipping)
        else:
            transaction_type = "SÄLJ"
            transaction_shipping = abs(transaction_shipping)

        Transaction.objects.create(
            axe=axe,
            contact=contact,
            platform=platform,
            transaction_date=transaction_date,
            type=transaction_type,
            price=transaction_price,
            shipping_cost=transaction_shipping,
            comment=transaction_comment,
        )


@login_required
def axe_create(request):
    if request.method == "POST":
        # Hantera AJAX-förfrågan för URL-parsning
        if request.POST.get("parse_only") == "true":
            auction_url = request.POST.get("auction_url", "").strip()
            if not auction_url:
                return JsonResponse({"success": False, "error": "Ingen URL angiven"})

            try:
                # Bestäm vilken parser att använda baserat på URL
                if "tradera.com" in auction_url:
                    from .utils.tradera_parser import TraderaParser

                    parser = TraderaParser()
                    auction_data = parser.parse_tradera_page(auction_url)
                    platform_name = "Tradera"

                    # Skapa Tradera-plattformen automatiskt om den inte finns
                    try:
                        platform, created = Platform.objects.get_or_create(
                            name="Tradera",
                            defaults={
                                "url": "https://www.tradera.com",
                                "comment": "Tradera-auktionsplattform",
                                "color_class": "bg-primary",
                            },
                        )
                        if created:
                            platform.save()
                    except Exception as e:
                        logger.error(f"Kunde inte skapa Tradera-plattform: {e}")
                elif (
                    "ebay.com" in auction_url
                    or "ebay.co.uk" in auction_url
                    or "ebay.de" in auction_url
                    or "ebay.se" in auction_url
                ):
                    from .utils.ebay_parser import EbayParser

                    parser = EbayParser()
                    auction_data = parser.parse_ebay_page(auction_url)
                    platform_name = "eBay"

                    # Skapa eBay-plattformen automatiskt om den inte finns
                    try:
                        platform, created = Platform.objects.get_or_create(
                            name="eBay",
                            defaults={
                                "url": "https://www.ebay.com",
                                "comment": "eBay-auktionsplattform",
                                "color_class": "bg-success",
                            },
                        )
                        if created:
                            platform.save()
                    except Exception as e:
                        logger.error(f"Kunde inte skapa eBay-plattform: {e}")
                else:
                    return JsonResponse(
                        {
                            "success": False,
                            "error": "Endast Tradera och eBay-auktions-URL:er stöds för närvarande",
                        }
                    )

                # Sök efter befintlig kontakt baserat på säljaralias
                seller_alias = auction_data.get("seller_alias", "")
                matching_contacts = []
                if seller_alias:
                    # Sök efter kontakter med samma alias
                    matching_contacts = Contact.objects.filter(
                        alias__iexact=seller_alias
                    ).values("id", "name", "alias", "email", "city", "country")

                # Hitta plattformen
                platform = Platform.objects.filter(name=platform_name).first()
                platform_id = platform.id if platform else None

                # Lägg till kontakt- och plattformsinformation i svaret
                auction_data["matching_contacts"] = list(matching_contacts)
                auction_data["platform_id"] = platform_id

                return JsonResponse({"success": True, "auction_data": auction_data})
            except Exception as e:
                return JsonResponse(
                    {
                        "success": False,
                        "error": f"Kunde inte hämta auktionsdata: {str(e)}",
                    }
                )
        # Vanlig formulärhantering
        form = AxeForm(request.POST, request.FILES)
        if form.is_valid():
            axe = _create_axe_from_form(form, request.user)
            _handle_uploaded_images(axe, request)
            _handle_url_images(axe, request)

            # Hantera automatisk nedladdning av auktionsbilder
            auction_images = request.POST.getlist("auction_images")
            if auction_images:
                _download_auction_images(axe, auction_images)

            _rename_axe_images(axe)
            contact = _handle_contact_creation(axe, form)
            platform = _handle_platform_creation(axe, form)
            _handle_transaction_creation(axe, form, contact, platform)
            return redirect("axe_detail", pk=axe.pk)
    else:
        form = AxeForm()

    # Hämta nästa ID utan att öka räknaren
    next_id = NextAxeID.peek_next_id()

    # Skicka samma context som i edit
    measurement_form = MeasurementForm()
    context = {
        "form": form,
        "axe": None,
        "is_edit": False,
        "next_id": next_id,
        "measurements": [],
        "measurement_form": measurement_form,
        "measurement_templates": {},
        "measurement_types_data": measurement_form.measurement_types_data,
    }
    return render(request, "axes/axe_form.html", context)


def _update_axe_from_form(axe, form, user):
    """Uppdatera yxa från formulärdata"""
    axe = form.save(commit=False)
    axe.updated_by = user
    axe.save()
    axe.refresh_from_db()
    return axe


def _handle_image_removal(axe, request):
    """Hantera borttagning av befintliga bilder"""
    if "remove_images" in request.POST:
        print(
            f"DEBUG: remove_images found in POST data: {request.POST.getlist('remove_images')}"
        )
        for image_id in request.POST.getlist("remove_images"):
            try:
                image = AxeImage.objects.get(id=image_id, axe=axe)
                print(f"DEBUG: Deleting image {image_id} for axe {axe.id}")
                image.delete()
            except AxeImage.DoesNotExist:
                print(f"DEBUG: Image {image_id} not found for axe {axe.id}")
                pass
    else:
        print(
            f"DEBUG: No remove_images in POST data. Available keys: {list(request.POST.keys())}"
        )


def _handle_new_images_for_edit(axe, request):
    """Hantera nya bilder för redigering"""
    if "images" in request.FILES:
        max_order = axe.images.aggregate(Max("order"))["order__max"] or 0
        for i, image_file in enumerate(request.FILES.getlist("images"), 1):
            try:
                axe_image = AxeImage(axe=axe, image=image_file, order=max_order + i)
                axe_image.save()
            except Exception as e:
                logger.exception(
                    "Fel vid uppladdning (edit) för yxa %s (filnamn: %s)",
                    getattr(axe, "id", "okänd"),
                    getattr(image_file, "name", "okänt"),
                )


def _handle_url_images_for_edit(axe, request):
    """Hantera URL-bilder för redigering"""
    if "image_urls" in request.POST:
        max_order = axe.images.aggregate(Max("order"))["order__max"] or 0
        for i, image_url in enumerate(request.POST.getlist("image_urls"), 1):
            if image_url and image_url.startswith("http"):
                try:
                    response = requests.get(image_url, timeout=10)
                    if response.status_code == 200:
                        file_extension = (
                            os.path.splitext(urlparse(image_url).path)[1] or ".jpg"
                        )
                        filename = f"{axe.id}_{uuid.uuid4().hex[:8]}{file_extension}"
                        image_file = ContentFile(response.content, name=filename)
                        axe_image = AxeImage(
                            axe=axe, image=image_file, order=max_order + i
                        )
                        axe_image.save()
                    else:
                        logger.error(
                            "Kunde inte hämta bild (edit) från URL (status %s) för yxa %s: %s",
                            response.status_code,
                            getattr(axe, "id", "okänd"),
                            image_url,
                        )
                except Exception as e:
                    logger.exception(
                        "Fel vid URL-bilduppladdning (edit) för yxa %s: %s",
                        getattr(axe, "id", "okänd"),
                        image_url,
                    )


def _handle_image_order_changes(axe, request):
    """Hantera bildordning från drag & drop"""
    image_orders = request.POST.getlist("image_order")
    if image_orders:
        for order_data in image_orders:
            if ":" in order_data:
                image_id, new_order = order_data.split(":", 1)
                try:
                    image = AxeImage.objects.get(id=image_id, axe=axe)
                    image.order = int(new_order)
                    image.save()
                except (AxeImage.DoesNotExist, ValueError):
                    pass
    return bool(image_orders)


def _should_rename_images(request, has_order_changes, axe):
    """Bestäm om bilder ska omdöpas"""
    has_new_images = "images" in request.FILES or "image_urls" in request.POST
    has_removals = "remove_images" in request.POST

    print(
        f"DEBUG: _should_rename_images - has_new_images: {has_new_images}, has_order_changes: {has_order_changes}, has_removals: {has_removals}"
    )

    # Om det finns borttagningar, kontrollera om den sista bilden tas bort
    skip_renaming_for_removals = False
    if has_removals:
        remaining_count = axe.images.count() - len(
            request.POST.getlist("remove_images")
        )
        print(
            f"DEBUG: Current image count: {axe.images.count()}, removing: {len(request.POST.getlist('remove_images'))}, remaining: {remaining_count}"
        )
        if remaining_count == 0:
            # Alla bilder tas bort, ingen omdöpning behövs
            skip_renaming_for_removals = True
            print("DEBUG: All images being removed, skipping renaming")

    result = (
        has_new_images
        or has_order_changes
        or (has_removals and not skip_renaming_for_removals)
    )
    print(f"DEBUG: Should rename images: {result}")
    return result


def _rename_axe_images_for_edit(axe):
    """Omnumrera och döp om alla bilder för redigering"""
    from django.core.files.storage import default_storage

    remaining_images = list(axe.images.all().order_by("order"))
    temp_paths = []
    temp_webps = []

    # Steg 1: Döp om till temporära namn
    for idx, image in enumerate(remaining_images, 1):
        old_path = image.image.name
        file_ext = os.path.splitext(old_path)[1]
        temp_filename = f"{axe.id}_tmp_{idx}{file_ext}"
        temp_path = f"axe_images/{temp_filename}"
        # Temporärt namn för .webp
        old_webp = os.path.splitext(old_path)[0] + ".webp"
        temp_webp = f"axe_images/{axe.id}_tmp_{idx}.webp"
        # Döp om originalfilen
        if old_path != temp_path and default_storage.exists(old_path):
            with default_storage.open(old_path, "rb") as old_file:
                default_storage.save(temp_path, old_file)
            default_storage.delete(old_path)
        temp_paths.append((image, temp_path, file_ext))
        # Döp om .webp om den finns
        if default_storage.exists(old_webp):
            try:
                with default_storage.open(old_webp, "rb") as old_webp_file:
                    default_storage.save(temp_webp, old_webp_file)
                default_storage.delete(old_webp)
            except Exception:
                pass
        temp_webps.append(temp_webp)

    # Steg 2: Döp om till slutgiltiga namn baserat på den nya ordningen
    for idx, (image, temp_path, file_ext) in enumerate(temp_paths, 1):
        final_filename = f"{axe.id}{chr(96 + idx)}{file_ext}"
        final_path = f"axe_images/{final_filename}"
        # Döp om originalfilen
        if temp_path != final_path and default_storage.exists(temp_path):
            with default_storage.open(temp_path, "rb") as temp_file:
                default_storage.save(final_path, temp_file)
            default_storage.delete(temp_path)
        # Döp om .webp om den finns
        temp_webp = temp_webps[idx - 1]
        final_webp = f"axe_images/{axe.id}{chr(96 + idx)}.webp"
        if default_storage.exists(temp_webp):
            try:
                with default_storage.open(temp_webp, "rb") as temp_webp_file:
                    default_storage.save(final_webp, temp_webp_file)
                default_storage.delete(temp_webp)
            except Exception:
                pass
        # Uppdatera databasen med den nya ordningen
        image.image = final_path
        image.order = idx
        image.description = (
            f"Bild {chr(96 + idx).upper()} av {axe.manufacturer.name} {axe.model}"
        )
        image.save()


@login_required
def axe_edit(request, pk):
    axe = get_object_or_404(
        Axe.objects.prefetch_related("images__stamp_markings__stamp__manufacturer"),
        pk=pk,
    )
    if request.method == "POST":
        form = AxeForm(request.POST, request.FILES, instance=axe)
        if form.is_valid():
            axe = _update_axe_from_form(axe, form, request.user)

            # Hantera nya bilder först
            _handle_new_images_for_edit(axe, request)
            _handle_url_images_for_edit(axe, request)
            has_order_changes = _handle_image_order_changes(axe, request)

            # Kontrollera om omdöpning behövs (före borttagning)
            needs_renaming = _should_rename_images(request, has_order_changes, axe)

            # Omnumrera och döp om alla bilder endast om det behövs
            if needs_renaming:
                _rename_axe_images_for_edit(axe)

            # Ta bort bilder sist (efter omdöpning)
            _handle_image_removal(axe, request)

            return redirect("axe_detail", pk=axe.pk)
    else:
        form = AxeForm(instance=axe)

    # Hämta mått och mallar för formuläret
    measurements = axe.measurements.all().order_by("name")
    measurement_templates = {}

    # Gruppera mått efter namn (eftersom Measurement inte har measurement_type)
    for measurement in measurements:
        template_name = measurement.name
        if template_name not in measurement_templates:
            measurement_templates[template_name] = []
        measurement_templates[template_name].append(measurement)

    context = {
        "form": form,
        "axe": axe,
        "is_edit": True,
        "measurements": measurements,
        "measurement_form": MeasurementForm(),
        "measurement_templates": measurement_templates,
    }
    return render(request, "axes/axe_form.html", context)


def axe_gallery(request, pk=None):
    """Visa yxor i galleriformat med navigation mellan dem"""
    all_axes = (
        Axe.objects.all()
        .select_related("manufacturer")
        .prefetch_related("images")
        .order_by("id")
    )

    # Applicera publik filtrering om användaren inte är inloggad
    if not request.user.is_authenticated:
        from .models import Settings

        try:
            settings = Settings.get_settings()
            if settings.show_only_received_axes_public:
                all_axes = all_axes.filter(status="MOTTAGEN")
        except Exception:
            # Fallback om Settings-modellen inte finns ännu
            pass
    if pk:
        current_axe = get_object_or_404(
            Axe.objects.select_related("manufacturer").prefetch_related(
                "images", "measurements"
            ),
            pk=pk,
        )
        axe_list = list(all_axes)
        try:
            current_index = axe_list.index(current_axe)
        except ValueError:
            current_index = 0
        prev_axe = axe_list[current_index - 1] if current_index > 0 else None
        next_axe = (
            axe_list[current_index + 1] if current_index < len(axe_list) - 1 else None
        )
        transactions = (
            Transaction.objects.filter(axe=current_axe)
            .select_related("contact", "platform")
            .order_by("-transaction_date")
        )
        total_cost = (
            transactions.filter(type="KÖP").aggregate(total=Sum("price"))["total"] or 0
        )
        total_shipping_cost = (
            transactions.filter(type="KÖP").aggregate(total=Sum("shipping_cost"))[
                "total"
            ]
            or 0
        )
        total_revenue = (
            transactions.filter(type="SÄLJ").aggregate(total=Sum("price"))["total"] or 0
        )
        total_shipping_revenue = (
            transactions.filter(type="SÄLJ").aggregate(total=Sum("shipping_cost"))[
                "total"
            ]
            or 0
        )
        total_investment = total_cost + total_shipping_cost
        total_income = total_revenue + total_shipping_revenue
        profit_loss = total_income - total_investment
        visible = visible_kinds(request)
        if not visible.prices:
            total_cost = total_shipping_cost = total_revenue = 0
            total_shipping_revenue = total_investment = total_income = profit_loss = 0
        transactions = redact_transactions(list(transactions), visible)
        context = {
            "current_axe": current_axe,
            "prev_axe": prev_axe,
            "next_axe": next_axe,
            "current_index": current_index + 1,  # 1-baserat index för visning
            "total_axes": len(axe_list),
            "transactions": transactions,
            "total_cost": total_cost,
            "total_shipping_cost": total_shipping_cost,
            "total_revenue": total_revenue,
            "total_shipping_revenue": total_shipping_revenue,
            "total_investment": total_investment,
            "total_income": total_income,
            "profit_loss": profit_loss,
        }
        return render(request, "axes/axe_gallery.html", context)
    else:
        if all_axes.exists():
            last_axe = all_axes.last()
            return axe_gallery(request, last_axe.pk)
        else:
            return render(
                request,
                "axes/axe_gallery.html",
                {
                    "current_axe": None,
                    "prev_axe": None,
                    "next_axe": None,
                    "current_index": 0,
                    "total_axes": 0,
                },
            )


@login_required
def receiving_workflow(request, pk):
    axe = get_object_or_404(Axe, pk=pk)
    # Ladda måttmallar
    measurement_templates = {}
    templates = MeasurementTemplate.objects.filter(is_active=True).prefetch_related(
        "items__measurement_type"
    )
    for template in templates:
        measurement_templates[template.name] = [
            {"name": item.measurement_type.name, "unit": item.measurement_type.unit}
            for item in template.items.all()
        ]
    measurement_form = MeasurementForm()
    measurements = axe.measurements.all().order_by("name")
    images = axe.images.all().order_by("order")

    if request.method == "POST":
        # Hantera statusändringar
        if "status" in request.POST:
            new_status = request.POST["status"]
            if new_status in ["KÖPT", "MOTTAGEN", "SÄLJD"]:
                axe.status = new_status
                axe.save()
                return redirect("axe_list")

        # Hantera bilduppladdning
        elif "images" in request.FILES or "image_urls" in request.POST:
            # Hantera nya bilder
            if "images" in request.FILES:
                max_order = axe.images.aggregate(Max("order"))["order__max"] or 0
                for i, image_file in enumerate(request.FILES.getlist("images"), 1):
                    try:
                        axe_image = AxeImage(
                            axe=axe, image=image_file, order=max_order + i
                        )
                        axe_image.save()
                    except Exception as e:
                        logger.exception(
                            "Fel vid bilduppladdning i mottagningsflöde för yxa %s (filnamn: %s)",
                            getattr(axe, "id", "okänd"),
                            getattr(image_file, "name", "okänt"),
                        )

            # Hantera URL-bilder
            if "image_urls" in request.POST:
                max_order = axe.images.aggregate(Max("order"))["order__max"] or 0
                for i, image_url in enumerate(request.POST.getlist("image_urls"), 1):
                    if image_url and image_url.startswith("http"):
                        try:
                            response = requests.get(image_url, timeout=10)
                            if response.status_code == 200:
                                file_extension = (
                                    os.path.splitext(urlparse(image_url).path)[1]
                                    or ".jpg"
                                )
                                filename = (
                                    f"{axe.id}_{uuid.uuid4().hex[:8]}{file_extension}"
                                )
                                image_file = ContentFile(
                                    response.content, name=filename
                                )
                                axe_image = AxeImage(
                                    axe=axe, image=image_file, order=max_order + i
                                )
                                axe_image.save()
                        except Exception as e:
                            logger.exception(
                                "Fel vid URL-bilduppladdning i mottagningsflöde för yxa %s: %s",
                                getattr(axe, "id", "okänd"),
                                image_url,
                            )

            # Omdöpning av bilder (samma logik som i axe_edit)
            remaining_images = list(axe.images.all().order_by("order"))
            if remaining_images:
                temp_paths = []
                temp_webps = []
                # Steg 1: Döp om till temporära namn
                for idx, image in enumerate(remaining_images, 1):
                    old_path = image.image.name
                    file_ext = os.path.splitext(old_path)[1]
                    temp_filename = f"{axe.id}_tmp_{idx}{file_ext}"
                    temp_path = f"axe_images/{temp_filename}"
                    # Temporärt namn för .webp
                    old_webp = os.path.splitext(old_path)[0] + ".webp"
                    temp_webp = f"axe_images/{axe.id}_tmp_{idx}.webp"
                    # Döp om originalfilen
                    if old_path != temp_path and default_storage.exists(old_path):
                        with default_storage.open(old_path, "rb") as old_file:
                            default_storage.save(temp_path, old_file)
                        default_storage.delete(old_path)
                    temp_paths.append((image, temp_path, file_ext))
                    # Döp om .webp om den finns
                    if default_storage.exists(old_webp):
                        try:
                            with default_storage.open(old_webp, "rb") as old_webp_file:
                                default_storage.save(temp_webp, old_webp_file)
                            default_storage.delete(old_webp)
                        except Exception:
                            pass
                    temp_webps.append(temp_webp)
                # Steg 2: Döp om till slutgiltiga namn
                for idx, (image, temp_path, file_ext) in enumerate(temp_paths, 1):
                    final_filename = f"{axe.id}{chr(96 + idx)}{file_ext}"
                    final_path = f"axe_images/{final_filename}"
                    # Döp om originalfilen
                    if temp_path != final_path and default_storage.exists(temp_path):
                        with default_storage.open(temp_path, "rb") as temp_file:
                            default_storage.save(final_path, temp_file)
                        default_storage.delete(temp_path)
                    # Döp om .webp om den finns
                    temp_webp = temp_webps[idx - 1]
                    final_webp = f"axe_images/{axe.id}{chr(96 + idx)}.webp"
                    if default_storage.exists(temp_webp):
                        try:
                            with default_storage.open(
                                temp_webp, "rb"
                            ) as temp_webp_file:
                                default_storage.save(final_webp, temp_webp_file)
                            default_storage.delete(temp_webp)
                        except Exception:
                            pass
                    # Uppdatera databasen
                    image.image = final_path
                    image.order = idx
                    image.description = f"Bild {chr(96 + idx).upper()} av {axe.manufacturer.name} {axe.model}"
                    image.save()

            # Omladda sidan för att visa nya bilder
            return redirect("receiving_workflow", pk=axe.pk)

    # Returnera template för GET-requests
    return render(
        request,
        "axes/receiving_workflow.html",
        {
            "axe": axe,
            "measurement_templates": measurement_templates,
            "measurement_form": measurement_form,
            "measurement_types_data": measurement_form.measurement_types_data,
            "measurements": measurements,
            "images": images,
        },
    )


@login_required
@require_http_methods(["POST"])
def update_axe_status(request, pk):
    """Uppdatera status för en yxa"""
    try:
        axe = get_object_or_404(Axe, pk=pk)
        new_status = request.POST.get("status")

        if new_status in ["KÖPT", "MOTTAGEN"]:
            axe.status = new_status
            axe.save()
            return JsonResponse({"success": True})
        else:
            return JsonResponse({"success": False, "error": "Ogiltig status"})
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)})


@login_required
@require_POST
def add_measurement(request, pk):
    axe = get_object_or_404(Axe, pk=pk)
    measurement_form = MeasurementForm(request.POST)

    if measurement_form.is_valid():
        measurement = measurement_form.save(commit=False)
        measurement.axe = axe
        measurement.save()
        return JsonResponse(
            {"success": True, "message": "Mått lades till framgångsrikt."}
        )
    else:
        # Returnera detaljerade felmeddelanden
        errors = []
        for field, field_errors in measurement_form.errors.items():
            for error in field_errors:
                errors.append(f"{field}: {error}")

        return JsonResponse(
            {
                "success": False,
                "error": "; ".join(errors) if errors else "Ogiltig måttdata.",
            },
            status=400,
        )


@login_required
@require_POST
def add_measurements_from_template(request, pk):
    axe = get_object_or_404(Axe, pk=pk)

    # Hämta measurements från POST-data
    measurements_data = []
    i = 0
    while f"measurements[{i}][name]" in request.POST:
        name = request.POST.get(f"measurements[{i}][name]")
        value = request.POST.get(f"measurements[{i}][value]")
        unit = request.POST.get(f"measurements[{i}][unit]")

        if name and value and unit:
            try:
                value = float(value)
                measurements_data.append({"name": name, "value": value, "unit": unit})
            except ValueError:
                return JsonResponse(
                    {"error": f"Ogiltigt värde för {name}: {value}"}, status=400
                )
        i += 1

    if not measurements_data:
        return JsonResponse({"error": "Inga giltiga mått att lägga till."}, status=400)

    # Skapa mått
    created_count = 0
    for measurement_data in measurements_data:
        measurement = Measurement(
            axe=axe,
            name=measurement_data["name"],
            value=measurement_data["value"],
            unit=measurement_data["unit"],
        )
        measurement.save()
        created_count += 1

    return JsonResponse(
        {"success": True, "message": f"{created_count} mått lades till framgångsrikt."}
    )


@login_required
@require_POST
def delete_measurement(request, pk, measurement_id):
    axe = get_object_or_404(Axe, pk=pk)
    try:
        measurement = Measurement.objects.get(id=measurement_id)
        if measurement.axe == axe:
            measurement.delete()
            return JsonResponse(
                {"success": True, "message": "Mått borttaget framgångsrikt."}
            )
        else:
            return JsonResponse(
                {"success": False, "error": "Ogiltigt mått-ID."}, status=400
            )
    except Measurement.DoesNotExist:
        return JsonResponse(
            {"success": False, "error": "Mått hittades inte."}, status=404
        )


@login_required
@require_POST
def update_measurement(request, pk, measurement_id):
    axe = get_object_or_404(Axe, pk=pk)
    try:
        measurement = Measurement.objects.get(id=measurement_id)
        if measurement.axe == axe:
            measurement_form = MeasurementForm(request.POST, instance=measurement)
            if measurement_form.is_valid():
                measurement = measurement_form.save(commit=False)
                measurement.axe = axe
                measurement.save()
                return JsonResponse(
                    {"success": True, "message": "Mått uppdaterat framgångsrikt."}
                )
            else:
                return JsonResponse(
                    {"success": False, "error": "Ogiltig måttdata."}, status=400
                )
        else:
            return JsonResponse(
                {"success": False, "error": "Ogiltigt mått-ID."}, status=400
            )
    except Measurement.DoesNotExist:
        return JsonResponse(
            {"success": False, "error": "Mått hittades inte."}, status=404
        )


def statistics_dashboard(request):
    """Dedikerad statistik-sida för hela samlingen"""
    visible = visible_kinds(request)

    # Grundläggande statistik
    total_axes = Axe.objects.count()
    total_manufacturers = Manufacturer.objects.count()
    total_contacts = Contact.objects.count()
    total_transactions = Transaction.objects.count()

    # Status-statistik
    bought_axes = Axe.objects.filter(status="KÖPT").count()
    received_axes = Axe.objects.filter(status="MOTTAGEN").count()

    # Transaktionsstatistik
    buy_transactions = Transaction.objects.filter(type="KÖP")
    sale_transactions = Transaction.objects.filter(type="SÄLJ")

    total_buy_value = buy_transactions.aggregate(total=Sum("price"))["total"] or 0
    total_sale_value = sale_transactions.aggregate(total=Sum("price"))["total"] or 0
    total_buy_shipping = (
        buy_transactions.aggregate(total=Sum("shipping_cost"))["total"] or 0
    )
    total_sale_shipping = (
        sale_transactions.aggregate(total=Sum("shipping_cost"))["total"] or 0
    )

    total_profit = total_sale_value - total_buy_value
    total_profit_with_shipping = (total_sale_value + total_sale_shipping) - (
        total_buy_value + total_buy_shipping
    )

    # Mest populära tillverkare (top 5)
    top_manufacturers = Manufacturer.objects.annotate(total_axes=Count("axe")).order_by(
        "-total_axes"
    )[:5]

    # Dyraste köp (top 5)
    most_expensive_buys = (
        Transaction.objects.filter(type="KÖP")
        .select_related("axe__manufacturer")
        .order_by("-price")[:5]
    )

    # Dyraste försäljningar (top 5)
    most_expensive_sales = (
        Transaction.objects.filter(type="SÄLJ")
        .select_related("axe__manufacturer")
        .order_by("-price")[:5]
    )

    # Billigaste köp (top 5)
    cheapest_buys = (
        Transaction.objects.filter(type="KÖP")
        .select_related("axe__manufacturer")
        .order_by("price")[:5]
    )

    # Billigaste försäljningar (top 5)
    cheapest_sales = (
        Transaction.objects.filter(type="SÄLJ")
        .select_related("axe__manufacturer")
        .order_by("price")[:5]
    )

    # Mest aktiva plattformar (top 5)
    top_platforms = Platform.objects.annotate(
        transaction_count=Count("transaction")
    ).order_by("-transaction_count")[:5]

    # Mest aktiva kontakter (top 5)
    top_contacts = Contact.objects.annotate(
        transaction_count=Count("transaction")
    ).order_by("-transaction_count")[:5]

    # Genomsnittsstatistik
    avg_price_per_axe = total_buy_value / total_axes if total_axes > 0 else 0
    avg_profit_per_axe = total_profit / total_axes if total_axes > 0 else 0
    avg_transactions_per_axe = total_transactions / total_axes if total_axes > 0 else 0

    # Sålda yxor
    sold_axes = Axe.objects.filter(transactions__type="SÄLJ").distinct().count()
    sold_axes_percentage = (sold_axes / total_axes * 100) if total_axes > 0 else 0

    # NAJ-medlemmar
    naj_members = Contact.objects.filter(is_naj_member=True).count()
    naj_percentage = (naj_members / total_contacts * 100) if total_contacts > 0 else 0

    # Data för kombinerad tidslinje - inköp vs samling över tid
    # Hämta alla transaktioner sorterade efter datum
    all_transactions = Transaction.objects.select_related("axe").order_by(
        "transaction_date"
    )

    # Skapa data för Chart.js
    chart_labels = []
    bought_data = []
    collection_data = []

    # Gruppera transaktioner per månad
    current_month = None
    monthly_buys = 0
    monthly_sales = 0
    cumulative_buys = 0
    cumulative_sales = 0

    for transaction in all_transactions:
        # Gruppera per månad
        transaction_month = transaction.transaction_date.replace(day=1)

        if current_month is None:
            current_month = transaction_month
        elif transaction_month != current_month:
            # Spara data för föregående månad
            month_str = current_month.strftime("%b %Y")
            chart_labels.append(month_str)
            bought_data.append(cumulative_buys)
            collection_data.append(cumulative_buys - cumulative_sales)

            # Nollställ månadsräknare
            monthly_buys = 0
            monthly_sales = 0
            current_month = transaction_month

        # Räkna transaktioner
        if transaction.type == "KÖP":
            monthly_buys += 1
            cumulative_buys += 1
        elif transaction.type == "SÄLJ":
            monthly_sales += 1
            cumulative_sales += 1

    # Lägg till sista månaden om det finns data
    if current_month is not None:
        month_str = current_month.strftime("%b %Y")
        chart_labels.append(month_str)
        bought_data.append(cumulative_buys)
        collection_data.append(cumulative_buys - cumulative_sales)

    # Om vi inte har någon data, skapa en tom graf
    if not chart_labels:
        chart_labels = ["Ingen data"]
        bought_data = [0]
        collection_data = [0]

    # Data för ekonomisk stapeldiagram - transaktionsvärden per månad
    # Skapa en dictionary för att samla värden per månad
    monthly_data = {}

    for transaction in all_transactions:
        # Gruppera per månad
        month_key = transaction.transaction_date.strftime("%b %Y")

        if month_key not in monthly_data:
            monthly_data[month_key] = {"buy": 0, "sale": 0}

        # Räkna ekonomiska värden per månad
        if transaction.type == "KÖP":
            monthly_data[month_key]["buy"] += float(transaction.price)
        elif transaction.type == "SÄLJ":
            monthly_data[month_key]["sale"] += float(transaction.price)

    # Skapa arrays för Chart.js
    financial_labels = []
    buy_values = []
    sale_values = []

    # Använd samma månader som yxgrafen för konsistens
    for month in chart_labels:
        financial_labels.append(month)
        if month in monthly_data:
            buy_values.append(monthly_data[month]["buy"])
            sale_values.append(monthly_data[month]["sale"])
        else:
            buy_values.append(0)
            sale_values.append(0)

    # Data för mest aktiva månader (antal transaktioner per månad, köp/sälj)
    monthly_activity = {}
    for transaction in all_transactions:
        month_key = transaction.transaction_date.strftime("%b %Y")
        if month_key not in monthly_activity:
            monthly_activity[month_key] = {"buy": 0, "sale": 0}
        if transaction.type == "KÖP":
            monthly_activity[month_key]["buy"] += 1
        elif transaction.type == "SÄLJ":
            monthly_activity[month_key]["sale"] += 1
    # Skapa arrays för Chart.js (använd samma ordning som övriga diagram)
    activity_labels = []
    activity_buys = []
    activity_sales = []
    for month in chart_labels:
        activity_labels.append(month)
        if month in monthly_activity:
            activity_buys.append(monthly_activity[month]["buy"])
            activity_sales.append(monthly_activity[month]["sale"])
        else:
            activity_buys.append(0)
            activity_sales.append(0)

    # Data för senaste aktivitet
    latest_purchases = Transaction.objects.filter(type="KÖP").order_by(
        "-transaction_date"
    )[:5]
    latest_sales = Transaction.objects.filter(type="SÄLJ").order_by(
        "-transaction_date"
    )[:5]
    latest_axes = Axe.objects.all().order_by("-id")[:5]

    # Ta bort det besökaren inte får se innan datan når mallen. Ordningen är
    # satt av de ofiltrerade frågorna ovan, så inget annat ändras.
    if not visible.prices:
        total_buy_value = total_sale_value = 0
        total_buy_shipping = total_sale_shipping = 0
        total_profit = total_profit_with_shipping = 0
        avg_price_per_axe = avg_profit_per_axe = 0
        most_expensive_buys = most_expensive_sales = []
        cheapest_buys = cheapest_sales = []
        financial_labels, buy_values, sale_values = [], [], []
    if not visible.platforms:
        top_platforms = []
    if not request.user.is_authenticated:
        # Kontaktstatistiken är bara till för inloggade, oavsett flagga.
        total_contacts = naj_members = naj_percentage = 0
        top_contacts = []
    most_expensive_buys = redact_transactions(list(most_expensive_buys), visible)
    most_expensive_sales = redact_transactions(list(most_expensive_sales), visible)
    cheapest_buys = redact_transactions(list(cheapest_buys), visible)
    cheapest_sales = redact_transactions(list(cheapest_sales), visible)
    latest_purchases = redact_transactions(list(latest_purchases), visible)
    latest_sales = redact_transactions(list(latest_sales), visible)

    context = {
        "can_see_prices": visible.prices,
        # Grundläggande statistik
        "total_axes": total_axes,
        "total_manufacturers": total_manufacturers,
        "total_contacts": total_contacts,
        "total_transactions": total_transactions,
        # Status-statistik
        "bought_axes": bought_axes,
        "received_axes": received_axes,
        # Transaktionsstatistik
        "buy_transactions": buy_transactions.count(),
        "sale_transactions": sale_transactions.count(),
        "total_buy_value": total_buy_value,
        "total_sale_value": total_sale_value,
        "total_buy_shipping": total_buy_shipping,
        "total_sale_shipping": total_sale_shipping,
        "total_profit": total_profit,
        "total_profit_with_shipping": total_profit_with_shipping,
        # Topplistor
        "top_manufacturers": top_manufacturers,
        "most_expensive_buys": most_expensive_buys,
        "most_expensive_sales": most_expensive_sales,
        "cheapest_buys": cheapest_buys,
        "cheapest_sales": cheapest_sales,
        "top_platforms": top_platforms,
        "top_contacts": top_contacts,
        # Genomsnitt
        "avg_price_per_axe": avg_price_per_axe,
        "avg_profit_per_axe": avg_profit_per_axe,
        "avg_transactions_per_axe": avg_transactions_per_axe,
        # Procentuell statistik
        "sold_axes": sold_axes,
        "sold_axes_percentage": sold_axes_percentage,
        "naj_members": naj_members,
        "naj_percentage": naj_percentage,
        # Chart data
        "chart_labels": chart_labels,
        "bought_data": bought_data,
        "collection_data": collection_data,
        "financial_labels": financial_labels,
        "buy_values": buy_values,
        "sale_values": sale_values,
        "activity_labels": activity_labels,
        "activity_buys": activity_buys,
        "activity_sales": activity_sales,
        "latest_purchases": latest_purchases,
        "latest_sales": latest_sales,
        "latest_axes": latest_axes,
    }

    return render(request, "axes/statistics_dashboard.html", context)


@ajax_login_required
@require_http_methods(["GET"])
def get_latest_axe_info(request):
    """Hämta information om den senaste yxan för att visa i modalen"""
    try:
        latest_axe = (
            Axe.objects.select_related("manufacturer")
            .prefetch_related("images", "transactions")
            .order_by("-id")
            .first()
        )

        if not latest_axe:
            return JsonResponse({"success": False, "message": "Inga yxor att ta bort"})

        # Hämta kontakt från senaste transaktionen
        latest_transaction = latest_axe.transactions.order_by(
            "-transaction_date"
        ).first()
        contact_name = (
            latest_transaction.contact.name
            if latest_transaction and latest_transaction.contact
            else None
        )

        return JsonResponse(
            {
                "success": True,
                "axe": {
                    "id": latest_axe.id,
                    "manufacturer": latest_axe.manufacturer.name,
                    "model": latest_axe.model,
                    "image_count": latest_axe.images.count(),
                    "transaction_count": latest_axe.transactions.count(),
                    "contact_name": contact_name,
                },
            }
        )
    except Exception as e:
        return JsonResponse(
            {"success": False, "message": f"Fel vid hämtning av information: {str(e)}"}
        )


@ajax_login_required
@require_http_methods(["POST"])
def delete_latest_axe(request):
    """Ta bort en yxa med valfria kopplade data"""
    try:
        axe_id = request.POST.get("axe_id")
        if axe_id:
            # Ta bort specifik yxa
            axe = get_object_or_404(
                Axe.objects.select_related("manufacturer").prefetch_related(
                    "images", "transactions__contact"
                ),
                pk=axe_id,
            )
        else:
            # Fallback: ta bort den senaste yxan
            axe = (
                Axe.objects.select_related("manufacturer")
                .prefetch_related("images", "transactions__contact")
                .order_by("-id")
                .first()
            )

        if not axe:
            messages.error(request, "Inga yxor att ta bort")
            return redirect("axe_list")

        # Kontrollera att det är den senaste yxan
        if not axe.is_latest:
            messages.error(request, "Endast den senaste yxan kan tas bort")
            return redirect("axe_detail", pk=axe.id)

        delete_images = request.POST.get("delete_images") == "on"
        delete_transactions = request.POST.get("delete_transactions") == "on"
        delete_contact = request.POST.get("delete_contact") == "on"

        axe_info = f"{axe.manufacturer.name} - {axe.model} (ID: {axe.id})"

        # Samla kontakter som kan tas bort
        contacts_to_delete = set()
        if delete_contact:
            for transaction in axe.transactions.all():
                if transaction.contact:
                    # Kontrollera om kontakten är kopplad till andra yxor
                    if transaction.contact.unique_axes_count == 1:
                        contacts_to_delete.add(transaction.contact)
                    else:
                        messages.warning(
                            request,
                            f'Kontakt "{transaction.contact.name}" kunde inte tas bort eftersom den är kopplad till andra yxor.',
                        )

        # Hantera bilder - antingen ta bort eller flytta till okopplade bilder
        image_count = axe.images.count()
        if image_count > 0:
            if delete_images:
                # Ta bort bilderna
                result = move_images_to_unlinked_folder(
                    axe.images.all(), delete_images=True
                )
                if result["deleted"] > 0:
                    messages.info(request, f'{result["deleted"]} bilder togs bort.')
            else:
                # Flytta bilderna till okopplade bilder
                result = move_images_to_unlinked_folder(
                    axe.images.all(), delete_images=False
                )
                if result["moved"] > 0:
                    messages.info(
                        request,
                        f'{result["moved"]} bilder flyttades till okopplade bilder (timestamp: {result["timestamp"]}).',
                    )
                if result["errors"] > 0:
                    messages.warning(
                        request, f'{result["errors"]} bilder kunde inte flyttas.'
                    )

        # Ta bort yxan (detta tar automatiskt bort mått och eventuellt kvarvarande bilder)
        deleted_axe_id = axe.id
        axe.delete()

        # Ta bort transaktioner om valt
        if not delete_transactions:
            # Återställ transaktionerna (de togs bort med yxan)
            # Detta är komplex, så vi varnar användaren
            messages.warning(
                request, "Transaktioner togs bort med yxan. Detta kan inte ångras."
            )

        # Ta bort kontakter om valt
        for contact in contacts_to_delete:
            contact.delete()
            messages.info(
                request,
                f'Kontakt "{contact.name}" togs bort eftersom den inte användes av andra yxor.',
            )

        # Återställ nästa ID om det var den senaste yxan
        NextAxeID.reset_if_last_axe_deleted(deleted_axe_id)

        messages.success(request, f'Yxa "{axe_info}" togs bort framgångsrikt.')

    except Exception as e:
        messages.error(request, f"Fel vid borttagning av yxa: {str(e)}")

    return redirect("axe_list")


@login_required
def unlinked_images_view(request):
    """Visa och hantera okopplade bilder"""
    import glob
    import os
    from datetime import datetime

    unlinked_base_folder = os.path.join(settings.MEDIA_ROOT, "unlinked_images")

    if not os.path.exists(unlinked_base_folder):
        return render(
            request,
            "axes/unlinked_images.html",
            {
                "axe_groups": [],
                "manufacturer_groups": [],
                "total_count": 0,
                "total_size": 0,
            },
        )

    # Hämta alla bildfiler i båda mapparna (exkluderar .webp för webboptimering)
    image_extensions = ["*.jpg", "*.jpeg", "*.png", "*.gif", "*.bmp"]

    # Yxbilder
    axe_folder = os.path.join(unlinked_base_folder, "axes")
    axe_files = []
    if os.path.exists(axe_folder):
        for ext in image_extensions:
            axe_files.extend(glob.glob(os.path.join(axe_folder, ext)))

    # Tillverkarbilder
    manufacturer_folder = os.path.join(unlinked_base_folder, "manufacturers")
    manufacturer_files = []
    if os.path.exists(manufacturer_folder):
        for ext in image_extensions:
            manufacturer_files.extend(glob.glob(os.path.join(manufacturer_folder, ext)))

    # Gruppera yxbilder efter yx-ID
    axe_groups = {}
    for file_path in axe_files:
        filename = os.path.basename(file_path)
        file_size = os.path.getsize(file_path)

        # Extrahera yx-ID från filnamnet (t.ex. "yxa-123-20250717_225600-a.jpg" -> "123")
        if filename.startswith("yxa-"):
            parts = filename.split("-")
            if len(parts) >= 3:
                axe_id = parts[1]
                timestamp_part = parts[2]
                try:
                    timestamp_obj = datetime.strptime(timestamp_part, "%Y%m%d_%H%M%S")
                    formatted_timestamp = timestamp_obj.strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    formatted_timestamp = timestamp_part

                if axe_id not in axe_groups:
                    axe_groups[axe_id] = {
                        "axe_id": axe_id,
                        "timestamp": formatted_timestamp,
                        "images": [],
                    }

                axe_groups[axe_id]["images"].append(
                    {
                        "filename": filename,
                        "file_path": file_path,
                        "url": f"/media/unlinked_images/axes/{filename}",
                        "size": file_size,
                        "size_formatted": (
                            f"{file_size / 1024:.1f} KB"
                            if file_size < 1024 * 1024
                            else f"{file_size / (1024*1024):.1f} MB"
                        ),
                    }
                )

    # Gruppera tillverkarbilder efter tillverkare
    manufacturer_groups = {}
    for file_path in manufacturer_files:
        filename = os.path.basename(file_path)
        file_size = os.path.getsize(file_path)

        # Extrahera tillverkarnamn och ID från filnamnet (t.ex. "Hults_bruk-15-20250717_225600-a.jpg")
        if "-" in filename:
            parts = filename.split("-")
            if len(parts) >= 4:
                manufacturer_name = parts[0].replace("_", " ")
                manufacturer_id = parts[1]
                timestamp_part = parts[2]
                try:
                    timestamp_obj = datetime.strptime(timestamp_part, "%Y%m%d_%H%M%S")
                    formatted_timestamp = timestamp_obj.strftime("%Y-%m-%d %H:%M:%S")
                except ValueError:
                    formatted_timestamp = timestamp_part

                group_key = f"{manufacturer_name}-{manufacturer_id}"
                if group_key not in manufacturer_groups:
                    manufacturer_groups[group_key] = {
                        "manufacturer_name": manufacturer_name,
                        "manufacturer_id": manufacturer_id,
                        "timestamp": formatted_timestamp,
                        "images": [],
                    }

                manufacturer_groups[group_key]["images"].append(
                    {
                        "filename": filename,
                        "file_path": file_path,
                        "url": f"/media/unlinked_images/manufacturers/{filename}",
                        "size": file_size,
                        "size_formatted": (
                            f"{file_size / 1024:.1f} KB"
                            if file_size < 1024 * 1024
                            else f"{file_size / (1024*1024):.1f} MB"
                        ),
                    }
                )

    # Sortera grupper efter timestamp (nyaste först)
    sorted_axe_groups = sorted(
        axe_groups.values(), key=lambda x: x["timestamp"], reverse=True
    )
    sorted_manufacturer_groups = sorted(
        manufacturer_groups.values(), key=lambda x: x["timestamp"], reverse=True
    )

    # Beräkna total statistik
    total_count = len(axe_files) + len(manufacturer_files)
    total_size = sum(os.path.getsize(f) for f in axe_files + manufacturer_files)

    context = {
        "axe_groups": sorted_axe_groups,
        "manufacturer_groups": sorted_manufacturer_groups,
        "total_count": total_count,
        "total_size": total_size,
        "total_size_formatted": (
            f"{total_size / 1024:.1f} KB"
            if total_size < 1024 * 1024
            else f"{total_size / (1024*1024):.1f} MB"
        ),
        "axe_count": len(axe_files),
        "manufacturer_count": len(manufacturer_files),
    }

    return render(request, "axes/unlinked_images.html", context)


@ajax_login_required
@require_POST
def delete_unlinked_image(request):
    """Ta bort en okopplad bild (både original och .webp-version)"""
    try:
        filename = request.POST.get("filename")
        image_type = request.POST.get("type", "axe")  # 'axe' eller 'manufacturer'
        if not filename:
            return JsonResponse({"success": False, "error": "Inget filnamn angivet"})

        # Bestäm rätt mapp baserat på bildtyp
        if image_type == "manufacturer":
            folder = "manufacturers"
        else:
            folder = "axes"

        folder_path = os.path.join(settings.MEDIA_ROOT, "unlinked_images", folder)
        file_path = resolve_file_in_dir(folder_path, filename)
        if file_path is None:
            return JsonResponse(
                {"success": False, "error": "Ogiltigt filnamn"}, status=400
            )

        if os.path.exists(file_path):
            # Ta bort originalfilen
            os.remove(file_path)

            # Ta bort även .webp-versionen om den finns
            name_without_ext = os.path.splitext(filename)[0]
            webp_path = resolve_file_in_dir(folder_path, f"{name_without_ext}.webp")
            if webp_path and os.path.exists(webp_path):
                os.remove(webp_path)

            return JsonResponse({"success": True})
        else:
            return JsonResponse({"success": False, "error": "Filen hittades inte"})

    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)})


@ajax_login_required
@require_POST
def download_unlinked_images(request):
    """Ladda ner valda eller alla okopplade bilder som ZIP-fil"""
    import zipfile
    import tempfile
    from django.http import HttpResponse

    try:
        unlinked_base_folder = os.path.join(settings.MEDIA_ROOT, "unlinked_images")

        if not os.path.exists(unlinked_base_folder):
            return JsonResponse(
                {"success": False, "error": "Inga okopplade bilder att ladda ner"}
            )

        # Kontrollera om specifika filer är valda
        selected_files = request.POST.getlist("selected_files")
        selected_types = request.POST.getlist(
            "selected_types"
        )  # 'axe' eller 'manufacturer'

        # Avvisa hela anropet om något filnamn inte är ett rent basnamn
        if any(
            resolve_file_in_dir(unlinked_base_folder, name) is None
            for name in selected_files
        ):
            return JsonResponse(
                {"success": False, "error": "Ogiltigt filnamn"}, status=400
            )

        # Skapa temporär ZIP-fil
        with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp_file:
            with zipfile.ZipFile(tmp_file.name, "w") as zipf:
                if selected_files and selected_types:
                    # Ladda ner endast valda filer
                    for i, filename in enumerate(selected_files):
                        if i < len(selected_types):
                            image_type = selected_types[i]
                            if image_type == "manufacturer":
                                folder = "manufacturers"
                            else:
                                folder = "axes"

                            file_path = resolve_file_in_dir(
                                os.path.join(unlinked_base_folder, folder), filename
                            )
                            if (
                                file_path
                                and os.path.exists(file_path)
                                and not filename.endswith(".webp")
                            ):
                                # Lägg till i ZIP med mappstruktur
                                arcname = os.path.join(folder, filename)
                                zipf.write(file_path, arcname)
                else:
                    # Ladda ner alla filer (fallback för GET-requests)
                    for root, dirs, files in os.walk(unlinked_base_folder):
                        for file in files:
                            file_path = os.path.join(root, file)
                            # Hoppa över symlänkar som pekar utanför mappen
                            if os.path.realpath(file_path) != os.path.join(
                                os.path.realpath(root), file
                            ):
                                continue
                            # Exkludera .webp-filer från ZIP-nedladdning
                            if not file.endswith(".webp"):
                                arcname = os.path.relpath(
                                    file_path, unlinked_base_folder
                                )
                                zipf.write(file_path, arcname)

        # Läs ZIP-filen och skicka som response
        with open(tmp_file.name, "rb") as f:
            response = HttpResponse(f.read(), content_type="application/zip")
            if selected_files:
                response["Content-Disposition"] = (
                    'attachment; filename="valda_bilder.zip"'
                )
            else:
                response["Content-Disposition"] = (
                    'attachment; filename="okopplade_bilder.zip"'
                )

        # Ta bort temporär fil
        os.unlink(tmp_file.name)

        return response

    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)})


@ajax_login_required
@require_POST
def bulk_move_axe_images_to_unlinked(request):
    """Flyttar flera yxbilder till okopplade bilder via AJAX i en transaktion"""
    try:
        data = json.loads(request.body)
        image_ids = data.get("image_ids", [])
        if not image_ids:
            return JsonResponse(
                {"success": False, "error": "Inga bilder valda"}, status=400
            )

        images = AxeImage.objects.filter(id__in=image_ids)
        if not images.exists():
            return JsonResponse(
                {"success": False, "error": "Inga bilder hittades"}, status=404
            )

        with transaction.atomic():
            result = move_images_to_unlinked_folder(images)

        return JsonResponse(
            {
                "success": True,
                "moved_count": result["moved"],
                "error_count": result["errors"],
            }
        )
    except json.JSONDecodeError:
        return JsonResponse(
            {"success": False, "error": "Ogiltig JSON-data"}, status=400
        )
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


@ajax_login_required
@require_POST
def bulk_download_axe_images(request):
    """Ladda ner valda yxbilder som ZIP-fil"""
    import zipfile
    import tempfile

    try:
        image_ids = request.POST.getlist("image_ids")
        if not image_ids:
            return JsonResponse(
                {"success": False, "error": "Inga bilder valda"}, status=400
            )

        images = AxeImage.objects.filter(id__in=image_ids)
        if not images.exists():
            return JsonResponse(
                {"success": False, "error": "Inga bilder hittades"}, status=404
            )

        used_names = set()
        with tempfile.NamedTemporaryFile(delete=False, suffix=".zip") as tmp_file:
            with zipfile.ZipFile(tmp_file.name, "w") as zipf:
                for image in images:
                    if (
                        image.image
                        and image.image.name
                        and os.path.exists(image.image.path)
                    ):
                        arcname = os.path.basename(image.image.name)
                        if arcname in used_names:
                            arcname = f"{image.id}_{arcname}"
                        used_names.add(arcname)
                        zipf.write(image.image.path, arcname)

        with open(tmp_file.name, "rb") as f:
            response = HttpResponse(f.read(), content_type="application/zip")
            response["Content-Disposition"] = 'attachment; filename="yxbilder.zip"'

        os.unlink(tmp_file.name)
        return response
    except Exception as e:
        return JsonResponse({"success": False, "error": str(e)}, status=500)


def _download_auction_images(axe, image_urls):
    """Ladda ner och spara auktionsbilder automatiskt"""
    if not image_urls:
        return

    max_order = axe.images.aggregate(Max("order"))["order__max"] or 0

    for i, image_url in enumerate(image_urls, 1):
        if image_url and image_url.startswith("http"):
            try:
                response = requests.get(image_url, timeout=15)
                if response.status_code == 200:
                    # Bestäm filändelse baserat på URL eller Content-Type
                    file_extension = os.path.splitext(urlparse(image_url).path)[1]
                    if not file_extension:
                        content_type = response.headers.get("content-type", "")
                        if "jpeg" in content_type or "jpg" in content_type:
                            file_extension = ".jpg"
                        elif "png" in content_type:
                            file_extension = ".png"
                        elif "webp" in content_type:
                            file_extension = ".webp"
                        else:
                            file_extension = ".jpg"  # Fallback

                    # Skapa unikt filnamn
                    filename = f"{axe.id}_{uuid.uuid4().hex[:8]}{file_extension}"
                    image_file = ContentFile(response.content, name=filename)

                    # Skapa AxeImage-objekt
                    axe_image = AxeImage(
                        axe=axe,
                        image=image_file,
                        order=max_order + i,
                        description=f"Auktionsbild {i} från Tradera",
                    )
                    axe_image.save()

                    logger.info(
                        f"Laddade ner auktionsbild {i} för yxa {axe.id}: {image_url}"
                    )

            except Exception as e:
                logger.error(
                    f"Fel vid nedladdning av auktionsbild {i} för yxa {axe.id}: {e}"
                )
                continue
