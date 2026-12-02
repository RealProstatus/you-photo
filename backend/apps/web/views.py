"""Session-authenticated customer views backed by the common order API."""

from collections.abc import Callable
from functools import wraps
from uuid import UUID

from api.orders import photo_download_url
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.core.enums import OrderType, UserRole
from apps.core.models import Order, PhotoFile, User
from apps.core.services.accounts import authenticate_login, register_client

from .forms import ConsentForm, LoginForm, RegistrationForm
from .throttling import limit_account_posts


def customer_required(view: Callable) -> Callable:
    """Require the customer's own authenticated web session."""

    @wraps(view)
    @never_cache
    def protected(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), reverse("web:login"))
        if request.user.role != UserRole.CLIENT:
            return render(request, "web/staff_only.html", status=403)
        return view(request, *args, **kwargs)

    return protected


def _safe_next(request: HttpRequest) -> str:
    destination = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(
        destination, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return destination
    return ""


@require_safe
def home(request: HttpRequest) -> HttpResponse:
    """Open the order cabinet or the login page."""
    return redirect("web:orders" if request.user.is_authenticated else "web:login")


@never_cache
@require_http_methods(["GET", "POST"])
@limit_account_posts
def sign_in(request: HttpRequest) -> HttpResponse:
    """Authenticate customer credentials and honor a safe return path."""
    next_url = _safe_next(request)
    form = LoginForm(request.POST if request.method == "POST" else None)
    if request.user.is_authenticated and request.user.role == UserRole.CLIENT:
        return redirect(next_url or reverse("web:orders"))

    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            user = authenticate(
                request,
                login=authenticate_login(form.cleaned_data["login"]),
                password=form.cleaned_data["password"],
            )
            if user is None:
                form.add_error(None, "Неверные данные для входа или учётная запись заблокирована.")
                status = 401
            elif user.role != UserRole.CLIENT:
                return render(request, "web/staff_only.html", status=403)
            else:
                login(request, user)
                return redirect(next_url or reverse("web:orders"))
    return render(request, "web/login.html", {"form": form, "next_url": next_url}, status=status)


@never_cache
@require_http_methods(["GET", "POST"])
@limit_account_posts
def register(request: HttpRequest) -> HttpResponse:
    """Create a customer account and start an authenticated web session."""
    next_url = _safe_next(request)
    form = RegistrationForm(request.POST if request.method == "POST" else None)
    if request.user.is_authenticated and request.user.role == UserRole.CLIENT:
        return redirect(next_url or reverse("web:orders"))

    if request.method == "POST" and form.is_valid():
        registration_fields = {
            field: value
            for field, value in form.cleaned_data.items()
            if field != "password_confirm"
        }
        try:
            user = register_client(**registration_fields)
        except ValidationError as error:
            if hasattr(error, "message_dict"):
                for field, messages in error.message_dict.items():
                    form.add_error(field if field in form.fields else None, messages)
            else:
                form.add_error(None, error)
        else:
            login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
            return redirect(next_url or reverse("web:profile"))

    return render(
        request,
        "web/register.html",
        {"form": form, "next_url": next_url},
        status=400 if request.method == "POST" else 200,
    )


@require_POST
def sign_out(request: HttpRequest) -> HttpResponse:
    """End the browser session."""
    logout(request)
    return redirect("web:login")


@require_http_methods(["GET", "POST"])
@customer_required
def profile(request: HttpRequest) -> HttpResponse:
    """Show contacts and record consent for customers with existing accounts."""
    consent = ConsentForm(request.POST if request.method == "POST" else None)
    next_url = _safe_next(request)
    if request.method == "POST" and consent.is_valid():
        User.objects.filter(pk=request.user.pk, pdn_consent_at__isnull=True).update(
            pdn_consent_at=timezone.now()
        )
        return redirect(next_url or reverse("web:profile"))
    return render(
        request,
        "web/profile.html",
        {"consent_form": consent, "next_url": next_url},
        status=400 if request.method == "POST" else 200,
    )


@require_safe
@customer_required
def order_list(request: HttpRequest) -> HttpResponse:
    """Display the customer's online orders and their pickup salons."""
    orders = (
        Order.objects.filter(client=request.user, order_type=OrderType.ONLINE)
        .select_related("pickup_salon")
        .order_by("-created_at", "id")
    )
    return render(request, "web/order_list.html", {"orders": orders})


@require_safe
@customer_required
def order_create(request: HttpRequest) -> HttpResponse:
    """Open order entry with any draft photos that already belong to this customer."""
    if request.user.pdn_consent_at is None:
        return redirect(reverse("web:profile", query={"next": reverse("web:order_create")}))
    drafts = PhotoFile.objects.filter(
        uploaded_by=request.user, order__isnull=True, is_deleted_from_storage=False
    ).values("id", "original_name", "file_format", "size_bytes")
    return render(request, "web/order_create.html", {"draft_photos": list(drafts)})


@require_safe
@customer_required
def order_detail(request: HttpRequest, order_id: UUID) -> HttpResponse:
    """Show an order card exclusively to the customer who owns the order."""
    order = get_object_or_404(
        Order.objects.select_related("pickup_salon", "assigned_salon"),
        id=order_id,
        client=request.user,
        order_type=OrderType.ONLINE,
    )
    photos = [
        {
            "id": photo.pk,
            "original_name": photo.original_name,
            "download_url": photo_download_url(photo, request.user),
        }
        for photo in order.photos.filter(
            order_items__order=order, is_deleted_from_storage=False
        ).distinct()
    ]
    return render(request, "web/order_detail.html", {"order": order, "photos": photos})
