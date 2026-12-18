"""Bundesnetzagentur SMARD.de native 15-minute market and generation connector."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from .. import LICENSE_CC_BY_4_0, UpstreamFetchError
from ..http_client import fetch_json

SMARD_BASE_URL: Final[str] = "https://www.smard.de/app/chart_data"
SMARD_PUBLISHER: Final[str] = "Bundesnetzagentur (SMARD.de)"
SMARD_ATTRIBUTION: Final[str] = "Bundesnetzagentur | SMARD.de"
SMARD_RESOLUTION: Final[str] = "quarterhour"
SMARD_ISP_MINUTES: Final[int] = 15

SmardMode = Literal["daily", "v0_90d", "backfill"]

_WEEK_MS: Final[int] = 7 * 24 * 60 * 60 * 1000
_MODE_WEEK_COUNTS: Final[dict[str, int]] = {
    "daily": 2,
    # 15 weekly chunks guarantee >= 90 full UTC days regardless of weekday alignment.
    "v0_90d": 15,
}


@dataclass(frozen=True, slots=True)
class SmardFilterSpec:
    """Metadata describing one SMARD 15-minute time-series filter."""

    filter_id: int
    series_key: str
    label: str
    bidding_zone: str
    unit: str
    region: str = "DE"


SMARD_FILTER_SPECS: Final[dict[int, SmardFilterSpec]] = {
    4169: SmardFilterSpec(
        filter_id=4169,
        series_key="de_lu_da_price",
        label="DE-LU Day-Ahead Wholesale Price",
        bidding_zone="DE-LU",
        unit="EUR/MWh",
    ),
    254: SmardFilterSpec(
        filter_id=254,
        series_key="fr_da_price",
        label="FR Day-Ahead Wholesale Price",
        bidding_zone="FR",
        unit="EUR/MWh",
    ),
    410: SmardFilterSpec(
        filter_id=410,
        series_key="de_load",
        label="Germany Total Grid Load",
        bidding_zone="DE-LU",
        unit="MWh",
    ),
    4067: SmardFilterSpec(
        filter_id=4067,
        series_key="de_wind_onshore",
        label="Germany Wind Onshore Generation",
        bidding_zone="DE-LU",
        unit="MWh",
    ),
    1225: SmardFilterSpec(
        filter_id=1225,
        series_key="de_wind_offshore",
        label="Germany Wind Offshore Generation",
        bidding_zone="DE-LU",
        unit="MWh",
    ),
    4068: SmardFilterSpec(
        filter_id=4068,
        series_key="de_solar_pv",
        label="Germany Solar PV Generation",
        bidding_zone="DE-LU",
        unit="MWh",
    ),
}

DEFAULT_SMARD_FILTER_IDS: Final[tuple[int, ...]] = (4169, 254, 410, 4067, 1225, 4068)


@dataclass(frozen=True, slots=True)
class SmardSeriesResult:
    """Normalized 15-minute UTC time series fetched from SMARD.de."""

    filter_id: int
    series_key: str
    label: str
    bidding_zone: str
    unit: str
    resolution: str
    isp_minutes: int
    mode: SmardMode
    fetched_at_utc: str
    index_url: str
    chunk_timestamps: tuple[int, ...]
    points: tuple[tuple[int, float], ...]
    first_timestamp_utc: str | None
    last_timestamp_utc: str | None
    license: str
    attribution: str
    raw_chunks: dict[int, dict[str, Any]]
    provenance: dict[str, Any]

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize series metadata and aligned points without duplicating raw chunks."""
        return {
            "filter_id": self.filter_id,
            "series_key": self.series_key,
            "label": self.label,
            "bidding_zone": self.bidding_zone,
            "unit": self.unit,
            "resolution": self.resolution,
            "isp_minutes": self.isp_minutes,
            "mode": self.mode,
            "fetched_at_utc": self.fetched_at_utc,
            "index_url": self.index_url,
            "chunk_timestamps": list(self.chunk_timestamps),
            "points_count": len(self.points),
            "first_timestamp_utc": self.first_timestamp_utc,
            "last_timestamp_utc": self.last_timestamp_utc,
            "license": self.license,
            "attribution": self.attribution,
            "points": [[ts_ms, val] for ts_ms, val in self.points],
            "provenance": self.provenance,
        }


def utc_ms_to_iso(timestamp_ms: int) -> str:
    """Convert a UTC epoch millisecond timestamp to an ISO-8601 ``Z`` string.

    Args:
        timestamp_ms: Milliseconds since 1970-01-01T00:00:00Z.

    Returns:
        UTC ISO-8601 timestamp string (e.g., ``"2026-12-18T00:00:00Z"``).
    """
    dt = datetime.fromtimestamp(timestamp_ms / 1000.0, tz=UTC).replace(microsecond=0)
    return dt.isoformat().replace("+00:00", "Z")


def build_smard_index_url(
    filter_id: int,
    *,
    region: str = "DE",
    resolution: str = SMARD_RESOLUTION,
    base_url: str = SMARD_BASE_URL,
) -> str:
    """Construct the SMARD JSON index URL for a filter and resolution."""
    cleaned_base = base_url.rstrip("/")
    return f"{cleaned_base}/{filter_id}/{region}/index_{resolution}.json"


def build_smard_chunk_url(
    filter_id: int,
    timestamp_ms: int,
    *,
    region: str = "DE",
    resolution: str = SMARD_RESOLUTION,
    base_url: str = SMARD_BASE_URL,
) -> str:
    """Construct the SMARD weekly JSON chunk URL for a filter and timestamp."""
    cleaned_base = base_url.rstrip("/")
    filename = f"{filter_id}_{region}_{resolution}_{timestamp_ms}.json"
    return f"{cleaned_base}/{filter_id}/{region}/{filename}"


def select_smard_chunk_timestamps(
    timestamps: Sequence[int],
    *,
    mode: SmardMode = "daily",
    start_year: int = 2022,
) -> list[int]:
    """Select weekly SMARD chunk timestamps according to the archival mode.

    Args:
        timestamps: Raw chunk timestamps (UTC epoch ms) from ``index_quarterhour.json``.
        mode: ``"daily"`` (latest 2 chunks), ``"v0_90d"`` (latest 15 chunks), or
            ``"backfill"`` (all chunks covering timestamps since ``start_year``).
        start_year: Inclusive UTC start year used when ``mode="backfill"``.

    Returns:
        Sorted ascending list of unique chunk timestamps to download.

    Raises:
        ValueError: If ``mode`` is unsupported or ``start_year`` is out of range.
    """
    if mode not in {"daily", "v0_90d", "backfill"}:
        raise ValueError(f"Unsupported SMARD mode: {mode!r}")
    if start_year < 2015 or start_year > 2100:
        raise ValueError(f"start_year out of supported range: {start_year}")

    cleaned = sorted({int(ts) for ts in timestamps})
    if not cleaned:
        return []

    if mode in _MODE_WEEK_COUNTS:
        count = _MODE_WEEK_COUNTS[mode]
        return cleaned[-count:]

    # Include the weekly chunk immediately preceding Jan 1 so boundary intervals are covered.
    start_cutoff_ms = int(datetime(start_year, 1, 1, tzinfo=UTC).timestamp() * 1000)
    chunk_floor_ms = start_cutoff_ms - _WEEK_MS
    return [ts for ts in cleaned if ts >= chunk_floor_ms]


def parse_smard_chunk_series(
    chunk_payload: Any,
    *,
    min_timestamp_ms: int | None = None,
) -> list[tuple[int, float]]:
    """Parse one SMARD JSON chunk, stripping null-value and non-finite points.

    Args:
        chunk_payload: Parsed JSON object containing a ``series`` array of
            ``[timestamp_ms, value]`` pairs.
        min_timestamp_ms: Optional inclusive lower UTC epoch ms bound.

    Returns:
        Sorted list of ``(utc_epoch_ms, float_value)`` pairs with all null trailing
        future intervals removed.

    Raises:
        UpstreamFetchError: If ``chunk_payload`` lacks a valid ``series`` list.
    """
    if not isinstance(chunk_payload, Mapping) or not isinstance(chunk_payload.get("series"), list):
        raise UpstreamFetchError("Malformed SMARD chunk payload: missing 'series' list")

    points: list[tuple[int, float]] = []
    for entry in chunk_payload["series"]:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        raw_ts, raw_val = entry[0], entry[1]
        if raw_ts is None or raw_val is None or isinstance(raw_val, bool):
            continue
        if not isinstance(raw_ts, (int, float)) or not isinstance(raw_val, (int, float)):
            continue

        ts_ms = int(raw_ts)
        val = float(raw_val)
        if not math.isfinite(val):
            continue
        if min_timestamp_ms is not None and ts_ms < min_timestamp_ms:
            continue
        points.append((ts_ms, val))

    points.sort(key=lambda pair: pair[0])
    return points


def merge_smard_chunks(
    chunks_by_ts: Mapping[int, Any],
    *,
    min_timestamp_ms: int | None = None,
) -> list[tuple[int, float]]:
    """Merge multiple weekly SMARD chunks into a deduplicated, UTC-sorted series.

    Chunks are processed in ascending chunk timestamp order so newer overlapping
    revisions overwrite earlier duplicates deterministically.

    Args:
        chunks_by_ts: Mapping of weekly chunk timestamp to raw SMARD JSON payload.
        min_timestamp_ms: Optional inclusive UTC epoch ms cutoff.

    Returns:
        Sorted ascending list of unique ``(utc_epoch_ms, float_value)`` pairs.
    """
    by_timestamp: dict[int, float] = {}
    for chunk_ts in sorted(chunks_by_ts.keys()):
        for ts_ms, val in parse_smard_chunk_series(
            chunks_by_ts[chunk_ts],
            min_timestamp_ms=min_timestamp_ms,
        ):
            by_timestamp[ts_ms] = val
    return sorted(by_timestamp.items(), key=lambda pair: pair[0])


def align_smard_series_by_timestamp(
    series_by_key: Mapping[str, Sequence[tuple[int, float]]],
) -> list[dict[str, Any]]:
    """Align multiple SMARD series onto a unified sorted UTC epoch-ms timeline.

    Args:
        series_by_key: Mapping of series name (e.g., ``"de_lu_da_price"``,
            ``"fr_da_price"``) to sequences of ``(utc_epoch_ms, value)`` pairs.

    Returns:
        List of dictionaries sorted by ``timestamp_utc_ms``, each containing
        ``timestamp_utc_ms``, ``timestamp_utc``, and one column per series key
        (``None`` when a series has no observation at that interval).
    """
    lookups: dict[str, dict[int, float]] = {
        key: {int(ts): float(val) for ts, val in points} for key, points in series_by_key.items()
    }
    all_timestamps = sorted({ts for mapping in lookups.values() for ts in mapping})
    ordered_keys = sorted(lookups.keys())

    aligned: list[dict[str, Any]] = []
    for ts_ms in all_timestamps:
        row: dict[str, Any] = {
            "timestamp_utc_ms": ts_ms,
            "timestamp_utc": utc_ms_to_iso(ts_ms),
        }
        for key in ordered_keys:
            row[key] = lookups[key].get(ts_ms)
        aligned.append(row)
    return aligned


def fetch_smard_filter(
    filter_id: int,
    *,
    mode: SmardMode = "daily",
    start_year: int = 2022,
    region: str = "DE",
    base_url: str = SMARD_BASE_URL,
    sleep_seconds: float = 0.1,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SmardSeriesResult:
    """Fetch native 15-minute chunks for a single SMARD.de filter.

    Args:
        filter_id: SMARD chart filter ID (e.g., ``4169``, ``254``, ``410``, ``4067``,
            ``1225``, ``4068``).
        mode: ``"daily"`` (latest 2 weekly chunks), ``"v0_90d"`` (latest 15 weekly
            chunks covering >= 90 days), or ``"backfill"`` (all chunks since ``start_year``).
        start_year: Inclusive UTC start year when ``mode="backfill"``.
        region: SMARD regional path segment (``"DE"`` for all six supported filters).
        base_url: SMARD chart_data base URL.
        sleep_seconds: Polite pause between chunk downloads.
        fetch_json_fn: Injectable JSON fetcher for deterministic unit testing.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        :class:`SmardSeriesResult` containing deduplicated UTC points, raw chunks, and
        CC BY 4.0 attribution provenance.

    Raises:
        UpstreamFetchError: If the index or any chunk payload is malformed or fails.
        ValueError: If ``mode`` or ``start_year`` is invalid.
    """
    spec = SMARD_FILTER_SPECS.get(
        filter_id,
        SmardFilterSpec(
            filter_id=filter_id,
            series_key=f"smard_{filter_id}",
            label=f"SMARD Filter {filter_id}",
            bidding_zone="DE-LU",
            unit="unknown",
            region=region,
        ),
    )

    index_url = build_smard_index_url(
        filter_id,
        region=region,
        resolution=SMARD_RESOLUTION,
        base_url=base_url,
    )
    index_payload = fetch_json_fn(index_url)
    if not isinstance(index_payload, Mapping) or not isinstance(
        index_payload.get("timestamps"), list
    ):
        raise UpstreamFetchError(
            f"Malformed SMARD index payload for filter {filter_id}",
            url=index_url,
        )

    raw_timestamps = [
        int(ts)
        for ts in index_payload["timestamps"]
        if isinstance(ts, (int, float)) and not isinstance(ts, bool)
    ]
    selected_ts = select_smard_chunk_timestamps(
        raw_timestamps,
        mode=mode,
        start_year=start_year,
    )

    raw_chunks: dict[int, dict[str, Any]] = {}
    for idx, chunk_ts in enumerate(selected_ts):
        if idx > 0 and sleep_seconds > 0:
            sleep_fn(sleep_seconds)
        chunk_url = build_smard_chunk_url(
            filter_id,
            chunk_ts,
            region=region,
            resolution=SMARD_RESOLUTION,
            base_url=base_url,
        )
        chunk_payload = fetch_json_fn(chunk_url)
        if not isinstance(chunk_payload, dict):
            raise UpstreamFetchError(
                f"Malformed SMARD chunk object for filter {filter_id} at {chunk_ts}",
                url=chunk_url,
            )
        raw_chunks[chunk_ts] = chunk_payload

    min_ts_ms = (
        int(datetime(start_year, 1, 1, tzinfo=UTC).timestamp() * 1000)
        if mode == "backfill"
        else None
    )
    merged_points = merge_smard_chunks(raw_chunks, min_timestamp_ms=min_ts_ms)
    first_utc = utc_ms_to_iso(merged_points[0][0]) if merged_points else None
    last_utc = utc_ms_to_iso(merged_points[-1][0]) if merged_points else None
    fetched_at_utc = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    provenance: dict[str, Any] = {
        "source_id": f"smard_{spec.series_key}",
        "dataset_name": f"SMARD 15-min {spec.label} (Filter {filter_id})",
        "publisher": SMARD_PUBLISHER,
        "source_url": index_url,
        "license": LICENSE_CC_BY_4_0,
        "fetched_at_utc": fetched_at_utc,
        "attribution_text": SMARD_ATTRIBUTION,
    }
    return SmardSeriesResult(
        filter_id=filter_id,
        series_key=spec.series_key,
        label=spec.label,
        bidding_zone=spec.bidding_zone,
        unit=spec.unit,
        resolution=SMARD_RESOLUTION,
        isp_minutes=SMARD_ISP_MINUTES,
        mode=mode,
        fetched_at_utc=fetched_at_utc,
        index_url=index_url,
        chunk_timestamps=tuple(selected_ts),
        points=tuple(merged_points),
        first_timestamp_utc=first_utc,
        last_timestamp_utc=last_utc,
        license=LICENSE_CC_BY_4_0,
        attribution=SMARD_ATTRIBUTION,
        raw_chunks=raw_chunks,
        provenance=provenance,
    )


def fetch_smard_bundle(
    *,
    filter_ids: Sequence[int] = DEFAULT_SMARD_FILTER_IDS,
    mode: SmardMode = "daily",
    start_year: int = 2022,
    region: str = "DE",
    base_url: str = SMARD_BASE_URL,
    sleep_seconds: float = 0.1,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[int, SmardSeriesResult]:
    """Fetch a multi-filter bundle of native 15-minute SMARD series.

    Args:
        filter_ids: Sequence of SMARD filter IDs to download. Defaults to all six
            GridCarta V0 filters (``4169``, ``254``, ``410``, ``4067``, ``1225``, ``4068``).
        mode: ``"daily"``, ``"v0_90d"``, or ``"backfill"``.
        start_year: Inclusive UTC start year when ``mode="backfill"``.
        region: SMARD regional path segment (``"DE"``).
        base_url: SMARD chart_data base URL.
        sleep_seconds: Polite pause between chunk/filter HTTP requests.
        fetch_json_fn: Injectable JSON fetcher for deterministic unit testing.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        Dictionary keyed by integer ``filter_id`` mapping to :class:`SmardSeriesResult`.
    """
    results: dict[int, SmardSeriesResult] = {}
    for idx, filter_id in enumerate(filter_ids):
        if idx > 0 and sleep_seconds > 0:
            sleep_fn(sleep_seconds)
        results[filter_id] = fetch_smard_filter(
            filter_id,
            mode=mode,
            start_year=start_year,
            region=region,
            base_url=base_url,
            sleep_seconds=sleep_seconds,
            fetch_json_fn=fetch_json_fn,
            sleep_fn=sleep_fn,
        )
    return results


__all__ = [
    "DEFAULT_SMARD_FILTER_IDS",
    "SMARD_ATTRIBUTION",
    "SMARD_BASE_URL",
    "SMARD_FILTER_SPECS",
    "SMARD_ISP_MINUTES",
    "SMARD_PUBLISHER",
    "SMARD_RESOLUTION",
    "SmardFilterSpec",
    "SmardMode",
    "SmardSeriesResult",
    "align_smard_series_by_timestamp",
    "build_smard_chunk_url",
    "build_smard_index_url",
    "fetch_smard_bundle",
    "fetch_smard_filter",
    "merge_smard_chunks",
    "parse_smard_chunk_series",
    "select_smard_chunk_timestamps",
    "utc_ms_to_iso",
]
