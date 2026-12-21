"""GB NESO Transmission Entry Capacity (TEC) & Embedded Register connector and diff engine.

Fetches the bi-weekly overwritten official NESO CSV registers via the public CKAN API
(zero authentication, NESO Open Data Licence permitting commercial reuse with attribution),
enforces zero-PII validation, and emits deterministic queue transition diffs.
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

from .. import LICENSE_NESO_OPEN_DATA, UpstreamFetchError
from ..http_client import fetch_bytes, fetch_json
from ..validation import assert_zero_pii

NESO_CKAN_BASE_URL: Final[str] = "https://api.neso.energy/api/3/action"
NESO_TEC_PACKAGE_ID: Final[str] = "transmission-entry-capacity-tec-register"
NESO_EMBEDDED_PACKAGE_ID: Final[str] = "embedded-register"
NESO_PUBLISHER: Final[str] = "National Energy System Operator (NESO)"
NESO_LICENSE_URL: Final[str] = "https://www.neso.energy/data-portal/ngeso-open-licence"
NESO_ATTRIBUTION: Final[str] = (
    "Source: National Energy System Operator (NESO) — NESO Open Data Licence"
)

_DMY_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_BESS_KEYWORDS: Final[tuple[str, ...]] = ("energy storage", "battery", "bess")


@dataclass(frozen=True, slots=True)
class NesoProjectRecord:
    """Normalized GB NESO TEC or Embedded Register queue row (corporate entities only)."""

    record_key: str
    register: str
    project_id: str
    project_number: str
    project_name: str
    customer_name: str
    connection_site: str
    stage: str | None
    mw_connected: float | None
    mw_delta: float | None
    cumulative_total_mw: float | None
    mw_effective_from: str | None
    project_status: str | None
    agreement_type: str | None
    host_to: str | None
    plant_type: str | None
    gate: str | None
    is_bess: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize record into a deterministic JSON-compatible dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class NesoGbSnapshot:
    """Complete bi-weekly GB NESO TEC + Embedded Register snapshot with raw CSV archives."""

    fetched_at_utc: str
    tec_csv_url: str
    embedded_csv_url: str
    tec_last_modified: str | None
    embedded_last_modified: str | None
    raw_tec_csv_bytes: bytes
    raw_embedded_csv_bytes: bytes
    tec_row_count: int
    embedded_row_count: int
    bess_row_count: int
    records_by_key: dict[str, NesoProjectRecord]
    provenance: dict[str, Any]


def _utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean_text(raw: Any) -> str | None:
    """Strip whitespace and normalize empty or dash-only markers to ``None``."""
    if raw is None:
        return None
    cleaned = " ".join(str(raw).strip().split())
    if not cleaned or cleaned in {"-", "--", "N/A", "n/a", "null", "None"}:
        return None
    return cleaned


def _parse_float(raw: Any) -> float | None:
    """Parse a finite float from a CSV numeric cell, returning ``None`` if blank/invalid."""
    text = _clean_text(raw)
    if text is None:
        return None
    normalized = text.replace(",", "")
    try:
        value = float(normalized)
    except ValueError:
        return None
    return round(value, 4) if math.isfinite(value) else None


def _parse_date_iso(raw: Any) -> str | None:
    """Normalize ``DD/MM/YYYY`` or ``YYYY-MM-DD`` strings into ISO ``YYYY-MM-DD``."""
    text = _clean_text(raw)
    if text is None:
        return None
    dmy = _DMY_DATE_RE.match(text)
    if dmy is not None:
        day_s, month_s, year_s = dmy.groups()
        try:
            return date(int(year_s), int(month_s), int(day_s)).isoformat()
        except ValueError:
            return text
    iso = _ISO_DATE_RE.match(text)
    if iso is not None:
        return text
    return text


def _is_bess_plant_type(plant_type: str | None) -> bool:
    """Return True when the NESO ``Plant Type`` label includes battery/energy storage."""
    if not plant_type:
        return False
    lowered = plant_type.lower()
    return any(keyword in lowered for keyword in _BESS_KEYWORDS)


def parse_neso_register_csv(
    raw_csv_bytes: bytes,
    *,
    register: str,
) -> dict[str, NesoProjectRecord]:
    """Parse a raw NESO TEC or Embedded Register CSV into keyed :class:`NesoProjectRecord` rows.

    Phased projects share the same Salesforce ``Project ID`` across Stage 1/2/3 rows while
    carrying distinct ``Project Number`` values (e.g. ``PRO-002752-1``, ``PRO-002752-2``).
    Keying by ``{register}:{project_number}`` prevents phased stages from colliding.

    Args:
        raw_csv_bytes: Raw UTF-8 (optional BOM) bytes downloaded from NESO CKAN.
        register: Logical register tag (``"TEC"`` or ``"EMBEDDED"``).

    Returns:
        Deterministic dictionary mapping ``record_key`` to :class:`NesoProjectRecord`.

    Raises:
        UpstreamFetchError: If the CSV payload is empty or lacks expected header columns.
    """
    text = raw_csv_bytes.decode("utf-8-sig", errors="replace").strip()
    if not text:
        raise UpstreamFetchError(f"Empty NESO {register} CSV payload")

    reader = csv.DictReader(io.StringIO(text))
    fieldnames = set(reader.fieldnames or ())
    if "Project Name" not in fieldnames or "Customer Name" not in fieldnames:
        raise UpstreamFetchError(
            f"Unexpected NESO {register} CSV schema: missing required project columns"
        )

    records: dict[str, NesoProjectRecord] = {}
    for row_index, raw_row in enumerate(reader, start=1):
        project_name = _clean_text(raw_row.get("Project Name"))
        customer_name = _clean_text(raw_row.get("Customer Name")) or "UNKNOWN_CORPORATE_ENTITY"
        if project_name is None:
            continue

        project_id = _clean_text(raw_row.get("Project ID")) or f"ROW-{row_index}"
        stage = _clean_text(raw_row.get("Stage"))
        project_number = _clean_text(raw_row.get("Project Number")) or (
            f"{project_id}-S{stage}" if stage else project_id
        )

        # Guarantee collision-free key even if an upstream release introduces duplicate numbers.
        base_key = f"{register}:{project_number}"
        record_key = base_key
        suffix = 2
        while record_key in records:
            record_key = f"{base_key}#{suffix}"
            suffix += 1

        plant_type = _clean_text(raw_row.get("Plant Type"))
        records[record_key] = NesoProjectRecord(
            record_key=record_key,
            register=register,
            project_id=project_id,
            project_number=project_number,
            project_name=project_name,
            customer_name=customer_name,
            connection_site=_clean_text(raw_row.get("Connection Site")) or "UNKNOWN",
            stage=stage,
            mw_connected=_parse_float(raw_row.get("MW Connected")),
            mw_delta=_parse_float(raw_row.get("MW Increase / Decrease")),
            cumulative_total_mw=_parse_float(raw_row.get("Cumulative Total Capacity (MW)")),
            mw_effective_from=_parse_date_iso(raw_row.get("MW Effective From")),
            project_status=_clean_text(raw_row.get("Project Status")),
            agreement_type=_clean_text(raw_row.get("Agreement Type")),
            host_to=_clean_text(raw_row.get("HOST TO")),
            plant_type=plant_type,
            gate=_clean_text(raw_row.get("Gate")),
            is_bess=_is_bess_plant_type(plant_type),
        )

    if not records:
        raise UpstreamFetchError(f"Zero valid rows parsed from NESO {register} CSV")
    return dict(sorted(records.items()))


def _resolve_ckan_csv_resource(
    package_id: str,
    *,
    json_fetcher: Callable[..., Any],
) -> tuple[str, str | None]:
    """Resolve the active CSV download URL and ``last_modified`` timestamp from NESO CKAN."""
    pkg_url = f"{NESO_CKAN_BASE_URL}/package_show?id={package_id}"
    payload = json_fetcher(pkg_url)
    if not isinstance(payload, Mapping) or payload.get("success") is not True:
        raise UpstreamFetchError(
            f"Malformed CKAN package_show response for NESO package {package_id!r}",
            url=pkg_url,
        )

    result = payload.get("result")
    resources = result.get("resources") if isinstance(result, Mapping) else None
    if not isinstance(resources, list) or not resources:
        raise UpstreamFetchError(
            f"No downloadable CKAN resources found for NESO package {package_id!r}",
            url=pkg_url,
        )

    # Prefer the first CSV-formatted resource; fall back to resources[0] if format is omitted.
    chosen: Mapping[str, Any] | None = None
    for item in resources:
        if isinstance(item, Mapping) and str(item.get("format") or "").upper() == "CSV":
            chosen = item
            break
    if chosen is None and isinstance(resources[0], Mapping):
        chosen = resources[0]

    csv_url = str(chosen.get("url") or "").strip() if chosen is not None else ""
    if not csv_url.startswith("https://"):
        raise UpstreamFetchError(
            f"Invalid CSV resource URL in CKAN package {package_id!r}",
            url=pkg_url,
        )
    last_mod = _clean_text(chosen.get("last_modified")) if chosen is not None else None
    return csv_url, last_mod


def fetch_neso_gb_snapshot(
    *,
    json_fetcher: Callable[..., Any] = fetch_json,
    bytes_fetcher: Callable[..., bytes] = fetch_bytes,
) -> NesoGbSnapshot:
    """Fetch and validate the live GB NESO TEC and Embedded Register CSV snapshots.

    Args:
        json_fetcher: Injectable HTTP JSON fetcher for unit test isolation.
        bytes_fetcher: Injectable HTTP bytes fetcher for unit test isolation.

    Returns:
        Validated :class:`NesoGbSnapshot` ready for bronze archival and delta diffing.

    Raises:
        UpstreamFetchError: If CKAN discovery or CSV downloads fail.
        PiiLeakError: If potential natural-person PII is detected in parsed records.
    """
    tec_url, tec_last_mod = _resolve_ckan_csv_resource(
        NESO_TEC_PACKAGE_ID, json_fetcher=json_fetcher
    )
    emb_url, emb_last_mod = _resolve_ckan_csv_resource(
        NESO_EMBEDDED_PACKAGE_ID, json_fetcher=json_fetcher
    )

    tec_bytes = bytes_fetcher(tec_url)
    emb_bytes = bytes_fetcher(emb_url)

    tec_records = parse_neso_register_csv(tec_bytes, register="TEC")
    emb_records = parse_neso_register_csv(emb_bytes, register="EMBEDDED")

    merged = dict(sorted({**tec_records, **emb_records}.items()))
    # Enforce zero-PII gate on all normalized records before returning.
    assert_zero_pii([rec.to_dict() for rec in merged.values()])

    fetched_at_utc = _utc_now_iso()
    bess_count = sum(1 for rec in merged.values() if rec.is_bess)

    provenance: dict[str, Any] = {
        "source_id": "neso_gb_tec_embedded",
        "dataset_name": "NESO Transmission Entry Capacity (TEC) & Embedded Registers",
        "publisher": NESO_PUBLISHER,
        "source_url": f"{NESO_CKAN_BASE_URL}/package_show?id={NESO_TEC_PACKAGE_ID}",
        "license": LICENSE_NESO_OPEN_DATA,
        "license_url": NESO_LICENSE_URL,
        "fetched_at_utc": fetched_at_utc,
        "attribution_text": NESO_ATTRIBUTION,
    }

    return NesoGbSnapshot(
        fetched_at_utc=fetched_at_utc,
        tec_csv_url=tec_url,
        embedded_csv_url=emb_url,
        tec_last_modified=tec_last_mod,
        embedded_last_modified=emb_last_mod,
        raw_tec_csv_bytes=tec_bytes,
        raw_embedded_csv_bytes=emb_bytes,
        tec_row_count=len(tec_records),
        embedded_row_count=len(emb_records),
        bess_row_count=bess_count,
        records_by_key=merged,
        provenance=provenance,
    )


def _as_record_dict(value: NesoProjectRecord | Mapping[str, Any]) -> dict[str, Any]:
    """Normalize a :class:`NesoProjectRecord` or raw mapping into a plain dictionary."""
    return value.to_dict() if isinstance(value, NesoProjectRecord) else dict(value)


def _date_shift_days(prev_iso: str | None, curr_iso: str | None) -> int | None:
    """Return signed day shift ``(curr - prev)`` when both inputs are valid ISO dates."""
    if not prev_iso or not curr_iso:
        return None
    try:
        return (date.fromisoformat(curr_iso) - date.fromisoformat(prev_iso)).days
    except ValueError:
        return None


def _base_event(
    *,
    event_type: str,
    record_key: str,
    rec: Mapping[str, Any],
    field: str,
    prev_date: str,
    curr_date: str,
    previous_value: Any,
    current_value: Any,
    summary: str,
    delta: float | None = None,
    delta_mw: float | None = None,
    unit: str | None = None,
    shift_days: int | None = None,
) -> dict[str, Any]:
    """Construct one schema-consistent silver delta event for GB NESO queues."""
    event: dict[str, Any] = {
        "event_type": event_type,
        "source": "neso_gb",
        "country": "GB",
        "register": rec.get("register"),
        "record_key": record_key,
        "project_id": rec.get("project_id"),
        "project_number": rec.get("project_number"),
        "project_name": rec.get("project_name"),
        "customer_name": rec.get("customer_name"),
        "connection_site": rec.get("connection_site"),
        "host_to": rec.get("host_to"),
        "plant_type": rec.get("plant_type"),
        "is_bess": bool(rec.get("is_bess")),
        "field": field,
        "prev_date": prev_date,
        "curr_date": curr_date,
        "previous_value": previous_value,
        "current_value": current_value,
        "summary": summary,
    }
    if delta is not None:
        event["delta"] = round(delta, 4)
    if delta_mw is not None:
        event["delta_mw"] = round(delta_mw, 4)
    if unit is not None:
        event["unit"] = unit
    if shift_days is not None:
        event["shift_days"] = shift_days
    return event


def diff_neso_snapshots(
    prev_records: Mapping[str, NesoProjectRecord | Mapping[str, Any]],
    curr_records: Mapping[str, NesoProjectRecord | Mapping[str, Any]],
    *,
    prev_date: str,
    curr_date: str,
) -> list[dict[str, Any]]:
    """Compute deterministic queue transition diffs between two NESO GB snapshots.

    Tracks six high-signal developer & fund events:
    ``NEW_PROJECT``, ``REMOVED_PROJECT``, ``CONNECTION_DATE_SHIFT``, ``GATE_TRANSITION``,
    ``STATUS_TRANSITION``, and ``CAPACITY_CHANGE``.

    Args:
        prev_records: Previous snapshot keyed by ``record_key``.
        curr_records: Current snapshot keyed by ``record_key``.
        prev_date: ISO ``YYYY-MM-DD`` partition date of ``prev_records``.
        curr_date: ISO ``YYYY-MM-DD`` partition date of ``curr_records``.

    Returns:
        Deterministically ordered list of silver delta event dictionaries.
    """
    prev_map = {k: _as_record_dict(v) for k, v in prev_records.items()}
    curr_map = {k: _as_record_dict(v) for k, v in curr_records.items()}

    events: list[dict[str, Any]] = []
    all_keys = sorted(set(prev_map.keys()) | set(curr_map.keys()))

    for key in all_keys:
        prev_rec = prev_map.get(key)
        curr_rec = curr_map.get(key)

        if prev_rec is None and curr_rec is not None:
            mw_val = curr_rec.get("cumulative_total_mw")
            mw_num = float(mw_val) if isinstance(mw_val, (int, float)) else None
            events.append(
                _base_event(
                    event_type="NEW_PROJECT",
                    record_key=key,
                    rec=curr_rec,
                    field="record_key",
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=None,
                    current_value=curr_rec.get("project_status") or "LISTED",
                    delta_mw=mw_num,
                    unit="MW" if mw_num is not None else None,
                    summary=(
                        f"New {curr_rec.get('register')} entry {curr_rec.get('project_name')} "
                        f"at {curr_rec.get('connection_site')} ({mw_num or 0.0:.1f} MW)"
                    ),
                )
            )
            continue

        if curr_rec is None and prev_rec is not None:
            mw_val = prev_rec.get("cumulative_total_mw")
            mw_num = -float(mw_val) if isinstance(mw_val, (int, float)) else None
            events.append(
                _base_event(
                    event_type="REMOVED_PROJECT",
                    record_key=key,
                    rec=prev_rec,
                    field="record_key",
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=prev_rec.get("project_status") or "LISTED",
                    current_value=None,
                    delta_mw=mw_num,
                    unit="MW" if mw_num is not None else None,
                    summary=(
                        f"Removed {prev_rec.get('register')} entry {prev_rec.get('project_name')} "
                        f"at {prev_rec.get('connection_site')}"
                    ),
                )
            )
            continue

        assert prev_rec is not None and curr_rec is not None

        # 1. Connection date slippage / acceleration (MW Effective From)
        prev_eff = prev_rec.get("mw_effective_from")
        curr_eff = curr_rec.get("mw_effective_from")
        if prev_eff != curr_eff:
            days = _date_shift_days(
                prev_eff if isinstance(prev_eff, str) else None,
                curr_eff if isinstance(curr_eff, str) else None,
            )
            events.append(
                _base_event(
                    event_type="CONNECTION_DATE_SHIFT",
                    record_key=key,
                    rec=curr_rec,
                    field="mw_effective_from",
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=prev_eff,
                    current_value=curr_eff,
                    shift_days=days,
                    summary=(
                        f"{curr_rec.get('project_name')} connection date shifted "
                        f"{prev_eff} -> {curr_eff}"
                    ),
                )
            )

        # 2. Connections Reform Gate transition (e.g. None -> 1 -> 2)
        if prev_rec.get("gate") != curr_rec.get("gate"):
            events.append(
                _base_event(
                    event_type="GATE_TRANSITION",
                    record_key=key,
                    rec=curr_rec,
                    field="gate",
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=prev_rec.get("gate"),
                    current_value=curr_rec.get("gate"),
                    summary=(
                        f"{curr_rec.get('project_name')} Gate changed "
                        f"{prev_rec.get('gate')} -> {curr_rec.get('gate')}"
                    ),
                )
            )

        # 3. Project Status transition
        if prev_rec.get("project_status") != curr_rec.get("project_status"):
            events.append(
                _base_event(
                    event_type="STATUS_TRANSITION",
                    record_key=key,
                    rec=curr_rec,
                    field="project_status",
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=prev_rec.get("project_status"),
                    current_value=curr_rec.get("project_status"),
                    summary=(
                        f"{curr_rec.get('project_name')} status changed "
                        f"{prev_rec.get('project_status')} -> {curr_rec.get('project_status')}"
                    ),
                )
            )

        # 4. Capacity changes (cumulative total MW and connected MW)
        for field_name in ("cumulative_total_mw", "mw_connected"):
            p_val = prev_rec.get(field_name)
            c_val = curr_rec.get(field_name)
            p_num = float(p_val) if isinstance(p_val, (int, float)) else None
            c_num = float(c_val) if isinstance(c_val, (int, float)) else None
            if p_num is None and c_num is None:
                continue
            if p_num is not None and c_num is not None and abs(c_num - p_num) < 1e-4:
                continue
            delta_val = (c_num - p_num) if (p_num is not None and c_num is not None) else None
            events.append(
                _base_event(
                    event_type="CAPACITY_CHANGE",
                    record_key=key,
                    rec=curr_rec,
                    field=field_name,
                    prev_date=prev_date,
                    curr_date=curr_date,
                    previous_value=p_num,
                    current_value=c_num,
                    delta=delta_val,
                    delta_mw=delta_val,
                    unit="MW",
                    summary=(
                        f"{curr_rec.get('project_name')} {field_name} changed {p_num} -> {c_num} MW"
                    ),
                )
            )

    return events


__all__ = [
    "NESO_ATTRIBUTION",
    "NESO_CKAN_BASE_URL",
    "NESO_EMBEDDED_PACKAGE_ID",
    "NESO_LICENSE_URL",
    "NESO_PUBLISHER",
    "NESO_TEC_PACKAGE_ID",
    "NesoGbSnapshot",
    "NesoProjectRecord",
    "diff_neso_snapshots",
    "fetch_neso_gb_snapshot",
    "parse_neso_register_csv",
]
