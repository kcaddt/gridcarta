"""Capareseau (French S3REnR hosting capacity) connector and snapshot diff engine."""

from __future__ import annotations

import csv
import io
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Final

from .. import LICENSE_CAPARESEAU_PUBLIC_REUSE, UpstreamFetchError
from ..http_client import fetch_bytes, fetch_json, fetch_text

CAPARESEAU_BASE_URL: Final[str] = "https://www.capareseau.fr"
CAPARESEAU_PUBLISHER: Final[str] = "RTE / Enedis / ADEeF (Caparéseau)"
CAPARESEAU_DATASET_NAME: Final[str] = "Caparéseau S3REnR Substation Hosting Capacity"
CAPARESEAU_ATTRIBUTION: Final[str] = (
    "Source: Caparéseau (RTE, Enedis, ADEeF) — Public S3REnR Hosting Capacity Data"
)

METROPOLITAN_REGION_IDS: Final[tuple[str, ...]] = (
    "11",
    "24",
    "27",
    "28",
    "32",
    "44",
    "52",
    "53",
    "75",
    "76",
    "84",
    "93",
)
CORSICA_REGION_ID: Final[str] = "94"
ALL_REGION_IDS: Final[tuple[str, ...]] = (*METROPOLITAN_REGION_IDS, CORSICA_REGION_ID)

_UUID_PATTERN: Final[str] = (
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_NATIONAL_CSV_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        rf'id=["\']autocompleteDownload["\'][^>]*href=["\']/medias/({_UUID_PATTERN})["\']',
        re.IGNORECASE,
    ),
    re.compile(
        rf'href=["\']/medias/({_UUID_PATTERN})["\'][^>]*id=["\']autocompleteDownload["\']',
        re.IGNORECASE,
    ),
)
_REGIONAL_JSON_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        rf"window\.regionPostUrl\s*=\s*['\"]/medias/({_UUID_PATTERN})['\"]",
        re.IGNORECASE,
    ),
    re.compile(
        rf"window\.posts_key\s*=\s*['\"]({_UUID_PATTERN})['\"]",
        re.IGNORECASE,
    ),
)
_UNIT_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:k€\s*/\s*mw|keur\s*/\s*mw|€\s*/\s*mw|mva|mw|%)",
    re.IGNORECASE,
)
_DATE_DMY_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_DATE_ISO_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

_NUMERIC_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "TXA",
    "INFO_TX",
    "INFO_ESS3R",
    "INFO_NA",
    "INFO_CR",
    "INFO_QP",
    "INFO_FAS3R",
    "RTE_CDR",
    "RTE_ESS3R",
    "RTE_FAS3R",
    "GRD1_FAS3R",
    "GRD1_CDR",
    "GRD1_ESS3R",
    "GRD1_PTRE",
    "GRD1_TRE",
    "GRD2_FAS3R",
    "GRD2_CDR",
    "GRD2_ESS3R",
    "GRD2_PTRE",
    "GRD2_TRE",
    "GRDHTB_ESS3R",
    "GRDHTB_FAS3R",
    "GRDHTB_CDR",
)
_TEXT_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "INFO_TRF",
    "RTE_TVX",
    "GRD1_TVX",
    "GRD2_TVX",
    "GRDHTB_TVX",
)

# Field-to-event specifications used by diff_capareseau_snapshots in deterministic order.
_NUMERIC_DIFF_SPECS: Final[tuple[tuple[str, str, str, str], ...]] = (
    ("INFO_NA", "info_na_mw", "HEADROOM_CHANGE", "MW"),
    ("RTE_CDR", "rte_cdr_mw", "HEADROOM_CHANGE", "MW"),
    ("GRD1_CDR", "grd1_cdr_mw", "HEADROOM_CHANGE", "MW"),
    ("INFO_FAS3R", "info_fas3r_mw", "QUEUE_CHANGE", "MW"),
    ("RTE_FAS3R", "rte_fas3r_mw", "QUEUE_CHANGE", "MW"),
    ("GRD1_FAS3R", "grd1_fas3r_mw", "QUEUE_CHANGE", "MW"),
    ("INFO_TX", "info_tx_pct", "FILL_RATE_CHANGE", "%"),
    ("INFO_QP", "info_qp_keur_mw", "QUOTE_PART_CHANGE", "kEUR/MW"),
)
_WORKS_DIFF_SPECS: Final[tuple[tuple[str, str], ...]] = (
    ("RTE_TVX", "rte_tvx"),
    ("GRD1_TVX", "grd1_tvx"),
)


@dataclass(frozen=True, slots=True)
class CapareseauMediaDiscovery:
    """Discovered media UUIDs and download URLs from a Capareseau region page."""

    region_id: str
    region_url: str
    national_csv_uuid: str | None
    national_csv_url: str | None
    regional_json_uuid: str | None
    regional_json_url: str | None


@dataclass(frozen=True, slots=True)
class CapareseauRegionRecord:
    """Normalized geographic and operator metadata from a Capareseau regional JSON."""

    code: str
    name: str | None
    region_id: str | None
    territory_name: str | None
    lat: float | None
    lon: float | None
    x_l93: float | None
    y_l93: float | None
    updated_date: str | None
    htb_type: str | None
    u_max: float | None
    grd1_name: str | None
    grd2_name: str | None
    grdhtb_name: str | None
    region_avg_info_tx: float | None
    values: dict[str, float | str | None]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the regional substation record to a plain JSON-safe dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CapareseauSubstation:
    """Normalized French substation record combining Capareseau CSV and regional JSON."""

    code: str
    name: str | None
    s3renr_zone: str | None
    region_id: str | None
    territory_name: str | None
    lat: float | None
    lon: float | None
    x_l93: float | None
    y_l93: float | None
    updated_date: str | None
    htb_type: str | None
    grd1_name: str | None
    grd2_name: str | None
    grdhtb_name: str | None
    txa_pct: float | None
    info_tx_pct: float | None
    info_ess3r_mw: float | None
    info_na_mw: float | None
    info_cr_mw: float | None
    info_trf: str | None
    info_qp_keur_mw: float | None
    info_fas3r_mw: float | None
    rte_cdr_mw: float | None
    rte_tvx: str | None
    rte_ess3r_mw: float | None
    rte_fas3r_mw: float | None
    grd1_fas3r_mw: float | None
    grd1_cdr_mw: float | None
    grd1_ess3r_mw: float | None
    grd1_ptre_mva: float | None
    grd1_tre_count: float | None
    grd1_tvx: str | None
    grd2_fas3r_mw: float | None
    grd2_cdr_mw: float | None
    grd2_ess3r_mw: float | None
    grd2_ptre_mva: float | None
    grd2_tre_count: float | None
    grd2_tvx: str | None
    grdhtb_tvx: str | None
    grdhtb_ess3r_mw: float | None
    grdhtb_fas3r_mw: float | None
    grdhtb_cdr_mw: float | None
    raw_metrics: dict[str, float | str | None]

    def to_dict(self) -> dict[str, Any]:
        """Serialize the substation snapshot to a JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CapareseauSnapshot:
    """Full daily Capareseau download containing raw payloads and merged substations."""

    fetched_at_utc: str
    national_csv_url: str
    raw_csv_bytes: bytes
    region_urls: dict[str, str]
    raw_region_payloads: dict[str, list[dict[str, Any]]]
    substations_by_code: dict[str, CapareseauSubstation]
    provenance: dict[str, Any]


def parse_french_float(value: Any) -> float | None:
    """Parse a French-formatted numeric string with optional unit suffixes into a float.

    Safely handles decimal commas, thin/non-breaking thousands spaces, ``%`` and
    ``k€/MW`` suffixes, and empty or sentinel text values.

    Args:
        value: Raw numeric value or string cell from Capareseau CSV/JSON.

    Returns:
        Finite float value, or ``None`` when blank or non-numeric.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        numeric = float(value)
        return numeric if math.isfinite(numeric) else None
    if not isinstance(value, str):
        return None

    cleaned = value.strip()
    if not cleaned:
        return None

    # Strip known display suffixes (e.g. "100 %", "1.88  k€/MW") and French spacing.
    cleaned = _UNIT_SUFFIX_RE.sub("", cleaned)
    cleaned = cleaned.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    cleaned = cleaned.replace(",", ".")
    if not cleaned or cleaned in {"-", "--", "N/A", "NA", "NC", "ND", "n/a", "null"}:
        return None

    try:
        parsed = float(cleaned)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def parse_capareseau_date(value: Any) -> str | None:
    """Normalize a Capareseau date string (``DD/MM/YYYY`` or ISO) to ``YYYY-MM-DD``.

    Args:
        value: Raw date string from Capareseau regional JSON.

    Returns:
        ISO-8601 ``YYYY-MM-DD`` date string, or ``None`` if absent or unparseable.
    """
    if not isinstance(value, str):
        return None
    cleaned = value.strip().replace("\\/", "/")
    if not cleaned:
        return None

    iso_match = _DATE_ISO_RE.match(cleaned)
    if iso_match is not None:
        return cleaned

    dmy_match = _DATE_DMY_RE.match(cleaned)
    if dmy_match is not None:
        day, month, year = dmy_match.groups()
        try:
            datetime(int(year), int(month), int(day))
        except ValueError:
            return None
        return f"{year}-{month}-{day}"
    return None


def _clean_optional_text(value: Any) -> str | None:
    """Normalize optional Capareseau text cells by collapsing excess whitespace."""
    if not isinstance(value, str):
        return None
    collapsed = " ".join(value.replace("\u00a0", " ").split())
    return collapsed if collapsed else None


def _extract_operator_name(raw_operator: Any) -> str | None:
    """Extract the operator name from a regional JSON ``grd1``/``grdHTB`` object."""
    if isinstance(raw_operator, Mapping):
        return _clean_optional_text(raw_operator.get("name"))
    return _clean_optional_text(raw_operator)


def discover_region_media(
    region_id: str,
    html: str,
    *,
    base_url: str = CAPARESEAU_BASE_URL,
) -> CapareseauMediaDiscovery:
    """Extract live national CSV and regional JSON media UUIDs from region page HTML.

    Args:
        region_id: French INSEE region identifier (e.g., ``"11"``, ``"94"``).
        html: Raw HTML markup downloaded from ``/region/<region_id>``.
        base_url: Canonical Capareseau base URL.

    Returns:
        :class:`CapareseauMediaDiscovery` with discovered UUIDs and absolute URLs.
    """
    cleaned_base = base_url.rstrip("/")
    region_url = f"{cleaned_base}/region/{region_id}"

    national_uuid: str | None = None
    for pattern in _NATIONAL_CSV_PATTERNS:
        match = pattern.search(html)
        if match is not None:
            national_uuid = match.group(1)
            break

    regional_uuid: str | None = None
    for pattern in _REGIONAL_JSON_PATTERNS:
        match = pattern.search(html)
        if match is not None:
            regional_uuid = match.group(1)
            break

    return CapareseauMediaDiscovery(
        region_id=region_id,
        region_url=region_url,
        national_csv_uuid=national_uuid,
        national_csv_url=(
            f"{cleaned_base}/medias/{national_uuid}" if national_uuid is not None else None
        ),
        regional_json_uuid=regional_uuid,
        regional_json_url=(
            f"{cleaned_base}/medias/{regional_uuid}" if regional_uuid is not None else None
        ),
    )


def parse_capareseau_csv(csv_content: bytes | str) -> dict[str, CapareseauSubstation]:
    """Parse Capareseau's UTF-8-SIG semicolon-delimited national CSV backup.

    Skips Capareseau's French human-readable subtitle row (where ``Code == "Code"``)
    and keys normalized substations by uppercase stripped ``Code``.

    Args:
        csv_content: Raw bytes (UTF-8-SIG) or decoded text of ``backup_*.csv``.

    Returns:
        Dictionary mapping normalized substation ``code`` to :class:`CapareseauSubstation`.
    """
    if isinstance(csv_content, bytes):
        text = csv_content.decode("utf-8-sig")
    else:
        text = csv_content.lstrip("\ufeff")

    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    substations: dict[str, CapareseauSubstation] = {}

    for row in reader:
        raw_code = row.get("Code")
        if raw_code is None:
            continue
        code = raw_code.strip().upper()
        # Capareseau national CSVs include a second header row describing each column.
        if not code or code == "CODE":
            continue

        raw_metrics: dict[str, float | str | None] = {}
        for col in _NUMERIC_CSV_COLUMNS:
            raw_metrics[col] = parse_french_float(row.get(col))
        for col in _TEXT_CSV_COLUMNS:
            raw_metrics[col] = _clean_optional_text(row.get(col))

        substations[code] = CapareseauSubstation(
            code=code,
            name=_clean_optional_text(row.get("Nom")),
            s3renr_zone=_clean_optional_text(row.get("S3REnR")),
            region_id=None,
            territory_name=None,
            lat=None,
            lon=None,
            x_l93=None,
            y_l93=None,
            updated_date=None,
            htb_type=None,
            grd1_name=None,
            grd2_name=None,
            grdhtb_name=None,
            txa_pct=_as_opt_float(raw_metrics["TXA"]),
            info_tx_pct=_as_opt_float(raw_metrics["INFO_TX"]),
            info_ess3r_mw=_as_opt_float(raw_metrics["INFO_ESS3R"]),
            info_na_mw=_as_opt_float(raw_metrics["INFO_NA"]),
            info_cr_mw=_as_opt_float(raw_metrics["INFO_CR"]),
            info_trf=_as_opt_str(raw_metrics["INFO_TRF"]),
            info_qp_keur_mw=_as_opt_float(raw_metrics["INFO_QP"]),
            info_fas3r_mw=_as_opt_float(raw_metrics["INFO_FAS3R"]),
            rte_cdr_mw=_as_opt_float(raw_metrics["RTE_CDR"]),
            rte_tvx=_as_opt_str(raw_metrics["RTE_TVX"]),
            rte_ess3r_mw=_as_opt_float(raw_metrics["RTE_ESS3R"]),
            rte_fas3r_mw=_as_opt_float(raw_metrics["RTE_FAS3R"]),
            grd1_fas3r_mw=_as_opt_float(raw_metrics["GRD1_FAS3R"]),
            grd1_cdr_mw=_as_opt_float(raw_metrics["GRD1_CDR"]),
            grd1_ess3r_mw=_as_opt_float(raw_metrics["GRD1_ESS3R"]),
            grd1_ptre_mva=_as_opt_float(raw_metrics["GRD1_PTRE"]),
            grd1_tre_count=_as_opt_float(raw_metrics["GRD1_TRE"]),
            grd1_tvx=_as_opt_str(raw_metrics["GRD1_TVX"]),
            grd2_fas3r_mw=_as_opt_float(raw_metrics["GRD2_FAS3R"]),
            grd2_cdr_mw=_as_opt_float(raw_metrics["GRD2_CDR"]),
            grd2_ess3r_mw=_as_opt_float(raw_metrics["GRD2_ESS3R"]),
            grd2_ptre_mva=_as_opt_float(raw_metrics["GRD2_PTRE"]),
            grd2_tre_count=_as_opt_float(raw_metrics["GRD2_TRE"]),
            grd2_tvx=_as_opt_str(raw_metrics["GRD2_TVX"]),
            grdhtb_tvx=_as_opt_str(raw_metrics["GRDHTB_TVX"]),
            grdhtb_ess3r_mw=_as_opt_float(raw_metrics["GRDHTB_ESS3R"]),
            grdhtb_fas3r_mw=_as_opt_float(raw_metrics["GRDHTB_FAS3R"]),
            grdhtb_cdr_mw=_as_opt_float(raw_metrics["GRDHTB_CDR"]),
            raw_metrics=raw_metrics,
        )

    return substations


def parse_capareseau_region_json(
    payload: Any,
    *,
    region_id: str | None = None,
) -> dict[str, CapareseauRegionRecord]:
    """Parse a Capareseau regional substation JSON array keyed by substation code.

    Args:
        payload: Parsed JSON list returned by ``/medias/<regional_json_uuid>``.
        region_id: Optional INSEE region identifier associated with the file.

    Returns:
        Dictionary mapping normalized uppercase substation ``code`` to
        :class:`CapareseauRegionRecord`.

    Raises:
        UpstreamFetchError: If ``payload`` is not a JSON list.
    """
    if not isinstance(payload, list):
        raise UpstreamFetchError("Capareseau regional JSON payload must be a list")

    records: dict[str, CapareseauRegionRecord] = {}
    for item in payload:
        if not isinstance(item, Mapping):
            continue
        raw_code = item.get("code")
        if not isinstance(raw_code, str) or not raw_code.strip():
            continue
        code = raw_code.strip().upper()

        raw_values = item.get("values")
        parsed_values: dict[str, float | str | None] = {}
        if isinstance(raw_values, Mapping):
            for key, raw_val in raw_values.items():
                key_str = str(key).strip()
                if key_str in _TEXT_CSV_COLUMNS:
                    parsed_values[key_str] = _clean_optional_text(raw_val)
                else:
                    parsed_values[key_str] = parse_french_float(raw_val)

        records[code] = CapareseauRegionRecord(
            code=code,
            name=_clean_optional_text(item.get("name")),
            region_id=region_id,
            territory_name=_clean_optional_text(item.get("territory_name")),
            lat=parse_french_float(item.get("Y")),
            lon=parse_french_float(item.get("X")),
            x_l93=parse_french_float(item.get("X_l93")),
            y_l93=parse_french_float(item.get("Y_l93")),
            updated_date=parse_capareseau_date(item.get("updated")),
            htb_type=_clean_optional_text(item.get("htb_type")),
            u_max=parse_french_float(item.get("u_max")),
            grd1_name=_extract_operator_name(item.get("grd1")),
            grd2_name=_extract_operator_name(item.get("grd2")),
            grdhtb_name=_extract_operator_name(item.get("grdHTB")),
            region_avg_info_tx=parse_french_float(item.get("region_avg_info_tx")),
            values=parsed_values,
        )

    return records


def merge_capareseau_csv_and_regions(
    csv_by_code: Mapping[str, CapareseauSubstation],
    region_by_code: Mapping[str, CapareseauRegionRecord],
) -> dict[str, CapareseauSubstation]:
    """Merge national CSV metrics with regional JSON coordinates and operator metadata.

    The national CSV is authoritative for tabular metrics and UTF-8 works notes, while
    regional JSON enriches WGS84/Lambert-93 coordinates, ``updated_date``, ``htb_type``,
    and operator names (and fills any missing metric cells).

    Args:
        csv_by_code: Substations parsed from the national CSV backup.
        region_by_code: Substations parsed from regional JSON files.

    Returns:
        Merged dictionary sorted by substation code.
    """
    all_codes = sorted(set(csv_by_code.keys()) | set(region_by_code.keys()))
    merged: dict[str, CapareseauSubstation] = {}

    for code in all_codes:
        csv_row = csv_by_code.get(code)
        reg_row = region_by_code.get(code)

        raw_metrics: dict[str, float | str | None] = {}
        if reg_row is not None:
            raw_metrics.update(reg_row.values)
        if csv_row is not None:
            for key, val in csv_row.raw_metrics.items():
                if val is not None or key not in raw_metrics:
                    raw_metrics[key] = val

        for col in _NUMERIC_CSV_COLUMNS:
            raw_metrics.setdefault(col, None)
        for col in _TEXT_CSV_COLUMNS:
            raw_metrics.setdefault(col, None)

        merged[code] = CapareseauSubstation(
            code=code,
            name=(
                csv_row.name
                if csv_row is not None and csv_row.name is not None
                else (reg_row.name if reg_row is not None else None)
            ),
            s3renr_zone=(
                csv_row.s3renr_zone
                if csv_row is not None and csv_row.s3renr_zone is not None
                else (reg_row.territory_name if reg_row is not None else None)
            ),
            region_id=reg_row.region_id if reg_row is not None else None,
            territory_name=reg_row.territory_name if reg_row is not None else None,
            lat=reg_row.lat if reg_row is not None else None,
            lon=reg_row.lon if reg_row is not None else None,
            x_l93=reg_row.x_l93 if reg_row is not None else None,
            y_l93=reg_row.y_l93 if reg_row is not None else None,
            updated_date=reg_row.updated_date if reg_row is not None else None,
            htb_type=reg_row.htb_type if reg_row is not None else None,
            grd1_name=reg_row.grd1_name if reg_row is not None else None,
            grd2_name=reg_row.grd2_name if reg_row is not None else None,
            grdhtb_name=reg_row.grdhtb_name if reg_row is not None else None,
            txa_pct=_as_opt_float(raw_metrics["TXA"]),
            info_tx_pct=_as_opt_float(raw_metrics["INFO_TX"]),
            info_ess3r_mw=_as_opt_float(raw_metrics["INFO_ESS3R"]),
            info_na_mw=_as_opt_float(raw_metrics["INFO_NA"]),
            info_cr_mw=_as_opt_float(raw_metrics["INFO_CR"]),
            info_trf=_as_opt_str(raw_metrics["INFO_TRF"]),
            info_qp_keur_mw=_as_opt_float(raw_metrics["INFO_QP"]),
            info_fas3r_mw=_as_opt_float(raw_metrics["INFO_FAS3R"]),
            rte_cdr_mw=_as_opt_float(raw_metrics["RTE_CDR"]),
            rte_tvx=_as_opt_str(raw_metrics["RTE_TVX"]),
            rte_ess3r_mw=_as_opt_float(raw_metrics["RTE_ESS3R"]),
            rte_fas3r_mw=_as_opt_float(raw_metrics["RTE_FAS3R"]),
            grd1_fas3r_mw=_as_opt_float(raw_metrics["GRD1_FAS3R"]),
            grd1_cdr_mw=_as_opt_float(raw_metrics["GRD1_CDR"]),
            grd1_ess3r_mw=_as_opt_float(raw_metrics["GRD1_ESS3R"]),
            grd1_ptre_mva=_as_opt_float(raw_metrics["GRD1_PTRE"]),
            grd1_tre_count=_as_opt_float(raw_metrics["GRD1_TRE"]),
            grd1_tvx=_as_opt_str(raw_metrics["GRD1_TVX"]),
            grd2_fas3r_mw=_as_opt_float(raw_metrics["GRD2_FAS3R"]),
            grd2_cdr_mw=_as_opt_float(raw_metrics["GRD2_CDR"]),
            grd2_ess3r_mw=_as_opt_float(raw_metrics["GRD2_ESS3R"]),
            grd2_ptre_mva=_as_opt_float(raw_metrics["GRD2_PTRE"]),
            grd2_tre_count=_as_opt_float(raw_metrics["GRD2_TRE"]),
            grd2_tvx=_as_opt_str(raw_metrics["GRD2_TVX"]),
            grdhtb_tvx=_as_opt_str(raw_metrics["GRDHTB_TVX"]),
            grdhtb_ess3r_mw=_as_opt_float(raw_metrics["GRDHTB_ESS3R"]),
            grdhtb_fas3r_mw=_as_opt_float(raw_metrics["GRDHTB_FAS3R"]),
            grdhtb_cdr_mw=_as_opt_float(raw_metrics["GRDHTB_CDR"]),
            raw_metrics=raw_metrics,
        )

    return merged


def fetch_capareseau_snapshot(
    *,
    region_ids: Sequence[str] | None = None,
    include_corsica: bool = True,
    base_url: str = CAPARESEAU_BASE_URL,
    sleep_seconds: float = 0.2,
    fetch_text_fn: Callable[..., str] = fetch_text,
    fetch_bytes_fn: Callable[..., bytes] = fetch_bytes,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CapareseauSnapshot:
    """Discover live Capareseau media UUIDs and download national CSV + regional JSONs.

    Args:
        region_ids: Explicit sequence of region IDs to scrape. Defaults to all 12
            metropolitan regions (plus Corsica ``"94"`` when ``include_corsica=True``).
        include_corsica: Include Corsica (region ``"94"``) best-effort when
            ``region_ids`` is not explicitly provided.
        base_url: Capareseau base URL.
        sleep_seconds: Polite delay between consecutive upstream HTTP requests.
        fetch_text_fn: Injectable text fetcher for unit tests.
        fetch_bytes_fn: Injectable binary fetcher for unit tests.
        fetch_json_fn: Injectable JSON fetcher for unit tests.
        sleep_fn: Injectable sleep function for unit tests.

    Returns:
        :class:`CapareseauSnapshot` containing raw payloads, merged substations, and
        license provenance.

    Raises:
        UpstreamFetchError: If no national CSV media URL can be discovered or a
            metropolitan region page fails to load.
    """
    target_regions = (
        tuple(region_ids)
        if region_ids is not None
        else (ALL_REGION_IDS if include_corsica else METROPOLITAN_REGION_IDS)
    )
    cleaned_base = base_url.rstrip("/")

    national_csv_url: str | None = None
    region_urls: dict[str, str] = {}
    raw_region_payloads: dict[str, list[dict[str, Any]]] = {}
    region_records_by_code: dict[str, CapareseauRegionRecord] = {}

    for idx, region_id in enumerate(target_regions):
        if idx > 0 and sleep_seconds > 0:
            sleep_fn(sleep_seconds)
        page_url = f"{cleaned_base}/region/{region_id}"
        try:
            html = fetch_text_fn(page_url, encoding="utf-8", errors="replace")
        except UpstreamFetchError:
            # Corsica (94) is optional and may not publish a dedicated regional feed.
            if region_id == CORSICA_REGION_ID:
                continue
            raise

        discovered = discover_region_media(region_id, html, base_url=cleaned_base)
        if national_csv_url is None and discovered.national_csv_url is not None:
            national_csv_url = discovered.national_csv_url

        if discovered.regional_json_url is not None:
            if sleep_seconds > 0:
                sleep_fn(sleep_seconds)
            region_urls[region_id] = discovered.regional_json_url
            raw_json = fetch_json_fn(discovered.regional_json_url)
            parsed_region = parse_capareseau_region_json(raw_json, region_id=region_id)
            raw_region_payloads[region_id] = list(raw_json)
            region_records_by_code.update(parsed_region)

    if national_csv_url is None:
        raise UpstreamFetchError(
            "Unable to discover Capareseau national CSV media UUID from region pages",
            url=f"{cleaned_base}/region/{target_regions[0]}" if target_regions else cleaned_base,
        )

    if sleep_seconds > 0:
        sleep_fn(sleep_seconds)
    raw_csv_bytes = fetch_bytes_fn(national_csv_url)
    csv_by_code = parse_capareseau_csv(raw_csv_bytes)
    merged = merge_capareseau_csv_and_regions(csv_by_code, region_records_by_code)

    fetched_at_utc = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    provenance: dict[str, Any] = {
        "source_id": "capareseau_s3renr",
        "dataset_name": CAPARESEAU_DATASET_NAME,
        "publisher": CAPARESEAU_PUBLISHER,
        "source_url": national_csv_url,
        "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
        "fetched_at_utc": fetched_at_utc,
        "attribution_text": CAPARESEAU_ATTRIBUTION,
    }
    return CapareseauSnapshot(
        fetched_at_utc=fetched_at_utc,
        national_csv_url=national_csv_url,
        raw_csv_bytes=raw_csv_bytes,
        region_urls=region_urls,
        raw_region_payloads=raw_region_payloads,
        substations_by_code=merged,
        provenance=provenance,
    )


def _as_opt_float(value: float | str | None) -> float | None:
    """Narrow a union metric value to ``float | None``."""
    return value if isinstance(value, (int, float)) else None


def _as_opt_str(value: float | str | None) -> str | None:
    """Narrow a union metric value to ``str | None``."""
    return value if isinstance(value, str) else None


def _extract_substation_meta(
    record: CapareseauSubstation | Mapping[str, Any],
) -> tuple[str | None, str | None]:
    """Extract ``(name, s3renr_zone)`` from a substation dataclass or serialized dict."""
    if isinstance(record, CapareseauSubstation):
        return record.name, record.s3renr_zone
    name = _clean_optional_text(record.get("name") or record.get("Nom"))
    zone = _clean_optional_text(record.get("s3renr_zone") or record.get("S3REnR"))
    return name, zone


def _extract_numeric_field(
    record: CapareseauSubstation | Mapping[str, Any],
    raw_key: str,
    attr_name: str,
) -> float | None:
    """Read a numeric Capareseau field from either a dataclass or a dictionary."""
    if isinstance(record, CapareseauSubstation):
        val = getattr(record, attr_name)
        return float(val) if val is not None else None
    raw_metrics = record.get("raw_metrics")
    if isinstance(raw_metrics, Mapping) and raw_key in raw_metrics:
        return parse_french_float(raw_metrics.get(raw_key))
    if raw_key in record:
        return parse_french_float(record.get(raw_key))
    if attr_name in record:
        return parse_french_float(record.get(attr_name))
    return None


def _extract_text_field(
    record: CapareseauSubstation | Mapping[str, Any],
    raw_key: str,
    attr_name: str,
) -> str | None:
    """Read a normalized works note field from either a dataclass or a dictionary."""
    if isinstance(record, CapareseauSubstation):
        val = getattr(record, attr_name)
        return _clean_optional_text(val)
    raw_metrics = record.get("raw_metrics")
    if isinstance(raw_metrics, Mapping) and raw_key in raw_metrics:
        return _clean_optional_text(raw_metrics.get(raw_key))
    if raw_key in record:
        return _clean_optional_text(record.get(raw_key))
    if attr_name in record:
        return _clean_optional_text(record.get(attr_name))
    return None


def diff_capareseau_snapshots(
    prev_by_code: Mapping[str, CapareseauSubstation | Mapping[str, Any]],
    curr_by_code: Mapping[str, CapareseauSubstation | Mapping[str, Any]],
    *,
    prev_date: str,
    curr_date: str,
    numeric_epsilon: float = 1e-6,
) -> list[dict[str, Any]]:
    """Deterministically diff two Capareseau substation snapshots keyed by ``Code``.

    Emits sorted delta events covering ``HEADROOM_CHANGE`` (``INFO_NA``, ``RTE_CDR``,
    ``GRD1_CDR``), ``QUEUE_CHANGE`` (``INFO_FAS3R``, ``RTE_FAS3R``, ``GRD1_FAS3R``),
    ``FILL_RATE_CHANGE`` (``INFO_TX``), ``QUOTE_PART_CHANGE`` (``INFO_QP``),
    ``WORKS_UPDATED`` (``RTE_TVX``, ``GRD1_TVX``), ``SUBSTATION_ADDED``, and
    ``SUBSTATION_REMOVED``.

    Args:
        prev_by_code: Earlier snapshot mapping substation code to record.
        curr_by_code: Later snapshot mapping substation code to record.
        prev_date: Snapshot date string (``YYYY-MM-DD``) of ``prev_by_code``.
        curr_date: Snapshot date string (``YYYY-MM-DD``) of ``curr_by_code``.
        numeric_epsilon: Minimum absolute difference required to emit a numeric change.

    Returns:
        Deterministic list of event dictionaries ordered by substation code and field.
    """
    events: list[dict[str, Any]] = []
    all_codes = sorted(set(prev_by_code.keys()) | set(curr_by_code.keys()))

    for code in all_codes:
        prev_rec = prev_by_code.get(code)
        curr_rec = curr_by_code.get(code)

        if prev_rec is None and curr_rec is not None:
            name, zone = _extract_substation_meta(curr_rec)
            info_na = _extract_numeric_field(curr_rec, "INFO_NA", "info_na_mw")
            events.append(
                {
                    "event_type": "SUBSTATION_ADDED",
                    "source": "capareseau",
                    "code": code,
                    "substation_name": name,
                    "s3renr_zone": zone,
                    "field": "SUBSTATION",
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": None,
                    "current_value": info_na,
                    "delta": info_na,
                    "unit": "MW",
                    "summary": (
                        f"Substation {code} ({name or 'unnamed'}) added in {curr_date} snapshot"
                    ),
                }
            )
            continue

        if prev_rec is not None and curr_rec is None:
            name, zone = _extract_substation_meta(prev_rec)
            prev_na = _extract_numeric_field(prev_rec, "INFO_NA", "info_na_mw")
            events.append(
                {
                    "event_type": "SUBSTATION_REMOVED",
                    "source": "capareseau",
                    "code": code,
                    "substation_name": name,
                    "s3renr_zone": zone,
                    "field": "SUBSTATION",
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_na,
                    "current_value": None,
                    "delta": (-prev_na if prev_na is not None else None),
                    "unit": "MW",
                    "summary": (
                        f"Substation {code} ({name or 'unnamed'}) removed in {curr_date} snapshot"
                    ),
                }
            )
            continue

        if prev_rec is None or curr_rec is None:
            continue
        name, zone = _extract_substation_meta(curr_rec)

        for raw_key, attr_name, event_type, unit in _NUMERIC_DIFF_SPECS:
            prev_val = _extract_numeric_field(prev_rec, raw_key, attr_name)
            curr_val = _extract_numeric_field(curr_rec, raw_key, attr_name)
            if prev_val is None and curr_val is None:
                continue
            if (
                prev_val is not None
                and curr_val is not None
                and abs(curr_val - prev_val) <= numeric_epsilon
            ):
                continue

            delta = (
                round(curr_val - prev_val, 4)
                if prev_val is not None and curr_val is not None
                else None
            )
            events.append(
                {
                    "event_type": event_type,
                    "source": "capareseau",
                    "code": code,
                    "substation_name": name,
                    "s3renr_zone": zone,
                    "field": raw_key,
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_val,
                    "current_value": curr_val,
                    "delta": delta,
                    "unit": unit,
                    "summary": (
                        f"{code} {raw_key} changed from {prev_val} to {curr_val} {unit} "
                        f"({prev_date} -> {curr_date})"
                    ),
                }
            )

        for raw_key, attr_name in _WORKS_DIFF_SPECS:
            prev_text = _extract_text_field(prev_rec, raw_key, attr_name)
            curr_text = _extract_text_field(curr_rec, raw_key, attr_name)
            if prev_text == curr_text:
                continue
            events.append(
                {
                    "event_type": "WORKS_UPDATED",
                    "source": "capareseau",
                    "code": code,
                    "substation_name": name,
                    "s3renr_zone": zone,
                    "field": raw_key,
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_text,
                    "current_value": curr_text,
                    "delta": None,
                    "unit": "text",
                    "summary": (
                        f"{code} {raw_key} planned works updated ({prev_date} -> {curr_date})"
                    ),
                }
            )

    return events


__all__ = [
    "ALL_REGION_IDS",
    "CAPARESEAU_ATTRIBUTION",
    "CAPARESEAU_BASE_URL",
    "CAPARESEAU_DATASET_NAME",
    "CAPARESEAU_PUBLISHER",
    "CORSICA_REGION_ID",
    "METROPOLITAN_REGION_IDS",
    "CapareseauMediaDiscovery",
    "CapareseauRegionRecord",
    "CapareseauSnapshot",
    "CapareseauSubstation",
    "diff_capareseau_snapshots",
    "discover_region_media",
    "fetch_capareseau_snapshot",
    "merge_capareseau_csv_and_regions",
    "parse_capareseau_csv",
    "parse_capareseau_date",
    "parse_capareseau_region_json",
    "parse_french_float",
]
