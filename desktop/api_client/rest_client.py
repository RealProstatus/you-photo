"""Local workstation client for the authenticated YouPhoto HTTP API."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

from desktop.config import api_base_url

TIMEOUT = (4, 60)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ApiError(RuntimeError):
    """A localized API error with the server's machine-readable details."""

    def __init__(self, code: str, message: str, *, status: int = 0, details: Any = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details


class RestApiClient:
    """Call the backend without exposing employee credentials to other origins."""

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = (base_url or api_base_url()).rstrip("/") + "/"
        self._origin = self._safe_origin(self.base_url)
        self._session = requests.Session()
        self.token = ""
        self.user: dict[str, Any] = {}

    @staticmethod
    def _safe_origin(url: str) -> tuple[str, str, int]:
        parsed = urlsplit(url)
        if (
            not parsed.hostname
            or parsed.username
            or parsed.password
            or (
                parsed.scheme != "https"
                and not (parsed.scheme == "http" and parsed.hostname in LOCAL_HOSTS)
            )
        ):
            raise ApiError("UNSAFE_URL", "Для подключения к серверу требуется адрес HTTPS.")
        return (
            parsed.scheme,
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
        )

    def _send(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        headers = {"Accept": "application/json"}
        if self._safe_origin(url) == self._origin and self.token:
            headers["Authorization"] = f"Token {self.token}"
        try:
            response = self._session.request(
                method,
                url,
                headers=headers,
                allow_redirects=False,
                timeout=TIMEOUT,
                **kwargs,
            )
        except requests.RequestException as error:
            raise ApiError(
                "NETWORK_ERROR", "Сервер недоступен. Проверьте подключение и повторите."
            ) from error
        if 200 <= response.status_code < 300:
            return response
        with response:
            try:
                body = response.json()
            except ValueError:
                body = {}
            if not isinstance(body, dict):
                body = {}
            fallbacks = {
                401: "Неверные данные для входа или срок сеанса истёк.",
                403: "У вас нет доступа к этому действию.",
                404: "Запрошенные данные не найдены.",
            }
            message = fallbacks.get(response.status_code, "Сервер не смог выполнить запрос.")
            raise ApiError(
                body.get("code") or "REQUEST_FAILED",
                body.get("message") or message,
                status=response.status_code,
                details=body.get("details"),
            )

    def _api(self, method: str, path: str, **kwargs: Any) -> Any:
        with self._send(method, self.base_url + path, **kwargs) as response:
            if response.status_code == 204:
                return None
            try:
                return response.json()
            except ValueError as error:
                raise ApiError("INVALID_RESPONSE", "Сервер прислал неверный ответ.") from error

    def login(self, login: str, password: str) -> dict:
        """Authenticate an employee by phone or email."""
        self.token = ""
        self.user = {}
        result = self._api("POST", "auth/login/", json={"login": login, "password": password})
        user = result["user"]
        if user["role"] not in {"MANAGER", "ADMIN"}:
            raise ApiError("STAFF_ONLY", "Доступ разрешен только сотрудникам салона.")
        self.user = user
        self.token = result["token"]
        return user

    def logout(self) -> None:
        """Clear the credentials and connections for this workstation session."""
        self.token = ""
        self.user = {}
        self._session.cookies.clear()
        self._session.close()

    def list_orders(self, filters: dict | None = None) -> list[dict]:
        """List the visible orders matching the current queue filters."""
        return self._api("GET", "orders/", params=filters)

    def get_order(self, order_id: str) -> dict:
        """Read a visible order and the actions permitted by the server."""
        return self._api("GET", f"orders/{order_id}/")

    def update_order_status(self, order_id: str, status: str, comment: str = "") -> dict:
        """Request one status transition."""
        return self._api(
            "POST",
            f"orders/{order_id}/status/",
            json={
                "status": status,
                "comment": comment,
            },
        )

    def reassign_order(self, order_id: str, salon_id: str, comment: str = "") -> dict:
        """Choose a replacement production salon."""
        return self._api(
            "POST",
            f"orders/{order_id}/reassign/",
            json={
                "salon_id": salon_id,
                "comment": comment,
            },
        )

    def complete_pickup(
        self,
        order_id: str,
        pickup_code: str,
        *,
        paid: bool,
        immediate: bool = False,
    ) -> dict:
        """Record a paid handover after the API verifies its conditions."""
        return self._api(
            "POST",
            f"orders/{order_id}/complete-pickup/",
            json={
                "pickup_code": pickup_code,
                "paid": paid,
                "immediate": immediate,
            },
        )

    def pickup_reminder(self, order_id: str) -> dict:
        """Request a pickup reminder without changing the order status."""
        return self._api("POST", f"orders/{order_id}/pickup-reminder/", json={})

    def document_quote(self, standard: str, copies: int) -> dict:
        """Return the authoritative price for an in-salon photo."""
        return self._api(
            "GET",
            "orders/document-photo/quote/",
            params={
                "standard": standard,
                "copies": copies,
            },
        )

    def create_document_order(self, file_path: str, standard: str, copies: int) -> dict:
        """Upload the cropped JPEG and create the in-salon order."""
        with Path(file_path).open("rb") as photo:
            return self._api(
                "POST",
                "orders/document-photo/",
                data={"standard": standard, "copies": copies},
                files={"file": ("document-photo.jpg", photo, "image/jpeg")},
            )

    def download_photo(self, download_url: str, target_path: str | Path) -> Path:
        """Stream a permitted photo to a new local file."""
        url = urljoin(self.base_url, download_url)
        target = Path(target_path)
        # A redirect may point at a presigned storage URL hosted on a different origin.
        with (
            self._download_response(url) as response,
            NamedTemporaryFile(dir=target.parent, delete=False) as file,
        ):
            temporary = Path(file.name)
            try:
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    file.write(chunk)
                file.close()
                temporary.replace(target)
            finally:
                file.close()
                temporary.unlink(missing_ok=True)
        return target

    def _download_response(self, url: str) -> requests.Response:
        # Use the API's authenticated endpoint directly. It can return a signed redirect.
        for _ in range(3):
            origin = self._safe_origin(url)
            headers = {}
            if origin == self._origin and self.token:
                headers["Authorization"] = f"Token {self.token}"
            try:
                response = self._session.get(
                    url,
                    headers=headers,
                    stream=True,
                    timeout=TIMEOUT,
                    allow_redirects=False,
                )
            except requests.RequestException as error:
                raise ApiError("DOWNLOAD_FAILED", "Не удалось скачать фотографию.") from error
            if response.status_code == 200:
                return response
            with response:
                if (
                    response.status_code in {301, 302, 303, 307, 308}
                    and "Location" in response.headers
                ):
                    url = urljoin(url, response.headers["Location"])
                    continue
                raise ApiError(
                    "DOWNLOAD_FAILED",
                    "Ссылка истекла или файл недоступен. Обновите карточку заказа.",
                    status=response.status_code,
                )
        raise ApiError("DOWNLOAD_FAILED", "Ссылка для скачивания ведёт по кругу.")

    def list_salons(self) -> list[dict]:
        """List salons visible to this employee."""
        return self._api("GET", "salons/")

    def create_salon(self, payload: dict) -> dict:
        """Create a salon from the administrator's form."""
        return self._api("POST", "salons/", json=payload)

    def update_salon(self, salon_id: str, payload: dict) -> dict:
        """Update a salon's information or its visibility."""
        return self._api("PATCH", f"salons/{salon_id}/", json=payload)

    def delete_salon(self, salon_id: str) -> None:
        """Remove an unused salon if accepted by the server."""
        self._api("DELETE", f"salons/{salon_id}/")

    def list_services(self) -> list[dict]:
        """List the service definitions available in the catalog."""
        return self._api("GET", "services/")

    def create_service(self, payload: dict) -> dict:
        """Create a service definition as an administrator."""
        return self._api("POST", "services/", json=payload)

    def update_service(self, service_id: str, payload: dict) -> dict:
        """Update a service, including optional rerouting confirmation."""
        return self._api("PATCH", f"services/{service_id}/", json=payload)

    def get_catalog(self, salon_id: str) -> dict:
        """Read a salon's service assignments and equipment."""
        return self._api("GET", f"salons/{salon_id}/catalog/")

    def manage_salon_catalog(self, salon_id: str, payload: dict) -> dict:
        """Replace service assignments and save current equipment."""
        return self._api("PUT", f"salons/{salon_id}/catalog/", json=payload)

    def list_users(self) -> list[dict]:
        """Read employee accounts for administration."""
        return self._api("GET", "users/")

    def create_user(self, payload: dict) -> dict:
        """Create a new employee account."""
        return self._api("POST", "users/", json=payload)

    def update_user(self, user_id: str, payload: dict) -> dict:
        """Update employee details, role, or access."""
        return self._api("PATCH", f"users/{user_id}/", json=payload)
