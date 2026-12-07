"""Authentication endpoints and staff account administration."""

from apps.core.enums import UserRole
from apps.core.models import Salon, User
from apps.core.services.accounts import (
    authenticate_login,
    register_client,
    validate_contacts,
    validate_password,
)
from django.contrib.auth import authenticate
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle


class AccountThrottle(ScopedRateThrottle):
    """Bound public login and registration attempts."""

    def allow_request(self, request: Request, view: object) -> bool:
        """Set a shared scope for public authentication endpoints."""
        view.throttle_scope = "account"
        return super().allow_request(request, view)


class LoginInput(serializers.Serializer):
    """Credentials for account login."""

    login = serializers.CharField(max_length=254)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class RegistrationInput(serializers.Serializer):
    """Contact details and explicit consent from a new client."""

    name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=32)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)
    password_confirmation = serializers.CharField(max_length=128, trim_whitespace=False)
    pdn_consent = serializers.BooleanField()

    def to_internal_value(self, data: dict) -> dict:
        """Accept consent under either spelling in the accepted specifications."""
        if "pdn_consent" not in data and "consent_accepted" in data:
            data = data.copy()
            data["pdn_consent"] = data["consent_accepted"]
        return super().to_internal_value(data)


class StaffInput(serializers.ModelSerializer):
    """Fields administrators can set on staff accounts."""

    role = serializers.ChoiceField(choices=[UserRole.MANAGER, UserRole.ADMIN])
    salon_id = serializers.PrimaryKeyRelatedField(
        source="salon", queryset=Salon.objects.filter(archived_at__isnull=True),
        required=False, allow_null=True,
    )
    email = serializers.EmailField()
    phone = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=150)
    password = serializers.CharField(
        max_length=128, trim_whitespace=False, write_only=True,
        error_messages={
            "blank": "Укажите пароль для нового сотрудника.",
            "required": "Укажите пароль для нового сотрудника.",
            "max_length": "Пароль должен содержать не более {max_length} символов.",
        },
    )

    class Meta:
        model = User
        fields = ("name", "email", "phone", "password", "role", "salon_id", "is_blocked")

    def validate_password(self, value: str) -> str:
        """Report password failures on the field alongside other input errors."""
        try:
            validate_password(value)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.messages) from error
        return value

    def validate(self, attrs: dict) -> dict:
        """Require one salon for managers and unique contacts."""
        instance = self.instance
        role = attrs.get("role", getattr(instance, "role", None))
        salon = attrs.get("salon", getattr(instance, "salon", None))
        if role == UserRole.MANAGER and salon is None:
            raise serializers.ValidationError({"salon_id": "Менеджеру нужен салон."})
        if role == UserRole.ADMIN:
            attrs["salon"] = None
        email, phone = validate_contacts(
            email=attrs.get("email", getattr(instance, "email", "")),
            phone=attrs.get("phone", getattr(instance, "phone", "")),
            excluding=instance,
        )
        attrs.update(email=email, phone=phone)
        return attrs

    def create(self, validated_data: dict) -> User:
        """Create a staff account with a hashed password."""
        return User.objects.create_user(**validated_data)

    def update(self, instance: User, validated_data: dict) -> User:
        """Revoke credentials after a password change or blocking."""
        password = validated_data.pop("password", None)
        if password is not None:
            instance.set_password(password)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        instance.save()
        if password is not None or instance.is_blocked:
            Token.objects.filter(user=instance).delete()
        return instance


def user_data(user: User) -> dict:
    """Serialize account information without credentials."""
    return {
        "id": user.pk,
        "role": user.role,
        "salon_id": user.salon_id,
        "name": user.name,
        "email": user.email,
        "phone": user.phone,
        "is_blocked": user.is_blocked,
    }


def _token_data(user: User) -> dict:
    token, _ = Token.objects.get_or_create(user=user)
    return {
        "token": token.key,
        "user": user_data(user),
        "role": user.role,
        "salon_id": user.salon_id,
    }


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AccountThrottle])
def login(request: Request) -> Response:
    """Authenticate by email or phone and return a reusable access token."""
    form = LoginInput(data=request.data)
    form.is_valid(raise_exception=True)
    user = authenticate(
        request, username=authenticate_login(form.validated_data["login"]),
        password=form.validated_data["password"],
    )
    if user is None:
        raise AuthenticationFailed("Неверный логин или пароль, либо учётная запись заблокирована.")
    return Response(_token_data(user))


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AccountThrottle])
def register(request: Request) -> Response:
    """Register a client, regardless of any staff role sent in the input."""
    form = RegistrationInput(data=request.data)
    form.is_valid(raise_exception=True)
    data = form.validated_data.copy()
    if data.pop("password_confirmation") != data["password"]:
        raise serializers.ValidationError({"password_confirmation": "Пароли не совпадают."})
    with transaction.atomic():
        data = _token_data(register_client(**data))
    return Response(data, status=status.HTTP_201_CREATED)


def _require_admin(actor: User) -> None:
    if actor.role != UserRole.ADMIN:
        raise PermissionDenied("Это действие доступно только администратору.")


def _staff_accounts(actor: User) -> QuerySet[User]:
    accounts = User.objects.exclude(role=UserRole.CLIENT)
    return accounts if actor.is_superuser else accounts.exclude(is_superuser=True)


def _save_staff(form: StaffInput) -> User:
    try:
        with transaction.atomic():
            return form.save()
    except IntegrityError as error:
        raise serializers.ValidationError("Электронная почта или телефон уже заняты.") from error


@api_view(["GET", "POST"])
def users(request: Request) -> Response:
    """List staff accounts or create a new manager or administrator."""
    _require_admin(request.user)
    if request.method == "GET":
        return Response([
            user_data(user) for user in _staff_accounts(request.user)
        ])
    form = StaffInput(data=request.data)
    form.is_valid(raise_exception=True)
    return Response(user_data(_save_staff(form)), status=status.HTTP_201_CREATED)


@api_view(["GET", "PATCH"])
def user_detail(request: Request, user_id: str) -> Response:
    """Read or edit one staff account."""
    _require_admin(request.user)
    user = get_object_or_404(_staff_accounts(request.user), pk=user_id)
    if request.method == "GET":
        return Response(user_data(user))
    form = StaffInput(user, data=request.data, partial=True)
    form.is_valid(raise_exception=True)
    if user.pk == request.user.pk and (
        form.validated_data.get("is_blocked") or form.validated_data.get("role") == UserRole.MANAGER
    ):
        raise PermissionDenied("Нельзя заблокировать или понизить свою учётную запись.")
    return Response(user_data(_save_staff(form)))
