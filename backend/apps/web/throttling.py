"""Bound the cost of public browser authentication requests."""

from collections.abc import Callable
from functools import wraps
from ipaddress import ip_address
from time import time

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

AUTH_ATTEMPTS = 30
AUTH_WINDOW_SECONDS = 60


def _client_ip(request: HttpRequest) -> str:
    """Use a forwarded IP only when the deployment declares its proxy count."""
    proxies = settings.REST_FRAMEWORK.get("NUM_PROXIES", 0) or 0
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    addresses = forwarded.split(",") if proxies > 0 and forwarded else []
    remote = request.META.get("REMOTE_ADDR", "")
    address = addresses[-proxies] if addresses and len(addresses) >= proxies else remote
    try:
        return ip_address(address.strip()).compressed
    except ValueError:
        return "unknown"


def limit_account_posts(view: Callable) -> Callable:
    """Share one rate limit across sign-in and registration for each client IP."""

    @wraps(view)
    def limited(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        if request.method == "POST":
            window, elapsed = divmod(int(time()), AUTH_WINDOW_SECONDS)
            retry_after = AUTH_WINDOW_SECONDS - elapsed
            key = f"youphoto:web-auth:{_client_ip(request)}:{window}"
            cache.add(key, 0, timeout=AUTH_WINDOW_SECONDS)
            try:
                attempts = cache.incr(key)
            except ValueError:
                # The cache can evict a counter between add and increment.
                attempts = AUTH_ATTEMPTS + 1
            if attempts > AUTH_ATTEMPTS:
                response = render(
                    request,
                    "web/auth_rate_limit.html",
                    {"retry_after": retry_after, "return_path": request.path},
                    status=429,
                )
                response["Retry-After"] = str(retry_after)
                return response
        return view(request, *args, **kwargs)

    return limited
