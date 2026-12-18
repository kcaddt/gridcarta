"""German MaStR utility-scale BESS connector with strict zero-PII gate and diff engine."""

from __future__ import annotations

import math
import re
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Final

from .. import LICENSE_DL_DE_BY_2_0, UpstreamFetchError
from ..http_client import fetch_json

MASTR_ENDPOINT_URL: Final[str] = (
    "https://www.marktstammdatenregister.de/MaStR/Einheit/EinheitJson/"
    "GetErweiterteOeffentlicheEinheitStromerzeugung"
)
MASTR_PUBLISHER: Final[str] = "Bundesnetzagentur (Marktstammdatenregister / MaStR)"
MASTR_DATASET_NAME: Final[str] = "MaStR Public Electricity Storage Registry (>= 1 MW)"
MASTR_ATTRIBUTION: Final[str] = (
    "Datenquelle: Bundesnetzagentur | Marktstammdatenregister (MaStR), dl-de/by-2-0"
)

MASTR_STORAGE_ENERGY_CARRIER_ID: Final[int] = 2496
MASTR_STATUS_IN_PLANUNG: Final[int] = 31
MASTR_STATUS_IN_BETRIEB: Final[int] = 35
MASTR_STATUS_VORUEBERGEHEND_STILLGELEGT: Final[int] = 37
MASTR_STATUS_ENDGUELTIG_STILLGELEGT: Final[int] = 38
MASTR_DEFAULT_STATUS_IDS: Final[tuple[int, ...]] = (
    MASTR_STATUS_IN_BETRIEB,
    MASTR_STATUS_IN_PLANUNG,
)
MASTR_NATURAL_PERSON_TYPE_ID: Final[int] = 518
MASTR_DEFAULT_MIN_NET_POWER_KW: Final[float] = 1000.0
MASTR_DEFAULT_PAGE_SIZE: Final[int] = 500

_STATUS_ID_TO_CODE: Final[dict[int, str]] = {
    MASTR_STATUS_IN_PLANUNG: "PLANNED",
    MASTR_STATUS_IN_BETRIEB: "OPERATING",
    MASTR_STATUS_VORUEBERGEHEND_STILLGELEGT: "TEMPORARILY_SHUTDOWN",
    MASTR_STATUS_ENDGUELTIG_STILLGELEGT: "DECOMMISSIONED",
}

_MS_JSON_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^/Date\((-?\d+)(?:[+-]\d{4})?\)/$")
_ISO_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4}-\d{2}-\d{2})")

# Strict zero-PII exclusion patterns covering natural-person markers, civility titles, and emails.
_PII_NATURAL_PERSON_RE: Final[re.Pattern[str]] = re.compile(
    r"nat(?:ü|ue)rliche\s+person",
    re.IGNORECASE,
)
_PII_CIVILITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[\s,(;/])(?:herrn?|frau|dr\.|prof\.|monsieur|madame|mme\.?|mr\.|mrs\.|ms\.)\s+",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class MastrStorageUnit:
    """Normalized corporate utility-scale (>= 1 MW) German storage unit from MaStR."""

    mastr_id: str
    unit_name: str | None
    operator_name: str | None
    operator_mastr_id: str | None
    operator_person_type: int | None
    status_id: int | None
    status_code: str
    status_label_de: str | None
    net_power_kw: float
    net_power_mw: float
    gross_power_kw: float | None
    gross_power_mw: float | None
    usable_energy_kwh: float | None
    usable_energy_mwh: float | None
    storage_technology: str | None
    bundesland: str | None
    landkreis: str | None
    gemeinde: str | None
    ags: str | None
    postal_code: str | None
    lat: float | None
    lon: float | None
    grid_operator_names: str | None
    control_area: str | None
    voltage_level: str | None
    commissioning_date: str | None
    planned_commissioning_date: str | None
    last_updated_date: str | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the corporate storage unit to a JSON-safe dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MastrSnapshot:
    """Daily MaStR utility-scale storage snapshot containing strictly non-PII units."""

    fetched_at_utc: str
    status_ids: tuple[int, ...]
    min_net_power_kw: float
    total_raw_fetched: int
    excluded_pii_count: int
    excluded_non_storage_or_small_count: int
    units_by_id: dict[str, MastrStorageUnit]
    provenance: dict[str, Any]


def contains_personal_pii(text: Any) -> bool:
    """Return True if ``text`` matches natural-person markers, civility titles, or ``@``.

    Args:
        text: Candidate string field (typically operator or unit name).

    Returns:
        ``True`` if personal PII indicators are present, ``False`` otherwise.
    """
    if not isinstance(text, str):
        return False
    stripped = text.strip()
    if not stripped:
        return False
    if "@" in stripped:
        return True
    if _PII_NATURAL_PERSON_RE.search(stripped) is not None:
        return True
    if _PII_CIVILITY_RE.search(stripped) is not None:
        return True
    return False


def is_natural_person_record(raw: Mapping[str, Any]) -> bool:
    """Evaluate the strict MaStR zero-PII gate on a raw API record.

    Rejects any record where ``AnlagenbetreiberPersonenArt == 518`` OR where
    ``AnlagenbetreiberName``, ``AnlagenbetreiberMaskedName``, or ``EinheitName``
    contains ``"natürliche Person"`` or matches personal civility/email patterns
    (``Herr ``, ``Frau ``, ``Dr. ``, ``@``).

    Args:
        raw: Raw unit dictionary returned by the MaStR JSON API.

    Returns:
        ``True`` if the record must be excluded to guarantee zero natural-person PII.
    """
    person_art = raw.get("AnlagenbetreiberPersonenArt")
    if isinstance(person_art, (int, float)) and not isinstance(person_art, bool):
        if int(person_art) == MASTR_NATURAL_PERSON_TYPE_ID:
            return True
    elif str(person_art).strip() == str(MASTR_NATURAL_PERSON_TYPE_ID):
        return True

    for field_name in (
        "AnlagenbetreiberName",
        "AnlagenbetreiberMaskedName",
        "EinheitName",
    ):
        if contains_personal_pii(raw.get(field_name)):
            return True

    return False


def parse_mastr_date(raw_value: Any) -> str | None:
    """Parse a MaStR Microsoft JSON date ``/Date(<epoch_ms>)/`` or ISO date to ``YYYY-MM-DD``.

    Args:
        raw_value: Raw date value from MaStR JSON response.

    Returns:
        UTC ``YYYY-MM-DD`` date string, or ``None`` if absent or invalid.
    """
    if not isinstance(raw_value, str):
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None

    ms_match = _MS_JSON_DATE_RE.match(cleaned)
    if ms_match is not None:
        epoch_ms = int(ms_match.group(1))
        try:
            dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
        return dt.strftime("%Y-%m-%d")

    iso_match = _ISO_DATE_RE.match(cleaned)
    if iso_match is not None:
        return iso_match.group(1)
    return None


def _parse_opt_float(value: Any) -> float | None:
    """Coerce a MaStR numeric field to a finite float or ``None``."""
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


def _parse_opt_int(value: Any) -> int | None:
    """Coerce a MaStR integer enum field to ``int | None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _clean_text(value: Any) -> str | None:
    """Return normalized whitespace-collapsed text or ``None``."""
    if not isinstance(value, str):
        return None
    collapsed = " ".join(value.replace("\u00a0", " ").split())
    return collapsed if collapsed else None


def build_mastr_filter(
    *,
    status_id: int,
    min_net_power_kw: float = MASTR_DEFAULT_MIN_NET_POWER_KW,
    energy_carrier_id: int = MASTR_STORAGE_ENERGY_CARRIER_ID,
) -> str:
    """Build the live-verified MaStR Kendo grid filter expression.

    MaStR's production endpoint requires German column titles (``Betriebs-Status``,
    ``Energieträger``, ``Nettonennleistung der Einheit``) and only accepts strict
    ``~gt~`` on numeric fields (``~gte~`` returns ``Error: true``). Subtracting
    ``0.001`` kW captures units at exactly ``1000.0`` kW, enforced client-side too.

    Args:
        status_id: MaStR operational status ID (``35`` In Betrieb, ``31`` In Planung).
        min_net_power_kw: Inclusive minimum net nominal power in kW (default ``1000.0``).
        energy_carrier_id: MaStR energy carrier ID (``2496`` = Speicher).

    Returns:
        Kendo filter string ready for URL query encoding.
    """
    strict_gt_threshold = f"{max(0.0, min_net_power_kw - 0.001):.3f}"
    return (
        f"Betriebs-Status~eq~'{status_id}'"
        f"~and~Energieträger~eq~'{energy_carrier_id}'"
        f"~and~Nettonennleistung der Einheit~gt~'{strict_gt_threshold}'"
    )


def build_mastr_page_url(
    *,
    status_id: int,
    page: int = 1,
    page_size: int = MASTR_DEFAULT_PAGE_SIZE,
    min_net_power_kw: float = MASTR_DEFAULT_MIN_NET_POWER_KW,
    endpoint_url: str = MASTR_ENDPOINT_URL,
) -> str:
    """Construct a paginated MaStR JSON API request URL."""
    query = urllib.parse.urlencode(
        {
            "page": page,
            "pageSize": page_size,
            "filter": build_mastr_filter(
                status_id=status_id,
                min_net_power_kw=min_net_power_kw,
            ),
        }
    )
    return f"{endpoint_url}?{query}"


def parse_mastr_unit(
    raw: Mapping[str, Any],
    *,
    min_net_power_kw: float = MASTR_DEFAULT_MIN_NET_POWER_KW,
) -> MastrStorageUnit | None:
    """Parse and gate one raw MaStR JSON record into a corporate :class:`MastrStorageUnit`.

    Returns ``None`` if the record fails the zero-PII gate, lacks a ``MaStRNummer``,
    is not storage (``EnergietraegerId != 2496`` when present), or falls below
    ``min_net_power_kw``.

    Args:
        raw: Raw unit dictionary from MaStR ``Data`` array.
        min_net_power_kw: Minimum net nominal electrical power in kW.

    Returns:
        Normalized :class:`MastrStorageUnit`, or ``None`` if filtered out.
    """
    if is_natural_person_record(raw):
        return None

    mastr_id = _clean_text(raw.get("MaStRNummer"))
    if mastr_id is None:
        return None

    carrier_id = _parse_opt_int(raw.get("EnergietraegerId"))
    if carrier_id is not None and carrier_id != MASTR_STORAGE_ENERGY_CARRIER_ID:
        return None

    net_kw = _parse_opt_float(raw.get("Nettonennleistung"))
    if net_kw is None or net_kw < min_net_power_kw:
        return None

    gross_kw = _parse_opt_float(raw.get("Bruttoleistung"))
    energy_kwh = _parse_opt_float(raw.get("NutzbareSpeicherkapazitaet"))
    status_id = _parse_opt_int(raw.get("BetriebsStatusId"))
    status_code = _STATUS_ID_TO_CODE.get(status_id or -1, "UNKNOWN")

    operator_name = _clean_text(raw.get("AnlagenbetreiberName")) or _clean_text(
        raw.get("AnlagenbetreiberMaskedName")
    )

    return MastrStorageUnit(
        mastr_id=mastr_id,
        unit_name=_clean_text(raw.get("EinheitName")),
        operator_name=operator_name,
        operator_mastr_id=_clean_text(raw.get("AnlagenbetreiberMaStRNummer")),
        operator_person_type=_parse_opt_int(raw.get("AnlagenbetreiberPersonenArt")),
        status_id=status_id,
        status_code=status_code,
        status_label_de=_clean_text(raw.get("BetriebsStatusName")),
        net_power_kw=net_kw,
        net_power_mw=round(net_kw / 1000.0, 6),
        gross_power_kw=gross_kw,
        gross_power_mw=(round(gross_kw / 1000.0, 6) if gross_kw is not None else None),
        usable_energy_kwh=energy_kwh,
        usable_energy_mwh=(round(energy_kwh / 1000.0, 6) if energy_kwh is not None else None),
        storage_technology=_clean_text(raw.get("StromspeichertechnologieBezeichnung")),
        bundesland=_clean_text(raw.get("Bundesland")),
        landkreis=_clean_text(raw.get("Landkreis")),
        gemeinde=_clean_text(raw.get("Gemeinde")),
        ags=_clean_text(raw.get("Gemeindeschluessel")),
        postal_code=_clean_text(raw.get("Plz")),
        lat=_parse_opt_float(raw.get("Breitengrad")),
        lon=_parse_opt_float(raw.get("Laengengrad")),
        grid_operator_names=_clean_text(raw.get("NetzbetreiberNamen")),
        control_area=_clean_text(raw.get("Regelzone")),
        voltage_level=_clean_text(raw.get("SpannungsebenenNamen")),
        commissioning_date=parse_mastr_date(raw.get("InbetriebnahmeDatum")),
        planned_commissioning_date=parse_mastr_date(raw.get("GeplantesInbetriebsnahmeDatum")),
        last_updated_date=parse_mastr_date(raw.get("DatumLetzteAktualisierung")),
    )


def fetch_mastr_storage_snapshot(
    *,
    status_ids: Sequence[int] = MASTR_DEFAULT_STATUS_IDS,
    min_net_power_kw: float = MASTR_DEFAULT_MIN_NET_POWER_KW,
    page_size: int = MASTR_DEFAULT_PAGE_SIZE,
    endpoint_url: str = MASTR_ENDPOINT_URL,
    sleep_seconds: float = 0.25,
    max_pages_per_status: int = 100,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> MastrSnapshot:
    """Fetch paginated German utility-scale (>= 1 MW) BESS units from MaStR.

    Applies the strict zero-PII exclusion gate before storing any record in memory so
    natural-person operator names never enter downstream archives or outputs.

    Args:
        status_ids: MaStR operational status IDs to query (default ``(35, 31)`` for
            In Betrieb + In Planung).
        min_net_power_kw: Inclusive utility-scale floor in kW (default ``1000.0``).
        page_size: Number of records requested per MaStR JSON page (default ``500``).
        endpoint_url: MaStR JSON API endpoint URL.
        sleep_seconds: Polite sleep between consecutive page requests.
        max_pages_per_status: Safety cap on pages per status query.
        fetch_json_fn: Injectable JSON fetcher for deterministic unit testing.
        sleep_fn: Injectable sleep function for deterministic unit testing.

    Returns:
        :class:`MastrSnapshot` keyed deterministically by ``MaStRNummer``.

    Raises:
        ValueError: If ``page_size`` or ``max_pages_per_status`` is invalid.
        UpstreamFetchError: If MaStR returns an error envelope or malformed JSON.
    """
    if page_size <= 0:
        raise ValueError("page_size must be strictly positive")
    if max_pages_per_status <= 0:
        raise ValueError("max_pages_per_status must be strictly positive")

    units_by_id: dict[str, MastrStorageUnit] = {}
    total_raw_fetched = 0
    excluded_pii_count = 0
    excluded_other_count = 0
    request_count = 0

    for status_id in status_ids:
        fetched_for_status = 0
        for page in range(1, max_pages_per_status + 1):
            if request_count > 0 and sleep_seconds > 0:
                sleep_fn(sleep_seconds)
            request_count += 1

            url = build_mastr_page_url(
                status_id=status_id,
                page=page,
                page_size=page_size,
                min_net_power_kw=min_net_power_kw,
                endpoint_url=endpoint_url,
            )
            payload = fetch_json_fn(url)
            if not isinstance(payload, Mapping):
                raise UpstreamFetchError(
                    f"Malformed MaStR response for status {status_id} page {page}",
                    url=url,
                )
            if payload.get("Error"):
                raise UpstreamFetchError(
                    f"MaStR API returned an error envelope for status {status_id} page {page}",
                    url=url,
                )

            data_rows = payload.get("Data")
            if not isinstance(data_rows, list):
                raise UpstreamFetchError(
                    f"MaStR response missing 'Data' list for status {status_id} page {page}",
                    url=url,
                )

            total_raw_fetched += len(data_rows)
            fetched_for_status += len(data_rows)

            for raw_row in data_rows:
                if not isinstance(raw_row, Mapping):
                    excluded_other_count += 1
                    continue
                if is_natural_person_record(raw_row):
                    excluded_pii_count += 1
                    continue
                unit = parse_mastr_unit(raw_row, min_net_power_kw=min_net_power_kw)
                if unit is None:
                    excluded_other_count += 1
                    continue
                units_by_id[unit.mastr_id] = unit

            total_reported_raw = payload.get("Total")
            total_reported = (
                int(total_reported_raw)
                if isinstance(total_reported_raw, (int, float))
                and not isinstance(total_reported_raw, bool)
                else None
            )

            if not data_rows or len(data_rows) < page_size:
                break
            if total_reported is not None and fetched_for_status >= total_reported:
                break

    ordered_units = {uid: units_by_id[uid] for uid in sorted(units_by_id.keys())}
    fetched_at_utc = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    provenance: dict[str, Any] = {
        "source_id": "mastr_bess",
        "dataset_name": MASTR_DATASET_NAME,
        "publisher": MASTR_PUBLISHER,
        "source_url": endpoint_url,
        "license": LICENSE_DL_DE_BY_2_0,
        "fetched_at_utc": fetched_at_utc,
        "attribution_text": MASTR_ATTRIBUTION,
    }
    return MastrSnapshot(
        fetched_at_utc=fetched_at_utc,
        status_ids=tuple(status_ids),
        min_net_power_kw=min_net_power_kw,
        total_raw_fetched=total_raw_fetched,
        excluded_pii_count=excluded_pii_count,
        excluded_non_storage_or_small_count=excluded_other_count,
        units_by_id=ordered_units,
        provenance=provenance,
    )


def _read_unit_fields(
    record: MastrStorageUnit | Mapping[str, Any],
) -> tuple[str | None, str | None, str, float | None, float | None]:
    """Extract ``(unit_name, bundesland, status_code, net_power_mw, usable_energy_mwh)``."""
    if isinstance(record, MastrStorageUnit):
        return (
            record.unit_name,
            record.bundesland,
            record.status_code,
            record.net_power_mw,
            record.usable_energy_mwh,
        )

    unit_name = _clean_text(record.get("unit_name") or record.get("EinheitName"))
    bundesland = _clean_text(record.get("bundesland") or record.get("Bundesland"))

    raw_status_code = record.get("status_code")
    if isinstance(raw_status_code, str) and raw_status_code.strip():
        status_code = raw_status_code.strip().upper()
    else:
        status_id = _parse_opt_int(record.get("status_id") or record.get("BetriebsStatusId"))
        status_code = _STATUS_ID_TO_CODE.get(status_id or -1, "UNKNOWN")

    net_mw = _parse_opt_float(record.get("net_power_mw"))
    if net_mw is None:
        net_kw = _parse_opt_float(record.get("net_power_kw") or record.get("Nettonennleistung"))
        net_mw = round(net_kw / 1000.0, 6) if net_kw is not None else None

    energy_mwh = _parse_opt_float(record.get("usable_energy_mwh"))
    if energy_mwh is None:
        energy_kwh = _parse_opt_float(
            record.get("usable_energy_kwh") or record.get("NutzbareSpeicherkapazitaet")
        )
        energy_mwh = round(energy_kwh / 1000.0, 6) if energy_kwh is not None else None

    return unit_name, bundesland, status_code, net_mw, energy_mwh


def diff_mastr_snapshots(
    prev_by_id: Mapping[str, MastrStorageUnit | Mapping[str, Any]],
    curr_by_id: Mapping[str, MastrStorageUnit | Mapping[str, Any]],
    *,
    prev_date: str,
    curr_date: str,
    capacity_epsilon_mw: float = 0.01,
) -> list[dict[str, Any]]:
    """Deterministically diff two MaStR storage snapshots keyed by ``MaStRNummer``.

    Emits sorted delta events:
    - ``NEW_PLANNED_BESS`` when a new planned (status ``PLANNED`` / ``31``) unit appears.
    - ``STATUS_TRANSITION`` when an existing unit changes status (e.g., ``PLANNED`` ->
      ``OPERATING``) or a newly appearing non-planned unit enters the registry.
    - ``CAPACITY_CHANGE`` when ``net_power_mw`` or ``usable_energy_mwh`` changes beyond
      ``capacity_epsilon_mw``.
    - ``UNIT_REMOVED`` when a previously tracked unit disappears from the snapshot.

    Args:
        prev_by_id: Earlier snapshot mapping ``MaStRNummer`` to unit record.
        curr_by_id: Later snapshot mapping ``MaStRNummer`` to unit record.
        prev_date: Date string (``YYYY-MM-DD``) of ``prev_by_id``.
        curr_date: Date string (``YYYY-MM-DD``) of ``curr_by_id``.
        capacity_epsilon_mw: Minimum absolute MW/MWh change required to emit
            ``CAPACITY_CHANGE``.

    Returns:
        Deterministic list of event dictionaries sorted by ``mastr_id``.
    """
    events: list[dict[str, Any]] = []
    all_ids = sorted(set(prev_by_id.keys()) | set(curr_by_id.keys()))

    for mastr_id in all_ids:
        prev_rec = prev_by_id.get(mastr_id)
        curr_rec = curr_by_id.get(mastr_id)

        if prev_rec is None and curr_rec is not None:
            unit_name, bundesland, curr_status, curr_mw, _ = _read_unit_fields(curr_rec)
            if curr_status == "PLANNED":
                events.append(
                    {
                        "event_type": "NEW_PLANNED_BESS",
                        "source": "mastr",
                        "mastr_id": mastr_id,
                        "unit_name": unit_name,
                        "bundesland": bundesland,
                        "field": "status_code",
                        "prev_date": prev_date,
                        "curr_date": curr_date,
                        "previous_value": None,
                        "current_value": curr_status,
                        "delta_mw": curr_mw,
                        "unit": "MW",
                        "summary": (
                            f"New planned BESS {mastr_id} ({curr_mw} MW, "
                            f"{bundesland or 'DE'}) registered in {curr_date} snapshot"
                        ),
                    }
                )
            else:
                events.append(
                    {
                        "event_type": "STATUS_TRANSITION",
                        "source": "mastr",
                        "mastr_id": mastr_id,
                        "unit_name": unit_name,
                        "bundesland": bundesland,
                        "field": "status_code",
                        "prev_date": prev_date,
                        "curr_date": curr_date,
                        "previous_value": None,
                        "current_value": curr_status,
                        "delta_mw": curr_mw,
                        "unit": "MW",
                        "summary": (
                            f"BESS {mastr_id} entered registry with status {curr_status} "
                            f"({curr_mw} MW) on {curr_date}"
                        ),
                    }
                )
            continue

        if prev_rec is not None and curr_rec is None:
            unit_name, bundesland, prev_status, prev_mw, _ = _read_unit_fields(prev_rec)
            events.append(
                {
                    "event_type": "UNIT_REMOVED",
                    "source": "mastr",
                    "mastr_id": mastr_id,
                    "unit_name": unit_name,
                    "bundesland": bundesland,
                    "field": "status_code",
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_status,
                    "current_value": None,
                    "delta_mw": (-prev_mw if prev_mw is not None else None),
                    "unit": "MW",
                    "summary": (
                        f"BESS {mastr_id} ({prev_mw} MW, was {prev_status}) removed "
                        f"in {curr_date} snapshot"
                    ),
                }
            )
            continue

        if prev_rec is None or curr_rec is None:
            continue
        _, _, prev_status, prev_mw, prev_mwh = _read_unit_fields(prev_rec)
        unit_name, bundesland, curr_status, curr_mw, curr_mwh = _read_unit_fields(curr_rec)

        if prev_status != curr_status:
            events.append(
                {
                    "event_type": "STATUS_TRANSITION",
                    "source": "mastr",
                    "mastr_id": mastr_id,
                    "unit_name": unit_name,
                    "bundesland": bundesland,
                    "field": "status_code",
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_status,
                    "current_value": curr_status,
                    "delta_mw": curr_mw,
                    "unit": "MW",
                    "summary": (
                        f"BESS {mastr_id} transitioned {prev_status} -> {curr_status} "
                        f"({prev_date} -> {curr_date})"
                    ),
                }
            )

        for field_name, unit_label, prev_val, curr_val in (
            ("net_power_mw", "MW", prev_mw, curr_mw),
            ("usable_energy_mwh", "MWh", prev_mwh, curr_mwh),
        ):
            if prev_val is None and curr_val is None:
                continue
            if (
                prev_val is not None
                and curr_val is not None
                and abs(curr_val - prev_val) <= capacity_epsilon_mw
            ):
                continue
            delta_val = (
                round(curr_val - prev_val, 4)
                if prev_val is not None and curr_val is not None
                else None
            )
            events.append(
                {
                    "event_type": "CAPACITY_CHANGE",
                    "source": "mastr",
                    "mastr_id": mastr_id,
                    "unit_name": unit_name,
                    "bundesland": bundesland,
                    "field": field_name,
                    "prev_date": prev_date,
                    "curr_date": curr_date,
                    "previous_value": prev_val,
                    "current_value": curr_val,
                    "delta_mw": delta_val if unit_label == "MW" else None,
                    "delta": delta_val,
                    "unit": unit_label,
                    "summary": (
                        f"BESS {mastr_id} {field_name} changed {prev_val} -> {curr_val} "
                        f"{unit_label} ({prev_date} -> {curr_date})"
                    ),
                }
            )

    return events


__all__ = [
    "MASTR_ATTRIBUTION",
    "MASTR_DATASET_NAME",
    "MASTR_DEFAULT_MIN_NET_POWER_KW",
    "MASTR_DEFAULT_PAGE_SIZE",
    "MASTR_DEFAULT_STATUS_IDS",
    "MASTR_ENDPOINT_URL",
    "MASTR_NATURAL_PERSON_TYPE_ID",
    "MASTR_PUBLISHER",
    "MASTR_STATUS_ENDGUELTIG_STILLGELEGT",
    "MASTR_STATUS_IN_BETRIEB",
    "MASTR_STATUS_IN_PLANUNG",
    "MASTR_STATUS_VORUEBERGEHEND_STILLGELEGT",
    "MASTR_STORAGE_ENERGY_CARRIER_ID",
    "MastrSnapshot",
    "MastrStorageUnit",
    "build_mastr_filter",
    "build_mastr_page_url",
    "contains_personal_pii",
    "diff_mastr_snapshots",
    "fetch_mastr_storage_snapshot",
    "is_natural_person_record",
    "parse_mastr_date",
    "parse_mastr_unit",
]
