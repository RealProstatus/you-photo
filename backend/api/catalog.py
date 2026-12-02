"""Catalog endpoints filtered by the caller's role and salon."""

import math
from decimal import Decimal
from uuid import UUID

from apps.core.enums import UserRole
from apps.core.models import Equipment, Order, Salon, Service
from apps.core.services.catalog import (
    active_orders,
    apply_catalog_impact,
    delete_salon,
    editable_salon,
    update_salon_catalog,
)
from apps.core.services.orders import lock_salons
from apps.core.services.pricing import DOCUMENT_SERVICE_TYPE
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.response import Response


class SalonData(serializers.ModelSerializer):
    """Public salon details and editable fields."""

    delivery_cost = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.00"), required=False,
    )

    class Meta:
        model = Salon
        fields = ("id", "name", "address", "is_active", "delivery_cost", "current_load")
        read_only_fields = ("id", "current_load")


class EquipmentData(serializers.ModelSerializer):
    """Equipment fields accepted in a salon catalog update."""

    id = serializers.UUIDField(required=False)
    max_width_cm = serializers.FloatField(min_value=0.01, max_value=10_000)
    max_height_cm = serializers.FloatField(min_value=0.01, max_value=10_000)

    class Meta:
        model = Equipment
        fields = (
            "id", "name", "equipment_type", "max_width_cm", "max_height_cm", "is_operational",
        )

    def validate(self, attrs: dict) -> dict:
        """Reject JSON non-finite numeric values."""
        if not math.isfinite(attrs["max_width_cm"]) or not math.isfinite(attrs["max_height_cm"]):
            raise serializers.ValidationError("Размеры оборудования должны быть конечными числами.")
        return attrs


class CatalogInput(serializers.Serializer):
    """Complete equipment and service selection for a salon."""

    service_ids = serializers.ListField(child=serializers.UUIDField(), max_length=200)
    equipment = EquipmentData(many=True, max_length=200)
    confirm_reassign = serializers.BooleanField(default=False)


class ServiceData(serializers.ModelSerializer):
    """Catalog service configuration and localized naming."""

    base_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal(0),
    )
    price_per_sq_cm = serializers.DecimalField(
        max_digits=10, decimal_places=4, min_value=Decimal(0), required=False,
    )

    class Meta:
        model = Service
        fields = (
            "id", "name", "service_type", "base_price", "price_per_sq_cm",
            "allowed_materials", "allowed_options", "required_equipment_type", "is_active",
        )
        read_only_fields = ("id",)

    def validate_allowed_materials(self, value: object) -> list[str]:
        """Accept a list of unique material names."""
        field = serializers.ListField(
            child=serializers.CharField(max_length=100), max_length=100,
        )
        materials = field.run_validation(value)
        if len(set(materials)) != len(materials):
            raise serializers.ValidationError("Материалы не должны повторяться.")
        return materials

    def validate_allowed_options(self, value: object) -> object:
        """Validate either a list of named options or a name-to-price mapping."""
        if not isinstance(value, (list, dict)) or len(value) > 100:
            raise serializers.ValidationError("Укажите допустимые опции и цены.")
        prices = Service(allowed_options=value).get_allowed_options_map()
        if len(prices) != len(value) or any(
            len(name) > 100 or not Decimal(0) <= price <= Decimal("99999999.99")
            for name, price in prices.items()
        ):
            raise serializers.ValidationError("Названия опций и цены должны быть корректными.")
        return value


def _admin(request: Request) -> None:
    if request.user.role != UserRole.ADMIN:
        raise PermissionDenied("Это действие доступно только администратору.")


@api_view(["GET", "POST"])
def salons(request: Request) -> Response:
    """List visible salons or create one as an administrator."""
    if request.method == "POST":
        _admin(request)
        form = SalonData(data=request.data)
        form.is_valid(raise_exception=True)
        return Response(SalonData(form.save()).data, status=status.HTTP_201_CREATED)

    qs = Salon.objects.filter(archived_at__isnull=True)
    if request.user.role == UserRole.MANAGER:
        qs = qs.filter(pk=request.user.salon_id)
    if request.user.role == UserRole.CLIENT or request.query_params.get("activeOnly") == "true":
        qs = qs.filter(is_active=True)
    return Response(SalonData(qs, many=True).data)


@api_view(["GET", "PUT", "PATCH", "DELETE"])
def salon_detail(request: Request, salon_id: UUID) -> Response:
    """Read or edit a staff-visible salon while protecting historic orders."""
    if request.method == "GET":
        return Response(SalonData(editable_salon(request.user, salon_id)).data)
    _admin(request)
    if request.method == "DELETE":
        delete_salon(request.user, salon_id)
        return Response(status=status.HTTP_204_NO_CONTENT)

    with transaction.atomic():
        locked = lock_salons()
        salon = editable_salon(request.user, salon_id)
        was_active = salon.is_active
        form = SalonData(salon, data=request.data, partial=request.method == "PATCH")
        form.is_valid(raise_exception=True)
        salon = form.save()
        if was_active and not salon.is_active:
            apply_catalog_impact(
                request.user, locked, active_orders(salon),
                confirmed=serializers.BooleanField().run_validation(
                    request.data.get("confirm_reassign", False),
                ),
            )
    return Response(SalonData(salon).data)


@api_view(["GET", "PUT"])
def catalog(request: Request, salon_id: UUID) -> Response:
    """Read or update the equipment and services of one salon."""
    if request.method == "PUT":
        form = CatalogInput(data=request.data)
        form.is_valid(raise_exception=True)
        salon = update_salon_catalog(request.user, salon_id, **form.validated_data)
    else:
        salon = editable_salon(request.user, salon_id)
    data = SalonData(salon).data
    data["service_ids"] = list(salon.services.values_list("pk", flat=True))
    data["equipment"] = EquipmentData(salon.equipment.all(), many=True).data
    return Response(data)


@api_view(["GET", "POST"])
def services(request: Request) -> Response:
    """List services or create a global service as an administrator."""
    if request.method == "GET":
        qs = Service.objects.all()
        if request.user.role != UserRole.ADMIN:
            qs = qs.filter(is_active=True)
        if request.user.role == UserRole.CLIENT:
            qs = qs.exclude(service_type=DOCUMENT_SERVICE_TYPE)
        return Response(ServiceData(qs, many=True).data)
    _admin(request)
    form = ServiceData(data=request.data)
    form.is_valid(raise_exception=True)
    return Response(ServiceData(form.save()).data, status=status.HTTP_201_CREATED)


@api_view(["PATCH"])
def service_detail(request: Request, service_id: UUID) -> Response:
    """Update a service without invalidating an active assignment silently."""
    _admin(request)
    with transaction.atomic():
        locked = lock_salons()
        service = get_object_or_404(Service, pk=service_id)
        orders = list(
            Order.objects.select_for_update().filter(
                pk__in=Order.objects.filter(
                    items__service=service, assigned_salon__isnull=False,
                    status__in=Salon.ACTIVE_LOAD_STATUSES,
                ).values("pk"),
            ).order_by("pk")
        )
        affected_candidates = [
            order for order in orders if order.assigned_salon.can_fulfill_order(order)
        ]
        form = ServiceData(service, data=request.data, partial=True)
        form.is_valid(raise_exception=True)
        service = form.save()
        affected = [
            order for order in affected_candidates
            if not order.assigned_salon.can_fulfill_order(order)
        ]
        apply_catalog_impact(
            request.user, locked, affected,
            confirmed=serializers.BooleanField().run_validation(
                request.data.get("confirm_reassign", False),
            ),
        )
    return Response(ServiceData(service).data)
