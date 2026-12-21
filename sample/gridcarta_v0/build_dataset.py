"""Gold dataset builder assembling sample_grid_v0.json from GridCarta archive sinks."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from . import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    LICENSE_ETALAB_V2,
    PiiLeakError,
    SchemaValidationError,
)
from .sources.capareseau import (
    CAPARESEAU_ATTRIBUTION,
    CAPARESEAU_BASE_URL,
    CAPARESEAU_DATASET_NAME,
    CAPARESEAU_PUBLISHER,
)
from .sources.mastr import (
    MASTR_ATTRIBUTION,
    MASTR_DATASET_NAME,
    MASTR_ENDPOINT_URL,
    MASTR_PUBLISHER,
    is_natural_person_record,
)
from .sources.odre import (
    ODRE_API_BASE_URL,
    ODRE_ATTRIBUTION,
    ODRE_PUBLISHER,
    normalize_postesource_code,
)
from .sources.smard import (
    SMARD_ATTRIBUTION,
    SMARD_BASE_URL,
    SMARD_PUBLISHER,
)
from .storage_sink import ArchiveSink, create_archive_sink
from .validation import (
    COUNTRY_COORD_BOUNDS,
    MAX_TOP_BESS_ASSETS,
    MIN_UTILITY_BESS_POWER_MW,
    VALID_EVENT_TYPES,
    assert_zero_pii,
    compute_daily_bess_spreads,
    summarize_market_signals_90d,
    validate_dataset_bundle,
)

SCHEMA_VERSION: Final[str] = "1.0.0"
DEFAULT_LAKEHOUSE_DIR: Final[str] = "data/02-gridcarta-grid/lakehouse"
DEFAULT_OUTPUT_PATH: Final[str] = "niches/02-gridcarta-grid/sample/sandbox/data/sample_grid_v0.json"
DEFAULT_HEATMAP_OUTPUT_PATH: Final[str] = (
    "niches/02-gridcarta-grid/sample/sandbox/data/market_heatmap_v0.json"
)
DEFAULT_MAX_FR_NODES: Final[int] = 120
DEFAULT_MAX_DE_NODES: Final[int] = 80
DEFAULT_MAX_BUNDLE_BYTES: Final[int] = 1_800_000

_DT_PARTITION_RE: Final[re.Pattern[str]] = re.compile(r"dt=(\d{4}-\d{2}-\d{2})")
_VOLTAGE_KV_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(400|380|225|220|150|110|90|63|45|20)(?:\s*/\s*\d{2,3})?\s*kV\b",
    re.IGNORECASE,
)
_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Z0-9]+")
_SNB_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"\s*\(SNB\d+\)", re.IGNORECASE)

# Fallback geographic centroids for German Bundesländer when MaStR hides unit coordinates.
_DE_BUNDESLAND_CENTROIDS: Final[dict[str, tuple[float, float]]] = {
    "Baden-Württemberg": (48.6616, 9.3501),
    "Bayern": (48.7904, 11.4979),
    "Berlin": (52.5200, 13.4050),
    "Brandenburg": (52.4125, 12.5316),
    "Bremen": (53.0793, 8.8017),
    "Hamburg": (53.5511, 9.9937),
    "Hessen": (50.6521, 9.1624),
    "Mecklenburg-Vorpommern": (53.6127, 12.4296),
    "Niedersachsen": (52.6367, 9.8451),
    "Nordrhein-Westfalen": (51.4332, 7.6616),
    "Rheinland-Pfalz": (50.1183, 7.3090),
    "Saarland": (49.3964, 7.0230),
    "Sachsen": (51.1045, 13.2017),
    "Sachsen-Anhalt": (51.9503, 11.6923),
    "Schleswig-Holstein": (54.2194, 9.6961),
    "Thüringen": (50.9848, 11.0299),
}

_DE_CONTROL_AREA_ALIASES: Final[dict[str, str]] = {
    "50hertz": "50Hertz Transmission",
    "amprion": "Amprion",
    "tennet": "TenneT TSO",
    "transnetbw": "TransnetBW",
}

_FR_ZONE_TO_REGION: Final[dict[str, str]] = {
    "AUVERGNE-RHONE-ALPES": "Auvergne-Rhône-Alpes",
    "BOURGOGNE-FRANCHE-COMTE": "Bourgogne-Franche-Comté",
    "BRETAGNE": "Bretagne",
    "CENTRE-VAL DE LOIRE": "Centre-Val de Loire",
    "CENTRE-VAL-DE-LOIRE": "Centre-Val de Loire",
    "GRAND EST": "Grand Est",
    "GRAND-EST": "Grand Est",
    "HAUTS-DE-FRANCE": "Hauts-de-France",
    "ILE-DE-FRANCE": "Île-de-France",
    "NORMANDIE": "Normandie",
    "NOUVELLE-AQUITAINE": "Nouvelle-Aquitaine",
    "OCCITANIE": "Occitanie",
    "PAYS DE LA LOIRE": "Pays de la Loire",
    "PAYS-DE-LA-LOIRE": "Pays de la Loire",
    "PROVENCE-ALPES-COTE D'AZUR": "Provence-Alpes-Côte d'Azur",
    "PACA": "Provence-Alpes-Côte d'Azur",
}


def _utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 ``Z`` format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _extract_dt_from_key(key: str) -> str | None:
    """Extract ``YYYY-MM-DD`` from a lakehouse key containing ``dt=YYYY-MM-DD``."""
    match = _DT_PARTITION_RE.search(key)
    return match.group(1) if match is not None else None


def _as_float(value: Any) -> float | None:
    """Coerce a finite numeric value to float, excluding booleans and NaN/Inf."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", ".")
        if not cleaned:
            return None
        try:
            num = float(cleaned)
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def _sanitize_non_pii_text(value: Any, *, max_length: int | None = None) -> str | None:
    """Return whitespace-normalized text only if it strictly passes :func:`assert_zero_pii`."""
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.replace("\u00a0", " ").split())
    if not cleaned:
        return None
    try:
        assert_zero_pii(cleaned)
    except PiiLeakError:
        return None
    if max_length is not None and len(cleaned) > max_length:
        return cleaned[: max_length - 1].rstrip() + "…"
    return cleaned


def _coords_within_country(country: str, lat: float | None, lon: float | None) -> bool:
    """Return True when ``(lat, lon)`` are finite and inside ``COUNTRY_COORD_BOUNDS``."""
    if lat is None or lon is None:
        return False
    bounds = COUNTRY_COORD_BOUNDS.get(country)
    if bounds is None:
        return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0
    min_lat, max_lat, min_lon, max_lon = bounds
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def _read_json_object(sink: ArchiveSink, key: str) -> Any:
    """Read and parse a plain JSON or gzipped JSON object from ``sink``."""
    raw = sink.read_gzip_bytes(key) if key.endswith(".gz") else sink.read_bytes(key)
    return json.loads(raw.decode("utf-8"))


def _read_jsonl_objects(sink: ArchiveSink, key: str) -> list[dict[str, Any]]:
    """Read and parse a JSONL or gzipped JSONL object from ``sink``."""
    raw = sink.read_gzip_bytes(key) if key.endswith(".gz") else sink.read_bytes(key)
    rows: list[dict[str, Any]] = []
    for line in raw.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def _find_latest_matching_key(
    sink: ArchiveSink,
    prefix: str,
    *,
    suffixes: tuple[str, ...],
) -> tuple[str | None, list[str]]:
    """Find the lexicographically latest key under ``prefix`` ending in ``suffixes``."""
    all_keys = [k for k in sink.list_keys(prefix) if k.endswith(suffixes)]
    if not all_keys:
        return None, []
    return all_keys[-1], all_keys


def _extract_capareseau_substations(
    payload: Any,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None, str | None]:
    """Normalize archived Capareseau snapshot JSON to ``(substations_by_code, prov, ts)``."""
    if not isinstance(payload, Mapping):
        return {}, None, None

    provenance = (
        payload.get("provenance") if isinstance(payload.get("provenance"), Mapping) else None
    )
    fetched_at = (
        payload.get("fetched_at_utc") if isinstance(payload.get("fetched_at_utc"), str) else None
    )

    for container_key in ("substations_by_code", "substations"):
        container = payload.get(container_key)
        if isinstance(container, Mapping):
            out = {
                str(code).strip().upper(): dict(rec)
                for code, rec in container.items()
                if isinstance(rec, Mapping)
            }
            return out, dict(provenance) if provenance else None, fetched_at
        if isinstance(container, list):
            out_list: dict[str, dict[str, Any]] = {}
            for rec in container:
                if not isinstance(rec, Mapping):
                    continue
                code = str(rec.get("code") or rec.get("Code") or "").strip().upper()
                if code:
                    out_list[code] = dict(rec)
            return out_list, dict(provenance) if provenance else None, fetched_at

    return {}, dict(provenance) if provenance else None, fetched_at


def _extract_smard_points(
    payload: Any,
) -> tuple[dict[int, list[tuple[int, float]]], dict[int, dict[str, Any]], str | None]:
    """Extract per-filter ``[(utc_ms, value), ...]`` series and provenance from SMARD bronze."""
    series_points: dict[int, list[tuple[int, float]]] = {}
    provenances: dict[int, dict[str, Any]] = {}
    fetched_at: str | None = None

    if not isinstance(payload, Mapping):
        return series_points, provenances, fetched_at

    if isinstance(payload.get("fetched_at_utc"), str):
        fetched_at = payload["fetched_at_utc"]

    # Support nested {"series": {...}}, {"filters": {...}}, or top-level {"4169": {...}}.
    candidates: Mapping[Any, Any] = payload
    for nested_key in ("series", "filters", "series_by_filter"):
        if isinstance(payload.get(nested_key), Mapping):
            candidates = payload[nested_key]
            break

    for raw_key, entry in candidates.items():
        if not isinstance(entry, Mapping):
            continue
        fid_raw = entry.get("filter_id", raw_key)
        try:
            fid = int(str(fid_raw))
        except ValueError:
            continue

        raw_points = entry.get("points")
        pts: list[tuple[int, float]] = []
        if isinstance(raw_points, list):
            for pair in raw_points:
                if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                    ts_val = pair[0]
                    num_val = _as_float(pair[1])
                    if (
                        isinstance(ts_val, (int, float))
                        and not isinstance(ts_val, bool)
                        and num_val is not None
                    ):
                        pts.append((int(ts_val), num_val))
        pts.sort(key=lambda item: item[0])
        series_points[fid] = pts

        prov = entry.get("provenance")
        if isinstance(prov, Mapping):
            provenances[fid] = dict(prov)
        if fetched_at is None and isinstance(entry.get("fetched_at_utc"), str):
            fetched_at = entry["fetched_at_utc"]

    return series_points, provenances, fetched_at


def _load_merged_smard_series(
    sink: ArchiveSink,
    smard_keys: Sequence[str],
) -> tuple[dict[int, list[tuple[int, float]]], dict[int, dict[str, Any]], str | None, int]:
    """Merge all SMARD bronze partitions chronologically so daily runs keep full backfill depth.

    Returns:
        Tuple ``(series_by_filter, latest_provenances, latest_fetched_utc, total_unique_points)``.
    """
    merged_maps: dict[int, dict[int, float]] = {}
    latest_provs: dict[int, dict[str, Any]] = {}
    latest_fetched_utc: str | None = None

    for key in sorted(smard_keys):
        payload = _read_json_object(sink, key)
        pts_by_fid, provs, fetched_utc = _extract_smard_points(payload)
        for fid, pts in pts_by_fid.items():
            bucket = merged_maps.setdefault(fid, {})
            for ts_ms, value in pts:
                bucket[ts_ms] = value
        for fid, prov in provs.items():
            latest_provs[fid] = prov
        if fetched_utc is not None:
            latest_fetched_utc = fetched_utc

    series_points: dict[int, list[tuple[int, float]]] = {}
    total_points = 0
    for fid, ts_map in merged_maps.items():
        ordered = sorted(ts_map.items(), key=lambda item: item[0])
        series_points[fid] = ordered
        total_points += len(ordered)

    return series_points, latest_provs, latest_fetched_utc, total_points


def _compute_month_hour_heatmap(points: Sequence[tuple[int, float]]) -> dict[str, Any]:
    """Aggregate 15-minute UTC prices into a 12-month x 24-hour mean EUR/MWh heatmap."""
    sums: list[list[float]] = [[0.0] * 24 for _ in range(12)]
    counts: list[list[int]] = [[0] * 24 for _ in range(12)]
    hour_sums: list[float] = [0.0] * 24
    hour_counts: list[int] = [0] * 24

    min_ts: int | None = None
    max_ts: int | None = None
    for ts_ms, price in points:
        if min_ts is None or ts_ms < min_ts:
            min_ts = ts_ms
        if max_ts is None or ts_ms > max_ts:
            max_ts = ts_ms
        dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC)
        m_idx = dt.month - 1
        h_idx = dt.hour
        sums[m_idx][h_idx] += price
        counts[m_idx][h_idx] += 1
        hour_sums[h_idx] += price
        hour_counts[h_idx] += 1

    matrix: list[list[float | None]] = []
    finite_cells: list[float] = []
    for m_idx in range(12):
        row: list[float | None] = []
        for h_idx in range(24):
            c = counts[m_idx][h_idx]
            if c > 0:
                val = round(sums[m_idx][h_idx] / c, 1)
                row.append(val)
                finite_cells.append(val)
            else:
                row.append(None)
        matrix.append(row)

    hourly_profile = [
        round(hour_sums[h] / hour_counts[h], 1) if hour_counts[h] > 0 else None for h in range(24)
    ]

    earliest_date = (
        datetime.fromtimestamp(min_ts / 1000.0, tz=UTC).strftime("%Y-%m-%d")
        if min_ts is not None
        else None
    )
    latest_date = (
        datetime.fromtimestamp(max_ts / 1000.0, tz=UTC).strftime("%Y-%m-%d")
        if max_ts is not None
        else None
    )

    return {
        "months": [
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ],
        "hours_utc": list(range(24)),
        "matrix_eur_mwh": matrix,
        "hourly_profile_eur_mwh": hourly_profile,
        "min_cell_eur_mwh": min(finite_cells) if finite_cells else None,
        "max_cell_eur_mwh": max(finite_cells) if finite_cells else None,
        "intervals_count": len(points),
        "earliest_date": earliest_date,
        "latest_date": latest_date,
    }


def _extract_public_delta_feed(
    sink: ArchiveSink,
    *,
    max_items: int = 25,
) -> list[dict[str, Any]]:
    """Collect deduplicated, zero-PII registry delta rows sorted by date and MW magnitude."""
    items: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    for delta_key in sorted(
        k
        for k in sink.list_keys("silver/deltas/mastr_bess/")
        if k.endswith((".jsonl.gz", ".jsonl"))
    ):
        for raw in _read_jsonl_objects(sink, delta_key):
            mastr_id = _sanitize_non_pii_text(raw.get("mastr_id")) or ""
            unit_name = _sanitize_non_pii_text(raw.get("unit_name"), max_length=64) or mastr_id
            region = _sanitize_non_pii_text(raw.get("bundesland"), max_length=48) or "Germany"
            curr_date = _sanitize_non_pii_text(raw.get("curr_date")) or ""
            event_type = str(raw.get("event_type") or "CAPACITY_CHANGE").strip().upper()
            dedup = (curr_date, mastr_id, event_type)
            if not mastr_id or dedup in seen_keys:
                continue
            seen_keys.add(dedup)
            delta_mw = _as_float(raw.get("delta_mw"))
            delta_val = _as_float(raw.get("delta"))
            unit = _sanitize_non_pii_text(raw.get("unit")) or "MW"
            prev_val = raw.get("previous_value")
            curr_val = raw.get("current_value")
            if event_type == "STATUS_TRANSITION":
                transition = f"{prev_val} → {curr_val}" if prev_val and curr_val else "Commissioned"
            elif event_type == "NEW_PLANNED_BESS":
                transition = "New planned utility BESS"
            else:
                transition = "Usable energy upgraded" if unit == "MWh" else "Capacity changed"

            if delta_mw is not None:
                prefix = "+" if event_type == "NEW_PLANNED_BESS" else ""
                delta_display = f"{prefix}{delta_mw:.2f} MW".replace(".00 MW", ".0 MW")
                sort_mag = abs(delta_mw)
            elif prev_val is not None and curr_val is not None and unit == "MWh":
                delta_display = f"{float(prev_val):.0f} → {float(curr_val):.0f} MWh"
                sort_mag = abs(delta_val or 0.0)
            else:
                delta_display = f"{delta_val or 0.0:.1f} {unit}"
                sort_mag = abs(delta_val or 0.0)

            items.append(
                {
                    "date": curr_date,
                    "country": "DE",
                    "source": "MaStR",
                    "asset_id": mastr_id,
                    "asset_name": unit_name,
                    "region": region,
                    "event_type": event_type,
                    "transition": transition,
                    "delta_display": delta_display,
                    "sort_mag": sort_mag,
                }
            )

    items.sort(key=lambda row: (row["date"], row["sort_mag"], row["asset_id"]), reverse=True)
    cleaned = [{k: v for k, v in row.items() if k != "sort_mag"} for row in items[:max_items]]
    assert_zero_pii(cleaned)
    return cleaned


def build_market_heatmap_bundle(
    sink: ArchiveSink,
    *,
    dataset_bundle: Mapping[str, Any],
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build compact FR/DE 12x24h SMARD price heatmaps, delta feed, and coverage metadata."""
    gen_utc = generated_at_utc or _utc_now_iso()
    _, smard_keys = _find_latest_matching_key(
        sink, "bronze/smard/", suffixes=("series.json.gz", "series.json")
    )
    smard_series, _, _, total_smard_points = _load_merged_smard_series(sink, smard_keys)

    fr_heatmap = _compute_month_hour_heatmap(smard_series.get(254, []))
    de_heatmap = _compute_month_hour_heatmap(smard_series.get(4169, []))
    recent_deltas = _extract_public_delta_feed(sink, max_items=25)

    all_archived_keys = sink.list_keys("")
    capa_dates = sorted(
        {
            dt
            for k in sink.list_keys("bronze/capareseau/")
            if k.endswith(("snapshot.json.gz", "snapshot.json"))
            and (dt := _extract_dt_from_key(k)) is not None
        }
    )
    summary = dataset_bundle.get("summary", {})
    payload: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": gen_utc,
        "coverage": {
            "archived_objects_count": len(all_archived_keys),
            "days_tracked": summary.get("days_tracked", len(capa_dates)),
            "first_snapshot_date": capa_dates[0] if capa_dates else None,
            "latest_snapshot_date": capa_dates[-1] if capa_dates else None,
            "smard_total_intervals": total_smard_points,
            "smard_earliest_date": fr_heatmap["earliest_date"] or de_heatmap["earliest_date"],
            "smard_latest_date": fr_heatmap["latest_date"] or de_heatmap["latest_date"],
            "fr_substations_total": summary.get("fr_substations_total", 0),
            "fr_odre_storage_units_total": summary.get("fr_odre_storage_units_total", 0),
            "de_mastr_bess_units_total": summary.get("de_mastr_bess_units_total", 0),
            "de_bess_pipeline_mw": summary.get("de_bess_pipeline_mw", 0.0),
            "mastr_delta_events_count": summary.get("mastr_delta_events_count", len(recent_deltas)),
            "capareseau_delta_events_count": summary.get("capareseau_delta_events_count", 0),
        },
        "heatmaps": {
            "FR": fr_heatmap,
            "DE-LU": de_heatmap,
        },
        "recent_deltas": recent_deltas,
    }
    assert_zero_pii(payload)
    return payload


def _extract_odre_datasets(
    payload: Any,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], str | None]:
    """Extract ODRÉ storage assets by dataset ID and provenance entries from bronze JSON."""
    if not isinstance(payload, Mapping):
        return {}, [], None

    fetched_at = (
        payload.get("fetched_at_utc") if isinstance(payload.get("fetched_at_utc"), str) else None
    )
    raw_prov = payload.get("provenance")
    prov_list = (
        [dict(p) for p in raw_prov if isinstance(p, Mapping)] if isinstance(raw_prov, list) else []
    )

    raw_assets = payload.get("assets_by_dataset")
    assets_by_ds: dict[str, list[dict[str, Any]]] = {}
    if isinstance(raw_assets, Mapping):
        for ds_id, rows in raw_assets.items():
            if isinstance(rows, list):
                assets_by_ds[str(ds_id)] = [dict(r) for r in rows if isinstance(r, Mapping)]

    return assets_by_ds, prov_list, fetched_at


def _extract_mastr_units(
    payload: Any,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None, str | None]:
    """Extract corporate MaStR storage units and provenance from bronze JSON."""
    if not isinstance(payload, Mapping):
        return {}, None, None

    fetched_at = (
        payload.get("fetched_at_utc") if isinstance(payload.get("fetched_at_utc"), str) else None
    )
    prov_raw = payload.get("provenance")
    prov = dict(prov_raw) if isinstance(prov_raw, Mapping) else None

    for key in ("units_by_id", "units"):
        container = payload.get(key)
        if isinstance(container, Mapping):
            out = {
                str(uid).strip(): dict(rec)
                for uid, rec in container.items()
                if isinstance(rec, Mapping)
            }
            return out, prov, fetched_at
        if isinstance(container, list):
            out_list: dict[str, dict[str, Any]] = {}
            for rec in container:
                if not isinstance(rec, Mapping):
                    continue
                uid = str(rec.get("mastr_id") or rec.get("MaStRNummer") or "").strip()
                if uid:
                    out_list[uid] = dict(rec)
            return out_list, prov, fetched_at

    return {}, prov, fetched_at


def _map_odre_regime_to_status(regime: Any, commissioning_date: str | None) -> str:
    """Normalize ODRÉ ``regime`` text to ``schema.json`` asset status enum."""
    if isinstance(regime, str):
        low = regime.strip().lower()
        if "service" in low or "exploit" in low:
            return "OPERATING"
        if "construction" in low or "chantier" in low:
            return "UNDER_CONSTRUCTION"
        if "projet" in low or "planif" in low or "instruction" in low:
            return "PLANNED"
        if "arrêt" in low or "arret" in low or "déclass" in low or "declass" in low:
            return "DECOMMISSIONED"
    return "OPERATING" if commissioning_date is not None else "UNKNOWN"


def _infer_fr_voltage_kv(sub: Mapping[str, Any]) -> float | None:
    """Infer primary nominal voltage in kV from works notes or Capareseau ``htb_type``."""
    for field in ("rte_tvx", "grd1_tvx", "grd2_tvx", "grdhtb_tvx"):
        raw = sub.get(field)
        if isinstance(raw, str):
            match = _VOLTAGE_KV_RE.search(raw)
            if match is not None:
                return float(match.group(1))
    htb = str(sub.get("htb_type") or "").strip().upper()
    if htb in {"HTB2", "HTB3"}:
        return 225.0
    if htb in {"HTB", "HTB1"}:
        return 63.0
    if htb == "HTA":
        return 20.0
    return None


def _compute_fr_congestion_tier(
    fill_rate_pct: float | None,
    remaining_allocatable_mw: float | None,
    queue_s3renr_mw: float | None,
) -> str:
    """Deterministically classify French substation congestion tier."""
    queue = queue_s3renr_mw or 0.0
    if fill_rate_pct is not None and fill_rate_pct >= 95.0:
        return "CRITICAL"
    if remaining_allocatable_mw is not None and remaining_allocatable_mw <= 0.0 and queue >= 20.0:
        return "CRITICAL"
    if (fill_rate_pct is not None and fill_rate_pct >= 75.0) or queue >= 30.0:
        return "HIGH"
    if (fill_rate_pct is not None and fill_rate_pct >= 40.0) or queue >= 10.0:
        return "MODERATE"
    if fill_rate_pct is not None or remaining_allocatable_mw is not None:
        return "LOW"
    return "UNKNOWN"


def _compute_de_congestion_tier(operating_mw: float, planned_mw: float) -> str:
    """Deterministically classify German BESS hub pipeline pressure tier."""
    total_mw = operating_mw + planned_mw
    if planned_mw >= 200.0 or total_mw >= 300.0:
        return "CRITICAL"
    if planned_mw >= 75.0 or total_mw >= 100.0:
        return "HIGH"
    if planned_mw >= 20.0 or total_mw >= 30.0:
        return "MODERATE"
    if total_mw > 0.0:
        return "LOW"
    return "UNKNOWN"


def _format_delta_event(
    raw_event: Mapping[str, Any],
    *,
    fallback_utc: str,
) -> dict[str, Any] | None:
    """Convert a silver delta event dictionary into a schema-compliant ``recent_events`` item."""
    event_type = str(raw_event.get("event_type") or "OTHER").strip().upper()
    if event_type not in VALID_EVENT_TYPES:
        event_type = "OTHER"

    field = _sanitize_non_pii_text(raw_event.get("field")) or "status"
    summary = _sanitize_non_pii_text(raw_event.get("summary"), max_length=240)
    if summary is None:
        summary = f"{event_type} detected on {field}"

    curr_date = raw_event.get("curr_date")
    if isinstance(raw_event.get("event_utc"), str) and "T" in raw_event["event_utc"]:
        event_utc = raw_event["event_utc"]
    elif isinstance(curr_date, str) and len(curr_date) == 10:
        event_utc = f"{curr_date}T00:00:00Z"
    else:
        event_utc = fallback_utc

    delta_mw = _as_float(raw_event.get("delta_mw"))
    if delta_mw is None and raw_event.get("unit") == "MW":
        delta_mw = _as_float(raw_event.get("delta"))

    prev_val = raw_event.get("previous_value")
    curr_val = raw_event.get("current_value")
    if isinstance(prev_val, str):
        prev_val = _sanitize_non_pii_text(prev_val, max_length=160)
    if isinstance(curr_val, str):
        curr_val = _sanitize_non_pii_text(curr_val, max_length=160)

    return {
        "event_utc": event_utc,
        "event_type": event_type,
        "field": field,
        "previous_value": prev_val,
        "current_value": curr_val,
        "delta_mw": round(delta_mw, 4) if delta_mw is not None else None,
        "summary": summary,
    }


def _normalize_provenance_source(
    raw_prov: Mapping[str, Any] | None,
    *,
    default_source_id: str,
    default_dataset_name: str,
    default_publisher: str,
    default_source_url: str,
    default_license: str,
    default_fetched_at_utc: str,
    default_attribution: str,
    archive_key: str | None = None,
) -> dict[str, Any]:
    """Build one schema-compliant ``provenance.sources[]`` entry."""
    prov = raw_prov if isinstance(raw_prov, Mapping) else {}
    return {
        "source_id": str(prov.get("source_id") or default_source_id),
        "dataset_name": str(prov.get("dataset_name") or default_dataset_name),
        "publisher": str(prov.get("publisher") or default_publisher),
        "source_url": str(prov.get("source_url") or default_source_url),
        "license": str(prov.get("license") or default_license),
        "fetched_at_utc": str(prov.get("fetched_at_utc") or default_fetched_at_utc),
        "attribution_text": (
            _sanitize_non_pii_text(prov.get("attribution_text")) or default_attribution
        ),
        "archive_key": archive_key,
    }


def _compact_daily_spreads(
    daily_rows: Sequence[Mapping[str, Any]],
    *,
    window_days: int = 90,
) -> list[dict[str, Any]]:
    """Trim and round daily BESS spread rows for lightweight frontend sparkline rendering."""
    ordered = sorted(daily_rows, key=lambda r: str(r["date_utc"]))
    sliced = ordered[-window_days:] if len(ordered) > window_days else ordered
    compact: list[dict[str, Any]] = []
    for row in sliced:
        compact.append(
            {
                "date_utc": str(row["date_utc"]),
                "negative_hours": round(float(row["negative_hours"]), 2),
                "min_eur_mwh": (
                    round(float(row["min_eur_mwh"]), 2)
                    if _as_float(row.get("min_eur_mwh")) is not None
                    else None
                ),
                "max_eur_mwh": (
                    round(float(row["max_eur_mwh"]), 2)
                    if _as_float(row.get("max_eur_mwh")) is not None
                    else None
                ),
                "mean_eur_mwh": (
                    round(float(row["mean_eur_mwh"]), 2)
                    if _as_float(row.get("mean_eur_mwh")) is not None
                    else None
                ),
                "spread_2h_eur_mwh": (
                    round(float(row["spread_2h_eur_mwh"]), 2)
                    if _as_float(row.get("spread_2h_eur_mwh")) is not None
                    else None
                ),
                "spread_4h_eur_mwh": (
                    round(float(row["spread_4h_eur_mwh"]), 2)
                    if _as_float(row.get("spread_4h_eur_mwh")) is not None
                    else None
                ),
            }
        )
    return compact


def _build_fr_nodes_and_summary(
    *,
    substations_by_code: Mapping[str, Mapping[str, Any]],
    odre_assets_by_ds: Mapping[str, Sequence[Mapping[str, Any]]],
    fr_market_signals: Mapping[str, Any],
    fr_delta_events_by_code: Mapping[str, list[dict[str, Any]]],
    fr_days_tracked: int,
    fr_first_utc: str | None,
    fr_latest_utc: str | None,
    fr_provenance_sources: list[dict[str, Any]],
    generated_at_utc: str,
    max_fr_nodes: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Join Capareseau + ODRÉ 1:1 via ``Code == postesource`` and select highest-signal FR nodes."""
    # Identify latest (e.g. 311225) and prior (e.g. 311224) ODRÉ vintages by descending dataset ID.
    sorted_vintages = sorted(odre_assets_by_ds.keys(), reverse=True)
    curr_vintage = sorted_vintages[0] if sorted_vintages else None
    prev_vintage = sorted_vintages[1] if len(sorted_vintages) > 1 else None

    curr_odre_by_code: dict[str, list[Mapping[str, Any]]] = {}
    prev_odre_mw_by_code: dict[str, float] = {}
    odre_total_units = 0
    odre_total_mw = 0.0

    if curr_vintage is not None:
        for asset in odre_assets_by_ds[curr_vintage]:
            odre_total_units += 1
            mw = _as_float(asset.get("puismaxinstallee_mw"))
            if mw is None:
                kw = _as_float(asset.get("puismaxinstallee_kw"))
                mw = kw / 1000.0 if kw is not None else None
            if mw is not None and mw > 0:
                odre_total_mw += mw
            ps_code = normalize_postesource_code(asset.get("postesource"))
            if ps_code is not None:
                curr_odre_by_code.setdefault(ps_code, []).append(asset)

    if prev_vintage is not None:
        for asset in odre_assets_by_ds[prev_vintage]:
            mw = _as_float(asset.get("puismaxinstallee_mw"))
            if mw is None:
                kw = _as_float(asset.get("puismaxinstallee_kw"))
                mw = kw / 1000.0 if kw is not None else None
            ps_code = normalize_postesource_code(asset.get("postesource"))
            if ps_code is not None and mw is not None and mw >= MIN_UTILITY_BESS_POWER_MW:
                prev_odre_mw_by_code[ps_code] = prev_odre_mw_by_code.get(ps_code, 0.0) + mw

    total_queue_mw = 0.0
    total_remaining_mw = 0.0
    total_reserved_mw = 0.0
    matched_substations_count = 0

    candidates: list[tuple[dict[str, Any], float, bool, float]] = []

    for code in sorted(substations_by_code.keys()):
        sub = substations_by_code[code]
        info_cr = _as_float(sub.get("info_cr_mw"))
        info_na = _as_float(sub.get("info_na_mw"))
        info_fas3r = _as_float(sub.get("info_fas3r_mw"))
        info_tx = _as_float(sub.get("info_tx_pct"))
        if info_tx is None:
            info_tx = _as_float(sub.get("txa_pct"))
        info_qp = _as_float(sub.get("info_qp_keur_mw"))

        if info_fas3r is not None and info_fas3r > 0:
            total_queue_mw += info_fas3r
        if info_na is not None and info_na > 0:
            total_remaining_mw += info_na
        if info_cr is not None and info_cr > 0:
            total_reserved_mw += info_cr

        cdr_vals = [
            v
            for v in (
                _as_float(sub.get("rte_cdr_mw")),
                _as_float(sub.get("grd1_cdr_mw")),
                _as_float(sub.get("grd2_cdr_mw")),
                _as_float(sub.get("grdhtb_cdr_mw")),
            )
            if v is not None
        ]
        remaining_available_mw = round(sum(cdr_vals), 3) if cdr_vals else info_na

        # Join 1:1 with ODRÉ storage assets on normalized postesource == Code.
        matched_assets = curr_odre_by_code.get(code, [])
        if matched_assets:
            matched_substations_count += 1

        operating_mw = 0.0
        planned_mw = 0.0
        operating_count = 0
        planned_count = 0
        top_assets_raw: list[dict[str, Any]] = []

        for idx, asset in enumerate(matched_assets):
            power_mw = _as_float(asset.get("puismaxinstallee_mw"))
            if power_mw is None:
                kw = _as_float(asset.get("puismaxinstallee_kw"))
                power_mw = kw / 1000.0 if kw is not None else None
            if power_mw is None or power_mw < MIN_UTILITY_BESS_POWER_MW:
                continue

            comm_date = (
                asset.get("datemiseenservice")
                if isinstance(asset.get("datemiseenservice"), str)
                and len(asset["datemiseenservice"]) == 10
                else None
            )
            status = _map_odre_regime_to_status(asset.get("regime"), comm_date)
            if status == "OPERATING":
                operating_mw += power_mw
                operating_count += 1
            elif status in {"PLANNED", "UNDER_CONSTRUCTION"}:
                planned_mw += power_mw
                planned_count += 1

            energy_mwh = _as_float(asset.get("energiestockable_mwh"))
            if energy_mwh is not None and energy_mwh < 0:
                energy_mwh = None

            asset_id = _sanitize_non_pii_text(asset.get("codeeicresourceobject")) or (
                f"ODRE-{code}-{idx + 1:03d}"
            )
            raw_name = _sanitize_non_pii_text(asset.get("nominstallation"), max_length=120)
            if raw_name is not None and raw_name.lower() == "confidentiel":
                raw_name = None

            top_assets_raw.append(
                {
                    "asset_id": asset_id,
                    "asset_name": raw_name,
                    "operator_entity_name": _sanitize_non_pii_text(
                        asset.get("gestionnaire"), max_length=80
                    ),
                    "power_mw": round(power_mw, 3),
                    "energy_mwh": round(energy_mwh, 3) if energy_mwh is not None else None,
                    "status": status,
                    "commissioning_date": comm_date,
                    "source_system": "ODRE",
                }
            )

        top_assets_raw.sort(key=lambda a: (-float(a["power_mw"]), str(a["asset_id"])))
        top_bess_assets = top_assets_raw[:MAX_TOP_BESS_ASSETS]

        yoy_delta_mw: float | None = None
        if prev_vintage is not None and (operating_mw > 0 or code in prev_odre_mw_by_code):
            yoy_delta_mw = round(operating_mw - prev_odre_mw_by_code.get(code, 0.0), 3)

        works_parts = [
            part
            for part in (
                _sanitize_non_pii_text(sub.get("rte_tvx"), max_length=140),
                _sanitize_non_pii_text(sub.get("grd1_tvx"), max_length=140),
                _sanitize_non_pii_text(sub.get("grd2_tvx"), max_length=100),
                _sanitize_non_pii_text(sub.get("grdhtb_tvx"), max_length=100),
            )
            if part is not None
        ]
        unique_works = list(dict.fromkeys(works_parts))
        works_note = " | ".join(unique_works)[:240] if unique_works else None

        lat = _as_float(sub.get("lat"))
        lon = _as_float(sub.get("lon"))
        has_valid_coords = _coords_within_country("FR", lat, lon)
        coordinates = (
            {
                "lat": round(lat, 6) if lat is not None else None,
                "lon": round(lon, 6) if lon is not None else None,
                "precision": "EXACT_SUBSTATION",
            }
            if has_valid_coords
            else {"lat": None, "lon": None, "precision": "UNKNOWN"}
        )

        htb_type = str(sub.get("htb_type") or "").strip().upper()
        grd1_name = _sanitize_non_pii_text(sub.get("grd1_name"))
        grd2_name = _sanitize_non_pii_text(sub.get("grd2_name"))
        grdhtb_name = _sanitize_non_pii_text(sub.get("grdhtb_name"))
        rte_cdr = _as_float(sub.get("rte_cdr_mw")) or 0.0
        grd1_cdr = _as_float(sub.get("grd1_cdr_mw")) or 0.0
        is_tso = htb_type.startswith("HTB") or (
            grd1_name is None and (grdhtb_name is not None or (rte_cdr > 0 and grd1_cdr == 0))
        )
        grid_level = "TSO_EHV" if is_tso else "DSO_HV"

        ops = [
            op
            for op in dict.fromkeys(
                [
                    "RTE" if is_tso or rte_cdr > 0 or sub.get("rte_tvx") else None,
                    grdhtb_name,
                    grd1_name,
                    grd2_name,
                ]
            )
            if op is not None
        ]
        operator_name = " / ".join(ops) if ops else ("RTE" if is_tso else "Enedis / RTE")

        raw_territory = _sanitize_non_pii_text(sub.get("territory_name"))
        raw_zone = _sanitize_non_pii_text(sub.get("s3renr_zone"))
        region_name = (
            raw_territory
            or (_FR_ZONE_TO_REGION.get(raw_zone.upper(), raw_zone) if raw_zone else None)
            or "France"
        )

        fill_non_neg = max(0.0, round(info_tx, 2)) if info_tx is not None else None
        reserved_non_neg = max(0.0, round(info_cr, 3)) if info_cr is not None else None
        queue_non_neg = max(0.0, round(info_fas3r, 3)) if info_fas3r is not None else None
        qp_non_neg = max(0.0, round(info_qp, 2)) if info_qp is not None else None

        updated_date = (
            sub.get("updated_date")
            if isinstance(sub.get("updated_date"), str) and len(sub["updated_date"]) == 10
            else None
        )

        node: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "node_id": f"FR-POSTE-{code}",
            "node_name": _sanitize_non_pii_text(sub.get("name")) or code,
            "country": "FR",
            "bidding_zone": "FR",
            "grid_level": grid_level,
            "voltage_kv": _infer_fr_voltage_kv(sub),
            "operator_name": operator_name,
            "region_name": region_name,
            "coordinates": coordinates,
            "hosting_capacity": {
                "s3renr_zone": raw_zone,
                "reserved_capacity_mw": reserved_non_neg,
                "remaining_allocatable_mw": round(info_na, 3) if info_na is not None else None,
                "queue_s3renr_mw": queue_non_neg,
                "remaining_available_mw": (
                    round(remaining_available_mw, 3) if remaining_available_mw is not None else None
                ),
                "fill_rate_pct": fill_non_neg,
                "quote_part_keur_mw": qp_non_neg,
                "planned_works_note": works_note,
                "capareseau_updated_date": updated_date,
            },
            "storage_pipeline": {
                "operating_bess_mw": round(operating_mw, 3),
                "planned_bess_mw": round(planned_mw, 3),
                "operating_bess_count": operating_count,
                "planned_bess_count": planned_count,
                "yoy_storage_delta_mw": yoy_delta_mw,
                "congestion_tier": _compute_fr_congestion_tier(
                    fill_non_neg,
                    info_na,
                    queue_non_neg,
                ),
            },
            "market_signals_90d": dict(fr_market_signals),
            "observed_deltas": {
                "days_tracked": fr_days_tracked,
                "first_snapshot_utc": fr_first_utc,
                "latest_snapshot_utc": fr_latest_utc,
                "recent_events": list(fr_delta_events_by_code.get(code, []))[:10],
            },
            "top_bess_assets": top_bess_assets,
            "provenance": {
                "generated_at_utc": generated_at_utc,
                "sources": list(fr_provenance_sources),
            },
        }

        # Deterministic signal score favoring map-ready coords, BESS assets, queues, works, deltas.
        signal_score = 0.0
        if has_valid_coords:
            signal_score += 500.0
        if operating_mw > 0 or planned_mw > 0:
            signal_score += 1000.0 + (operating_mw + planned_mw) * 15.0
        signal_score += (queue_non_neg or 0.0) * 2.5
        if works_note is not None:
            signal_score += 45.0
        if fr_delta_events_by_code.get(code):
            signal_score += 120.0
        if fill_non_neg is not None and fill_non_neg >= 90.0:
            signal_score += 35.0
        open_headroom = (
            info_na
            if has_valid_coords
            and info_na is not None
            and info_na >= 20.0
            and (fill_non_neg is None or fill_non_neg < 65.0)
            else 0.0
        )

        candidates.append((node, signal_score, has_valid_coords, open_headroom))

    selected_fr = _select_diverse_fr_nodes(candidates, max_fr_nodes=max_fr_nodes)
    fr_summary = {
        "fr_substations_total": len(substations_by_code),
        "fr_s3renr_queue_mw_total": round(total_queue_mw, 2),
        "fr_s3renr_remaining_mw_total": round(total_remaining_mw, 2),
        "fr_s3renr_reserved_mw_total": round(total_reserved_mw, 2),
        "fr_odre_storage_units_total": odre_total_units,
        "fr_odre_storage_mw_total": round(odre_total_mw, 2),
        "fr_odre_matched_substations": matched_substations_count,
    }
    return selected_fr, fr_summary


def _select_diverse_fr_nodes(
    candidates: Sequence[tuple[dict[str, Any], float, bool, float]],
    *,
    max_fr_nodes: int,
) -> list[dict[str, Any]]:
    """Select up to ``max_fr_nodes`` FR substations balancing all 12 mainland regions & headroom."""
    if len(candidates) <= max_fr_nodes:
        ordered_all = sorted(candidates, key=lambda c: (-c[1], str(c[0]["node_id"])))
        return [item[0] for item in ordered_all]

    selected_ids: set[str] = set()
    selected: list[dict[str, Any]] = []

    by_region: dict[str, list[tuple[dict[str, Any], float, bool, float]]] = {}
    for item in candidates:
        reg = str(item[0]["region_name"])
        by_region.setdefault(reg, []).append(item)

    # Pass 1: Guarantee top 4 highest-signal substations per mainland region.
    per_region_floor = max(1, min(4, max_fr_nodes // max(1, len(by_region))))
    for reg in sorted(by_region.keys()):
        reg_items = sorted(by_region[reg], key=lambda c: (-c[1], str(c[0]["node_id"])))
        for item in reg_items[:per_region_floor]:
            if len(selected) >= max_fr_nodes:
                break
            nid = str(item[0]["node_id"])
            if nid not in selected_ids:
                selected_ids.add(nid)
                selected.append(item[0])

    # Pass 2: Reserve ~20% of slots for highest open-headroom substations (for BESS/DC siting).
    open_quota = max(1, max_fr_nodes // 5)
    open_candidates = sorted(
        [c for c in candidates if c[3] > 0 and str(c[0]["node_id"]) not in selected_ids],
        key=lambda c: (-c[3], -c[1], str(c[0]["node_id"])),
    )
    open_added = 0
    for item in open_candidates:
        if len(selected) >= max_fr_nodes or open_added >= open_quota:
            break
        nid = str(item[0]["node_id"])
        selected_ids.add(nid)
        selected.append(item[0])
        open_added += 1

    # Pass 3: Fill remaining slots by overall signal score.
    remaining = sorted(
        [c for c in candidates if str(c[0]["node_id"]) not in selected_ids],
        key=lambda c: (-c[1], str(c[0]["node_id"])),
    )
    for item in remaining:
        if len(selected) >= max_fr_nodes:
            break
        selected_ids.add(str(item[0]["node_id"]))
        selected.append(item[0])

    selected.sort(key=lambda n: str(n["node_id"]))
    return selected


def _clean_de_operator(raw_grid_ops: Any, raw_control_area: Any) -> str:
    """Clean MaStR grid operator / control area name into a concise corporate label."""
    cleaned_ops = _sanitize_non_pii_text(raw_grid_ops)
    if cleaned_ops is not None:
        first_op = cleaned_ops.split(";")[0].split(",")[0].strip()
        stripped = _SNB_SUFFIX_RE.sub("", first_op).strip()
        if stripped:
            return stripped[:96]
    cleaned_ca = _sanitize_non_pii_text(raw_control_area)
    if cleaned_ca is not None:
        low = cleaned_ca.lower()
        for key, canonical in _DE_CONTROL_AREA_ALIASES.items():
            if key in low:
                return canonical
        return cleaned_ca[:96]
    return "German TSO / DSO"


def _infer_de_voltage_and_level(
    units: Sequence[Mapping[str, Any]],
    total_mw: float,
) -> tuple[str, float | None]:
    """Derive ``grid_level`` and nominal ``voltage_kv`` from MaStR voltage tier labels."""
    labels = " ".join(str(u.get("voltage_level") or "") for u in units).lower()
    if "höchstspannung" in labels or "380" in labels or "220" in labels:
        return "TSO_EHV", 380.0
    if total_mw >= 100.0:
        return "TSO_EHV", 220.0
    if "hochspannung" in labels or "110" in labels:
        return "DSO_HV", 110.0
    if "mittelspannung" in labels:
        return "DSO_HV", 20.0
    return "DSO_HV", None


def _build_de_nodes_and_summary(
    *,
    mastr_units_by_id: Mapping[str, Mapping[str, Any]],
    de_market_signals: Mapping[str, Any],
    de_delta_events_by_unit_id: Mapping[str, list[dict[str, Any]]],
    de_days_tracked: int,
    de_first_utc: str | None,
    de_latest_utc: str | None,
    de_provenance_sources: list[dict[str, Any]],
    generated_at_utc: str,
    max_de_nodes: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Aggregate German corporate utility-scale MaStR BESS units into AGS/DSO hubs."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    total_operating_mw = 0.0
    total_planned_mw = 0.0
    total_operating_count = 0
    total_planned_count = 0
    total_valid_units = 0

    for uid in sorted(mastr_units_by_id.keys()):
        unit = mastr_units_by_id[uid]
        if is_natural_person_record(unit):
            continue

        # Restrict German BESS hubs strictly to battery storage (exclude Pumpspeicher / hydro).
        tech_raw = unit.get("storage_technology")
        if isinstance(tech_raw, str) and tech_raw.strip():
            tech_low = tech_raw.strip().lower()
            if "pumpspeicher" in tech_low or (
                "batterie" not in tech_low and "bess" not in tech_low
            ):
                continue

        power_mw = _as_float(unit.get("net_power_mw"))
        if power_mw is None:
            kw = _as_float(unit.get("net_power_kw"))
            power_mw = kw / 1000.0 if kw is not None else None
        if power_mw is None or power_mw < MIN_UTILITY_BESS_POWER_MW:
            continue

        ags_raw = str(unit.get("ags") or "").strip()
        ags_digits = "".join(ch for ch in ags_raw if ch.isdigit())
        bundesland_clean = _sanitize_non_pii_text(unit.get("bundesland"))
        # Skip foreign cross-border units (e.g., Austrian hydro/storage) lacking DE AGS & state.
        if len(ags_digits) < 5 and bundesland_clean not in _DE_BUNDESLAND_CENTROIDS:
            continue

        status = str(unit.get("status_code") or "UNKNOWN").strip().upper()
        if status not in {
            "OPERATING",
            "PLANNED",
            "UNDER_CONSTRUCTION",
            "DECOMMISSIONED",
            "UNKNOWN",
        }:
            status = "UNKNOWN"

        total_valid_units += 1
        if status == "OPERATING":
            total_operating_mw += power_mw
            total_operating_count += 1
        elif status in {"PLANNED", "UNDER_CONSTRUCTION"}:
            total_planned_mw += power_mw
            total_planned_count += 1

        if len(ags_digits) >= 5:
            hub_key = f"DE-AGS-{ags_digits[:5]}"
        else:
            bl = bundesland_clean or "DE"
            loc = (
                _sanitize_non_pii_text(unit.get("landkreis"))
                or _sanitize_non_pii_text(unit.get("gemeinde"))
                or bl
            )
            slug = _SLUG_RE.sub("-", f"{bl}-{loc}".upper()).strip("-")[:36] or "UNKNOWN"
            hub_key = f"DE-HUB-{slug}"

        enriched = dict(unit)
        enriched["_power_mw"] = power_mw
        enriched["_status"] = status
        enriched["_mastr_id"] = uid
        grouped.setdefault(hub_key, []).append(enriched)

    candidates: list[tuple[dict[str, Any], float, str, bool]] = []
    for hub_id in sorted(grouped.keys()):
        units = grouped[hub_id]
        op_mw = sum(float(u["_power_mw"]) for u in units if u["_status"] == "OPERATING")
        pl_mw = sum(
            float(u["_power_mw"])
            for u in units
            if u["_status"] in {"PLANNED", "UNDER_CONSTRUCTION"}
        )
        op_cnt = sum(1 for u in units if u["_status"] == "OPERATING")
        pl_cnt = sum(1 for u in units if u["_status"] in {"PLANNED", "UNDER_CONSTRUCTION"})
        total_hub_mw = op_mw + pl_mw

        # Representative names via weighted frequency.
        bl_counts = Counter(
            bl_name
            for u in units
            if (bl_name := _sanitize_non_pii_text(u.get("bundesland"))) is not None
        )
        region_name = bl_counts.most_common(1)[0][0] if bl_counts else "Deutschland"

        lk_counts = Counter(
            lk_name
            for u in units
            if (lk_name := _sanitize_non_pii_text(u.get("landkreis"))) is not None
        )
        gm_counts = Counter(
            gm_name
            for u in units
            if (gm_name := _sanitize_non_pii_text(u.get("gemeinde"))) is not None
        )
        if lk_counts:
            district_label = lk_counts.most_common(1)[0][0]
            node_name = f"{district_label} ({region_name})"
        elif gm_counts:
            node_name = f"{gm_counts.most_common(1)[0][0]} ({region_name})"
        else:
            node_name = f"{region_name} BESS Hub ({hub_id})"

        op_counts = Counter(
            _clean_de_operator(u.get("grid_operator_names"), u.get("control_area")) for u in units
        )
        operator_name = op_counts.most_common(1)[0][0] if op_counts else "German TSO / DSO"

        ca_counts = Counter(
            _clean_de_operator(None, u.get("control_area"))
            for u in units
            if u.get("control_area") is not None
        )
        control_area = ca_counts.most_common(1)[0][0] if ca_counts else "UNKNOWN"

        # Compute power-weighted coordinate centroid from valid in-country MaStR unit coords.
        valid_coords: list[tuple[float, float, float]] = []
        for u in units:
            lat = _as_float(u.get("lat"))
            lon = _as_float(u.get("lon"))
            if _coords_within_country("DE", lat, lon) and lat is not None and lon is not None:
                valid_coords.append((lat, lon, float(u["_power_mw"])))

        has_unit_coords = bool(valid_coords)
        if valid_coords:
            weight_sum = sum(w for _, _, w in valid_coords)
            avg_lat = sum(la * w for la, _, w in valid_coords) / weight_sum
            avg_lon = sum(lo * w for _, lo, w in valid_coords) / weight_sum
            distinct_munis = {
                gm for u in units if (gm := _sanitize_non_pii_text(u.get("gemeinde"))) is not None
            }
            precision = "MUNICIPALITY_CENTROID" if len(distinct_munis) == 1 else "DISTRICT_CENTROID"
            coordinates = {
                "lat": round(avg_lat, 6),
                "lon": round(avg_lon, 6),
                "precision": precision,
            }
        elif region_name in _DE_BUNDESLAND_CENTROIDS:
            c_lat, c_lon = _DE_BUNDESLAND_CENTROIDS[region_name]
            coordinates = {
                "lat": c_lat,
                "lon": c_lon,
                "precision": "REGION_CENTROID",
            }
        else:
            coordinates = {"lat": None, "lon": None, "precision": "UNKNOWN"}

        grid_level, voltage_kv = _infer_de_voltage_and_level(units, total_hub_mw)

        top_assets_raw: list[dict[str, Any]] = []
        hub_events: list[dict[str, Any]] = []
        for u in units:
            uid = str(u["_mastr_id"])
            hub_events.extend(de_delta_events_by_unit_id.get(uid, []))
            energy_mwh = _as_float(u.get("usable_energy_mwh"))
            if energy_mwh is not None and energy_mwh < 0:
                energy_mwh = None
            comm_date = (
                u.get("commissioning_date")
                if isinstance(u.get("commissioning_date"), str)
                and len(u["commissioning_date"]) == 10
                else (
                    u.get("planned_commissioning_date")
                    if isinstance(u.get("planned_commissioning_date"), str)
                    and len(u["planned_commissioning_date"]) == 10
                    else None
                )
            )
            top_assets_raw.append(
                {
                    "asset_id": uid,
                    "asset_name": _sanitize_non_pii_text(u.get("unit_name"), max_length=120),
                    "operator_entity_name": _sanitize_non_pii_text(
                        u.get("operator_name"), max_length=120
                    ),
                    "power_mw": round(float(u["_power_mw"]), 3),
                    "energy_mwh": round(energy_mwh, 3) if energy_mwh is not None else None,
                    "status": str(u["_status"]),
                    "commissioning_date": comm_date,
                    "source_system": "MASTR",
                }
            )

        top_assets_raw.sort(key=lambda a: (-float(a["power_mw"]), str(a["asset_id"])))
        hub_events.sort(key=lambda e: (str(e["event_utc"]), str(e["event_type"])), reverse=True)

        node: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "node_id": hub_id,
            "node_name": node_name,
            "country": "DE",
            "bidding_zone": "DE-LU",
            "grid_level": grid_level,
            "voltage_kv": voltage_kv,
            "operator_name": operator_name,
            "region_name": region_name,
            "coordinates": coordinates,
            # Germany has no unified public S3REnR hosting-capacity feed; keep null honestly.
            "hosting_capacity": None,
            "storage_pipeline": {
                "operating_bess_mw": round(op_mw, 3),
                "planned_bess_mw": round(pl_mw, 3),
                "operating_bess_count": op_cnt,
                "planned_bess_count": pl_cnt,
                "yoy_storage_delta_mw": None,
                "congestion_tier": _compute_de_congestion_tier(op_mw, pl_mw),
            },
            "market_signals_90d": dict(de_market_signals),
            "observed_deltas": {
                "days_tracked": de_days_tracked,
                "first_snapshot_utc": de_first_utc,
                "latest_snapshot_utc": de_latest_utc,
                "recent_events": hub_events[:10],
            },
            "top_bess_assets": top_assets_raw[:MAX_TOP_BESS_ASSETS],
            "provenance": {
                "generated_at_utc": generated_at_utc,
                "sources": list(de_provenance_sources),
            },
        }

        score = pl_mw + op_mw * 1.2 + len(units) * 5.0
        if has_unit_coords:
            score += 250.0
        if hub_events:
            score += 100.0
        candidates.append((node, score, control_area, has_unit_coords))

    selected_de = _select_diverse_de_nodes(candidates, max_de_nodes=max_de_nodes)
    de_summary = {
        "de_mastr_bess_operating_mw_total": round(total_operating_mw, 2),
        "de_mastr_bess_planned_mw_total": round(total_planned_mw, 2),
        "de_bess_pipeline_mw": round(total_operating_mw + total_planned_mw, 2),
        "de_mastr_bess_units_total": total_valid_units,
        "de_mastr_bess_operating_count": total_operating_count,
        "de_mastr_bess_planned_count": total_planned_count,
        "de_mastr_hubs_total": len(grouped),
    }
    return selected_de, de_summary


def _select_diverse_de_nodes(
    candidates: Sequence[tuple[dict[str, Any], float, str, bool]],
    *,
    max_de_nodes: int,
) -> list[dict[str, Any]]:
    """Select up to ``max_de_nodes`` DE hubs covering all 4 TSO control areas and Bundesländer."""
    if len(candidates) <= max_de_nodes:
        ordered = sorted(candidates, key=lambda c: (-c[1], str(c[0]["node_id"])))
        return [item[0] for item in ordered]

    selected_ids: set[str] = set()
    selected: list[dict[str, Any]] = []

    # Pass 1: Guarantee representation across all present TSO control areas.
    by_ca: dict[str, list[tuple[dict[str, Any], float, str, bool]]] = {}
    for item in candidates:
        by_ca.setdefault(item[2], []).append(item)
    for ca in sorted(by_ca.keys()):
        if ca == "UNKNOWN":
            continue
        ca_items = sorted(by_ca[ca], key=lambda c: (-c[1], str(c[0]["node_id"])))
        for item in ca_items[:4]:
            if len(selected) >= max_de_nodes:
                break
            nid = str(item[0]["node_id"])
            if nid not in selected_ids:
                selected_ids.add(nid)
                selected.append(item[0])

    # Pass 2: Guarantee representation across every present Bundesland.
    by_bl: dict[str, list[tuple[dict[str, Any], float, str, bool]]] = {}
    for item in candidates:
        by_bl.setdefault(str(item[0]["region_name"]), []).append(item)
    for bl in sorted(by_bl.keys()):
        bl_items = sorted(by_bl[bl], key=lambda c: (-c[1], str(c[0]["node_id"])))
        for item in bl_items[:2]:
            if len(selected) >= max_de_nodes:
                break
            nid = str(item[0]["node_id"])
            if nid not in selected_ids:
                selected_ids.add(nid)
                selected.append(item[0])

    # Pass 3: Fill remaining slots by overall BESS pipeline signal score.
    remaining = sorted(
        [c for c in candidates if str(c[0]["node_id"]) not in selected_ids],
        key=lambda c: (-c[1], str(c[0]["node_id"])),
    )
    for item in remaining:
        if len(selected) >= max_de_nodes:
            break
        selected_ids.add(str(item[0]["node_id"]))
        selected.append(item[0])

    selected.sort(key=lambda n: str(n["node_id"]))
    return selected


def build_grid_dataset_bundle(
    sink: ArchiveSink,
    *,
    max_fr_nodes: int = DEFAULT_MAX_FR_NODES,
    max_de_nodes: int = DEFAULT_MAX_DE_NODES,
    max_bundle_bytes: int = DEFAULT_MAX_BUNDLE_BYTES,
    generated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Assemble, validate, and zero-PII-verify the gold ``sample_grid_v0.json`` bundle.

    Reads the latest Capareseau, SMARD, ODRÉ, and MaStR bronze archives plus any
    accumulated Capareseau and MaStR silver delta logs from ``sink``.

    Args:
        sink: Configured :class:`ArchiveSink` (local filesystem or GCS).
        max_fr_nodes: Maximum French substations included in ``nodes`` (default ``120``).
        max_de_nodes: Maximum German BESS hubs included in ``nodes`` (default ``80``).
        max_bundle_bytes: Hard upper byte limit for serialized UTF-8 JSON (default 1.8 MB).
        generated_at_utc: Optional override for deterministic generation timestamp.

    Returns:
        Schema-validated, zero-PII dataset bundle dictionary ready for JSON serialization.

    Raises:
        SchemaValidationError: If required bronze snapshots are missing, validation fails,
            or serialized JSON exceeds ``max_bundle_bytes``.
        PiiLeakError: If any natural-person PII is detected anywhere in the bundle.
    """
    gen_utc = generated_at_utc or _utc_now_iso()

    capa_key, capa_keys = _find_latest_matching_key(
        sink, "bronze/capareseau/", suffixes=("snapshot.json.gz", "snapshot.json")
    )
    smard_key, smard_keys = _find_latest_matching_key(
        sink, "bronze/smard/", suffixes=("series.json.gz", "series.json")
    )
    odre_key, _ = _find_latest_matching_key(
        sink, "bronze/odre/", suffixes=("registry.json.gz", "registry.json")
    )
    mastr_key, mastr_keys = _find_latest_matching_key(
        sink, "bronze/mastr/", suffixes=("storage_ge_1mw.json.gz", "storage_ge_1mw.json")
    )

    missing_sources = [
        name
        for name, key in (
            ("capareseau", capa_key),
            ("smard", smard_key),
            ("odre", odre_key),
            ("mastr", mastr_key),
        )
        if key is None
    ]
    if capa_key is None or smard_key is None or odre_key is None or mastr_key is None:
        raise SchemaValidationError(
            f"Missing required bronze snapshots in lakehouse: {', '.join(missing_sources)}",
            errors=tuple(f"missing bronze/{src}" for src in missing_sources),
        )

    # 1. Load bronze payloads (merging all SMARD partitions to preserve full historical depth).
    capa_payload = _read_json_object(sink, capa_key)
    odre_payload = _read_json_object(sink, odre_key)
    mastr_payload = _read_json_object(sink, mastr_key)

    substations_by_code, capa_prov_raw, capa_fetched_utc = _extract_capareseau_substations(
        capa_payload
    )
    smard_series, smard_provs_raw, smard_fetched_utc, _ = _load_merged_smard_series(
        sink, smard_keys
    )
    odre_assets_by_ds, odre_provs_raw, odre_fetched_utc = _extract_odre_datasets(odre_payload)
    mastr_units_by_id, mastr_prov_raw, mastr_fetched_utc = _extract_mastr_units(mastr_payload)

    # 2. Compute 90-day 15-min UTC BESS spreads & market summaries.
    fr_daily = compute_daily_bess_spreads(smard_series.get(254, []), isp_minutes=15)
    de_daily = compute_daily_bess_spreads(smard_series.get(4169, []), isp_minutes=15)
    market_signals_90d = summarize_market_signals_90d(
        fr_daily,
        de_daily,
        isp_minutes=15,
        window_days=90,
    )
    daily_spreads_90d = {
        "FR": _compact_daily_spreads(fr_daily, window_days=90),
        "DE-LU": _compact_daily_spreads(de_daily, window_days=90),
    }

    # 3. Load silver delta logs and derive archival coverage dates.
    capa_dates = sorted({dt for k in capa_keys if (dt := _extract_dt_from_key(k)) is not None})
    mastr_dates = sorted({dt for k in mastr_keys if (dt := _extract_dt_from_key(k)) is not None})

    fr_days_tracked = max(1, len(capa_dates)) if substations_by_code else 0
    fr_first_utc = f"{capa_dates[0]}T00:00:00Z" if capa_dates else (capa_fetched_utc or gen_utc)
    fr_latest_utc = capa_fetched_utc or (f"{capa_dates[-1]}T00:00:00Z" if capa_dates else gen_utc)

    de_days_tracked = max(1, len(mastr_dates)) if mastr_units_by_id else 0
    de_first_utc = f"{mastr_dates[0]}T00:00:00Z" if mastr_dates else (mastr_fetched_utc or gen_utc)
    de_latest_utc = mastr_fetched_utc or (
        f"{mastr_dates[-1]}T00:00:00Z" if mastr_dates else gen_utc
    )

    fr_deltas_by_code: dict[str, list[dict[str, Any]]] = {}
    capa_delta_count = 0
    for delta_key in sorted(
        k
        for k in sink.list_keys("silver/deltas/capareseau/")
        if k.endswith((".jsonl.gz", ".jsonl"))
    ):
        for raw_evt in _read_jsonl_objects(sink, delta_key):
            code = str(raw_evt.get("code") or "").strip().upper()
            formatted = _format_delta_event(raw_evt, fallback_utc=fr_latest_utc)
            if code and formatted is not None:
                fr_deltas_by_code.setdefault(code, []).append(formatted)
                capa_delta_count += 1
    for code_events in fr_deltas_by_code.values():
        code_events.sort(key=lambda e: (str(e["event_utc"]), str(e["field"])), reverse=True)

    de_deltas_by_unit: dict[str, list[dict[str, Any]]] = {}
    mastr_delta_count = 0
    for delta_key in sorted(
        k
        for k in sink.list_keys("silver/deltas/mastr_bess/")
        if k.endswith((".jsonl.gz", ".jsonl"))
    ):
        for raw_evt in _read_jsonl_objects(sink, delta_key):
            uid = str(raw_evt.get("mastr_id") or "").strip()
            formatted = _format_delta_event(raw_evt, fallback_utc=de_latest_utc)
            if uid and formatted is not None:
                de_deltas_by_unit.setdefault(uid, []).append(formatted)
                mastr_delta_count += 1

    # 4. Build verified provenance records.
    capa_prov = _normalize_provenance_source(
        capa_prov_raw,
        default_source_id="capareseau_s3renr",
        default_dataset_name=CAPARESEAU_DATASET_NAME,
        default_publisher=CAPARESEAU_PUBLISHER,
        default_source_url=f"{CAPARESEAU_BASE_URL}/region/11",
        default_license=LICENSE_CAPARESEAU_PUBLIC_REUSE,
        default_fetched_at_utc=capa_fetched_utc or gen_utc,
        default_attribution=CAPARESEAU_ATTRIBUTION,
        archive_key=capa_key,
    )
    odre_ds_25 = "registre-national-installation-production-stockage-electricite-agrege-311225"
    odre_primary_prov = _normalize_provenance_source(
        odre_provs_raw[0] if odre_provs_raw else None,
        default_source_id="odre_storage_registry",
        default_dataset_name=odre_ds_25,
        default_publisher=ODRE_PUBLISHER,
        default_source_url=f"{ODRE_API_BASE_URL}/{odre_ds_25}/records",
        default_license=LICENSE_ETALAB_V2,
        default_fetched_at_utc=odre_fetched_utc or gen_utc,
        default_attribution=ODRE_ATTRIBUTION,
        archive_key=odre_key,
    )
    smard_fr_prov = _normalize_provenance_source(
        smard_provs_raw.get(254),
        default_source_id="smard_fr_da_price",
        default_dataset_name="SMARD 15-min FR Day-Ahead Wholesale Price (Filter 254)",
        default_publisher=SMARD_PUBLISHER,
        default_source_url=f"{SMARD_BASE_URL}/254/DE/index_quarterhour.json",
        default_license=LICENSE_CC_BY_4_0,
        default_fetched_at_utc=smard_fetched_utc or gen_utc,
        default_attribution=SMARD_ATTRIBUTION,
        archive_key=smard_key,
    )
    smard_de_prov = _normalize_provenance_source(
        smard_provs_raw.get(4169),
        default_source_id="smard_de_lu_da_price",
        default_dataset_name="SMARD 15-min DE-LU Day-Ahead Wholesale Price (Filter 4169)",
        default_publisher=SMARD_PUBLISHER,
        default_source_url=f"{SMARD_BASE_URL}/4169/DE/index_quarterhour.json",
        default_license=LICENSE_CC_BY_4_0,
        default_fetched_at_utc=smard_fetched_utc or gen_utc,
        default_attribution=SMARD_ATTRIBUTION,
        archive_key=smard_key,
    )
    mastr_prov = _normalize_provenance_source(
        mastr_prov_raw,
        default_source_id="mastr_bess",
        default_dataset_name=MASTR_DATASET_NAME,
        default_publisher=MASTR_PUBLISHER,
        default_source_url=MASTR_ENDPOINT_URL,
        default_license=LICENSE_DL_DE_BY_2_0,
        default_fetched_at_utc=mastr_fetched_utc or gen_utc,
        default_attribution=MASTR_ATTRIBUTION,
        archive_key=mastr_key,
    )

    # 5. Build FR + DE nodes and full national aggregate counters.
    fr_nodes, fr_summary = _build_fr_nodes_and_summary(
        substations_by_code=substations_by_code,
        odre_assets_by_ds=odre_assets_by_ds,
        fr_market_signals=market_signals_90d["FR"],
        fr_delta_events_by_code=fr_deltas_by_code,
        fr_days_tracked=fr_days_tracked,
        fr_first_utc=fr_first_utc,
        fr_latest_utc=fr_latest_utc,
        fr_provenance_sources=[capa_prov, odre_primary_prov, smard_fr_prov],
        generated_at_utc=gen_utc,
        max_fr_nodes=max_fr_nodes,
    )
    de_nodes, de_summary = _build_de_nodes_and_summary(
        mastr_units_by_id=mastr_units_by_id,
        de_market_signals=market_signals_90d["DE-LU"],
        de_delta_events_by_unit_id=de_deltas_by_unit,
        de_days_tracked=de_days_tracked,
        de_first_utc=de_first_utc,
        de_latest_utc=de_latest_utc,
        de_provenance_sources=[mastr_prov, smard_de_prov],
        generated_at_utc=gen_utc,
        max_de_nodes=max_de_nodes,
    )

    all_nodes = [*fr_nodes, *de_nodes]
    fr_sig = market_signals_90d["FR"]
    de_sig = market_signals_90d["DE-LU"]

    summary: dict[str, Any] = {
        "snapshot_utc": gen_utc,
        "days_tracked": max(fr_days_tracked, de_days_tracked),
        "selected_nodes_total": len(all_nodes),
        "selected_fr_nodes": len(fr_nodes),
        "selected_de_nodes": len(de_nodes),
        **fr_summary,
        **de_summary,
        "fr_neg_hours_90d": fr_sig["negative_price_hours"],
        "de_neg_hours_90d": de_sig["negative_price_hours"],
        "fr_spread_2h": fr_sig["mean_daily_2h_bess_spread_eur_mwh"],
        "de_spread_2h": de_sig["mean_daily_2h_bess_spread_eur_mwh"],
        "fr_spread_4h": fr_sig["mean_daily_4h_bess_spread_eur_mwh"],
        "de_spread_4h": de_sig["mean_daily_4h_bess_spread_eur_mwh"],
        "de_minus_fr_mean_spread_eur_mwh": de_sig["de_minus_fr_mean_spread_eur_mwh"],
        "capareseau_delta_events_count": capa_delta_count,
        "mastr_delta_events_count": mastr_delta_count,
    }

    bundle: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": gen_utc,
        "summary": summary,
        "market_signals_90d": market_signals_90d,
        "daily_spreads_90d": daily_spreads_90d,
        "provenance": {
            "generated_at_utc": gen_utc,
            "sources": [capa_prov, odre_primary_prov, smard_fr_prov, smard_de_prov, mastr_prov],
        },
        "nodes": all_nodes,
    }

    # 6. Enforce strict schema validation, zero-PII gate, and <= 1.8 MB payload budget.
    validation_errors = validate_dataset_bundle(bundle)
    if validation_errors:
        raise SchemaValidationError(
            f"Generated bundle failed schema validation ({len(validation_errors)} error(s))",
            errors=tuple(validation_errors[:25]),
        )
    assert_zero_pii(bundle)

    encoded = serialize_bundle_json(bundle)
    if len(encoded) > max_bundle_bytes:
        raise SchemaValidationError(
            f"Serialized bundle exceeds size budget ({len(encoded)} > {max_bundle_bytes} bytes)",
            errors=(f"bundle_bytes={len(encoded)} > max_bundle_bytes={max_bundle_bytes}",),
        )

    return bundle


def serialize_bundle_json(bundle: Mapping[str, Any]) -> bytes:
    """Serialize a validated GridCarta dataset bundle to deterministic compact UTF-8 JSON."""
    return json.dumps(bundle, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def write_dataset_bundle(bundle: Mapping[str, Any], output_path: Path | str) -> int:
    """Atomically write the validated bundle JSON to ``output_path`` and return byte count."""
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = serialize_bundle_json(bundle)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=".gridcarta-bundle-",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(payload)
        os.replace(tmp_path, target)
    except OSError:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return len(payload)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for ``python -m gridcarta_v0.build_dataset``."""
    parser = argparse.ArgumentParser(
        description="Build validated sample_grid_v0.json from GridCarta bronze/silver archives.",
    )
    parser.add_argument(
        "--lakehouse-dir",
        default=DEFAULT_LAKEHOUSE_DIR,
        help="Local archive sink root directory (used when --gcs-bucket is omitted).",
    )
    parser.add_argument(
        "--gcs-bucket",
        default=None,
        help="Optional GCS bucket name overriding --lakehouse-dir.",
    )
    parser.add_argument(
        "--gcs-prefix",
        default="",
        help="Optional GCS object prefix when --gcs-bucket is set.",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT_PATH,
        help="Destination path for the validated gold JSON bundle.",
    )
    parser.add_argument(
        "--heatmap-output",
        default=None,
        help=(
            "Destination path for the companion 12x24h SMARD heatmap and delta feed JSON "
            "(defaults to market_heatmap_v0.json next to --output)."
        ),
    )
    parser.add_argument(
        "--max-fr-nodes",
        type=int,
        default=DEFAULT_MAX_FR_NODES,
        help="Maximum French substations included in the static bundle.",
    )
    parser.add_argument(
        "--max-de-nodes",
        type=int,
        default=DEFAULT_MAX_DE_NODES,
        help="Maximum German BESS hubs included in the static bundle.",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BUNDLE_BYTES,
        help="Hard upper byte budget for the serialized JSON bundle.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for building and verifying ``sample_grid_v0.json``."""
    args = _parse_args(argv)
    sink = create_archive_sink(
        gcs_bucket=args.gcs_bucket,
        local_root=args.lakehouse_dir,
        prefix=args.gcs_prefix,
    )
    bundle = build_grid_dataset_bundle(
        sink,
        max_fr_nodes=args.max_fr_nodes,
        max_de_nodes=args.max_de_nodes,
        max_bundle_bytes=args.max_bytes,
    )
    byte_count = write_dataset_bundle(bundle, args.output)
    heatmap_target = (
        Path(args.heatmap_output)
        if args.heatmap_output is not None
        else Path(args.output).with_name("market_heatmap_v0.json")
    )
    heatmap_bundle = build_market_heatmap_bundle(
        sink,
        dataset_bundle=bundle,
        generated_at_utc=bundle["generated_at_utc"],
    )
    heatmap_bytes = write_dataset_bundle(heatmap_bundle, heatmap_target)
    summary_out = {
        "status": "OK",
        "output": str(args.output),
        "bytes": byte_count,
        "heatmap_output": str(heatmap_target),
        "heatmap_bytes": heatmap_bytes,
        "summary": bundle["summary"],
    }
    sys.stdout.write(json.dumps(summary_out, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "DEFAULT_HEATMAP_OUTPUT_PATH",
    "DEFAULT_LAKEHOUSE_DIR",
    "DEFAULT_MAX_BUNDLE_BYTES",
    "DEFAULT_MAX_DE_NODES",
    "DEFAULT_MAX_FR_NODES",
    "DEFAULT_OUTPUT_PATH",
    "SCHEMA_VERSION",
    "build_grid_dataset_bundle",
    "build_market_heatmap_bundle",
    "main",
    "serialize_bundle_json",
    "write_dataset_bundle",
]
