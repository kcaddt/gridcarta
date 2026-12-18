"""ODRÉ (Open Data Réseaux Énergies) French storage & grid-queue connector."""

from __future__ import annotations

import math
import re
import time
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from .. import LICENSE_ETALAB_V2, UpstreamFetchError
from ..http_client import fetch_json

ODRE_API_BASE_URL: Final[str] = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets"
ODRE_PUBLISHER: Final[str] = "ODRÉ (RTE / Enedis / Open Data Réseaux Énergies)"
ODRE_ATTRIBUTION: Final[str] = (
    "Source: ODRÉ — Registre national des installations de production et de stockage "
    "d'électricité (Licence Ouverte / Etalab v2.0)"
)
ODRE_STORAGE_WHERE_CLAUSE: Final[str] = 'search(filiere,"Stockage")'
ODRE_DEFAULT_PAGE_LIMIT: Final[int] = 100

ODRE_REGISTRE_DEFAULT_DATASETS: Final[tuple[str, ...]] = (
    "registre-national-installation-production-stockage-electricite-agrege-311225",
    "registre-national-installation-production-stockage-electricite-agrege-311224",
)
ODRE_REGISTRE_HISTORICAL_DATASETS: Final[tuple[str, ...]] = (
    "registre-national-installation-production-stockage-electricite-agrege-311223",
    "registre-national-installation-production-stockage-electricite-agrege-311222",
    "registre-national-installation-production-stockage-electricite-agrege-311221",
    "registre-national-installation-production-stockage-electricite-agrege-311220",
    "registre-national-installation-production-stockage-electricite-agrege-311219",
    "registre-national-installation-production-stockage-electricite-agrege-311218",
    "registre-national-installation-production-stockage-electricite-agrege-311217",
)
ODRE_REGISTRE_BACKFILL_DATASETS: Final[tuple[str, ...]] = (
    *ODRE_REGISTRE_DEFAULT_DATASETS,
    *ODRE_REGISTRE_HISTORICAL_DATASETS,
)
ODRE_SUIVI_RACCORDEMENT_DATASET: Final[str] = "suivi-projet-raccordement-enr"

OdreMode = Literal["daily", "v0_90d", "backfill"]

_DATE_DMY_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_DATE_ISO_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_SNAPSHOT_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"-3112(\d{2})$")
_EMAIL_RE: Final[re.Pattern[str]] = re.compile(r"\S+@\S+\.\S+")


@dataclass(frozen=True, slots=True)
class OdreStorageAsset:
    """Normalized French electricity storage installation from ODRÉ national registry."""

    dataset_id: str
    snapshot_year: int | None
    codeeicresourceobject: str | None
    nominstallation: str | None
    postesource: str | None
    technologie: str | None
    puismaxinstallee_kw: float | None
    puismaxinstallee_mw: float | None
    puismaxrac_kw: float | None
    puismaxrac_mw: float | None
    energiestockable_kwh: float | None
    energiestockable_mwh: float | None
    tensionraccordement: str | None
    gestionnaire: str | None
    regime: str | None
    datemiseenservice: str | None
    commune: str | None
    departement: str | None
    region: str | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the normalized storage installation to a JSON-safe dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class OdreRaccordementRecord:
    """Normalized regional renewable queue record from ``suivi-projet-raccordement-enr``."""

    code_insee_region: str | None
    region: str | None
    code_insee_ancienne_region: str | None
    ancienne_region: str | None
    filiere: str | None
    reseau: str | None
    projects_in_development_mw: float | None
    reference_field: str | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the queue record to a JSON-safe dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class OdreStorageBundle:
    """Multi-vintage ODRÉ storage registry and regional EnR queue snapshot."""

    fetched_at_utc: str
    mode: OdreMode
    datasets_fetched: tuple[str, ...]
    assets_by_dataset: dict[str, list[OdreStorageAsset]]
    raw_records_by_dataset: dict[str, list[dict[str, Any]]]
    raccordement_enr: list[OdreRaccordementRecord]
    raw_raccordement_records: list[dict[str, Any]]
    provenance: list[dict[str, Any]]


def normalize_postesource_code(raw_code: Any) -> str | None:
    """Normalize an ODRÉ ``postesource`` identifier for 1:1 joins with Capareseau ``Code``.

    Args:
        raw_code: Raw ``postesource`` field value from ODRÉ.

    Returns:
        Uppercase stripped substation code, or ``None`` if empty or sentinel.
    """
    if not isinstance(raw_code, str):
        return None
    cleaned = raw_code.strip().upper()
    if not cleaned or cleaned in {"-", "N/A", "NA", "NC", "ND", "INCONNU", "NULL"}:
        return None
    return cleaned


def _clean_text(value: Any) -> str | None:
    """Return stripped non-empty string with collapsed whitespace, or ``None``."""
    if not isinstance(value, str):
        return None
    collapsed = " ".join(value.replace("\u00a0", " ").split())
    if not collapsed:
        return None
    # Guard against accidental email leakage inside free-text installation names.
    if _EMAIL_RE.search(collapsed):
        return None
    return collapsed


def _parse_float(value: Any) -> float | None:
    """Parse an ODRÉ numeric field safely into a finite float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        cleaned = value.strip().replace("\u00a0", "").replace(" ", "").replace(",", ".")
        if not cleaned:
            return None
        try:
            num = float(cleaned)
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def _parse_odre_date(raw_iso: Any, raw_dmy: Any) -> str | None:
    """Parse an ODRÉ commissioning date from ISO or ``DD/MM/YYYY`` into ``YYYY-MM-DD``."""
    for candidate in (raw_iso, raw_dmy):
        if not isinstance(candidate, str):
            continue
        cleaned = candidate.strip()
        if not cleaned:
            continue
        iso_match = _DATE_ISO_RE.match(cleaned)
        if iso_match is not None:
            year, month, day = iso_match.groups()
            try:
                datetime(int(year), int(month), int(day))
            except ValueError:
                continue
            return f"{year}-{month}-{day}"
        dmy_match = _DATE_DMY_RE.match(cleaned)
        if dmy_match is not None:
            day, month, year = dmy_match.groups()
            try:
                datetime(int(year), int(month), int(day))
            except ValueError:
                continue
            return f"{year}-{month}-{day}"
    return None


def _extract_snapshot_year(dataset_id: str) -> int | None:
    """Derive 4-digit snapshot year from an ODRÉ dataset ID suffix (e.g. ``-311225``)."""
    match = _SNAPSHOT_SUFFIX_RE.search(dataset_id)
    if match is None:
        return None
    return 2000 + int(match.group(1))


def select_odre_registre_datasets(mode: OdreMode = "daily") -> tuple[str, ...]:
    """Return the ordered ODRÉ storage registry dataset IDs for the selected mode.

    Args:
        mode: ``"daily"`` / ``"v0_90d"`` fetches ``311225`` and ``311224``;
            ``"backfill"`` adds historical vintages ``311223`` through ``311217``.

    Returns:
        Tuple of canonical OpenDataSoft dataset identifiers.

    Raises:
        ValueError: If ``mode`` is unsupported.
    """
    if mode in {"daily", "v0_90d"}:
        return ODRE_REGISTRE_DEFAULT_DATASETS
    if mode == "backfill":
        return ODRE_REGISTRE_BACKFILL_DATASETS
    raise ValueError(f"Unsupported ODRÉ mode: {mode!r}")


def build_odre_records_url(
    dataset_id: str,
    *,
    limit: int = ODRE_DEFAULT_PAGE_LIMIT,
    offset: int = 0,
    where: str | None = None,
    base_url: str = ODRE_API_BASE_URL,
) -> str:
    """Build an OpenDataSoft Explore v2.1 records endpoint URL."""
    cleaned_base = base_url.rstrip("/")
    quoted_ds = urllib.parse.quote(dataset_id, safe="")
    params: dict[str, str | int] = {"limit": limit, "offset": offset}
    if where is not None and where.strip():
        params["where"] = where.strip()
    return f"{cleaned_base}/{quoted_ds}/records?{urllib.parse.urlencode(params)}"


def parse_odre_storage_record(
    raw: Mapping[str, Any],
    *,
    dataset_id: str,
) -> OdreStorageAsset:
    """Parse one ODRÉ national registry record into a typed :class:`OdreStorageAsset`.

    Converts ``puismaxinstallee`` and ``puismaxrac`` from kW to MW and
    ``energiestockable`` from kWh to MWh while preserving raw kW/kWh values.

    Args:
        raw: Single record object from the ODRÉ Explore v2.1 ``results`` array.
        dataset_id: Source dataset identifier (e.g., ``...-311225``).

    Returns:
        Normalized :class:`OdreStorageAsset`.
    """
    puis_inst_kw = _parse_float(raw.get("puismaxinstallee"))
    puis_rac_kw = _parse_float(raw.get("puismaxrac"))
    energy_kwh = _parse_float(raw.get("energiestockable"))

    return OdreStorageAsset(
        dataset_id=dataset_id,
        snapshot_year=_extract_snapshot_year(dataset_id),
        codeeicresourceobject=_clean_text(raw.get("codeeicresourceobject")),
        nominstallation=_clean_text(raw.get("nominstallation")),
        postesource=normalize_postesource_code(raw.get("postesource")),
        technologie=_clean_text(raw.get("technologie")),
        puismaxinstallee_kw=puis_inst_kw,
        puismaxinstallee_mw=(round(puis_inst_kw / 1000.0, 6) if puis_inst_kw is not None else None),
        puismaxrac_kw=puis_rac_kw,
        puismaxrac_mw=(round(puis_rac_kw / 1000.0, 6) if puis_rac_kw is not None else None),
        energiestockable_kwh=energy_kwh,
        energiestockable_mwh=(round(energy_kwh / 1000.0, 6) if energy_kwh is not None else None),
        tensionraccordement=_clean_text(raw.get("tensionraccordement")),
        gestionnaire=_clean_text(raw.get("gestionnaire")),
        regime=_clean_text(raw.get("regime")),
        datemiseenservice=_parse_odre_date(
            raw.get("datemiseenservice_date"),
            raw.get("datemiseenservice"),
        ),
        commune=_clean_text(raw.get("commune")),
        departement=_clean_text(raw.get("departement")),
        region=_clean_text(raw.get("region")),
    )


def parse_odre_raccordement_record(raw: Mapping[str, Any]) -> OdreRaccordementRecord:
    """Parse one record from ODRÉ ``suivi-projet-raccordement-enr``.

    Dynamically locates the dated ``projets_en_developpement_*_mw`` metric column so
    annual ODRÉ column renames do not break parsing.

    Args:
        raw: Single record object from the ODRÉ Explore v2.1 ``results`` array.

    Returns:
        Normalized :class:`OdreRaccordementRecord`.
    """
    dev_mw: float | None = None
    ref_field: str | None = None
    for key in sorted(raw.keys()):
        if key.startswith("projets_en_developpement") and key.endswith("_mw"):
            ref_field = key
            dev_mw = _parse_float(raw.get(key))
            break

    return OdreRaccordementRecord(
        code_insee_region=_clean_text(raw.get("code_insee_region")),
        region=_clean_text(raw.get("region")),
        code_insee_ancienne_region=_clean_text(raw.get("code_insee_ancienne_region")),
        ancienne_region=_clean_text(raw.get("ancienne_region")),
        filiere=_clean_text(raw.get("filiere")),
        reseau=_clean_text(raw.get("reseau")),
        projects_in_development_mw=dev_mw,
        reference_field=ref_field,
    )


def fetch_odre_dataset_records(
    dataset_id: str,
    *,
    where: str | None = None,
    limit: int = ODRE_DEFAULT_PAGE_LIMIT,
    base_url: str = ODRE_API_BASE_URL,
    sleep_seconds: float = 0.2,
    max_pages: int = 100,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    """Paginate politely through an ODRÉ Explore v2.1 dataset records endpoint.

    Args:
        dataset_id: OpenDataSoft dataset slug.
        where: Optional ODSQL ``where`` filter clause.
        limit: Page size per API request (1..100 for OpenDataSoft v2.1).
        base_url: ODRÉ Explore v2.1 datasets base URL.
        sleep_seconds: Polite delay between consecutive page requests.
        max_pages: Hard safety cap on page count to prevent runaway loops.
        fetch_json_fn: Injectable JSON fetcher for unit testing.
        sleep_fn: Injectable sleep function for unit testing.

    Returns:
        List of raw record dictionaries across all fetched pages.

    Raises:
        ValueError: If ``limit`` or ``max_pages`` is non-positive.
        UpstreamFetchError: If a response payload is malformed.
    """
    if limit <= 0 or limit > 100:
        raise ValueError("ODRÉ Explore v2.1 limit must be between 1 and 100")
    if max_pages <= 0:
        raise ValueError("max_pages must be strictly positive")

    records: list[dict[str, Any]] = []
    offset = 0

    for page_idx in range(max_pages):
        if page_idx > 0 and sleep_seconds > 0:
            sleep_fn(sleep_seconds)

        url = build_odre_records_url(
            dataset_id,
            limit=limit,
            offset=offset,
            where=where,
            base_url=base_url,
        )
        payload = fetch_json_fn(url)
        if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
            raise UpstreamFetchError(
                f"Malformed ODRÉ response for dataset {dataset_id} at offset {offset}",
                url=url,
            )

        page_items = [item for item in payload["results"] if isinstance(item, dict)]
        records.extend(page_items)

        total_count_raw = payload.get("total_count")
        total_count = (
            int(total_count_raw)
            if isinstance(total_count_raw, (int, float)) and not isinstance(total_count_raw, bool)
            else None
        )

        if not page_items or len(page_items) < limit:
            break
        offset += len(page_items)
        if total_count is not None and offset >= total_count:
            break

    return records


def fetch_odre_raccordement_enr(
    *,
    limit: int = ODRE_DEFAULT_PAGE_LIMIT,
    base_url: str = ODRE_API_BASE_URL,
    sleep_seconds: float = 0.2,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[OdreRaccordementRecord], list[dict[str, Any]]]:
    """Fetch and parse ODRÉ's regional renewable queue dataset ``suivi-projet-raccordement-enr``.

    Returns:
        Tuple of ``(parsed_records, raw_records)``.
    """
    raw_records = fetch_odre_dataset_records(
        ODRE_SUIVI_RACCORDEMENT_DATASET,
        where=None,
        limit=limit,
        base_url=base_url,
        sleep_seconds=sleep_seconds,
        fetch_json_fn=fetch_json_fn,
        sleep_fn=sleep_fn,
    )
    parsed = [parse_odre_raccordement_record(item) for item in raw_records]
    return parsed, raw_records


def fetch_odre_storage_registry(
    *,
    mode: OdreMode = "daily",
    dataset_ids: Sequence[str] | None = None,
    include_raccordement_enr: bool = True,
    where: str = ODRE_STORAGE_WHERE_CLAUSE,
    limit: int = ODRE_DEFAULT_PAGE_LIMIT,
    base_url: str = ODRE_API_BASE_URL,
    sleep_seconds: float = 0.2,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> OdreStorageBundle:
    """Fetch French storage installations across ODRÉ registry vintages plus EnR queue.

    Args:
        mode: ``"daily"`` / ``"v0_90d"`` (``311225`` + ``311224``) or ``"backfill"``
            (``311225`` down to ``311217``).
        dataset_ids: Optional explicit sequence of registry dataset IDs overriding ``mode``.
        include_raccordement_enr: Also fetch ``suivi-projet-raccordement-enr`` when True.
        where: ODSQL filter applied to storage registry datasets.
        limit: Pagination page size (default ``100``).
        base_url: ODRÉ Explore v2.1 datasets base URL.
        sleep_seconds: Polite pause between consecutive page/dataset requests.
        fetch_json_fn: Injectable JSON fetcher for unit testing.
        sleep_fn: Injectable sleep function for unit testing.

    Returns:
        :class:`OdreStorageBundle` containing parsed assets, raw records, EnR queue,
        and Etalab v2.0 provenance entries.
    """
    target_datasets = (
        tuple(dataset_ids) if dataset_ids is not None else select_odre_registre_datasets(mode)
    )
    fetched_at_utc = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    assets_by_dataset: dict[str, list[OdreStorageAsset]] = {}
    raw_by_dataset: dict[str, list[dict[str, Any]]] = {}
    provenance: list[dict[str, Any]] = []

    for idx, dataset_id in enumerate(target_datasets):
        if idx > 0 and sleep_seconds > 0:
            sleep_fn(sleep_seconds)
        raw_records = fetch_odre_dataset_records(
            dataset_id,
            where=where,
            limit=limit,
            base_url=base_url,
            sleep_seconds=sleep_seconds,
            fetch_json_fn=fetch_json_fn,
            sleep_fn=sleep_fn,
        )
        raw_by_dataset[dataset_id] = raw_records
        assets_by_dataset[dataset_id] = [
            parse_odre_storage_record(rec, dataset_id=dataset_id) for rec in raw_records
        ]
        provenance.append(
            {
                "source_id": f"odre_{dataset_id}",
                "dataset_name": dataset_id,
                "publisher": ODRE_PUBLISHER,
                "source_url": build_odre_records_url(
                    dataset_id,
                    limit=limit,
                    offset=0,
                    where=where,
                    base_url=base_url,
                ),
                "license": LICENSE_ETALAB_V2,
                "fetched_at_utc": fetched_at_utc,
                "attribution_text": ODRE_ATTRIBUTION,
            }
        )

    raccordement_parsed: list[OdreRaccordementRecord] = []
    raccordement_raw: list[dict[str, Any]] = []
    if include_raccordement_enr:
        if target_datasets and sleep_seconds > 0:
            sleep_fn(sleep_seconds)
        raccordement_parsed, raccordement_raw = fetch_odre_raccordement_enr(
            limit=limit,
            base_url=base_url,
            sleep_seconds=sleep_seconds,
            fetch_json_fn=fetch_json_fn,
            sleep_fn=sleep_fn,
        )
        provenance.append(
            {
                "source_id": "odre_suivi_projet_raccordement_enr",
                "dataset_name": ODRE_SUIVI_RACCORDEMENT_DATASET,
                "publisher": ODRE_PUBLISHER,
                "source_url": build_odre_records_url(
                    ODRE_SUIVI_RACCORDEMENT_DATASET,
                    limit=limit,
                    offset=0,
                    base_url=base_url,
                ),
                "license": LICENSE_ETALAB_V2,
                "fetched_at_utc": fetched_at_utc,
                "attribution_text": ODRE_ATTRIBUTION,
            }
        )

    return OdreStorageBundle(
        fetched_at_utc=fetched_at_utc,
        mode=mode,
        datasets_fetched=target_datasets,
        assets_by_dataset=assets_by_dataset,
        raw_records_by_dataset=raw_by_dataset,
        raccordement_enr=raccordement_parsed,
        raw_raccordement_records=raccordement_raw,
        provenance=provenance,
    )


__all__ = [
    "ODRE_API_BASE_URL",
    "ODRE_ATTRIBUTION",
    "ODRE_DEFAULT_PAGE_LIMIT",
    "ODRE_PUBLISHER",
    "ODRE_REGISTRE_BACKFILL_DATASETS",
    "ODRE_REGISTRE_DEFAULT_DATASETS",
    "ODRE_REGISTRE_HISTORICAL_DATASETS",
    "ODRE_STORAGE_WHERE_CLAUSE",
    "ODRE_SUIVI_RACCORDEMENT_DATASET",
    "OdreMode",
    "OdreRaccordementRecord",
    "OdreStorageAsset",
    "OdreStorageBundle",
    "build_odre_records_url",
    "fetch_odre_dataset_records",
    "fetch_odre_raccordement_enr",
    "fetch_odre_storage_registry",
    "normalize_postesource_code",
    "parse_odre_raccordement_record",
    "parse_odre_storage_record",
    "select_odre_registre_datasets",
]
