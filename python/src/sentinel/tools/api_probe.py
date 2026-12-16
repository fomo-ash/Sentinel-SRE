"""Measure one explicitly requested, read-only API response."""

import ipaddress
import math
from time import perf_counter
from urllib.parse import urlsplit, urlunsplit

import httpx


def probe_api(
    url: str,
    *,
    timeout: float = 5.0,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Return response status and elapsed time without storing a response body."""
    parsed = urlsplit(url)
    try:
        loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
    except ValueError:
        loopback = False
    if (
        parsed.scheme not in ("http", "https")
        or (parsed.scheme == "http" and not loopback)
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or not isinstance(timeout, (int, float))
        or isinstance(timeout, bool)
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError(
            "URL must be HTTPS or loopback HTTP without credentials or fragment"
        )
    displayed_url = urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path or "/", "", "")
    )
    started = perf_counter()
    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            with client.stream("GET", url) as response:
                status = response.status_code
    except httpx.TimeoutException:
        return {
            "url": displayed_url,
            "status": "timeout",
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        }
    except httpx.RequestError:
        return {
            "url": displayed_url,
            "status": "unavailable",
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        }
    return {
        "url": displayed_url,
        "status": status,
        "elapsed_ms": round((perf_counter() - started) * 1000, 3),
    }
