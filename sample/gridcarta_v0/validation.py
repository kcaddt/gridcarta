"""Pure-stdlib schema validation, zero-PII enforcement, and BESS market analytics."""

from __future__ import annotations

import datetime
import math
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from typing import Any, Final, TypeGuard

from . import ALLOWED_LICENSES, PiiLeakError

VALID_COUNTRIES: Final[frozenset[str]] = frozenset({"FR", "DE"})
VALID_BIDDING_ZONES: Final[frozenset[str]] = frozenset({"FR", "DE-LU"})
COUNTRY_TO_BIDDING_ZONE: Final[dict[str, str]] = {"FR": "FR", "DE": "DE-LU"}
VALID_GRID_LEVELS: Final[frozenset[str]] = frozenset({"TSO_EHV", "DSO_HV"})
VALID_COORD_PRECISIONS: Final[frozenset[str]] = frozenset(
    {
        "EXACT_SUBSTATION",
        "MUNICIPALITY_CENTROID",
        "DISTRICT_CENTROID",
        "REGION_CENTROID",
        "UNKNOWN",
    }
)
VALID_CONGESTION_TIERS: Final[frozenset[str]] = frozenset(
    {"CRITICAL", "HIGH", "MODERATE", "LOW", "UNKNOWN"}
)
VALID_ISP_MINUTES: Final[frozenset[int]] = frozenset({15, 30, 60})
VALID_ASSET_STATUSES: Final[frozenset[str]] = frozenset(
    {"OPERATING", "PLANNED", "UNDER_CONSTRUCTION", "DECOMMISSIONED", "UNKNOWN"}
)
VALID_EVENT_TYPES: Final[frozenset[str]] = frozenset(
    {
        "HEADROOM_CHANGE",
        "QUEUE_CHANGE",
        "FILL_RATE_CHANGE",
        "QUOTE_PART_CHANGE",
        "WORKS_UPDATED",
        "SUBSTATION_ADDED",
        "SUBSTATION_REMOVED",
        "STATUS_TRANSITION",
        "CAPACITY_CHANGE",
        "NEW_PLANNED_BESS",
        "UNIT_REMOVED",
        "CAPACITY_INCREASED",
        "CAPACITY_DECREASED",
        "QUEUE_SURGE",
        "QUEUE_DROP",
        "BESS_UNIT_ADDED",
        "BESS_STATUS_CHANGE",
        "SNAPSHOT_BASELINE",
        "OTHER",
    }
)

# Bounding boxes covering metropolitan France (+ Corsica) and Germany in WGS84.
COUNTRY_COORD_BOUNDS: Final[dict[str, tuple[float, float, float, float]]] = {
    "FR": (41.0, 51.5, -5.5, 10.0),
    "DE": (47.0, 55.5, 5.5, 15.5),
}

MAX_TOP_BESS_ASSETS: Final[int] = 8
MIN_UTILITY_BESS_POWER_MW: Final[float] = 1.0

_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_PII_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "email address",
        re.compile(
            r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9._%+-])"
        ),
    ),
    (
        "natural-person label",
        re.compile(r"\b(?:nat(?:ü|ue)rliche\s+person|personne\s+physique)\b", re.IGNORECASE),
    ),
    (
        "personal civility (DE/FR)",
        re.compile(
            r"(?:^|[\s,;(])(?:herrn?|frau|monsieur|madame|mme|mlle)\.?(?=\s|$|[,;)])",
            re.IGNORECASE,
        ),
    ),
    (
        "personal civility (Mr.)",
        re.compile(r"(?:^|[\s,;(])mr\.(?=\s|$|[,;)])", re.IGNORECASE),
    ),
    (
        "personal civility (M. <Name>)",
        re.compile(r"(?:^|[\s,;(])M\.\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ-]+"),
    ),
)


def _is_int(value: Any) -> TypeGuard[int]:
    """Return True if ``value`` is a strict integer (excluding ``bool``)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> TypeGuard[int | float]:
    """Return True if ``value`` is a finite int or float (excluding ``bool``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _is_non_empty_str(value: Any) -> TypeGuard[str]:
    """Return True if ``value`` is a non-empty, non-whitespace string."""
    return isinstance(value, str) and bool(value.strip())


def _is_iso_date(value: Any) -> TypeGuard[str]:
    """Return True if ``value`` is a valid ``YYYY-MM-DD`` calendar date string."""
    if not isinstance(value, str) or not _ISO_DATE_RE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _is_iso_datetime(value: Any) -> TypeGuard[str]:
    """Return True if ``value`` is a valid timezone-aware ISO-8601 date-time string."""
    if not isinstance(value, str) or "T" not in value:
        return False
    try:
        parsed = datetime.datetime.fromisoformat(value)
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _is_http_uri(value: Any) -> TypeGuard[str]:
    """Return True if ``value`` is a valid HTTP or HTTPS URI."""
    if not isinstance(value, str):
        return False
    parts = urllib.parse.urlsplit(value)
    return parts.scheme.lower() in {"http", "https"} and bool(parts.netloc)


def _check_nullable_number(
    mapping: Mapping[str, Any],
    field: str,
    prefix: str,
    errors: list[str],
    *,
    minimum: float | None = None,
) -> None:
    """Validate an optional nullable numeric field with an optional lower bound."""
    if field not in mapping or mapping[field] is None:
        return
    value = mapping[field]
    if not _is_number(value):
        errors.append(f"{prefix}.{field} must be a finite number or null")
        return
    if minimum is not None and float(value) < minimum:
        errors.append(f"{prefix}.{field} must be >= {minimum}")


def _validate_coordinates(
    coords: Any,
    country: Any,
    errors: list[str],
) -> None:
    """Validate the ``coordinates`` block including WGS84 and FR/DE bounds."""
    if not isinstance(coords, Mapping):
        errors.append("coordinates must be an object")
        return

    for req in ("lat", "lon", "precision"):
        if req not in coords:
            errors.append(f"coordinates.{req} is required")

    precision = coords.get("precision")
    if precision not in VALID_COORD_PRECISIONS:
        errors.append(f"coordinates.precision must be one of {sorted(VALID_COORD_PRECISIONS)}")

    lat = coords.get("lat")
    lon = coords.get("lon")
    if (lat is None) != (lon is None):
        errors.append("coordinates.lat and coordinates.lon must both be set or both be null")
        return
    if lat is None:
        return

    if not _is_number(lat) or not (-90.0 <= float(lat) <= 90.0):
        errors.append("coordinates.lat must be a finite number in [-90, 90]")
        return
    if not _is_number(lon) or not (-180.0 <= float(lon) <= 180.0):
        errors.append("coordinates.lon must be a finite number in [-180, 180]")
        return

    if isinstance(country, str) and country in COUNTRY_COORD_BOUNDS:
        min_lat, max_lat, min_lon, max_lon = COUNTRY_COORD_BOUNDS[country]
        lat_f, lon_f = float(lat), float(lon)
        if not (min_lat <= lat_f <= max_lat and min_lon <= lon_f <= max_lon):
            errors.append(
                f"coordinates ({lat_f}, {lon_f}) outside {country} bounds "
                f"lat=[{min_lat}, {max_lat}], lon=[{min_lon}, {max_lon}]"
            )


def _validate_hosting_capacity(hosting: Any, errors: list[str]) -> None:
    """Validate the nullable Capareseau S3REnR ``hosting_capacity`` block."""
    if hosting is None:
        return
    if not isinstance(hosting, Mapping):
        errors.append("hosting_capacity must be an object or null")
        return

    for str_field in ("s3renr_zone", "planned_works_note"):
        if str_field in hosting and hosting[str_field] is not None:
            if not isinstance(hosting[str_field], str):
                errors.append(f"hosting_capacity.{str_field} must be a string or null")

    for non_neg_field in (
        "reserved_capacity_mw",
        "queue_s3renr_mw",
        "fill_rate_pct",
        "quote_part_keur_mw",
    ):
        _check_nullable_number(hosting, non_neg_field, "hosting_capacity", errors, minimum=0.0)

    for signed_field in ("remaining_allocatable_mw", "remaining_available_mw"):
        _check_nullable_number(hosting, signed_field, "hosting_capacity", errors)

    updated = hosting.get("capareseau_updated_date")
    if updated is not None and not _is_iso_date(updated):
        errors.append("hosting_capacity.capareseau_updated_date must be YYYY-MM-DD or null")


def _validate_storage_pipeline(pipeline: Any, errors: list[str]) -> None:
    """Validate the ``storage_pipeline`` object."""
    if not isinstance(pipeline, Mapping):
        errors.append("storage_pipeline must be an object")
        return

    required = (
        "operating_bess_mw",
        "planned_bess_mw",
        "operating_bess_count",
        "planned_bess_count",
        "yoy_storage_delta_mw",
        "congestion_tier",
    )
    for key in required:
        if key not in pipeline:
            errors.append(f"storage_pipeline.{key} is required")

    for mw_field in ("operating_bess_mw", "planned_bess_mw"):
        if mw_field in pipeline:
            val = pipeline[mw_field]
            if not _is_number(val) or float(val) < 0.0:
                errors.append(f"storage_pipeline.{mw_field} must be a number >= 0")

    for cnt_field in ("operating_bess_count", "planned_bess_count"):
        if cnt_field in pipeline:
            val = pipeline[cnt_field]
            if not _is_int(val) or val < 0:
                errors.append(f"storage_pipeline.{cnt_field} must be an integer >= 0")

    _check_nullable_number(pipeline, "yoy_storage_delta_mw", "storage_pipeline", errors)

    tier = pipeline.get("congestion_tier")
    if tier not in VALID_CONGESTION_TIERS:
        errors.append(
            f"storage_pipeline.congestion_tier must be one of {sorted(VALID_CONGESTION_TIERS)}"
        )


def _validate_market_signals(signals: Any, prefix: str, errors: list[str]) -> None:
    """Validate a ``market_signals_90d`` object."""
    if not isinstance(signals, Mapping):
        errors.append(f"{prefix} must be an object")
        return

    required = (
        "window_start_utc",
        "window_end_utc",
        "isp_minutes",
        "negative_price_intervals_count",
        "negative_price_hours",
        "min_price_eur_mwh",
        "max_price_eur_mwh",
        "mean_daily_2h_bess_spread_eur_mwh",
        "mean_daily_4h_bess_spread_eur_mwh",
        "de_minus_fr_mean_spread_eur_mwh",
    )
    for key in required:
        if key not in signals:
            errors.append(f"{prefix}.{key} is required")

    start_raw = signals.get("window_start_utc")
    end_raw = signals.get("window_end_utc")
    if not _is_iso_datetime(start_raw):
        errors.append(f"{prefix}.window_start_utc must be a timezone-aware ISO-8601 date-time")
    if not _is_iso_datetime(end_raw):
        errors.append(f"{prefix}.window_end_utc must be a timezone-aware ISO-8601 date-time")
    if _is_iso_datetime(start_raw) and _is_iso_datetime(end_raw):
        if datetime.datetime.fromisoformat(start_raw) > datetime.datetime.fromisoformat(end_raw):
            errors.append(f"{prefix}.window_start_utc must be <= window_end_utc")

    isp = signals.get("isp_minutes")
    if not _is_int(isp) or isp not in VALID_ISP_MINUTES:
        errors.append(f"{prefix}.isp_minutes must be one of {sorted(VALID_ISP_MINUTES)}")

    neg_cnt = signals.get("negative_price_intervals_count")
    if not _is_int(neg_cnt) or neg_cnt < 0:
        errors.append(f"{prefix}.negative_price_intervals_count must be an integer >= 0")

    neg_hrs = signals.get("negative_price_hours")
    if not _is_number(neg_hrs) or float(neg_hrs) < 0.0:
        errors.append(f"{prefix}.negative_price_hours must be a number >= 0")

    for num_field in (
        "min_price_eur_mwh",
        "max_price_eur_mwh",
        "mean_daily_2h_bess_spread_eur_mwh",
        "mean_daily_4h_bess_spread_eur_mwh",
        "de_minus_fr_mean_spread_eur_mwh",
    ):
        _check_nullable_number(signals, num_field, prefix, errors)

    min_p = signals.get("min_price_eur_mwh")
    max_p = signals.get("max_price_eur_mwh")
    if _is_number(min_p) and _is_number(max_p) and float(min_p) > float(max_p):
        errors.append(f"{prefix}.min_price_eur_mwh must be <= max_price_eur_mwh")


def _validate_observed_deltas(deltas: Any, errors: list[str]) -> None:
    """Validate the ``observed_deltas`` object and its ``recent_events`` items."""
    if not isinstance(deltas, Mapping):
        errors.append("observed_deltas must be an object")
        return

    for key in ("days_tracked", "first_snapshot_utc", "latest_snapshot_utc", "recent_events"):
        if key not in deltas:
            errors.append(f"observed_deltas.{key} is required")

    days_tracked = deltas.get("days_tracked")
    if not _is_int(days_tracked) or days_tracked < 0:
        errors.append("observed_deltas.days_tracked must be an integer >= 0")

    for ts_field in ("first_snapshot_utc", "latest_snapshot_utc"):
        val = deltas.get(ts_field)
        if val is not None and not _is_iso_datetime(val):
            errors.append(
                f"observed_deltas.{ts_field} must be a timezone-aware ISO-8601 date-time or null"
            )

    events = deltas.get("recent_events")
    if not isinstance(events, list):
        errors.append("observed_deltas.recent_events must be an array")
        return

    for idx, event in enumerate(events):
        ep = f"observed_deltas.recent_events[{idx}]"
        if not isinstance(event, Mapping):
            errors.append(f"{ep} must be an object")
            continue
        if not _is_iso_datetime(event.get("event_utc")):
            errors.append(f"{ep}.event_utc must be a timezone-aware ISO-8601 date-time")
        if event.get("event_type") not in VALID_EVENT_TYPES:
            errors.append(f"{ep}.event_type must be a valid GridCarta event type")
        if not _is_non_empty_str(event.get("field")):
            errors.append(f"{ep}.field must be a non-empty string")
        if not _is_non_empty_str(event.get("summary")):
            errors.append(f"{ep}.summary must be a non-empty string")
        _check_nullable_number(event, "delta_mw", ep, errors)


def _validate_top_bess_assets(assets: Any, errors: list[str]) -> None:
    """Validate the ``top_bess_assets`` array (max 8 items, >= 1.0 MW utility-scale)."""
    if not isinstance(assets, list):
        errors.append("top_bess_assets must be an array")
        return

    if len(assets) > MAX_TOP_BESS_ASSETS:
        errors.append(f"top_bess_assets exceeds maxItems ({len(assets)} > {MAX_TOP_BESS_ASSETS})")

    for idx, asset in enumerate(assets):
        ap = f"top_bess_assets[{idx}]"
        if not isinstance(asset, Mapping):
            errors.append(f"{ap} must be an object")
            continue
        if not _is_non_empty_str(asset.get("asset_id")):
            errors.append(f"{ap}.asset_id must be a non-empty string")
        power = asset.get("power_mw")
        if not _is_number(power) or float(power) < MIN_UTILITY_BESS_POWER_MW:
            errors.append(f"{ap}.power_mw must be a number >= {MIN_UTILITY_BESS_POWER_MW}")
        if asset.get("status") not in VALID_ASSET_STATUSES:
            errors.append(f"{ap}.status must be one of {sorted(VALID_ASSET_STATUSES)}")
        if not _is_non_empty_str(asset.get("source_system")):
            errors.append(f"{ap}.source_system must be a non-empty string")
        for opt_str in ("asset_name", "operator_entity_name"):
            if (
                opt_str in asset
                and asset[opt_str] is not None
                and not isinstance(asset[opt_str], str)
            ):
                errors.append(f"{ap}.{opt_str} must be a string or null")
        _check_nullable_number(asset, "energy_mwh", ap, errors, minimum=0.0)
        comm_date = asset.get("commissioning_date")
        if comm_date is not None and not _is_iso_date(comm_date):
            errors.append(f"{ap}.commissioning_date must be YYYY-MM-DD or null")


def _validate_provenance(provenance: Any, prefix: str, errors: list[str]) -> None:
    """Validate the ``provenance`` block and license compliance of all sources."""
    if not isinstance(provenance, Mapping):
        errors.append(f"{prefix} must be an object")
        return

    generated_at = provenance.get("generated_at_utc")
    if generated_at is not None and not _is_iso_datetime(generated_at):
        errors.append(
            f"{prefix}.generated_at_utc must be a timezone-aware ISO-8601 date-time or null"
        )

    sources = provenance.get("sources")
    if not isinstance(sources, list) or len(sources) == 0:
        errors.append(f"{prefix}.sources must be a non-empty array")
        return

    for idx, source in enumerate(sources):
        sp = f"{prefix}.sources[{idx}]"
        if not isinstance(source, Mapping):
            errors.append(f"{sp} must be an object")
            continue
        for req_str in ("source_id", "dataset_name", "publisher"):
            if not _is_non_empty_str(source.get(req_str)):
                errors.append(f"{sp}.{req_str} must be a non-empty string")
        if not _is_http_uri(source.get("source_url")):
            errors.append(f"{sp}.source_url must be a valid HTTP(S) URI")
        if source.get("license") not in ALLOWED_LICENSES:
            errors.append(f"{sp}.license must be one of {sorted(ALLOWED_LICENSES)}")
        if not _is_iso_datetime(source.get("fetched_at_utc")):
            errors.append(f"{sp}.fetched_at_utc must be a timezone-aware ISO-8601 date-time")
        for opt_str in ("attribution_text", "archive_key"):
            if (
                opt_str in source
                and source[opt_str] is not None
                and not isinstance(source[opt_str], str)
            ):
                errors.append(f"{sp}.{opt_str} must be a string or null")


def validate_node_record(record: dict[str, Any]) -> list[str]:
    """Validate a single GridCarta node telemetry record against ``schema.json``.

    Checks required fields, strict Python types, enums, FR/DE WGS84 coordinate bounds,
    ``top_bess_assets`` limits (``<= 8`` items and ``power_mw >= 1.0``), and verified
    open-data licenses in ``provenance.sources[]``.

    Args:
        record: Normalized node telemetry dictionary to validate.

    Returns:
        List of human-readable validation error strings (empty list when valid).
    """
    if not isinstance(record, Mapping):
        return ["record must be a JSON object"]

    errors: list[str] = []

    required_top = (
        "node_id",
        "country",
        "bidding_zone",
        "grid_level",
        "operator_name",
        "region_name",
        "coordinates",
        "hosting_capacity",
        "storage_pipeline",
        "market_signals_90d",
        "observed_deltas",
        "top_bess_assets",
        "provenance",
    )
    for key in required_top:
        if key not in record:
            errors.append(f"missing required field: {key}")

    if "node_id" in record and not _is_non_empty_str(record["node_id"]):
        errors.append("node_id must be a non-empty string")
    if "operator_name" in record and not _is_non_empty_str(record["operator_name"]):
        errors.append("operator_name must be a non-empty string")
    if "region_name" in record and not _is_non_empty_str(record["region_name"]):
        errors.append("region_name must be a non-empty string")

    if "schema_version" in record and not _is_non_empty_str(record["schema_version"]):
        errors.append("schema_version must be a non-empty string")
    if "node_name" in record and record["node_name"] is not None:
        if not isinstance(record["node_name"], str):
            errors.append("node_name must be a string or null")
    _check_nullable_number(record, "voltage_kv", "record", errors, minimum=0.0)

    country = record.get("country")
    bidding_zone = record.get("bidding_zone")
    if "country" in record and country not in VALID_COUNTRIES:
        errors.append(f"country must be one of {sorted(VALID_COUNTRIES)}")
    if "bidding_zone" in record and bidding_zone not in VALID_BIDDING_ZONES:
        errors.append(f"bidding_zone must be one of {sorted(VALID_BIDDING_ZONES)}")
    if (
        isinstance(country, str)
        and country in COUNTRY_TO_BIDDING_ZONE
        and isinstance(bidding_zone, str)
        and bidding_zone in VALID_BIDDING_ZONES
        and COUNTRY_TO_BIDDING_ZONE[country] != bidding_zone
    ):
        errors.append(
            f"bidding_zone {bidding_zone!r} does not match country {country!r} "
            f"(expected {COUNTRY_TO_BIDDING_ZONE[country]!r})"
        )

    if "grid_level" in record and record["grid_level"] not in VALID_GRID_LEVELS:
        errors.append(f"grid_level must be one of {sorted(VALID_GRID_LEVELS)}")

    if "coordinates" in record:
        _validate_coordinates(record["coordinates"], country, errors)
    if "hosting_capacity" in record:
        _validate_hosting_capacity(record["hosting_capacity"], errors)
    if "storage_pipeline" in record:
        _validate_storage_pipeline(record["storage_pipeline"], errors)
    if "market_signals_90d" in record:
        _validate_market_signals(record["market_signals_90d"], "market_signals_90d", errors)
    if "observed_deltas" in record:
        _validate_observed_deltas(record["observed_deltas"], errors)
    if "top_bess_assets" in record:
        _validate_top_bess_assets(record["top_bess_assets"], errors)
    if "provenance" in record:
        _validate_provenance(record["provenance"], "provenance", errors)

    return errors


def validate_dataset_bundle(bundle: dict[str, Any]) -> list[str]:
    """Validate a complete GridCarta dataset bundle containing multiple node records.

    Verifies bundle-level metadata (when present), non-empty ``nodes`` list, unique
    ``node_id`` values, and full per-node schema compliance via
    :func:`validate_node_record`.

    Args:
        bundle: Gold dataset bundle dictionary containing a ``nodes`` array.

    Returns:
        List of validation error strings (empty list when valid).
    """
    if not isinstance(bundle, Mapping):
        return ["bundle must be a JSON object"]

    errors: list[str] = []

    if "generated_at_utc" in bundle and not _is_iso_datetime(bundle["generated_at_utc"]):
        errors.append("bundle.generated_at_utc must be a timezone-aware ISO-8601 date-time")
    if "schema_version" in bundle and not _is_non_empty_str(bundle["schema_version"]):
        errors.append("bundle.schema_version must be a non-empty string")
    if "provenance" in bundle:
        _validate_provenance(bundle["provenance"], "bundle.provenance", errors)

    if "market_signals_90d" in bundle:
        market_block = bundle["market_signals_90d"]
        if isinstance(market_block, Mapping) and any(
            zone in market_block for zone in VALID_BIDDING_ZONES
        ):
            for zone, zone_signals in market_block.items():
                if zone not in VALID_BIDDING_ZONES:
                    errors.append(f"bundle.market_signals_90d has unsupported zone {zone!r}")
                    continue
                _validate_market_signals(
                    zone_signals,
                    f"bundle.market_signals_90d.{zone}",
                    errors,
                )
        else:
            _validate_market_signals(market_block, "bundle.market_signals_90d", errors)

    nodes = bundle.get("nodes")
    if not isinstance(nodes, list) or len(nodes) == 0:
        errors.append("bundle.nodes must be a non-empty array")
        return errors

    seen_ids: set[str] = set()
    for idx, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(f"nodes[{idx}] must be a JSON object")
            continue
        node_id = node.get("node_id")
        label = str(node_id) if isinstance(node_id, str) and node_id else f"index={idx}"
        if isinstance(node_id, str) and node_id:
            if node_id in seen_ids:
                errors.append(f"nodes[{idx}] duplicate node_id: {node_id}")
            seen_ids.add(node_id)
        for node_err in validate_node_record(node):
            errors.append(f"nodes[{idx}] ({label}): {node_err}")

    return errors


def assert_zero_pii(obj: Any, *, path: str = "$") -> None:
    """Recursively assert that an object contains zero natural-person PII.

    Scans all nested strings (including dictionary keys and values) for email
    addresses, German/French personal civility prefixes (``Herr``, ``Frau``,
    ``Monsieur``, ``Madame``, ``Mme``, ``Mlle``, ``Mr.``, ``M. <Cap>``), and
    unredacted natural-person markers (``natürliche Person`` / ``personne physique``).

    Args:
        obj: Arbitrary JSON-like Python object to inspect recursively.
        path: Current JSON-path location for diagnostic reporting.

    Raises:
        PiiLeakError: Immediately upon detecting a PII pattern, reporting only the
            pattern category and field path (never echoing raw PII values).
    """
    if isinstance(obj, str):
        for label, pattern in _PII_PATTERNS:
            if pattern.search(obj) is not None:
                raise PiiLeakError(
                    f"Detected forbidden {label} PII pattern at {path}",
                    field=path,
                )
        return

    if isinstance(obj, Mapping):
        for key, value in obj.items():
            key_str = str(key)
            key_path = f"{path}.{key_str}"
            if isinstance(key, str):
                assert_zero_pii(key, path=f"{key_path}<key>")
            assert_zero_pii(value, path=key_path)
        return

    if isinstance(obj, (list, tuple, set, frozenset)):
        for idx, item in enumerate(obj):
            assert_zero_pii(item, path=f"{path}[{idx}]")


def compute_daily_bess_spreads(
    series_utc_ms_price: Sequence[tuple[int, float]],
    *,
    isp_minutes: int = 15,
) -> list[dict[str, Any]]:
    """Compute per-UTC-day negative-price metrics and 2h/4h BESS arbitrage spreads.

    For each UTC calendar day present in ``series_utc_ms_price``:
    - Deduplicates identical timestamps deterministically (last value wins).
    - Computes negative-price interval count and equivalent hours (``price < 0``).
    - Computes ``spread_2h_eur_mwh`` as mean(top ``120 // isp_minutes`` intervals) minus
      mean(bottom ``120 // isp_minutes`` intervals) — i.e., top-8 minus bottom-8 for
      15-minute ISP — requiring at least ``2 * k_2h`` intervals so charge/discharge
      windows never overlap.
    - Computes ``spread_4h_eur_mwh`` identically using ``240 // isp_minutes`` (top-16
      minus bottom-16 for 15-minute ISP), requiring at least ``2 * k_4h`` intervals.

    Args:
        series_utc_ms_price: Sequence of ``(epoch_ms_utc, price_eur_mwh)`` tuples.
        isp_minutes: Settlement interval duration in minutes (``15``, ``30``, or ``60``).

    Returns:
        Chronologically sorted list of daily summary dictionaries.

    Raises:
        ValueError: If ``isp_minutes`` is not one of ``{15, 30, 60}``.
    """
    if isp_minutes not in VALID_ISP_MINUTES:
        raise ValueError(f"isp_minutes must be one of {sorted(VALID_ISP_MINUTES)}")

    deduped: dict[int, float] = {}
    for ts_ms, price in series_utc_ms_price:
        if not _is_int(ts_ms) or not _is_number(price):
            continue
        deduped[ts_ms] = float(price)

    by_day: dict[str, list[float]] = {}
    for ts_ms in sorted(deduped):
        day_str = datetime.datetime.fromtimestamp(
            ts_ms / 1000.0,
            tz=datetime.UTC,
        ).strftime("%Y-%m-%d")
        by_day.setdefault(day_str, []).append(deduped[ts_ms])

    k_2h = 120 // isp_minutes
    k_4h = 240 // isp_minutes
    hours_per_interval = isp_minutes / 60.0

    daily_rows: list[dict[str, Any]] = []
    for day_str in sorted(by_day):
        prices = sorted(by_day[day_str])
        count = len(prices)
        neg_count = sum(1 for p in prices if p < 0.0)
        mean_val = sum(prices) / count

        spread_2h: float | None = None
        if count >= 2 * k_2h:
            low_2h = sum(prices[:k_2h]) / k_2h
            high_2h = sum(prices[-k_2h:]) / k_2h
            spread_2h = round(high_2h - low_2h, 4)

        spread_4h: float | None = None
        if count >= 2 * k_4h:
            low_4h = sum(prices[:k_4h]) / k_4h
            high_4h = sum(prices[-k_4h:]) / k_4h
            spread_4h = round(high_4h - low_4h, 4)

        daily_rows.append(
            {
                "date_utc": day_str,
                "intervals_count": count,
                "negative_intervals_count": neg_count,
                "negative_hours": round(neg_count * hours_per_interval, 4),
                "min_eur_mwh": round(prices[0], 4),
                "max_eur_mwh": round(prices[-1], 4),
                "mean_eur_mwh": round(mean_val, 4),
                "spread_2h_eur_mwh": spread_2h,
                "spread_4h_eur_mwh": spread_4h,
            }
        )

    return daily_rows


def _slice_recent_days(
    daily_rows: Sequence[Mapping[str, Any]],
    window_days: int,
) -> list[Mapping[str, Any]]:
    """Sort daily rows chronologically and retain the most recent ``window_days`` days."""
    sorted_rows = sorted(daily_rows, key=lambda row: str(row["date_utc"]))
    if window_days > 0 and len(sorted_rows) > window_days:
        return sorted_rows[-window_days:]
    return sorted_rows


def _mean_non_null(rows: Sequence[Mapping[str, Any]], field: str) -> float | None:
    """Compute arithmetic mean of non-null finite numeric values for ``field``."""
    values = [
        float(row[field]) for row in rows if row.get(field) is not None and _is_number(row[field])
    ]
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def _summarize_single_zone(
    rows: Sequence[Mapping[str, Any]],
    *,
    isp_minutes: int,
    de_minus_fr_mean_spread: float | None,
    fallback_window: tuple[str, str],
) -> dict[str, Any]:
    """Build one schema-compliant ``market_signals_90d`` dictionary for a bidding zone."""
    if not rows:
        return {
            "window_start_utc": fallback_window[0],
            "window_end_utc": fallback_window[1],
            "isp_minutes": isp_minutes,
            "negative_price_intervals_count": 0,
            "negative_price_hours": 0.0,
            "min_price_eur_mwh": None,
            "max_price_eur_mwh": None,
            "mean_daily_2h_bess_spread_eur_mwh": None,
            "mean_daily_4h_bess_spread_eur_mwh": None,
            "de_minus_fr_mean_spread_eur_mwh": de_minus_fr_mean_spread,
        }

    neg_intervals = sum(int(row["negative_intervals_count"]) for row in rows)
    neg_hours = round(sum(float(row["negative_hours"]) for row in rows), 4)
    min_vals = [float(row["min_eur_mwh"]) for row in rows if _is_number(row.get("min_eur_mwh"))]
    max_vals = [float(row["max_eur_mwh"]) for row in rows if _is_number(row.get("max_eur_mwh"))]

    return {
        "window_start_utc": f"{rows[0]['date_utc']}T00:00:00Z",
        "window_end_utc": f"{rows[-1]['date_utc']}T23:59:59Z",
        "isp_minutes": isp_minutes,
        "negative_price_intervals_count": neg_intervals,
        "negative_price_hours": neg_hours,
        "min_price_eur_mwh": round(min(min_vals), 4) if min_vals else None,
        "max_price_eur_mwh": round(max(max_vals), 4) if max_vals else None,
        "mean_daily_2h_bess_spread_eur_mwh": _mean_non_null(rows, "spread_2h_eur_mwh"),
        "mean_daily_4h_bess_spread_eur_mwh": _mean_non_null(rows, "spread_4h_eur_mwh"),
        "de_minus_fr_mean_spread_eur_mwh": de_minus_fr_mean_spread,
    }


def summarize_market_signals_90d(
    fr_daily: Sequence[Mapping[str, Any]],
    de_daily: Sequence[Mapping[str, Any]],
    *,
    isp_minutes: int = 15,
    window_days: int = 90,
) -> dict[str, dict[str, Any]]:
    """Aggregate daily FR and DE-LU series into schema-ready 90-day market summaries.

    Args:
        fr_daily: Daily summary rows for ``FR`` from :func:`compute_daily_bess_spreads`.
        de_daily: Daily summary rows for ``DE-LU`` from :func:`compute_daily_bess_spreads`.
        isp_minutes: Settlement interval duration in minutes (defaults to ``15``).
        window_days: Maximum number of trailing UTC days included (defaults to ``90``).

    Returns:
        Dictionary keyed by bidding zone (``"FR"`` and ``"DE-LU"``), where each value
        strictly conforms to the ``market_signals_90d`` contract in ``schema.json``.

    Raises:
        ValueError: If ``isp_minutes`` is invalid or ``window_days <= 0``.
    """
    if isp_minutes not in VALID_ISP_MINUTES:
        raise ValueError(f"isp_minutes must be one of {sorted(VALID_ISP_MINUTES)}")
    if window_days <= 0:
        raise ValueError("window_days must be strictly positive")

    fr_window = _slice_recent_days(fr_daily, window_days)
    de_window = _slice_recent_days(de_daily, window_days)

    fr_by_date = {
        str(row["date_utc"]): float(row["mean_eur_mwh"])
        for row in fr_window
        if _is_number(row.get("mean_eur_mwh"))
    }
    de_by_date = {
        str(row["date_utc"]): float(row["mean_eur_mwh"])
        for row in de_window
        if _is_number(row.get("mean_eur_mwh"))
    }
    common_dates = sorted(fr_by_date.keys() & de_by_date.keys())
    de_minus_fr_mean: float | None = None
    if common_dates:
        diffs = [de_by_date[d] - fr_by_date[d] for d in common_dates]
        de_minus_fr_mean = round(sum(diffs) / len(diffs), 4)

    all_dates = sorted(
        {str(row["date_utc"]) for row in fr_window} | {str(row["date_utc"]) for row in de_window}
    )
    if all_dates:
        fallback_window = (f"{all_dates[0]}T00:00:00Z", f"{all_dates[-1]}T23:59:59Z")
    else:
        now_iso = datetime.datetime.now(tz=datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        fallback_window = (now_iso, now_iso)

    return {
        "FR": _summarize_single_zone(
            fr_window,
            isp_minutes=isp_minutes,
            de_minus_fr_mean_spread=de_minus_fr_mean,
            fallback_window=fallback_window,
        ),
        "DE-LU": _summarize_single_zone(
            de_window,
            isp_minutes=isp_minutes,
            de_minus_fr_mean_spread=de_minus_fr_mean,
            fallback_window=fallback_window,
        ),
    }


__all__ = [
    "COUNTRY_COORD_BOUNDS",
    "COUNTRY_TO_BIDDING_ZONE",
    "MAX_TOP_BESS_ASSETS",
    "MIN_UTILITY_BESS_POWER_MW",
    "VALID_ASSET_STATUSES",
    "VALID_BIDDING_ZONES",
    "VALID_CONGESTION_TIERS",
    "VALID_COORD_PRECISIONS",
    "VALID_COUNTRIES",
    "VALID_EVENT_TYPES",
    "VALID_GRID_LEVELS",
    "VALID_ISP_MINUTES",
    "assert_zero_pii",
    "compute_daily_bess_spreads",
    "summarize_market_signals_90d",
    "validate_dataset_bundle",
    "validate_node_record",
]
