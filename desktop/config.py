"""Runtime settings for the employee workstation."""

import os


def api_base_url() -> str:
    """Return the configured API root."""
    return os.getenv("YOUPHOTO_API_BASE_URL", "http://localhost:8000/api/v1").rstrip("/")


def hardware_mock() -> bool:
    """Return whether local hardware adapters should use their test doubles."""
    return os.getenv("YOUPHOTO_HARDWARE_MOCK", "").strip().lower() in {"1", "true", "yes"}
