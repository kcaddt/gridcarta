"""Optional credential-gated adapters for Netztransparenz Redispatch 2.0 and ENTSO-E."""

from __future__ import annotations

import csv
import io
import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from .. import UpstreamFetchError
from ..http_client import fetch_json, fetch_text

ENV_NETZTRANSPARENZ_CLIENT_ID: Final[str] = "GRIDCARTA_NETZTRANSPARENZ_CLIENT_ID"
ENV_NETZTRANSPARENZ_CLIENT_SECRET: Final[str] = "GRIDCARTA_NETZTRANSPARENZ_CLIENT_SECRET"
ENV_ENTSOE_API_TOKEN: Final[str] = "GRIDCARTA_ENTSOE_API_TOKEN"

NETZTRANSPARENZ_TOKEN_URL: Final[str] = "https://identity.netztransparenz.de/users/connect/token"
NETZTRANSPARENZ_DATA_API_BASE: Final[str] = "https://ds.netztransparenz.de/api/v1/data"
NETZTRANSPARENZ_DEFAULT_SCOPE: Final[str] = "ntp.api.read"
NETZTRANSPARENZ_DEFAULT_DATA_TYPE: Final[str] = "Redispatch"

ENTSOE_API_URL: Final[str] = "https://web-api.tp.entsoe.eu/api"
ENTSOE_CONTROL_AREA_DE: Final[str] = "10Y1001A1001A83F"
ENTSOE_CONTROL_AREA_FR: Final[str] = "10YFR-RTE------C"
ENTSOE_DEFAULT_DOCUMENT_TYPE: Final[str] = "A84"

# ENTSO-E Transparency Platform business/process codes for balancing reserves.
ENTSOE_RESERVE_CODES: Final[dict[str, tuple[str, str]]] = {
    "aFRR": ("A96", "A51"),
    "mFRR": ("A97", "A47"),
}

OptionalFeedStatus = Literal["OK", "SKIPPED_NO_CREDENTIALS", "ERROR"]
EntsoeReserveType = Literal["aFRR", "mFRR"]


@dataclass(frozen=True, slots=True)
class OptionalFeedResult:
    """Typed execution envelope for optional credential-gated grid data feeds."""

    source: str
    status: OptionalFeedStatus
    endpoint: str | None = None
    fetched_at_utc: str | None = None
    record_count: int = 0
    payload: Any = None
    message: str = ""
    missing_env_vars: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """Serialize the feed result into a JSON-compatible dictionary."""
        return asdict(self)


def _utc_now_iso() -> str:
    """Return current UTC timestamp formatted as ``YYYY-MM-DDTHH:MM:SSZ``."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _default_utc_window(hours: int = 24) -> tuple[datetime, datetime]:
    """Return a clean UTC ``(start, end)`` window aligned to the top of the current hour."""
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours)
    return start, end


def _format_netztransparenz_utc(dt: datetime) -> str:
    """Format a UTC datetime for Netztransparenz REST path segments."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def _format_entsoe_utc(dt: datetime) -> str:
    """Format a UTC datetime as ENTSO-E ``YYYYMMDDHHMM`` period string."""
    return dt.astimezone(UTC).strftime("%Y%m%d%H%M")


def _parse_netztransparenz_body(raw_text: str) -> tuple[Any, int]:
    """Parse Netztransparenz response text as JSON or semicolon/comma CSV."""
    stripped = raw_text.lstrip("\ufeff").strip()
    if not stripped:
        return [], 0
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise UpstreamFetchError(
                f"Invalid JSON payload from Netztransparenz API: {exc}"
            ) from exc
        if isinstance(parsed, list):
            return parsed, len(parsed)
        if isinstance(parsed, dict):
            rows = parsed.get("data") or parsed.get("items") or parsed.get("results")
            count = len(rows) if isinstance(rows, list) else 1
            return parsed, count
        return parsed, 1

    first_line = stripped.splitlines()[0]
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    reader = csv.DictReader(io.StringIO(stripped), delimiter=delimiter)
    csv_rows = [dict(row) for row in reader]
    return csv_rows, len(csv_rows)


def _strip_xml_ns(tag: str) -> str:
    """Remove any ``{namespace}`` prefix from an XML element tag."""
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def parse_entsoe_balancing_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse ENTSO-E balancing ``TimeSeries`` XML into normalized point dictionaries.

    Handles arbitrary ENTSO-E XML namespaces cleanly using stdlib ``ElementTree``.

    Args:
        xml_text: Raw XML document returned by ``https://web-api.tp.entsoe.eu/api``.

    Returns:
        List of normalized balancing series dictionaries containing ``business_type``,
        ``flow_direction``, ``currency``, ``unit``, ``resolution``, ``start_utc``,
        ``end_utc``, and ``points``.

    Raises:
        UpstreamFetchError: If ``xml_text`` cannot be parsed as valid XML.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise UpstreamFetchError(f"Malformed ENTSO-E XML payload: {exc}") from exc

    parsed_series: list[dict[str, Any]] = []
    for elem in root.iter():
        if _strip_xml_ns(elem.tag) != "TimeSeries":
            continue

        business_type: str | None = None
        flow_direction: str | None = None
        currency: str | None = None
        unit: str | None = None
        periods: list[dict[str, Any]] = []

        for child in elem:
            child_name = _strip_xml_ns(child.tag)
            if child_name == "businessType" and child.text:
                business_type = child.text.strip()
            elif child_name == "flowDirection.direction" and child.text:
                flow_direction = child.text.strip()
            elif child_name == "currency_Unit.name" and child.text:
                currency = child.text.strip()
            elif child_name == "quantity_Measure_Unit.name" and child.text:
                unit = child.text.strip()
            elif child_name == "Period":
                start_utc: str | None = None
                end_utc: str | None = None
                resolution: str | None = None
                points: list[dict[str, Any]] = []
                for p_child in child:
                    p_name = _strip_xml_ns(p_child.tag)
                    if p_name == "timeInterval":
                        for t_child in p_child:
                            t_name = _strip_xml_ns(t_child.tag)
                            if t_name == "start" and t_child.text:
                                start_utc = t_child.text.strip()
                            elif t_name == "end" and t_child.text:
                                end_utc = t_child.text.strip()
                    elif p_name == "resolution" and p_child.text:
                        resolution = p_child.text.strip()
                    elif p_name == "Point":
                        point_data: dict[str, Any] = {}
                        for pt_child in p_child:
                            pt_name = _strip_xml_ns(pt_child.tag)
                            raw_val = pt_child.text.strip() if pt_child.text else ""
                            if not raw_val:
                                continue
                            if pt_name == "position":
                                point_data["position"] = int(raw_val)
                            elif pt_name == "quantity":
                                point_data["quantity"] = float(raw_val)
                            elif pt_name in {
                                "activation_Price.amount",
                                "imbalance_Price.amount",
                                "procurement_Price.amount",
                                "price.amount",
                            }:
                                point_data["price_eur_mwh"] = float(raw_val)
                        if point_data:
                            points.append(point_data)
                periods.append(
                    {
                        "start_utc": start_utc,
                        "end_utc": end_utc,
                        "resolution": resolution,
                        "points": points,
                    }
                )

        parsed_series.append(
            {
                "business_type": business_type,
                "flow_direction": flow_direction,
                "currency": currency,
                "unit": unit,
                "periods": periods,
            }
        )

    return parsed_series


def fetch_netztransparenz_redispatch(
    *,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    data_type: str = NETZTRANSPARENZ_DEFAULT_DATA_TYPE,
    scope: str = NETZTRANSPARENZ_DEFAULT_SCOPE,
    token_url: str = NETZTRANSPARENZ_TOKEN_URL,
    data_api_base: str = NETZTRANSPARENZ_DATA_API_BASE,
    env: Mapping[str, str] | None = None,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    fetch_text_fn: Callable[..., str] = fetch_text,
) -> OptionalFeedResult:
    """Fetch German Redispatch 2.0 data from Netztransparenz via OAuth2 client credentials.

    Returns ``OptionalFeedResult(status="SKIPPED_NO_CREDENTIALS")`` cleanly without
    performing any HTTP requests when ``GRIDCARTA_NETZTRANSPARENZ_CLIENT_ID`` or
    ``GRIDCARTA_NETZTRANSPARENZ_CLIENT_SECRET`` is unset or blank.

    Args:
        start_utc: Inclusive UTC window start (defaults to 24 hours before ``end_utc``).
        end_utc: Exclusive UTC window end (defaults to current top-of-hour UTC).
        data_type: Netztransparenz dataset segment (default ``"Redispatch"``).
        scope: OAuth2 token scope (default ``"ntp.api.read"``).
        token_url: Netztransparenz OAuth2 token endpoint.
        data_api_base: Netztransparenz v1 data API base URL.
        env: Optional environment mapping overriding ``os.environ`` for testing.
        fetch_json_fn: Injectable JSON fetcher used for OAuth2 token exchange.
        fetch_text_fn: Injectable text fetcher used for the Redispatch data GET call.

    Returns:
        Typed :class:`OptionalFeedResult`.
    """
    source_name = "netztransparenz_redispatch"
    env_map = os.environ if env is None else env
    client_id = env_map.get(ENV_NETZTRANSPARENZ_CLIENT_ID, "").strip()
    client_secret = env_map.get(ENV_NETZTRANSPARENZ_CLIENT_SECRET, "").strip()

    missing: list[str] = []
    if not client_id:
        missing.append(ENV_NETZTRANSPARENZ_CLIENT_ID)
    if not client_secret:
        missing.append(ENV_NETZTRANSPARENZ_CLIENT_SECRET)
    if missing:
        return OptionalFeedResult(
            source=source_name,
            status="SKIPPED_NO_CREDENTIALS",
            message=(
                "Netztransparenz Redispatch 2.0 feed skipped: missing credentials "
                f"({', '.join(missing)})"
            ),
            missing_env_vars=tuple(missing),
        )

    default_start, default_end = _default_utc_window(hours=24)
    win_start = start_utc if start_utc is not None else default_start
    win_end = end_utc if end_utc is not None else default_end

    form_body = urllib.parse.urlencode(
        {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
        }
    ).encode("utf-8")
    token_payload = fetch_json_fn(
        token_url,
        method="POST",
        data=form_body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    if not isinstance(token_payload, Mapping) or not isinstance(
        token_payload.get("access_token"), str
    ):
        raise UpstreamFetchError(
            "Netztransparenz OAuth2 response missing access_token",
            url=token_url,
        )
    access_token = token_payload["access_token"].strip()
    if not access_token:
        raise UpstreamFetchError(
            "Netztransparenz OAuth2 response returned an empty access_token",
            url=token_url,
        )

    quoted_type = urllib.parse.quote(data_type.strip(), safe="")
    start_seg = urllib.parse.quote(_format_netztransparenz_utc(win_start), safe="")
    end_seg = urllib.parse.quote(_format_netztransparenz_utc(win_end), safe="")
    endpoint = f"{data_api_base.rstrip('/')}/{quoted_type}/{start_seg}/{end_seg}"

    raw_text = fetch_text_fn(
        endpoint,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/csv;q=0.9",
        },
    )
    parsed_payload, record_count = _parse_netztransparenz_body(raw_text)
    return OptionalFeedResult(
        source=source_name,
        status="OK",
        endpoint=endpoint,
        fetched_at_utc=_utc_now_iso(),
        record_count=record_count,
        payload=parsed_payload,
        message=f"Fetched {record_count} Netztransparenz {data_type} record(s)",
    )


def fetch_entsoe_balancing(
    *,
    reserve_type: EntsoeReserveType = "aFRR",
    control_area_domain: str = ENTSOE_CONTROL_AREA_DE,
    document_type: str = ENTSOE_DEFAULT_DOCUMENT_TYPE,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    api_url: str = ENTSOE_API_URL,
    env: Mapping[str, str] | None = None,
    fetch_text_fn: Callable[..., str] = fetch_text,
) -> OptionalFeedResult:
    """Fetch ENTSO-E Transparency Platform ``aFRR`` or ``mFRR`` balancing XML data.

    Returns ``OptionalFeedResult(status="SKIPPED_NO_CREDENTIALS")`` cleanly without
    making any network call when ``GRIDCARTA_ENTSOE_API_TOKEN`` is unset or blank.

    Args:
        reserve_type: Balancing reserve product (``"aFRR"`` or ``"mFRR"``).
        control_area_domain: ENTSO-E EIC control area domain (default Germany).
        document_type: ENTSO-E document type code (default ``"A84"`` activated balancing).
        start_utc: Inclusive UTC window start (defaults to 24 hours before ``end_utc``).
        end_utc: Exclusive UTC window end (defaults to current top-of-hour UTC).
        api_url: ENTSO-E REST API endpoint URL.
        env: Optional environment mapping overriding ``os.environ`` for testing.
        fetch_text_fn: Injectable text fetcher for deterministic unit testing.

    Returns:
        Typed :class:`OptionalFeedResult` with redacted ``endpoint`` (token stripped).

    Raises:
        ValueError: If ``reserve_type`` is not ``"aFRR"`` or ``"mFRR"``.
        UpstreamFetchError: If the HTTP request or XML decoding fails.
    """
    if reserve_type not in ENTSOE_RESERVE_CODES:
        raise ValueError(f"Unsupported ENTSO-E reserve_type: {reserve_type!r}")

    source_name = f"entsoe_{reserve_type.lower()}"
    env_map = os.environ if env is None else env
    api_token = env_map.get(ENV_ENTSOE_API_TOKEN, "").strip()
    if not api_token:
        return OptionalFeedResult(
            source=source_name,
            status="SKIPPED_NO_CREDENTIALS",
            message=(
                f"ENTSO-E {reserve_type} balancing feed skipped: missing {ENV_ENTSOE_API_TOKEN}"
            ),
            missing_env_vars=(ENV_ENTSOE_API_TOKEN,),
        )

    default_start, default_end = _default_utc_window(hours=24)
    win_start = start_utc if start_utc is not None else default_start
    win_end = end_utc if end_utc is not None else default_end
    business_type, process_type = ENTSOE_RESERVE_CODES[reserve_type]

    base_params: dict[str, str] = {
        "documentType": document_type,
        "processType": process_type,
        "businessType": business_type,
        "controlArea_Domain": control_area_domain,
        "periodStart": _format_entsoe_utc(win_start),
        "periodEnd": _format_entsoe_utc(win_end),
    }
    request_params = {"securityToken": api_token, **base_params}
    request_url = f"{api_url}?{urllib.parse.urlencode(request_params)}"
    redacted_query = urllib.parse.urlencode({"securityToken": "***", **base_params})
    redacted_endpoint = f"{api_url}?{redacted_query}"

    xml_text = fetch_text_fn(
        request_url,
        headers={"Accept": "application/xml, text/xml;q=0.9"},
    )
    series = parse_entsoe_balancing_xml(xml_text)
    total_points = sum(
        len(period.get("points", [])) for item in series for period in item.get("periods", [])
    )
    return OptionalFeedResult(
        source=source_name,
        status="OK",
        endpoint=redacted_endpoint,
        fetched_at_utc=_utc_now_iso(),
        record_count=total_points,
        payload=series,
        message=(
            f"Fetched {len(series)} ENTSO-E {reserve_type} TimeSeries ({total_points} point(s))"
        ),
    )


def fetch_all_optional_feeds(
    *,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
    env: Mapping[str, str] | None = None,
    fetch_json_fn: Callable[..., Any] = fetch_json,
    fetch_text_fn: Callable[..., str] = fetch_text,
) -> dict[str, OptionalFeedResult]:
    """Run Netztransparenz Redispatch 2.0 and ENTSO-E ``aFRR``/``mFRR`` adapters.

    Returns a dictionary keyed by feed source name; feeds without credentials return
    ``status="SKIPPED_NO_CREDENTIALS"`` without raising.
    """
    return {
        "netztransparenz_redispatch": fetch_netztransparenz_redispatch(
            start_utc=start_utc,
            end_utc=end_utc,
            env=env,
            fetch_json_fn=fetch_json_fn,
            fetch_text_fn=fetch_text_fn,
        ),
        "entsoe_afrr": fetch_entsoe_balancing(
            reserve_type="aFRR",
            start_utc=start_utc,
            end_utc=end_utc,
            env=env,
            fetch_text_fn=fetch_text_fn,
        ),
        "entsoe_mfrr": fetch_entsoe_balancing(
            reserve_type="mFRR",
            start_utc=start_utc,
            end_utc=end_utc,
            env=env,
            fetch_text_fn=fetch_text_fn,
        ),
    }


__all__ = [
    "ENTSOE_API_URL",
    "ENTSOE_CONTROL_AREA_DE",
    "ENTSOE_CONTROL_AREA_FR",
    "ENTSOE_DEFAULT_DOCUMENT_TYPE",
    "ENTSOE_RESERVE_CODES",
    "ENV_ENTSOE_API_TOKEN",
    "ENV_NETZTRANSPARENZ_CLIENT_ID",
    "ENV_NETZTRANSPARENZ_CLIENT_SECRET",
    "NETZTRANSPARENZ_DATA_API_BASE",
    "NETZTRANSPARENZ_DEFAULT_DATA_TYPE",
    "NETZTRANSPARENZ_DEFAULT_SCOPE",
    "NETZTRANSPARENZ_TOKEN_URL",
    "EntsoeReserveType",
    "OptionalFeedResult",
    "OptionalFeedStatus",
    "fetch_all_optional_feeds",
    "fetch_entsoe_balancing",
    "fetch_netztransparenz_redispatch",
    "parse_entsoe_balancing_xml",
]
