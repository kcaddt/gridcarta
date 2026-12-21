"""Cloud Run Job & local CLI archival orchestrator for GridCarta V0.

Supports four operational modes:
- ``daily``: Capareseau daily snapshot + delta diff, SMARD 15-min rolling window,
  and optional credential-gated Netztransparenz/ENTSO-E feeds.
- ``weekly``: MaStR utility-scale (>= 1 MW) corporate BESS snapshot + zero-PII gate
  + delta diff, and ODRE storage registry + EnR connection queue.
- ``v0_init``: Single-command V0 bootstrap running Capareseau, SMARD (90d window),
  ODRE, MaStR, and optional feeds.
- ``backfill``: Historical backfill for SMARD (since 2022) and ODRE (2017–2025).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from . import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    LICENSE_ETALAB_V2,
    LICENSE_NESO_OPEN_DATA,
    GridCartaError,
)
from .sources.capareseau import (
    CapareseauSnapshot,
    diff_capareseau_snapshots,
    fetch_capareseau_snapshot,
)
from .sources.mastr import (
    MastrSnapshot,
    diff_mastr_snapshots,
    fetch_mastr_storage_snapshot,
)
from .sources.neso_gb import (
    NesoGbSnapshot,
    diff_neso_snapshots,
    fetch_neso_gb_snapshot,
)
from .sources.odre import OdreStorageBundle, fetch_odre_storage_registry
from .sources.optional_feeds import OptionalFeedResult, fetch_all_optional_feeds
from .sources.smard import SmardSeriesResult, fetch_smard_bundle
from .storage_sink import ArchiveSink, create_archive_sink
from .validation import assert_zero_pii

CollectorMode = Literal["daily", "weekly", "v0_init", "backfill"]

VALID_MODES: Final[tuple[CollectorMode, ...]] = ("daily", "weekly", "v0_init", "backfill")
DEFAULT_LOCAL_LAKEHOUSE_DIR: Final[str] = "data/02-gridcarta-grid/lakehouse"
ENV_GCS_BUCKET: Final[str] = "GRIDCARTA_GCS_BUCKET"
ENV_ARCHIVE_PREFIX: Final[str] = "GRIDCARTA_ARCHIVE_PREFIX"
BACKFILL_START_YEAR: Final[int] = 2022

_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DT_PARTITION_RE: Final[re.Pattern[str]] = re.compile(r"dt=(\d{4}-\d{2}-\d{2})")


@dataclass(frozen=True, slots=True)
class CollectorFetchers:
    """Injectable upstream connector callables for clean unit testing."""

    capareseau: Callable[..., CapareseauSnapshot] = fetch_capareseau_snapshot
    smard: Callable[..., dict[int, SmardSeriesResult]] = fetch_smard_bundle
    odre: Callable[..., OdreStorageBundle] = fetch_odre_storage_registry
    mastr: Callable[..., MastrSnapshot] = fetch_mastr_storage_snapshot
    neso_gb: Callable[..., NesoGbSnapshot] = fetch_neso_gb_snapshot
    optional_feeds: Callable[..., dict[str, OptionalFeedResult]] = fetch_all_optional_feeds


def _utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return (
        datetime.datetime.now(datetime.UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _validate_run_date(raw_date: str | None) -> str:
    """Validate an explicit ``YYYY-MM-DD`` run date or default to today UTC."""
    if raw_date is None:
        return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
    cleaned = raw_date.strip()
    if not _ISO_DATE_RE.match(cleaned):
        raise ValueError(f"Invalid --date format (expected YYYY-MM-DD): {raw_date!r}")
    # Raises ValueError for impossible calendar dates such as 2026-02-30.
    datetime.date.fromisoformat(cleaned)
    return cleaned


def _canonical_json_bytes(payload: Any) -> bytes:
    """Serialize a JSON-compatible object to deterministic UTF-8 bytes."""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _jsonl_bytes(events: Sequence[Mapping[str, Any]]) -> bytes:
    """Serialize a sequence of delta event dictionaries to UTF-8 JSON Lines bytes."""
    if not events:
        return b""
    lines = [
        json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for event in events
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def _extract_dt_partition(key: str) -> str | None:
    """Extract the ``YYYY-MM-DD`` partition date from an archive key, if present."""
    match = _DT_PARTITION_RE.search(key)
    return match.group(1) if match is not None else None


def _persist_gzip_artifact(
    sink: ArchiveSink,
    *,
    key: str,
    raw_bytes: bytes,
    dry_run: bool,
) -> dict[str, Any]:
    """Persist gzip-compressed bytes (unless ``dry_run``) and return artifact metadata."""
    uri: str | None = None
    if not dry_run:
        uri = sink.write_gzip_bytes(key, raw_bytes)
    return {
        "key": key,
        "sha256": _sha256_hex(raw_bytes),
        "bytes_uncompressed": len(raw_bytes),
        "uri": uri,
        "written": not dry_run,
    }


def _collect_capareseau(
    sink: ArchiveSink,
    *,
    run_date: str,
    dry_run: bool,
    fetchers: CollectorFetchers,
) -> dict[str, Any]:
    """Fetch Capareseau snapshot, archive raw CSV + JSON, and compute daily deltas."""
    snapshot = fetchers.capareseau()
    substations_serialized = {
        code: sub.to_dict() for code, sub in sorted(snapshot.substations_by_code.items())
    }
    snapshot_payload: dict[str, Any] = {
        "date": run_date,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "national_csv_url": snapshot.national_csv_url,
        "region_urls": snapshot.region_urls,
        "substation_count": len(substations_serialized),
        "provenance": snapshot.provenance,
        "substations_by_code": substations_serialized,
    }
    snapshot_bytes = _canonical_json_bytes(snapshot_payload)
    snapshot_key = f"bronze/capareseau/dt={run_date}/snapshot.json.gz"
    csv_key = f"bronze/capareseau/dt={run_date}/national.csv.gz"

    artifacts = [
        _persist_gzip_artifact(sink, key=snapshot_key, raw_bytes=snapshot_bytes, dry_run=dry_run),
        _persist_gzip_artifact(
            sink, key=csv_key, raw_bytes=snapshot.raw_csv_bytes, dry_run=dry_run
        ),
    ]

    prev_key = sink.find_latest_key_before(
        "bronze/capareseau/", f"bronze/capareseau/dt={run_date}/"
    )
    prev_date: str | None = None
    delta_events_count = 0

    if prev_key is not None:
        prev_date = _extract_dt_partition(prev_key)
        if prev_date is not None:
            prev_snapshot_key = f"bronze/capareseau/dt={prev_date}/snapshot.json.gz"
            prev_raw = sink.read_gzip_bytes(prev_snapshot_key)
            prev_payload = json.loads(prev_raw.decode("utf-8"))
            prev_by_code = prev_payload.get("substations_by_code", {})
            if isinstance(prev_by_code, Mapping):
                events = diff_capareseau_snapshots(
                    prev_by_code,
                    snapshot.substations_by_code,
                    prev_date=prev_date,
                    curr_date=run_date,
                )
                delta_events_count = len(events)
                delta_key = f"silver/deltas/capareseau/dt={run_date}.jsonl.gz"
                artifacts.append(
                    _persist_gzip_artifact(
                        sink,
                        key=delta_key,
                        raw_bytes=_jsonl_bytes(events),
                        dry_run=dry_run,
                    )
                )

    return {
        "status": "OK",
        "required": True,
        "record_count": len(substations_serialized),
        "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "previous_snapshot_date": prev_date,
        "delta_events_count": delta_events_count,
        "artifacts": artifacts,
    }


def _collect_smard(
    sink: ArchiveSink,
    *,
    run_date: str,
    smard_mode: Literal["daily", "v0_90d", "backfill"],
    dry_run: bool,
    fetchers: CollectorFetchers,
) -> dict[str, Any]:
    """Fetch SMARD 15-minute market and generation series and archive bronze JSON."""
    bundle = fetchers.smard(mode=smard_mode, start_year=BACKFILL_START_YEAR)
    series_by_filter = {
        str(filter_id): result.to_summary_dict() for filter_id, result in sorted(bundle.items())
    }
    total_points = sum(len(result.points) for result in bundle.values())
    fetched_at = next(
        (result.fetched_at_utc for result in bundle.values()),
        _utc_now_iso(),
    )

    payload: dict[str, Any] = {
        "date": run_date,
        "mode": smard_mode,
        "fetched_at_utc": fetched_at,
        "isp_minutes": 15,
        "license": LICENSE_CC_BY_4_0,
        "attribution": "Bundesnetzagentur | SMARD.de",
        "filter_count": len(series_by_filter),
        "total_points": total_points,
        "series_by_filter": series_by_filter,
    }
    raw_bytes = _canonical_json_bytes(payload)
    key = f"bronze/smard/dt={run_date}/series.json.gz"
    artifact = _persist_gzip_artifact(sink, key=key, raw_bytes=raw_bytes, dry_run=dry_run)

    return {
        "status": "OK",
        "required": True,
        "mode": smard_mode,
        "record_count": total_points,
        "filter_count": len(series_by_filter),
        "license": LICENSE_CC_BY_4_0,
        "fetched_at_utc": fetched_at,
        "artifacts": [artifact],
    }


def _collect_odre(
    sink: ArchiveSink,
    *,
    run_date: str,
    odre_mode: Literal["daily", "v0_90d", "backfill"],
    dry_run: bool,
    fetchers: CollectorFetchers,
) -> dict[str, Any]:
    """Fetch ODRE French storage registries and EnR connection queue and archive bronze JSON."""
    bundle = fetchers.odre(mode=odre_mode)
    assets_by_dataset = {
        dataset_id: [asset.to_dict() for asset in assets]
        for dataset_id, assets in sorted(bundle.assets_by_dataset.items())
    }
    raccordement_rows = [rec.to_dict() for rec in bundle.raccordement_enr]
    total_assets = sum(len(items) for items in assets_by_dataset.values())

    payload: dict[str, Any] = {
        "date": run_date,
        "mode": odre_mode,
        "fetched_at_utc": bundle.fetched_at_utc,
        "datasets_fetched": list(bundle.datasets_fetched),
        "storage_asset_count": total_assets,
        "raccordement_enr_count": len(raccordement_rows),
        "provenance": bundle.provenance,
        "assets_by_dataset": assets_by_dataset,
        "raccordement_enr": raccordement_rows,
    }
    raw_bytes = _canonical_json_bytes(payload)
    key = f"bronze/odre/dt={run_date}/registry.json.gz"
    artifact = _persist_gzip_artifact(sink, key=key, raw_bytes=raw_bytes, dry_run=dry_run)

    return {
        "status": "OK",
        "required": True,
        "mode": odre_mode,
        "record_count": total_assets + len(raccordement_rows),
        "storage_asset_count": total_assets,
        "raccordement_enr_count": len(raccordement_rows),
        "license": LICENSE_ETALAB_V2,
        "fetched_at_utc": bundle.fetched_at_utc,
        "artifacts": [artifact],
    }


def _collect_mastr(
    sink: ArchiveSink,
    *,
    run_date: str,
    dry_run: bool,
    fetchers: CollectorFetchers,
) -> dict[str, Any]:
    """Fetch MaStR >= 1 MW corporate BESS units, enforce zero-PII gate, and diff snapshots."""
    snapshot = fetchers.mastr()
    units_serialized = {uid: unit.to_dict() for uid, unit in sorted(snapshot.units_by_id.items())}
    payload: dict[str, Any] = {
        "date": run_date,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "status_ids": list(snapshot.status_ids),
        "min_net_power_kw": snapshot.min_net_power_kw,
        "total_raw_fetched": snapshot.total_raw_fetched,
        "excluded_pii_count": snapshot.excluded_pii_count,
        "excluded_non_storage_or_small_count": snapshot.excluded_non_storage_or_small_count,
        "unit_count": len(units_serialized),
        "provenance": snapshot.provenance,
        "units_by_id": units_serialized,
    }
    # Hard zero-PII enforcement before any MaStR record can be persisted to bronze storage.
    assert_zero_pii(payload)

    raw_bytes = _canonical_json_bytes(payload)
    key = f"bronze/mastr/dt={run_date}/storage_ge_1mw.json.gz"
    artifacts = [_persist_gzip_artifact(sink, key=key, raw_bytes=raw_bytes, dry_run=dry_run)]

    prev_key = sink.find_latest_key_before("bronze/mastr/", f"bronze/mastr/dt={run_date}/")
    prev_date: str | None = None
    delta_events_count = 0

    if prev_key is not None:
        prev_date = _extract_dt_partition(prev_key)
        if prev_date is not None:
            prev_raw = sink.read_gzip_bytes(prev_key)
            prev_payload = json.loads(prev_raw.decode("utf-8"))
            prev_by_id = prev_payload.get("units_by_id", {})
            if isinstance(prev_by_id, Mapping):
                events = diff_mastr_snapshots(
                    prev_by_id,
                    snapshot.units_by_id,
                    prev_date=prev_date,
                    curr_date=run_date,
                )
                delta_events_count = len(events)
                delta_key = f"silver/deltas/mastr_bess/dt={run_date}.jsonl.gz"
                artifacts.append(
                    _persist_gzip_artifact(
                        sink,
                        key=delta_key,
                        raw_bytes=_jsonl_bytes(events),
                        dry_run=dry_run,
                    )
                )

    return {
        "status": "OK",
        "required": True,
        "record_count": len(units_serialized),
        "excluded_pii_count": snapshot.excluded_pii_count,
        "license": LICENSE_DL_DE_BY_2_0,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "previous_snapshot_date": prev_date,
        "delta_events_count": delta_events_count,
        "artifacts": artifacts,
    }


def _collect_neso_gb(
    sink: ArchiveSink,
    *,
    run_date: str,
    dry_run: bool,
    fetchers: CollectorFetchers,
) -> dict[str, Any]:
    """Fetch GB NESO TEC + Embedded Registers, enforce zero-PII gate, and diff snapshots."""
    snapshot = fetchers.neso_gb()
    records_serialized = {
        key: rec.to_dict() for key, rec in sorted(snapshot.records_by_key.items())
    }
    payload: dict[str, Any] = {
        "date": run_date,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "tec_csv_url": snapshot.tec_csv_url,
        "embedded_csv_url": snapshot.embedded_csv_url,
        "tec_last_modified": snapshot.tec_last_modified,
        "embedded_last_modified": snapshot.embedded_last_modified,
        "tec_row_count": snapshot.tec_row_count,
        "embedded_row_count": snapshot.embedded_row_count,
        "bess_row_count": snapshot.bess_row_count,
        "record_count": len(records_serialized),
        "provenance": snapshot.provenance,
        "records_by_key": records_serialized,
    }
    # Hard zero-PII enforcement before any GB NESO record is persisted to bronze storage.
    assert_zero_pii(payload)

    snapshot_key = f"bronze/neso_gb/dt={run_date}/snapshot.json.gz"
    tec_csv_key = f"bronze/neso_gb/dt={run_date}/tec_register.csv.gz"
    emb_csv_key = f"bronze/neso_gb/dt={run_date}/embedded_register.csv.gz"

    artifacts = [
        _persist_gzip_artifact(
            sink, key=snapshot_key, raw_bytes=_canonical_json_bytes(payload), dry_run=dry_run
        ),
        _persist_gzip_artifact(
            sink, key=tec_csv_key, raw_bytes=snapshot.raw_tec_csv_bytes, dry_run=dry_run
        ),
        _persist_gzip_artifact(
            sink, key=emb_csv_key, raw_bytes=snapshot.raw_embedded_csv_bytes, dry_run=dry_run
        ),
    ]

    prev_key = sink.find_latest_key_before("bronze/neso_gb/", f"bronze/neso_gb/dt={run_date}/")
    prev_date: str | None = None
    delta_events_count = 0

    if prev_key is not None:
        prev_date = _extract_dt_partition(prev_key)
        if prev_date is not None:
            prev_snapshot_key = f"bronze/neso_gb/dt={prev_date}/snapshot.json.gz"
            prev_raw = sink.read_gzip_bytes(prev_snapshot_key)
            prev_payload = json.loads(prev_raw.decode("utf-8"))
            prev_by_key = prev_payload.get("records_by_key", {})
            if isinstance(prev_by_key, Mapping):
                events = diff_neso_snapshots(
                    prev_by_key,
                    snapshot.records_by_key,
                    prev_date=prev_date,
                    curr_date=run_date,
                )
                delta_events_count = len(events)
                if events:
                    delta_key = f"silver/deltas/neso_gb/dt={run_date}.jsonl.gz"
                    artifacts.append(
                        _persist_gzip_artifact(
                            sink,
                            key=delta_key,
                            raw_bytes=_jsonl_bytes(events),
                            dry_run=dry_run,
                        )
                    )

    return {
        "status": "OK",
        "required": True,
        "record_count": len(records_serialized),
        "tec_row_count": snapshot.tec_row_count,
        "embedded_row_count": snapshot.embedded_row_count,
        "bess_row_count": snapshot.bess_row_count,
        "license": LICENSE_NESO_OPEN_DATA,
        "fetched_at_utc": snapshot.fetched_at_utc,
        "previous_snapshot_date": prev_date,
        "delta_events_count": delta_events_count,
        "artifacts": artifacts,
    }


def _collect_optional_feeds(
    sink: ArchiveSink,
    *,
    run_date: str,
    dry_run: bool,
    fetchers: CollectorFetchers,
    env: Mapping[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Run optional Netztransparenz & ENTSO-E feeds without failing on missing credentials."""
    results_summary: dict[str, dict[str, Any]] = {}
    try:
        feed_results = fetchers.optional_feeds(env=env)
    except GridCartaError as exc:
        return {
            "optional_feeds": {
                "status": "ERROR",
                "required": False,
                "record_count": 0,
                "license": LICENSE_CC_BY_4_0,
                "fetched_at_utc": _utc_now_iso(),
                "error": str(exc),
                "artifacts": [],
            }
        }

    for source_name, feed_res in sorted(feed_results.items()):
        if feed_res.status == "OK":
            raw_bytes = _canonical_json_bytes(feed_res.to_dict())
            key = f"bronze/optional/{source_name}/dt={run_date}/feed.json.gz"
            artifact = _persist_gzip_artifact(sink, key=key, raw_bytes=raw_bytes, dry_run=dry_run)
            results_summary[source_name] = {
                "status": "OK",
                "required": False,
                "record_count": feed_res.record_count,
                "license": LICENSE_CC_BY_4_0,
                "fetched_at_utc": feed_res.fetched_at_utc,
                "message": feed_res.message,
                "artifacts": [artifact],
            }
        else:
            results_summary[source_name] = {
                "status": feed_res.status,
                "required": False,
                "record_count": 0,
                "license": LICENSE_CC_BY_4_0,
                "fetched_at_utc": feed_res.fetched_at_utc,
                "message": feed_res.message,
                "missing_env_vars": list(feed_res.missing_env_vars),
                "artifacts": [],
            }

    return results_summary


def run_collector(
    *,
    mode: CollectorMode,
    sink: ArchiveSink,
    run_date: str | None = None,
    dry_run: bool = False,
    fetchers: CollectorFetchers | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], int]:
    """Execute one GridCarta archival run and persist its deterministic run manifest.

    Args:
        mode: Archival schedule mode (``daily``, ``weekly``, ``v0_init``, ``backfill``).
        sink: Target :class:`ArchiveSink` (local filesystem or GCS bucket).
        run_date: Optional ``YYYY-MM-DD`` partition date (defaults to current UTC date).
        dry_run: When True, fetch and compute diffs/hashes without writing to ``sink``.
        fetchers: Optional injectable connector callables for unit tests.
        env: Optional environment mapping passed to optional credential-gated feeds.

    Returns:
        Tuple ``(manifest_dict, exit_code)``, where ``exit_code`` is ``0`` unless one or
        more required sources failed.

    Raises:
        ValueError: If ``mode`` or ``run_date`` is invalid.
    """
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported collector mode: {mode!r}")

    resolved_date = _validate_run_date(run_date)
    active_fetchers = fetchers if fetchers is not None else CollectorFetchers()
    started_at_utc = _utc_now_iso()

    sources_report: dict[str, dict[str, Any]] = {}
    required_failures: list[str] = []

    def _run_required(name: str, license_name: str, fn: Callable[[], dict[str, Any]]) -> None:
        try:
            sources_report[name] = fn()
        except (GridCartaError, ValueError, KeyError, json.JSONDecodeError) as exc:
            required_failures.append(name)
            sources_report[name] = {
                "status": "FAILED",
                "required": True,
                "record_count": 0,
                "license": license_name,
                "fetched_at_utc": _utc_now_iso(),
                "error": str(exc),
                "artifacts": [],
            }

    if mode in {"daily", "v0_init"}:
        _run_required(
            "capareseau",
            LICENSE_CAPARESEAU_PUBLIC_REUSE,
            lambda: _collect_capareseau(
                sink, run_date=resolved_date, dry_run=dry_run, fetchers=active_fetchers
            ),
        )
        _run_required(
            "neso_gb",
            LICENSE_NESO_OPEN_DATA,
            lambda: _collect_neso_gb(
                sink, run_date=resolved_date, dry_run=dry_run, fetchers=active_fetchers
            ),
        )

    if mode in {"daily", "v0_init", "backfill"}:
        smard_mode: Literal["daily", "v0_90d", "backfill"] = (
            "v0_90d" if mode == "v0_init" else ("backfill" if mode == "backfill" else "daily")
        )
        _run_required(
            "smard",
            LICENSE_CC_BY_4_0,
            lambda: _collect_smard(
                sink,
                run_date=resolved_date,
                smard_mode=smard_mode,
                dry_run=dry_run,
                fetchers=active_fetchers,
            ),
        )

    if mode in {"weekly", "v0_init"}:
        _run_required(
            "mastr",
            LICENSE_DL_DE_BY_2_0,
            lambda: _collect_mastr(
                sink, run_date=resolved_date, dry_run=dry_run, fetchers=active_fetchers
            ),
        )

    if mode in {"weekly", "v0_init", "backfill"}:
        odre_mode: Literal["daily", "v0_90d", "backfill"] = (
            "backfill" if mode == "backfill" else "daily"
        )
        _run_required(
            "odre",
            LICENSE_ETALAB_V2,
            lambda: _collect_odre(
                sink,
                run_date=resolved_date,
                odre_mode=odre_mode,
                dry_run=dry_run,
                fetchers=active_fetchers,
            ),
        )

    if mode in {"daily", "v0_init"}:
        optional_report = _collect_optional_feeds(
            sink,
            run_date=resolved_date,
            dry_run=dry_run,
            fetchers=active_fetchers,
            env=env,
        )
        sources_report.update(optional_report)

    finished_at_utc = _utc_now_iso()
    overall_status = "FAILED" if required_failures else "OK"
    manifest_key = f"bronze/_manifests/dt={resolved_date}_{mode}.json"

    manifest: dict[str, Any] = {
        "schema_version": "1.0.0",
        "date": resolved_date,
        "mode": mode,
        "dry_run": dry_run,
        "started_at_utc": started_at_utc,
        "finished_at_utc": finished_at_utc,
        "overall_status": overall_status,
        "required_failures": required_failures,
        "manifest_key": manifest_key,
        "sources": sources_report,
    }

    if not dry_run:
        manifest_bytes = _canonical_json_bytes(manifest)
        try:
            manifest["manifest_uri"] = sink.write_bytes(
                manifest_key,
                manifest_bytes,
                content_type="application/json",
            )
        except GridCartaError as exc:
            required_failures.append("manifest")
            manifest["overall_status"] = "FAILED"
            manifest["manifest_error"] = str(exc)

    exit_code = 1 if manifest["overall_status"] != "OK" else 0
    return manifest, exit_code


def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser for ``python -m gridcarta_v0.collector``."""
    parser = argparse.ArgumentParser(
        prog="python -m gridcarta_v0.collector",
        description="GridCarta V0 serverless EU grid telemetry & hosting-capacity archiver.",
    )
    parser.add_argument(
        "--mode",
        choices=list(VALID_MODES),
        default="daily",
        help="Archival schedule mode (default: daily).",
    )
    parser.add_argument(
        "--gcs-bucket",
        default=None,
        help=(
            f"Target GCS bucket name (overrides ${ENV_GCS_BUCKET}). "
            "When unset, writes to --local-dir."
        ),
    )
    parser.add_argument(
        "--gcs-prefix",
        default=None,
        help=f"Optional GCS object prefix (overrides ${ENV_ARCHIVE_PREFIX}; default empty).",
    )
    parser.add_argument(
        "--local-dir",
        default=DEFAULT_LOCAL_LAKEHOUSE_DIR,
        help=f"Local lakehouse root directory (default: {DEFAULT_LOCAL_LAKEHOUSE_DIR}).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="UTC partition date override in YYYY-MM-DD format (default: today UTC).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, validate, and compute diffs/digests without writing objects to storage.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    fetchers: CollectorFetchers | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """CLI entrypoint emitting a compact JSON summary to stdout and returning exit code."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    env_map = os.environ if env is None else env

    gcs_bucket = args.gcs_bucket if args.gcs_bucket is not None else env_map.get(ENV_GCS_BUCKET)
    gcs_prefix = (
        args.gcs_prefix if args.gcs_prefix is not None else env_map.get(ENV_ARCHIVE_PREFIX, "")
    )
    sink = create_archive_sink(
        gcs_bucket=gcs_bucket,
        local_root=args.local_dir,
        prefix=gcs_prefix,
    )

    manifest, exit_code = run_collector(
        mode=args.mode,
        sink=sink,
        run_date=args.date,
        dry_run=bool(args.dry_run),
        fetchers=fetchers,
        env=env_map,
    )
    sys.stdout.write(json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
