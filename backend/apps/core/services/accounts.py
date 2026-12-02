"""Shared account validation for the API and customer portal."""

import re

from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.enums import UserRole
from apps.core.models import User


def normalize_phone(value: str) -> str:
    """Normalize a Russian domestic number or an international phone number."""
    phone = re.sub(r"[\s()-]", "", value)
    if re.fullmatch(r"[78][0-9]{10}", phone):
        phone = "+7" + phone[1:]
    if not re.fullmatch(r"\+[1-9][0-9]{9,14}", phone):
        raise ValidationError({"phone": "Введите корректный номер телефона с кодом страны."})
    return phone


def validate_contacts(
    *, email: str, phone: str, excluding: User | None = None
) -> tuple[str, str]:
    """Normalize contacts and detect duplicates before saving."""
    email = email.strip().lower()
    try:
        validate_email(email)
    except ValidationError as error:
        raise ValidationError({"email": "Введите корректную электронную почту."}) from error
    phone = normalize_phone(phone)
    accounts = User.objects.all()
    if excluding is not None:
        accounts = accounts.exclude(pk=excluding.pk)
    errors = {}
    if accounts.filter(email__iexact=email).exists():
        errors["email"] = "Эта почта уже зарегистрирована. Войдите в систему."
    if accounts.filter(phone=phone).exists():
        errors["phone"] = "Этот телефон уже зарегистрирован. Войдите в систему."
    if errors:
        raise ValidationError(errors)
    return email, phone


def validate_password(password: str) -> None:
    """Apply configured password rules with a localized validation error."""
    try:
        password_validation.validate_password(password)
    except ValidationError as error:
        raise ValidationError({"password": "Пароль должен содержать не менее 8 символов."}) from error


def register_client(
    *, name: str, email: str, phone: str, password: str, pdn_consent: bool
) -> User:
    """Register a client and record consent with the same database write."""
    if pdn_consent is not True:
        raise ValidationError({"pdn_consent": "Подтвердите согласие на обработку данных."})
    if not name.strip() or len(name.strip()) > 150:
        raise ValidationError({"name": "Укажите имя длиной до 150 символов."})
    validate_password(password)
    email, phone = validate_contacts(email=email, phone=phone)
    try:
        with transaction.atomic():
            return User.objects.create_user(
                name=name.strip(),
                email=email,
                phone=phone,
                password=password,
                role=UserRole.CLIENT,
                pdn_consent_at=timezone.now(),
            )
    except IntegrityError:
        validate_contacts(email=email, phone=phone)
        raise


def authenticate_login(value: str) -> str:
    """Normalize a login as far as possible without disclosing that it exists."""
    if "@" in value:
        return value.strip()
    try:
        return normalize_phone(value)
    except ValidationError:
        return value.strip()
