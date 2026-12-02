"""Stable Russian-language error responses for the first-version API."""

from apps.core.exceptions import (
    ActiveOrdersConflictError,
    EquipmentMismatchError,
    FileValidationError,
    InvalidPickupCodeError,
    InvalidStatusTransitionError,
    PermissionDeniedDomainError,
)
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.views import exception_handler as default_exception_handler

DOMAIN_ERRORS = {
    ActiveOrdersConflictError: (409, "ACTIVE_ORDERS_CONFLICT"),
    EquipmentMismatchError: (409, "EQUIPMENT_UNAVAILABLE"),
    FileValidationError: (400, "VALIDATION_ERROR"),
    InvalidPickupCodeError: (409, "INVALID_PICKUP_CODE"),
    InvalidStatusTransitionError: (409, "INVALID_STATUS_TRANSITION"),
    PermissionDeniedDomainError: (403, "FORBIDDEN"),
}


def error_response(status: int, code: str, message: str, details: object = None) -> Response:
    """Return the versioned error envelope."""
    return Response(
        {"code": code, "message": message, "details": details if details is not None else {}},
        status=status,
    )


def exception_handler(exc: Exception, context: dict) -> Response | None:
    """Map known failures to localized HTTP responses without dropping headers."""
    for error_type, (status, code) in DOMAIN_ERRORS.items():
        if isinstance(exc, error_type):
            affected = getattr(exc, "affected_order_ids", None)
            details = {"affected_order_ids": affected, "affectedOrderIds": affected} if affected else {}
            return error_response(status, code, str(exc), details)
    if isinstance(exc, DjangoValidationError):
        details = exc.message_dict if hasattr(exc, "error_dict") else {}
        return error_response(400, "VALIDATION_ERROR", exc.messages[0], details)

    response = default_exception_handler(exc, context)
    if response is None:
        return None
    status = response.status_code
    code, message = {
        400: ("VALIDATION_ERROR", "Проверьте введённые данные."),
        401: ("UNAUTHORIZED", "Для этого действия нужно войти в систему."),
        403: ("FORBIDDEN", "Доступ запрещён."),
        404: ("NOT_FOUND", "Запрошенные данные не найдены."),
        405: ("METHOD_NOT_ALLOWED", "Этот способ запроса не поддерживается."),
        413: ("VALIDATION_ERROR", "Размер запроса превышает допустимый предел."),
        415: ("VALIDATION_ERROR", "Формат запроса не поддерживается."),
        429: ("RATE_LIMIT_EXCEEDED", "Слишком много запросов. Повторите позже."),
    }.get(status, ("REQUEST_ERROR", "Не удалось выполнить запрос."))
    if isinstance(exc, exceptions.AuthenticationFailed):
        message = str(exc.detail)
    data = response.data
    details = data if status == 400 and isinstance(data, dict) and "detail" not in data else {}
    response.data = {"code": code, "message": message, "details": details}
    return response
