"""GridCarta V0 archival, normalization, and static telemetry package."""

from __future__ import annotations

from typing import Final

__version__: Final[str] = "0.1.0"

LICENSE_CC_BY_4_0: Final[str] = "CC BY 4.0"
LICENSE_DL_DE_BY_2_0: Final[str] = "DL-DE-BY-2.0"
LICENSE_ETALAB_V2: Final[str] = "Etalab v2.0"
LICENSE_CAPARESEAU_PUBLIC_REUSE: Final[str] = "Capareseau Public Reuse"
LICENSE_NESO_OPEN_DATA: Final[str] = "NESO Open Data Licence"

ALLOWED_LICENSES: Final[frozenset[str]] = frozenset(
    {
        LICENSE_CC_BY_4_0,
        LICENSE_DL_DE_BY_2_0,
        LICENSE_ETALAB_V2,
        LICENSE_CAPARESEAU_PUBLIC_REUSE,
        LICENSE_NESO_OPEN_DATA,
    }
)


class GridCartaError(Exception):
    """Base exception for all GridCarta V0 archival and telemetry errors."""


class UpstreamFetchError(GridCartaError):
    """Raised when fetching or decoding an upstream HTTP data source fails."""

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status_code: int | None = None,
    ) -> None:
        """Initialize an upstream fetch error.

        Args:
            message: Human-readable error summary (must never include secrets).
            url: Sanitized target URL associated with the failure, if known.
            status_code: HTTP status code returned by the upstream server, if any.
        """
        super().__init__(message)
        self.url = url
        self.status_code = status_code


class SchemaValidationError(GridCartaError):
    """Raised when a telemetry record violates grid-node-telemetry.schema.json."""

    def __init__(self, message: str, *, errors: tuple[str, ...] = ()) -> None:
        """Initialize a schema validation error.

        Args:
            message: Summary of the validation failure.
            errors: Individual field-level validation error messages.
        """
        super().__init__(message)
        self.errors = errors


class PiiLeakError(GridCartaError):
    """Raised when potential natural-person PII is detected in output telemetry."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        """Initialize a PII leak detection error.

        Args:
            message: Description of the detected PII violation (without raw PII).
            field: Field path where the violation occurred, if known.
        """
        super().__init__(message)
        self.field = field


class ArchiveSinkError(GridCartaError):
    """Raised when reading, writing, or listing objects in an ArchiveSink fails."""

    def __init__(
        self,
        message: str,
        *,
        key: str | None = None,
        status_code: int | None = None,
    ) -> None:
        """Initialize an archive sink error.

        Args:
            message: Human-readable failure summary (must never include credentials).
            key: Logical object key or prefix involved in the operation, if applicable.
            status_code: HTTP status code when backed by remote storage (e.g., GCS).
        """
        super().__init__(message)
        self.key = key
        self.status_code = status_code


__all__ = [
    "ALLOWED_LICENSES",
    "ArchiveSinkError",
    "GridCartaError",
    "LICENSE_CAPARESEAU_PUBLIC_REUSE",
    "LICENSE_CC_BY_4_0",
    "LICENSE_DL_DE_BY_2_0",
    "LICENSE_ETALAB_V2",
    "LICENSE_NESO_OPEN_DATA",
    "PiiLeakError",
    "SchemaValidationError",
    "UpstreamFetchError",
    "__version__",
]
