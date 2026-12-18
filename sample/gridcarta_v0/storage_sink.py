"""Pure-stdlib archival storage sinks (Local filesystem and GCS JSON API)."""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import tempfile
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from . import ArchiveSinkError, UpstreamFetchError
from .http_client import (
    DEFAULT_BACKOFF_BASE_SECONDS,
    DEFAULT_BACKOFF_MAX_SECONDS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SECONDS,
    fetch_bytes,
)

GCS_UPLOAD_API_BASE: Final[str] = "https://storage.googleapis.com/upload/storage/v1/b"
GCS_JSON_API_BASE: Final[str] = "https://storage.googleapis.com/storage/v1/b"
METADATA_TOKEN_URL: Final[str] = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)
_DEFAULT_METADATA_TIMEOUT_SECONDS: Final[float] = 2.0
_GCLOUD_TOKEN_TTL_SECONDS: Final[float] = 3000.0
_TOKEN_EXPIRY_SAFETY_MARGIN_SECONDS: Final[float] = 60.0
_TEMP_FILE_PREFIX: Final[str] = ".gridcarta-tmp-"


def _normalize_key(key: str) -> str:
    """Validate and normalize a relative POSIX object key.

    Args:
        key: Logical object key (e.g., ``bronze/capareseau/2026-12-18/raw.json.gz``).

    Returns:
        Normalized POSIX key without leading or trailing slashes.

    Raises:
        ArchiveSinkError: If the key is empty, contains null bytes or backslashes,
            ends with a slash, or includes relative path traversal segments.
    """
    cleaned = key.lstrip("/")
    if not cleaned or cleaned.endswith("/") or "\\" in cleaned or "\x00" in cleaned:
        raise ArchiveSinkError(f"Invalid archive key: {key!r}", key=key)

    segments = cleaned.split("/")
    if any(seg in {"", ".", ".."} for seg in segments):
        raise ArchiveSinkError(f"Invalid path segment in archive key: {key!r}", key=key)
    return cleaned


def _normalize_prefix(prefix: str) -> str:
    """Validate and normalize a logical listing prefix.

    Args:
        prefix: Relative prefix filter (empty string matches all keys).

    Returns:
        Normalized prefix without a leading slash (preserving trailing slash if given).

    Raises:
        ArchiveSinkError: If the prefix contains invalid characters or traversal segments.
    """
    cleaned = prefix.lstrip("/")
    if not cleaned:
        return ""
    if "\\" in cleaned or "\x00" in cleaned:
        raise ArchiveSinkError(f"Invalid archive prefix: {prefix!r}", key=prefix)

    segments = cleaned.rstrip("/").split("/")
    if any(seg in {"", ".", ".."} for seg in segments):
        raise ArchiveSinkError(f"Invalid path segment in archive prefix: {prefix!r}", key=prefix)
    return cleaned


def _compress_gzip(data: bytes) -> bytes:
    """Compress bytes deterministically using gzip with zeroed mtime."""
    return gzip.compress(data, mtime=0)


def _decompress_gzip(data: bytes, *, key: str) -> bytes:
    """Decompress gzip payload bytes into raw bytes.

    Args:
        data: Gzip-compressed bytes.
        key: Logical key used for error attribution.

    Returns:
        Uncompressed bytes.

    Raises:
        ArchiveSinkError: If the payload is not valid gzip data.
    """
    try:
        return gzip.decompress(data)
    except (gzip.BadGzipFile, EOFError, OSError) as exc:
        raise ArchiveSinkError(f"Failed decompressing gzip object {key}: {exc}", key=key) from exc


@runtime_checkable
class ArchiveSink(Protocol):
    """Protocol implemented by GridCarta bronze/silver/gold archival storage backends."""

    def write_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Write raw bytes to ``key`` and return the canonical target path or URI."""
        ...

    def write_gzip_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/gzip",
    ) -> str:
        """Gzip-compress ``data``, write it to ``key``, and return the canonical path or URI."""
        ...

    def read_bytes(self, key: str) -> bytes:
        """Read and return raw bytes stored at ``key``."""
        ...

    def read_gzip_bytes(self, key: str) -> bytes:
        """Read and gzip-decompress bytes stored at ``key``."""
        ...

    def list_keys(self, prefix: str = "") -> list[str]:
        """Return sorted logical keys matching ``prefix``."""
        ...

    def find_latest_key_before(self, prefix: str, before_key: str) -> str | None:
        """Return the lexicographically greatest key under ``prefix`` strictly less than
        ``before_key``, or ``None`` if no earlier key exists.
        """
        ...


class LocalArchiveSink:
    """Filesystem-backed implementation of :class:`ArchiveSink` for local runs and tests."""

    def __init__(self, root_dir: Path | str) -> None:
        """Initialize a local filesystem archive sink.

        Args:
            root_dir: Root directory where bronze/silver/gold object keys are stored.
        """
        self._root_dir = Path(root_dir).resolve()

    @property
    def root_dir(self) -> Path:
        """Return the resolved root directory path."""
        return self._root_dir

    def _resolve_key_path(self, key: str) -> tuple[str, Path]:
        """Resolve a normalized key under ``root_dir`` with path-traversal protection."""
        normalized = _normalize_key(key)
        target = (self._root_dir / normalized).resolve()
        if not target.is_relative_to(self._root_dir):
            raise ArchiveSinkError(
                f"Archive key resolves outside sink root: {key!r}",
                key=normalized,
            )
        return normalized, target

    def write_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Atomically write raw bytes to a local file under ``root_dir``.

        Args:
            key: Logical object key relative to ``root_dir``.
            data: Raw bytes to persist.
            content_type: Ignored for local files; accepted for protocol compatibility.

        Returns:
            Absolute filesystem path string of the written object.

        Raises:
            ArchiveSinkError: If the key is invalid or writing fails.
        """
        del content_type
        normalized, target = self._resolve_key_path(key)
        tmp_path: Path | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=target.parent,
                prefix=_TEMP_FILE_PREFIX,
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(data)
            # Atomic rename avoids leaving truncated snapshots on interrupted runs.
            os.replace(tmp_path, target)
            return str(target)
        except OSError as exc:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise ArchiveSinkError(
                f"Failed writing local archive object {normalized}: {exc}",
                key=normalized,
            ) from exc

    def write_gzip_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/gzip",
    ) -> str:
        """Compress ``data`` with gzip and atomically persist it at ``key``."""
        return self.write_bytes(key, _compress_gzip(data), content_type=content_type)

    def read_bytes(self, key: str) -> bytes:
        """Read raw bytes from ``key`` on the local filesystem.

        Args:
            key: Logical object key relative to ``root_dir``.

        Returns:
            Raw file contents.

        Raises:
            ArchiveSinkError: If the object does not exist (``status_code=404``) or
                cannot be read.
        """
        normalized, target = self._resolve_key_path(key)
        try:
            return target.read_bytes()
        except FileNotFoundError as exc:
            raise ArchiveSinkError(
                f"Local archive object not found: {normalized}",
                key=normalized,
                status_code=404,
            ) from exc
        except OSError as exc:
            raise ArchiveSinkError(
                f"Failed reading local archive object {normalized}: {exc}",
                key=normalized,
            ) from exc

    def read_gzip_bytes(self, key: str) -> bytes:
        """Read and gzip-decompress bytes stored at ``key``."""
        return _decompress_gzip(self.read_bytes(key), key=key)

    def list_keys(self, prefix: str = "") -> list[str]:
        """List sorted relative POSIX keys matching ``prefix`` under ``root_dir``.

        Args:
            prefix: Relative key prefix filter (matches all keys when empty).

        Returns:
            Ascending lexicographically sorted list of matching relative keys.
        """
        normalized_prefix = _normalize_prefix(prefix)
        if not self._root_dir.exists():
            return []

        matched: list[str] = []
        try:
            for path in self._root_dir.rglob("*"):
                if not path.is_file() or path.name.startswith(_TEMP_FILE_PREFIX):
                    continue
                rel_key = path.relative_to(self._root_dir).as_posix()
                if rel_key.startswith(normalized_prefix):
                    matched.append(rel_key)
        except OSError as exc:
            raise ArchiveSinkError(
                f"Failed listing local archive prefix {normalized_prefix!r}: {exc}",
                key=normalized_prefix,
            ) from exc

        matched.sort()
        return matched

    def find_latest_key_before(self, prefix: str, before_key: str) -> str | None:
        """Return the latest key under ``prefix`` strictly less than ``before_key``.

        Args:
            prefix: Relative prefix to scan (e.g., ``bronze/capareseau/``).
            before_key: Exclusive upper-bound key or prefix
                (e.g., ``bronze/capareseau/2026-12-18``).

        Returns:
            Lexicographically greatest key ``k`` with ``k < normalized_before``, or
            ``None`` when no earlier key exists.
        """
        normalized_before = _normalize_prefix(before_key)
        if not normalized_before:
            return None
        candidates = [k for k in self.list_keys(prefix) if k < normalized_before]
        return candidates[-1] if candidates else None


class GcsArchiveSink:
    """Google Cloud Storage JSON API implementation of :class:`ArchiveSink`.

    Uses pure Python stdlib HTTP requests against the official GCS JSON API with
    Cloud Run Metadata Server bearer tokens and an optional local ``gcloud`` CLI
    fallback.
    """

    def __init__(
        self,
        bucket: str,
        prefix: str = "",
        *,
        allow_gcloud_fallback: bool = True,
        token_provider: Callable[[], str] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS,
        metadata_timeout: float = _DEFAULT_METADATA_TIMEOUT_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        """Initialize a GCS JSON API archive sink.

        Args:
            bucket: Target GCS bucket name (e.g., ``gridcarta-lakehouse-marble-fund``).
            prefix: Optional bucket-level object prefix applied transparently to all
                reads, writes, and listings.
            allow_gcloud_fallback: Fall back to ``gcloud auth print-access-token`` when
                the Cloud Run metadata server is unreachable (for local CLI runs).
            token_provider: Optional callable returning an OAuth2 bearer token, mainly
                for unit tests or custom credential injection.
            timeout: Per-attempt HTTP timeout in seconds for GCS API calls.
            max_retries: Maximum retry attempts on transient GCS HTTP errors.
            backoff_base_seconds: Initial exponential backoff delay in seconds.
            backoff_max_seconds: Upper bound for exponential backoff sleep in seconds.
            metadata_timeout: Short timeout in seconds for querying the GCP metadata server.
            sleep_fn: Injectable sleep function for deterministic unit testing.

        Raises:
            ValueError: If ``bucket`` is empty or contains invalid characters.
        """
        cleaned_bucket = bucket.strip()
        if not cleaned_bucket or "/" in cleaned_bucket or " " in cleaned_bucket:
            raise ValueError(f"Invalid GCS bucket name: {bucket!r}")

        self._bucket = cleaned_bucket
        normalized_base = _normalize_prefix(prefix).rstrip("/")
        self._base_prefix = f"{normalized_base}/" if normalized_base else ""
        self._allow_gcloud_fallback = allow_gcloud_fallback
        self._token_provider = token_provider
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff_base_seconds = backoff_base_seconds
        self._backoff_max_seconds = backoff_max_seconds
        self._metadata_timeout = metadata_timeout
        self._sleep_fn = sleep_fn

        self._cached_token: str | None = None
        self._token_expiry_monotonic: float = 0.0

    @property
    def bucket(self) -> str:
        """Return the configured GCS bucket name."""
        return self._bucket

    @property
    def prefix(self) -> str:
        """Return the normalized base object prefix (empty or trailing slash)."""
        return self._base_prefix

    def _to_object_name(self, key: str) -> tuple[str, str]:
        """Return ``(normalized_logical_key, full_gcs_object_name)``."""
        normalized = _normalize_key(key)
        return normalized, f"{self._base_prefix}{normalized}"

    def _from_object_name(self, object_name: str) -> str | None:
        """Strip ``self._base_prefix`` from a raw GCS object name."""
        if not self._base_prefix:
            return object_name
        if not object_name.startswith(self._base_prefix):
            return None
        stripped = object_name.removeprefix(self._base_prefix)
        return stripped if stripped else None

    def _fetch_metadata_token(self) -> tuple[str, float]:
        """Retrieve an OAuth2 access token from the Cloud Run / GCE Metadata Server."""
        raw = fetch_bytes(
            METADATA_TOKEN_URL,
            headers={"Metadata-Flavor": "Google"},
            timeout=self._metadata_timeout,
            max_retries=1,
            backoff_base_seconds=0.2,
            backoff_max_seconds=0.5,
            sleep_fn=self._sleep_fn,
        )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ArchiveSinkError(
                f"Invalid metadata server token payload: {exc}",
            ) from exc

        if not isinstance(payload, dict) or not isinstance(payload.get("access_token"), str):
            raise ArchiveSinkError("Metadata server response missing access_token")

        token = payload["access_token"].strip()
        if not token:
            raise ArchiveSinkError("Metadata server returned an empty access_token")

        expires_in_raw = payload.get("expires_in", 3600)
        expires_in = float(expires_in_raw) if isinstance(expires_in_raw, (int, float)) else 3600.0
        ttl = max(0.0, expires_in - _TOKEN_EXPIRY_SAFETY_MARGIN_SECONDS)
        return token, ttl

    def _fetch_gcloud_token(self) -> tuple[str, float]:
        """Retrieve an OAuth2 access token via local ``gcloud auth print-access-token``."""
        try:
            proc = subprocess.run(
                ["gcloud", "auth", "print-access-token"],
                capture_output=True,
                text=True,
                check=False,
                timeout=15.0,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ArchiveSinkError(
                f"Local gcloud token fallback failed: {exc}",
            ) from exc

        if proc.returncode != 0:
            stderr_summary = proc.stderr.strip().splitlines()[:1]
            reason = stderr_summary[0] if stderr_summary else f"exit code {proc.returncode}"
            raise ArchiveSinkError(
                f"gcloud auth print-access-token failed: {reason}",
            )

        token = proc.stdout.strip()
        if not token:
            raise ArchiveSinkError("gcloud auth print-access-token returned empty output")
        return token, _GCLOUD_TOKEN_TTL_SECONDS

    def _get_access_token(self, *, force_refresh: bool = False) -> str:
        """Obtain a valid GCP OAuth2 bearer token using metadata server or gcloud fallback."""
        if self._token_provider is not None:
            token = self._token_provider().strip()
            if not token:
                raise ArchiveSinkError("Custom token_provider returned an empty token")
            return token

        now = time.monotonic()
        if (
            not force_refresh
            and self._cached_token is not None
            and now < self._token_expiry_monotonic
        ):
            return self._cached_token

        try:
            token, ttl = self._fetch_metadata_token()
        except (UpstreamFetchError, ArchiveSinkError) as metadata_exc:
            if not self._allow_gcloud_fallback:
                raise ArchiveSinkError(
                    "Unable to obtain GCP access token from metadata server "
                    "(gcloud fallback disabled)",
                ) from metadata_exc
            token, ttl = self._fetch_gcloud_token()

        self._cached_token = token
        self._token_expiry_monotonic = now + ttl
        return token

    def _request_gcs(
        self,
        url: str,
        *,
        key: str,
        method: str = "GET",
        data: bytes | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> bytes:
        """Execute an authenticated GCS JSON API call with one-shot 401 token refresh."""
        for auth_attempt in range(2):
            token = self._get_access_token(force_refresh=auth_attempt > 0)
            headers = {"Authorization": f"Bearer {token}"}
            if extra_headers is not None:
                headers.update(extra_headers)

            try:
                return fetch_bytes(
                    url,
                    headers=headers,
                    timeout=self._timeout,
                    max_retries=self._max_retries,
                    backoff_base_seconds=self._backoff_base_seconds,
                    backoff_max_seconds=self._backoff_max_seconds,
                    method=method,
                    data=data,
                    sleep_fn=self._sleep_fn,
                )
            except UpstreamFetchError as exc:
                # Refresh cached token once if a long-running job hits an expired credential.
                if exc.status_code == 401 and auth_attempt == 0 and self._token_provider is None:
                    self._cached_token = None
                    self._token_expiry_monotonic = 0.0
                    continue
                raise ArchiveSinkError(
                    f"GCS {method} failed for gs://{self._bucket}/{key}: {exc}",
                    key=key,
                    status_code=exc.status_code,
                ) from exc

        raise ArchiveSinkError(f"GCS {method} failed for gs://{self._bucket}/{key}", key=key)

    def write_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Upload raw bytes to GCS via the official media upload endpoint.

        Args:
            key: Logical object key relative to the sink prefix.
            data: Raw object bytes to upload.
            content_type: MIME ``Content-Type`` stored on the GCS object.

        Returns:
            Canonical ``gs://<bucket>/<object_name>`` URI.

        Raises:
            ArchiveSinkError: If authentication or the GCS upload fails.
        """
        normalized, object_name = self._to_object_name(key)
        quoted_bucket = urllib.parse.quote(self._bucket, safe="")
        query = urllib.parse.urlencode({"uploadType": "media", "name": object_name})
        url = f"{GCS_UPLOAD_API_BASE}/{quoted_bucket}/o?{query}"

        self._request_gcs(
            url,
            key=normalized,
            method="POST",
            data=data,
            extra_headers={"Content-Type": content_type},
        )
        return f"gs://{self._bucket}/{object_name}"

    def write_gzip_bytes(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/gzip",
    ) -> str:
        """Gzip-compress ``data`` and upload it to ``key`` in GCS."""
        return self.write_bytes(key, _compress_gzip(data), content_type=content_type)

    def read_bytes(self, key: str) -> bytes:
        """Download raw bytes for ``key`` from GCS via ``alt=media``.

        Args:
            key: Logical object key relative to the sink prefix.

        Returns:
            Raw object bytes.

        Raises:
            ArchiveSinkError: If authentication fails, the object is missing
                (``status_code=404``), or the download fails.
        """
        normalized, object_name = self._to_object_name(key)
        quoted_bucket = urllib.parse.quote(self._bucket, safe="")
        quoted_object = urllib.parse.quote(object_name, safe="")
        url = f"{GCS_JSON_API_BASE}/{quoted_bucket}/o/{quoted_object}?alt=media"
        return self._request_gcs(url, key=normalized, method="GET")

    def read_gzip_bytes(self, key: str) -> bytes:
        """Download and gzip-decompress bytes for ``key`` from GCS."""
        return _decompress_gzip(self.read_bytes(key), key=key)

    def list_keys(self, prefix: str = "") -> list[str]:
        """List sorted logical keys matching ``prefix`` in the GCS bucket.

        Follows ``nextPageToken`` pagination until all matching objects are returned.

        Args:
            prefix: Relative key prefix filter (matches all keys under sink prefix when empty).

        Returns:
            Ascending lexicographically sorted list of logical object keys.

        Raises:
            ArchiveSinkError: If listing fails or the JSON API response is malformed.
        """
        normalized_prefix = _normalize_prefix(prefix)
        full_prefix = f"{self._base_prefix}{normalized_prefix}"
        quoted_bucket = urllib.parse.quote(self._bucket, safe="")

        keys: list[str] = []
        page_token: str | None = None

        while True:
            params: dict[str, str] = {"fields": "items(name),nextPageToken"}
            if full_prefix:
                params["prefix"] = full_prefix
            if page_token is not None:
                params["pageToken"] = page_token

            url = f"{GCS_JSON_API_BASE}/{quoted_bucket}/o?{urllib.parse.urlencode(params)}"
            raw = self._request_gcs(
                url,
                key=normalized_prefix or "/",
                method="GET",
                extra_headers={"Accept": "application/json"},
            )
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ArchiveSinkError(
                    f"Invalid GCS list response JSON for prefix {normalized_prefix!r}: {exc}",
                    key=normalized_prefix,
                ) from exc

            if not isinstance(payload, dict):
                raise ArchiveSinkError(
                    "Unexpected non-object JSON payload from GCS list API",
                    key=normalized_prefix,
                )

            items = payload.get("items")
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        continue
                    logical_key = self._from_object_name(item["name"])
                    if logical_key is not None and not logical_key.endswith("/"):
                        keys.append(logical_key)

            next_token = payload.get("nextPageToken")
            if isinstance(next_token, str) and next_token:
                page_token = next_token
            else:
                break

        keys.sort()
        return keys

    def find_latest_key_before(self, prefix: str, before_key: str) -> str | None:
        """Return the latest key under ``prefix`` strictly less than ``before_key``.

        Args:
            prefix: Relative prefix to scan (e.g., ``bronze/capareseau/``).
            before_key: Exclusive upper-bound key or prefix
                (e.g., ``bronze/capareseau/2026-12-18``).

        Returns:
            Lexicographically greatest key ``k`` with ``k < normalized_before``, or
            ``None`` when no earlier key exists.
        """
        normalized_before = _normalize_prefix(before_key)
        if not normalized_before:
            return None
        candidates = [k for k in self.list_keys(prefix) if k < normalized_before]
        return candidates[-1] if candidates else None


def create_archive_sink(
    *,
    gcs_bucket: str | None = None,
    local_root: Path | str | None = None,
    prefix: str = "",
    allow_gcloud_fallback: bool = True,
) -> ArchiveSink:
    """Instantiate either a :class:`GcsArchiveSink` or :class:`LocalArchiveSink`.

    Args:
        gcs_bucket: Target GCS bucket name. Takes precedence when non-empty.
        local_root: Local directory path used when ``gcs_bucket`` is not configured.
        prefix: Optional object prefix for GCS storage.
        allow_gcloud_fallback: Passed through to :class:`GcsArchiveSink`.

    Returns:
        Configured :class:`ArchiveSink` instance.

    Raises:
        ValueError: If neither ``gcs_bucket`` nor ``local_root`` is provided.
    """
    if gcs_bucket is not None and gcs_bucket.strip():
        return GcsArchiveSink(
            bucket=gcs_bucket.strip(),
            prefix=prefix,
            allow_gcloud_fallback=allow_gcloud_fallback,
        )
    if local_root is not None:
        return LocalArchiveSink(root_dir=local_root)
    raise ValueError("Either gcs_bucket or local_root must be specified")


__all__ = [
    "ArchiveSink",
    "GCS_JSON_API_BASE",
    "GCS_UPLOAD_API_BASE",
    "GcsArchiveSink",
    "LocalArchiveSink",
    "METADATA_TOKEN_URL",
    "create_archive_sink",
]
