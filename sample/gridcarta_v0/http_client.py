"""Pure-stdlib HTTP client with bounded exponential backoff for GridCarta V0."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, Final

from . import UpstreamFetchError

DEFAULT_USER_AGENT: Final[str] = "GridCartaArchiver/0.1"
DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0
DEFAULT_MAX_RETRIES: Final[int] = 3
DEFAULT_BACKOFF_BASE_SECONDS: Final[float] = 1.0
DEFAULT_BACKOFF_MAX_SECONDS: Final[float] = 30.0

_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})
_SENSITIVE_QUERY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "client_secret",
        "key",
        "password",
        "secret",
        "securitytoken",
        "token",
    }
)


def _redact_url(url: str) -> str:
    """Redact sensitive query parameter values so errors never leak API tokens.

    Args:
        url: Raw request URL.

    Returns:
        URL string with sensitive query parameter values replaced by ``***``.
    """
    parts = urllib.parse.urlsplit(url)
    if not parts.query:
        return url

    raw_pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    redacted_pairs = [(k, "***" if k.lower() in _SENSITIVE_QUERY_KEYS else v) for k, v in raw_pairs]
    sanitized_query = urllib.parse.urlencode(redacted_pairs)
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, sanitized_query, parts.fragment)
    )


def _validate_http_url(url: str) -> str:
    """Validate that the URL uses an allowed HTTP(S) scheme.

    Args:
        url: Target URL string.

    Returns:
        Redacted URL safe for exception messages.

    Raises:
        UpstreamFetchError: If the URL lacks a valid HTTP(S) scheme or network host.
    """
    parts = urllib.parse.urlsplit(url)
    safe_url = _redact_url(url)
    if parts.scheme.lower() not in _ALLOWED_SCHEMES or not parts.netloc:
        raise UpstreamFetchError(
            f"Unsupported or malformed HTTP URL: {safe_url}",
            url=safe_url,
        )
    return safe_url


def _is_retryable_status(status_code: int) -> bool:
    """Return True when an HTTP status code is transient and safe to retry."""
    return status_code == 429 or 500 <= status_code < 600


def _build_headers(
    headers: Mapping[str, str] | None,
    user_agent: str,
    *,
    default_accept: str | None = None,
) -> dict[str, str]:
    """Build outbound HTTP headers ensuring explicit User-Agent and Connection: close.

    Args:
        headers: Optional caller-supplied headers.
        user_agent: Default User-Agent string applied when not overridden.
        default_accept: Optional Accept header applied when not overridden.

    Returns:
        Merged header dictionary ready for ``urllib.request.Request``.
    """
    merged: dict[str, str] = {}
    lower_keys: set[str] = set()

    if headers is not None:
        for key, value in headers.items():
            merged[key] = value
            lower_keys.add(key.lower())

    if "user-agent" not in lower_keys:
        merged["User-Agent"] = user_agent
    if "connection" not in lower_keys:
        # Force short-lived connections so serverless jobs never stall on stale keep-alives.
        merged["Connection"] = "close"
    if default_accept is not None and "accept" not in lower_keys:
        merged["Accept"] = default_accept

    return merged


def _compute_backoff_seconds(
    attempt: int,
    *,
    backoff_base_seconds: float,
    backoff_max_seconds: float,
    retry_after_header: str | None = None,
) -> float:
    """Compute bounded exponential backoff delay for a failed retryable attempt.

    Args:
        attempt: Zero-based attempt index that just failed.
        backoff_base_seconds: Base delay in seconds before exponential doubling.
        backoff_max_seconds: Upper ceiling for any single sleep interval.
        retry_after_header: Optional numeric ``Retry-After`` header from upstream.

    Returns:
        Bounded sleep duration in seconds.
    """
    # Cap exponent to prevent float overflow on large retry counts.
    exponent = min(max(attempt, 0), 30)
    delay: float = min(backoff_max_seconds, backoff_base_seconds * float(1 << exponent))
    if retry_after_header is None:
        return delay

    try:
        parsed_retry_after = float(retry_after_header.strip())
    except ValueError:
        return delay

    if parsed_retry_after <= 0:
        return delay
    return min(backoff_max_seconds, max(delay, parsed_retry_after))


def _validate_retry_config(
    *,
    timeout: float,
    max_retries: int,
    backoff_base_seconds: float,
    backoff_max_seconds: float,
) -> None:
    """Validate numeric timeout and retry parameters."""
    if timeout <= 0:
        raise ValueError("timeout must be strictly positive")
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")
    if backoff_base_seconds < 0:
        raise ValueError("backoff_base_seconds must be non-negative")
    if backoff_max_seconds < 0:
        raise ValueError("backoff_max_seconds must be non-negative")


def fetch_bytes(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
    user_agent: str = DEFAULT_USER_AGENT,
    method: str = "GET",
    data: bytes | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """Fetch raw bytes from an HTTP(S) endpoint with bounded exponential backoff.

    Retries transient HTTP ``429``/``5xx`` responses, ``URLError``, timeouts, and
    low-level ``HTTPException`` disconnects up to ``max_retries`` times. Non-retryable
    4xx responses fail immediately.

    Args:
        url: Target HTTP or HTTPS URL.
        headers: Optional additional request headers.
        timeout: Per-attempt socket timeout in seconds.
        max_retries: Maximum retry attempts after the initial request (0 disables retries).
        backoff_base_seconds: Initial exponential backoff delay in seconds.
        backoff_max_seconds: Hard upper bound for any single backoff sleep in seconds.
        user_agent: Explicit User-Agent header value.
        method: HTTP request method (defaults to ``GET``).
        data: Optional raw request body bytes.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        Raw response payload bytes.

    Raises:
        ValueError: If timeout or retry configuration parameters are invalid.
        UpstreamFetchError: If the URL is invalid, returns a non-retryable HTTP error,
            or exhausts all retry attempts.
    """
    _validate_retry_config(
        timeout=timeout,
        max_retries=max_retries,
        backoff_base_seconds=backoff_base_seconds,
        backoff_max_seconds=backoff_max_seconds,
    )
    safe_url = _validate_http_url(url)
    request_headers = _build_headers(headers, user_agent=user_agent)

    last_error: Exception | None = None
    last_status_code: int | None = None

    for attempt in range(max_retries + 1):
        request = urllib.request.Request(
            url=url,
            data=data,
            headers=request_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload: bytes = response.read()
                return payload
        except urllib.error.HTTPError as exc:
            status_code = int(exc.code)
            retry_after = exc.headers.get("Retry-After") if exc.headers is not None else None
            exc.close()
            if not _is_retryable_status(status_code):
                raise UpstreamFetchError(
                    f"HTTP {status_code} fetching {safe_url}",
                    url=safe_url,
                    status_code=status_code,
                ) from exc
            last_error = exc
            last_status_code = status_code
            if attempt < max_retries:
                delay = _compute_backoff_seconds(
                    attempt,
                    backoff_base_seconds=backoff_base_seconds,
                    backoff_max_seconds=backoff_max_seconds,
                    retry_after_header=retry_after,
                )
                sleep_fn(delay)
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as exc:
            last_error = exc
            last_status_code = None
            if attempt < max_retries:
                delay = _compute_backoff_seconds(
                    attempt,
                    backoff_base_seconds=backoff_base_seconds,
                    backoff_max_seconds=backoff_max_seconds,
                )
                sleep_fn(delay)

    attempts = max_retries + 1
    status_suffix = f" (last status {last_status_code})" if last_status_code is not None else ""
    raise UpstreamFetchError(
        f"Failed fetching {safe_url} after {attempts} attempt(s){status_suffix}: {last_error}",
        url=safe_url,
        status_code=last_status_code,
    ) from last_error


def fetch_text(
    url: str,
    *,
    encoding: str = "utf-8",
    errors: str = "strict",
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
    user_agent: str = DEFAULT_USER_AGENT,
    method: str = "GET",
    data: bytes | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> str:
    """Fetch and decode text content from an HTTP(S) endpoint.

    Args:
        url: Target HTTP or HTTPS URL.
        encoding: Character encoding used to decode the response bytes.
        errors: Error handling scheme passed to ``bytes.decode``.
        headers: Optional additional request headers.
        timeout: Per-attempt socket timeout in seconds.
        max_retries: Maximum retry attempts after the initial request.
        backoff_base_seconds: Initial exponential backoff delay in seconds.
        backoff_max_seconds: Hard upper bound for any single backoff sleep in seconds.
        user_agent: Explicit User-Agent header value.
        method: HTTP request method (defaults to ``GET``).
        data: Optional raw request body bytes.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        Decoded response text.

    Raises:
        ValueError: If timeout or retry configuration parameters are invalid.
        UpstreamFetchError: If fetching fails or response bytes cannot be decoded.
    """
    raw = fetch_bytes(
        url,
        headers=headers,
        timeout=timeout,
        max_retries=max_retries,
        backoff_base_seconds=backoff_base_seconds,
        backoff_max_seconds=backoff_max_seconds,
        user_agent=user_agent,
        method=method,
        data=data,
        sleep_fn=sleep_fn,
    )
    try:
        return raw.decode(encoding, errors=errors)
    except UnicodeDecodeError as exc:
        safe_url = _redact_url(url)
        raise UpstreamFetchError(
            f"Failed decoding {encoding} response from {safe_url}: {exc}",
            url=safe_url,
        ) from exc


def fetch_json(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_retries: int = DEFAULT_MAX_RETRIES,
    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
    user_agent: str = DEFAULT_USER_AGENT,
    method: str = "GET",
    data: bytes | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Fetch and parse a JSON payload from an HTTP(S) endpoint.

    Args:
        url: Target HTTP or HTTPS URL.
        headers: Optional additional request headers (``Accept: application/json`` is
            added automatically when not specified).
        timeout: Per-attempt socket timeout in seconds.
        max_retries: Maximum retry attempts after the initial request.
        backoff_base_seconds: Initial exponential backoff delay in seconds.
        backoff_max_seconds: Hard upper bound for any single backoff sleep in seconds.
        user_agent: Explicit User-Agent header value.
        method: HTTP request method (defaults to ``GET``).
        data: Optional raw request body bytes.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        Parsed JSON value (typically ``dict[str, Any]`` or ``list[Any]``).

    Raises:
        ValueError: If timeout or retry configuration parameters are invalid.
        UpstreamFetchError: If fetching fails or the response is not valid JSON.
    """
    json_headers = _build_headers(
        headers,
        user_agent=user_agent,
        default_accept="application/json",
    )
    text = fetch_text(
        url,
        encoding="utf-8",
        headers=json_headers,
        timeout=timeout,
        max_retries=max_retries,
        backoff_base_seconds=backoff_base_seconds,
        backoff_max_seconds=backoff_max_seconds,
        user_agent=user_agent,
        method=method,
        data=data,
        sleep_fn=sleep_fn,
    )
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        safe_url = _redact_url(url)
        raise UpstreamFetchError(
            f"Invalid JSON payload from {safe_url}: {exc}",
            url=safe_url,
        ) from exc


__all__ = [
    "DEFAULT_BACKOFF_BASE_SECONDS",
    "DEFAULT_BACKOFF_MAX_SECONDS",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_USER_AGENT",
    "fetch_bytes",
    "fetch_json",
    "fetch_text",
]
