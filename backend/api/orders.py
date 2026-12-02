"""Order API endpoints shared by the client portal and staff workstation."""

from io import BytesIO
from typing import Any
from uuid import UUID

from apps.core.enums import DocumentStandard, OrderStatus, UserRole
from apps.core.models import Order, PhotoFile, Service, User
from apps.core.services import orders as workflow
from apps.core.services.photos import discard_photo, upload_photo
from apps.core.services.pricing import DOCUMENT_SERVICE_TYPE, calculate_prices, document_quote
from apps.storage.services import MinioFileStorage
from django.core import signing
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.reverse import reverse

DOWNLOAD_MAX_AGE = 900
DOWNLOAD_SALT = "youphoto.photo-download"
PHOTO_CONTENT_TYPES = {
    "JPEG": "image/jpeg", "PNG": "image/png", "HEIC": "image/heic", "TIFF": "image/tiff",
}


class QuoteItem(serializers.Serializer):
    """Client-specified parameters for one order item."""

    service_id = serializers.PrimaryKeyRelatedField(
        source="service",
        queryset=Service.objects.filter(is_active=True).exclude(service_type=DOCUMENT_SERVICE_TYPE),
    )
    width_cm = serializers.FloatField(min_value=0.01, max_value=10_000)
    height_cm = serializers.FloatField(min_value=0.01, max_value=10_000)
    quantity = serializers.IntegerField(min_value=1, max_value=10_000)
    material = serializers.CharField(max_length=100, allow_blank=True, default="")
    options = serializers.ListField(
        child=serializers.CharField(max_length=100), max_length=50, default=list,
    )


class ItemInput(QuoteItem):
    """Order item tied to a previously uploaded draft photo."""

    photo_id = serializers.UUIDField()


class QuoteInput(serializers.Serializer):
    """One or more fully configured items for a price preview."""

    items = QuoteItem(many=True, allow_empty=False, max_length=200)


class OrderInput(serializers.Serializer):
    """Items and pickup salon for online checkout."""

    pickup_salon_id = serializers.UUIDField()
    items = ItemInput(many=True, allow_empty=False, max_length=200)


class UploadInput(serializers.Serializer):
    """One photo per request so a bad upload leaves other drafts intact."""

    file = serializers.FileField()


class DocumentQuoteInput(serializers.Serializer):
    """Selected document standard and copy count."""

    standard = serializers.ChoiceField(choices=DocumentStandard.choices())
    copies = serializers.IntegerField(min_value=1, max_value=12)


class DocumentInput(DocumentQuoteInput):
    """A cropped photograph and print options for a walk-in client."""

    file = serializers.FileField()


class StatusInput(serializers.Serializer):
    """Requested status and optional audit comment."""

    status = serializers.ChoiceField(choices=OrderStatus.choices())
    comment = serializers.CharField(allow_blank=True, default="", max_length=1000)


class ReassignInput(serializers.Serializer):
    """A replacement fulfillment salon and optional explanation."""

    salon_id = serializers.UUIDField()
    comment = serializers.CharField(allow_blank=True, default="", max_length=1000)


class PickupInput(serializers.Serializer):
    """Explicit payment confirmation and pickup verification."""

    pickup_code = serializers.CharField(max_length=20, allow_blank=True, default="")
    paid = serializers.BooleanField()
    immediate = serializers.BooleanField(default=False)

    def to_internal_value(self, data: dict) -> dict:
        """Accept both spellings of the pickup code in the specifications."""
        if "pickup_code" not in data and "pickupCode" in data:
            data = data.copy()
            data["pickup_code"] = data["pickupCode"]
        return super().to_internal_value(data)


class ClarificationInput(serializers.Serializer):
    """Client approval or a specific replacement for an existing photo."""

    agree_as_is = serializers.BooleanField(default=False)
    photo_id = serializers.UUIDField(required=False)
    replacement_photo_id = serializers.UUIDField(required=False)


def _parsed(serializer_class: type[serializers.Serializer], data: Any) -> dict:
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def photo_download_url(photo: PhotoFile, actor: User) -> str | None:
    """Issue a short-lived URL bound to an authenticated user and photo."""
    if photo.is_deleted_from_storage:
        return None
    route = reverse("api:photo-download", kwargs={"photo_id": photo.pk})
    token = signing.dumps([str(actor.pk), str(photo.pk)], salt=DOWNLOAD_SALT)
    return f"{route}?ticket={token}"


def _photo_data(photo: PhotoFile, actor: User) -> dict:
    return {
        "id": photo.pk,
        "original_name": photo.original_name,
        "file_format": photo.file_format,
        "size_bytes": photo.size_bytes,
        "download_url": photo_download_url(photo, actor),
        "deleted_at": photo.deleted_at,
        "is_deleted_from_storage": photo.is_deleted_from_storage,
    }


def can_download_order_photos(actor: User, order: Order) -> bool:
    """Distinguish source-file access from the pickup salon's order access."""
    return (
        actor.role == UserRole.ADMIN
        or (actor.role == UserRole.CLIENT and actor.pk == order.client_id)
        or (
            actor.role == UserRole.MANAGER and actor.salon_id is not None
            and actor.salon_id == order.assigned_salon_id
        )
    )


def _order_data(
    order: Order, actor: User, *, detail: bool = True, show_walk_in_code: bool = False,
) -> dict:
    data = {
        "id": order.pk,
        "order_number": order.order_number,
        "status": order.status,
        "status_label": order.get_status().label_ru,
        "order_type": order.order_type,
        "total_price": str(order.total_price),
        "assigned_salon_id": order.assigned_salon_id,
        "assigned_salon_name": order.assigned_salon.name if order.assigned_salon_id else None,
        "pickup_salon_id": order.pickup_salon_id,
        "pickup_salon_name": order.pickup_salon.name,
        "pickup_salon_address": order.pickup_salon.address,
        "clarification_comment": order.clarification_comment,
        "created_at": order.created_at,
        "completed_at": order.completed_at,
        "pickup_code": (
            order.pickup_code
            if (order.client_id == actor.pk or show_walk_in_code)
            and order.status != OrderStatus.COMPLETED
            else None
        ),
        "allowed_statuses": workflow.staff_statuses(order, actor),
    }
    if detail:
        items = list(order.items.select_related("service").order_by("pk"))
        current_files = {item.photo_id for item in items}
        data["items"] = [
            {
                "id": item.pk, "photo_id": item.photo_id, "service_id": item.service_id,
                "service_name": item.service.name, "width_cm": item.width_cm,
                "height_cm": item.height_cm, "quantity": item.quantity,
                "material": item.material, "options": item.options,
                "item_price": str(item.item_price),
            }
            for item in items
        ]
        data["photos"] = []
        if can_download_order_photos(actor, order):
            data["photos"] = [
                _photo_data(photo, actor) for photo in order.photos.all()
                if photo.pk in current_files
            ]
        data["history"] = [
            {
                "old_status": entry.old_status, "new_status": entry.new_status,
                "status_label": entry.get_status().label_ru, "comment": entry.comment,
                "changed_at": entry.changed_at,
                **({"actor_id": entry.actor_id} if actor.role != UserRole.CLIENT else {}),
            }
            for entry in order.history.all()
        ]
    return data


def _active_photographer(actor: User) -> None:
    if actor.role != UserRole.MANAGER or not actor.salon_id or not actor.salon.is_active:
        raise PermissionDenied("Услуга доступна менеджеру действующего салона.")


@api_view(["POST"])
def photo_upload(request: Request) -> Response:
    """Store an independently validated photo in the caller's draft."""
    if request.user.role == UserRole.CLIENT and not request.user.pdn_consent_at:
        raise PermissionDenied("Подтвердите согласие на обработку данных.")
    data = _parsed(UploadInput, request.data)
    return Response(
        _photo_data(upload_photo(request.user, data["file"]), request.user),
        status=status.HTTP_201_CREATED,
    )


@api_view(["DELETE"])
def photo_detail(request: Request, photo_id: UUID) -> Response:
    """Discard a draft photograph."""
    discard_photo(request.user, photo_id)
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["GET"])
def photo_download(request: Request, photo_id: UUID) -> FileResponse:
    """Stream a permitted original without exposing local media URLs."""
    photo = get_object_or_404(PhotoFile, pk=photo_id)
    actor = request.user
    permitted = (
        can_download_order_photos(actor, photo.order)
        if photo.order_id is not None
        else photo.uploaded_by_id == actor.pk
    )
    if not permitted:
        raise PermissionDenied("Этот файл недоступен.")
    value = request.query_params.get("ticket")
    if value is not None:
        try:
            ticket = signing.loads(value, salt=DOWNLOAD_SALT, max_age=DOWNLOAD_MAX_AGE)
        except signing.BadSignature as error:
            raise PermissionDenied("Срок действия ссылки истёк. Обновите карточку заказа.") from error
        if ticket != [str(actor.pk), str(photo.pk)]:
            raise PermissionDenied("Эта ссылка недоступна.")
    if photo.is_deleted_from_storage:
        raise NotFound("Срок хранения фотографии истёк.")
    try:
        content = MinioFileStorage().get_file_bytes(photo.file_key)
    except FileNotFoundError as error:
        raise NotFound("Фотография не найдена в хранилище.") from error
    response = FileResponse(
        BytesIO(content), filename=photo.original_name, as_attachment=True,
        content_type=PHOTO_CONTENT_TYPES.get(photo.file_format, "application/octet-stream"),
    )
    response["Cache-Control"] = "private, no-store"
    return response


@api_view(["GET", "POST"])
def orders(request: Request) -> Response:
    """List visible orders or submit an online client order."""
    actor = request.user
    if request.method == "POST":
        data = _parsed(OrderInput, request.data)
        order = workflow.create_online_order(actor, data["pickup_salon_id"], data["items"])
        return Response(_order_data(order, actor), status=status.HTTP_201_CREATED)

    qs = workflow.visible_orders(actor).select_related("assigned_salon", "pickup_salon")
    salon_filter = request.query_params.get("salon_id")
    status_filter = request.query_params.get("status")
    query = request.query_params.get("q", "").strip()
    if salon_filter:
        salon_id = serializers.UUIDField().run_validation(salon_filter)
        qs = qs.filter(assigned_salon_id=salon_id) | qs.filter(pickup_salon_id=salon_id)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if query:
        qs = qs.filter(order_number__icontains=query)
    return Response([_order_data(order, actor, detail=False) for order in qs])


@api_view(["GET"])
def order_detail(request: Request, order_id: UUID) -> Response:
    """Return one visible order with its items, downloads and audit history."""
    actor = request.user
    if not workflow.visible_orders(actor).filter(pk=order_id).exists():
        raise PermissionDenied("Заказ недоступен.")
    order = get_object_or_404(
        Order.objects.select_related("assigned_salon", "pickup_salon"),
        pk=order_id,
    )
    return Response(_order_data(order, actor))


@api_view(["POST"])
def quote(request: Request) -> Response:
    """Calculate all order lines using catalog pricing."""
    data = _parsed(QuoteInput, request.data)
    total, prices = calculate_prices(data["items"])
    return Response({"total_price": str(total), "item_prices": [str(price) for price in prices]})


@api_view(["GET"])
def walk_in_quote(request: Request) -> Response:
    """Preview a document-photo price for an active salon manager."""
    _active_photographer(request.user)
    data = _parsed(DocumentQuoteInput, request.query_params)
    _, price = document_quote(DocumentStandard(data["standard"]), data["copies"])
    return Response({"total_price": str(price)})


@api_view(["POST"])
def walk_in_order(request: Request) -> Response:
    """Persist a confirmed walk-in order with one cropped photo."""
    actor = request.user
    _active_photographer(actor)
    data = _parsed(DocumentInput, request.data)
    standard = DocumentStandard(data["standard"])
    document_quote(standard, data["copies"])
    photo = upload_photo(actor, data["file"])
    try:
        order = workflow.create_document_order(actor, photo.pk, standard, data["copies"])
    except Exception:
        discard_photo(actor, photo.pk)
        raise
    return Response(
        _order_data(order, actor, show_walk_in_code=True), status=status.HTTP_201_CREATED,
    )


@api_view(["POST", "PATCH"])
def change_status(request: Request, order_id: UUID) -> Response:
    """Apply a staff order transition."""
    data = _parsed(StatusInput, request.data)
    order = workflow.update_status(
        request.user, order_id, OrderStatus(data["status"]), data["comment"],
    )
    return Response(_order_data(order, request.user))


@api_view(["POST"])
def reassign(request: Request, order_id: UUID) -> Response:
    """Assign a single alternative fulfillment salon."""
    data = _parsed(ReassignInput, request.data)
    order = workflow.reassign_order(request.user, order_id, data["salon_id"], data["comment"])
    return Response(_order_data(order, request.user))


@api_view(["POST"])
def complete_pickup(request: Request, order_id: UUID) -> Response:
    """Finish handover after payment and code or immediate walk-in verification."""
    data = _parsed(PickupInput, request.data)
    order = workflow.complete_pickup(
        request.user, order_id, data["pickup_code"], paid=data["paid"], immediate=data["immediate"],
    )
    return Response(_order_data(order, request.user))


@api_view(["POST"])
def pickup_reminder(request: Request, order_id: UUID) -> Response:
    """Send an optional pickup reminder without modifying the order."""
    return Response({"sent": workflow.remind_pickup(request.user, order_id)})


@api_view(["POST"])
def clarification(request: Request, order_id: UUID) -> Response:
    """Accept an answer to a clarification from the order's owner."""
    data = _parsed(ClarificationInput, request.data)
    order = workflow.answer_clarification(
        request.user, order_id, data["agree_as_is"],
        data.get("photo_id"), data.get("replacement_photo_id"),
    )
    return Response(_order_data(order, request.user))
