"""Mocked unit tests for all GridCarta V0 upstream source connectors."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from gridcarta_v0 import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    LICENSE_ETALAB_V2,
    UpstreamFetchError,
)
from gridcarta_v0.sources.capareseau import (
    CORSICA_REGION_ID,
    CapareseauSubstation,
    diff_capareseau_snapshots,
    discover_region_media,
    fetch_capareseau_snapshot,
    merge_capareseau_csv_and_regions,
    parse_capareseau_csv,
    parse_capareseau_date,
    parse_capareseau_region_json,
    parse_french_float,
)
from gridcarta_v0.sources.mastr import (
    MASTR_DEFAULT_STATUS_IDS,
    MASTR_STATUS_IN_BETRIEB,
    MASTR_STATUS_IN_PLANUNG,
    build_mastr_filter,
    contains_personal_pii,
    diff_mastr_snapshots,
    fetch_mastr_storage_snapshot,
    is_natural_person_record,
    parse_mastr_date,
    parse_mastr_unit,
)
from gridcarta_v0.sources.odre import (
    ODRE_REGISTRE_BACKFILL_DATASETS,
    ODRE_REGISTRE_DEFAULT_DATASETS,
    ODRE_STORAGE_WHERE_CLAUSE,
    ODRE_SUIVI_RACCORDEMENT_DATASET,
    fetch_odre_dataset_records,
    fetch_odre_storage_registry,
    normalize_postesource_code,
    parse_odre_raccordement_record,
    parse_odre_storage_record,
    select_odre_registre_datasets,
)
from gridcarta_v0.sources.optional_feeds import (
    ENV_ENTSOE_API_TOKEN,
    ENV_NETZTRANSPARENZ_CLIENT_ID,
    ENV_NETZTRANSPARENZ_CLIENT_SECRET,
    fetch_all_optional_feeds,
    fetch_entsoe_balancing,
    fetch_netztransparenz_redispatch,
    parse_entsoe_balancing_xml,
)
from gridcarta_v0.sources.smard import (
    DEFAULT_SMARD_FILTER_IDS,
    SMARD_ATTRIBUTION,
    align_smard_series_by_timestamp,
    fetch_smard_bundle,
    fetch_smard_filter,
    merge_smard_chunks,
    parse_smard_chunk_series,
    select_smard_chunk_timestamps,
    utc_ms_to_iso,
)


@pytest.fixture(autouse=True)
def _block_live_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero live network requests can ever occur during unit tests."""

    def _forbid_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Live network calls via urllib.request.urlopen are forbidden in tests")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_urlopen)


# ---------------------------------------------------------------------------
# Capareseau tests
# ---------------------------------------------------------------------------


def test_parse_french_float_handles_commas_spaces_units_and_empties() -> None:
    assert parse_french_float("82,22") == pytest.approx(82.22)
    assert parse_french_float("1\u202f234,5") == pytest.approx(1234.5)
    assert parse_french_float("1 050,25 MW") == pytest.approx(1050.25)
    assert parse_french_float("100 %") == pytest.approx(100.0)
    assert parse_french_float("0%") == pytest.approx(0.0)
    assert parse_french_float("1.88  k€/MW") == pytest.approx(1.88)
    assert parse_french_float(42) == pytest.approx(42.0)
    assert parse_french_float("") is None
    assert parse_french_float("   ") is None
    assert parse_french_float("N/A") is None
    assert parse_french_float("OUI") is None
    assert parse_french_float(float("nan")) is None
    assert parse_french_float(True) is None


def test_parse_capareseau_date_handles_dmy_iso_and_invalid() -> None:
    assert parse_capareseau_date("29/04/2026") == "2026-04-29"
    assert parse_capareseau_date(r"29\/04\/2026") == "2026-04-29"
    assert parse_capareseau_date("2026-12-18") == "2026-12-18"
    assert parse_capareseau_date("31/02/2026") is None
    assert parse_capareseau_date("") is None
    assert parse_capareseau_date(None) is None


def test_discover_region_media_metropolitan_and_corsica() -> None:
    metro_html = """
    <html>
      <a id="autocompleteDownload" title="France entière"
         href="/medias/3FA40F56-1695-1B57-4F72-FFC502D0E0F7"></a>
      <script>
        window.posts_key = '0CEB0643-0D7F-23C9-874F-DC532AEA35B5';
        window.regionPostUrl = '/medias/0CEB0643-0D7F-23C9-874F-DC532AEA35B5';
      </script>
    </html>
    """
    metro = discover_region_media("11", metro_html)
    assert metro.national_csv_uuid == "3FA40F56-1695-1B57-4F72-FFC502D0E0F7"
    assert (
        metro.national_csv_url
        == "https://www.capareseau.fr/medias/3FA40F56-1695-1B57-4F72-FFC502D0E0F7"
    )
    assert metro.regional_json_uuid == "0CEB0643-0D7F-23C9-874F-DC532AEA35B5"
    assert (
        metro.regional_json_url
        == "https://www.capareseau.fr/medias/0CEB0643-0D7F-23C9-874F-DC532AEA35B5"
    )

    corsica_html = """
    <html>
      <a href="/medias/3FA40F56-1695-1B57-4F72-FFC502D0E0F7" id="autocompleteDownload"></a>
    </html>
    """
    corsica = discover_region_media(CORSICA_REGION_ID, corsica_html)
    assert corsica.national_csv_uuid == "3FA40F56-1695-1B57-4F72-FFC502D0E0F7"
    assert corsica.regional_json_uuid is None
    assert corsica.regional_json_url is None


def test_parse_capareseau_csv_skips_subtitle_row_and_parses_french_values() -> None:
    csv_text = (
        "Code;Nom;S3REnR;TXA;INFO_TX;INFO_ESS3R;INFO_NA;INFO_CR;INFO_TRF;INFO_QP;"
        "INFO_FAS3R;RTE_CDR;RTE_TVX;RTE_ESS3R;RTE_FAS3R;GRD1_FAS3R;GRD1_CDR;"
        "GRD1_ESS3R;GRD1_PTRE;GRD1_TRE;GRD1_TVX;GRD2_FAS3R;GRD2_CDR;GRD2_ESS3R;"
        "GRD2_PTRE;GRD2_TRE;GRD2_TVX;GRDHTB_TVX;GRDHTB_ESS3R;GRDHTB_FAS3R;GRDHTB_CDR\n"
        "Code;Nom;S3REnR;Taux d'affectation;Taux de remplissage;En service;A affecter;"
        "Reservee;Modifiee;Quote-Part;File d'attente;CDR RTE;Travaux RTE;ES RTE;FA RTE;"
        "FA GRD1;CDR GRD1;ES GRD1;PTRE;TRE;TVX GRD1;FA2;CDR2;ES2;P2;T2;TVX2;TVXH;ESH;FAH;CDRH\n"
        " aveli ;AVELIN;HAUTS-DE-FRANCE;92,5%;92,5 %;120,5;15,25;180;OUI;82,22;"
        "44,25;10,5;Création travée 225 kV;80;30;14,25;4,75;40,5;120;3;"
        "Ajout transfo 40 MVA;;;;;;;;;;\n"
        "BELLO;BELLOY;ILE-DE-FRANCE;100%;100;0;0;0,024;;1.88;0;0;;0;0;0;0;0;;;;;;;;;;;;;\n"
    )
    parsed = parse_capareseau_csv(csv_text.encode("utf-8-sig"))
    assert list(parsed.keys()) == ["AVELI", "BELLO"]

    aveli = parsed["AVELI"]
    assert aveli.name == "AVELIN"
    assert aveli.s3renr_zone == "HAUTS-DE-FRANCE"
    assert aveli.txa_pct == pytest.approx(92.5)
    assert aveli.info_tx_pct == pytest.approx(92.5)
    assert aveli.info_na_mw == pytest.approx(15.25)
    assert aveli.info_cr_mw == pytest.approx(180.0)
    assert aveli.info_qp_keur_mw == pytest.approx(82.22)
    assert aveli.info_fas3r_mw == pytest.approx(44.25)
    assert aveli.rte_cdr_mw == pytest.approx(10.5)
    assert aveli.grd1_cdr_mw == pytest.approx(4.75)
    assert aveli.rte_tvx == "Création travée 225 kV"
    assert aveli.grd1_tvx == "Ajout transfo 40 MVA"
    assert aveli.info_trf == "OUI"


def test_parse_region_json_and_merge_prefers_csv_utf8_works() -> None:
    csv_bytes = (
        "Code;Nom;S3REnR;TXA;INFO_TX;INFO_ESS3R;INFO_NA;INFO_CR;INFO_TRF;INFO_QP;"
        "INFO_FAS3R;RTE_CDR;RTE_TVX;RTE_ESS3R;RTE_FAS3R;GRD1_FAS3R;GRD1_CDR;"
        "GRD1_ESS3R;GRD1_PTRE;GRD1_TRE;GRD1_TVX;GRD2_FAS3R;GRD2_CDR;GRD2_ESS3R;"
        "GRD2_PTRE;GRD2_TRE;GRD2_TVX;GRDHTB_TVX;GRDHTB_ESS3R;GRDHTB_FAS3R;GRDHTB_CDR\n"
        "BELLO;BELLOY;ILE-DE-FRANCE;100%;100;0;0;0.024;OUI;1.88;0;0;"
        "Création poste;0;0;0;0;0;;;;;;;;;;;;;\n"
    ).encode("utf-8-sig")
    region_payload = [
        {
            "code": "bello",
            "name": "BELLOY",
            "territory_name": "Île-de-France",
            "X": 2.371338,
            "Y": 49.083393,
            "X_l93": 654074,
            "Y_l93": 6887244,
            "updated": "29/04/2026",
            "htb_type": "HTA",
            "u_max": 6,
            "grd1": {"asset": "abc", "name": "Enedis"},
            "grd2": {"asset": None, "name": None},
            "grdHTB": {"asset": "def", "name": "RTE"},
            "region_avg_info_tx": 79.17,
            "values": {
                "INFO_QP": "1.88  k€/MW",
                "INFO_TX": "100 %",
                "INFO_NA": "0",
                "RTE_TVX": "Cr,ation poste",
            },
        }
    ]
    csv_map = parse_capareseau_csv(csv_bytes)
    reg_map = parse_capareseau_region_json(region_payload, region_id="11")
    merged = merge_capareseau_csv_and_regions(csv_map, reg_map)

    bello = merged["BELLO"]
    assert bello.lat == pytest.approx(49.083393)
    assert bello.lon == pytest.approx(2.371338)
    assert bello.x_l93 == pytest.approx(654074.0)
    assert bello.y_l93 == pytest.approx(6887244.0)
    assert bello.updated_date == "2026-04-29"
    assert bello.htb_type == "HTA"
    assert bello.grd1_name == "Enedis"
    assert bello.grdhtb_name == "RTE"
    # CSV UTF-8 works note takes precedence over mojibake JSON value.
    assert bello.rte_tvx == "Création poste"


def test_fetch_capareseau_snapshot_downloads_csv_once_and_handles_corsica_gracefully() -> None:
    csv_uuid = "3FA40F56-1695-1B57-4F72-FFC502D0E0F7"
    r11_uuid = "0CEB0643-0D7F-23C9-874F-DC532AEA35B5"
    csv_payload = (
        "Code;Nom;S3REnR;TXA;INFO_TX;INFO_ESS3R;INFO_NA;INFO_CR;INFO_TRF;INFO_QP;"
        "INFO_FAS3R;RTE_CDR;RTE_TVX;RTE_ESS3R;RTE_FAS3R;GRD1_FAS3R;GRD1_CDR;"
        "GRD1_ESS3R;GRD1_PTRE;GRD1_TRE;GRD1_TVX;GRD2_FAS3R;GRD2_CDR;GRD2_ESS3R;"
        "GRD2_PTRE;GRD2_TRE;GRD2_TVX;GRDHTB_TVX;GRDHTB_ESS3R;GRDHTB_FAS3R;GRDHTB_CDR\n"
        "BELLO;BELLOY;ILE-DE-FRANCE;100%;100;0;12,5;50;;45,0;5;12,5;;0;0;5;0;0;;;;;;;;;;;;;\n"
    ).encode("utf-8-sig")

    text_calls: list[str] = []
    bytes_calls: list[str] = []
    json_calls: list[str] = []
    sleeps: list[float] = []

    def fake_fetch_text(url: str, **_: Any) -> str:
        text_calls.append(url)
        if url.endswith("/region/94"):
            raise UpstreamFetchError("HTTP 404", url=url, status_code=404)
        return (
            f'<a id="autocompleteDownload" href="/medias/{csv_uuid}"></a>'
            f"<script>window.regionPostUrl = '/medias/{r11_uuid}';</script>"
        )

    def fake_fetch_bytes(url: str, **_: Any) -> bytes:
        bytes_calls.append(url)
        return csv_payload

    def fake_fetch_json(url: str, **_: Any) -> Any:
        json_calls.append(url)
        return [
            {
                "code": "BELLO",
                "name": "BELLOY",
                "territory_name": "Île-de-France",
                "X": 2.37,
                "Y": 49.08,
                "updated": "18/12/2026",
                "htb_type": "HTA",
                "grd1": {"name": "Enedis"},
                "values": {},
            }
        ]

    snapshot = fetch_capareseau_snapshot(
        region_ids=("11", "94"),
        sleep_seconds=0.05,
        fetch_text_fn=fake_fetch_text,
        fetch_bytes_fn=fake_fetch_bytes,
        fetch_json_fn=fake_fetch_json,
        sleep_fn=sleeps.append,
    )

    assert len(bytes_calls) == 1
    assert len(json_calls) == 1
    assert len(text_calls) == 2
    assert len(sleeps) >= 2
    assert "BELLO" in snapshot.substations_by_code
    assert snapshot.substations_by_code["BELLO"].lat == pytest.approx(49.08)
    assert snapshot.provenance["license"] == LICENSE_CAPARESEAU_PUBLIC_REUSE


def test_diff_capareseau_snapshots_emits_all_seven_event_types() -> None:
    prev_csv = (
        "Code;Nom;S3REnR;TXA;INFO_TX;INFO_ESS3R;INFO_NA;INFO_CR;INFO_TRF;INFO_QP;"
        "INFO_FAS3R;RTE_CDR;RTE_TVX;RTE_ESS3R;RTE_FAS3R;GRD1_FAS3R;GRD1_CDR;"
        "GRD1_ESS3R;GRD1_PTRE;GRD1_TRE;GRD1_TVX;GRD2_FAS3R;GRD2_CDR;GRD2_ESS3R;"
        "GRD2_PTRE;GRD2_TRE;GRD2_TVX;GRDHTB_TVX;GRDHTB_ESS3R;GRDHTB_FAS3R;GRDHTB_CDR\n"
        "AVELI;AVELIN;HDF;80%;80;50;20;100;;75,0;10;15;Travaux A;40;6;4;5;10;;;GRD A;;;;;;;;;;\n"
        "OLD01;OLD;BRE;50%;50;10;10;20;;60,0;0;10;;10;0;0;0;0;;;;;;;;;;;;;\n"
    )
    curr_csv = (
        "Code;Nom;S3REnR;TXA;INFO_TX;INFO_ESS3R;INFO_NA;INFO_CR;INFO_TRF;INFO_QP;"
        "INFO_FAS3R;RTE_CDR;RTE_TVX;RTE_ESS3R;RTE_FAS3R;GRD1_FAS3R;GRD1_CDR;"
        "GRD1_ESS3R;GRD1_PTRE;GRD1_TRE;GRD1_TVX;GRD2_FAS3R;GRD2_CDR;GRD2_ESS3R;"
        "GRD2_PTRE;GRD2_TRE;GRD2_TVX;GRDHTB_TVX;GRDHTB_ESS3R;GRDHTB_FAS3R;GRDHTB_CDR\n"
        "AVELI;AVELIN;HDF;90%;90;50;12;100;;82,5;25;8;Travaux B;40;18;7;3;10;;;GRD B;;;;;;;;;;\n"
        "NEW01;NEW;OCC;10%;10;5;45;50;;55,0;0;45;;5;0;0;0;0;;;;;;;;;;;;;\n"
    )
    prev_map = parse_capareseau_csv(prev_csv)
    curr_map = parse_capareseau_csv(curr_csv)

    events = diff_capareseau_snapshots(
        prev_map,
        curr_map,
        prev_date="2026-12-17",
        curr_date="2026-12-18",
    )
    by_pair = {(e["code"], e["field"]): e for e in events}

    assert by_pair[("AVELI", "INFO_NA")]["event_type"] == "HEADROOM_CHANGE"
    assert by_pair[("AVELI", "INFO_NA")]["delta"] == pytest.approx(-8.0)
    assert by_pair[("AVELI", "RTE_CDR")]["event_type"] == "HEADROOM_CHANGE"
    assert by_pair[("AVELI", "GRD1_CDR")]["event_type"] == "HEADROOM_CHANGE"

    assert by_pair[("AVELI", "INFO_FAS3R")]["event_type"] == "QUEUE_CHANGE"
    assert by_pair[("AVELI", "RTE_FAS3R")]["event_type"] == "QUEUE_CHANGE"
    assert by_pair[("AVELI", "GRD1_FAS3R")]["event_type"] == "QUEUE_CHANGE"

    assert by_pair[("AVELI", "INFO_TX")]["event_type"] == "FILL_RATE_CHANGE"
    assert by_pair[("AVELI", "INFO_QP")]["event_type"] == "QUOTE_PART_CHANGE"
    assert by_pair[("AVELI", "RTE_TVX")]["event_type"] == "WORKS_UPDATED"
    assert by_pair[("AVELI", "GRD1_TVX")]["event_type"] == "WORKS_UPDATED"

    assert by_pair[("NEW01", "SUBSTATION")]["event_type"] == "SUBSTATION_ADDED"
    assert by_pair[("OLD01", "SUBSTATION")]["event_type"] == "SUBSTATION_REMOVED"

    # Dict inputs loaded from archived JSON produce identical events.
    dict_events = diff_capareseau_snapshots(
        {k: v.to_dict() for k, v in prev_map.items()},
        {k: v.to_dict() for k, v in curr_map.items()},
        prev_date="2026-12-17",
        curr_date="2026-12-18",
    )
    assert dict_events == events
    assert isinstance(prev_map["AVELI"], CapareseauSubstation)


# ---------------------------------------------------------------------------
# SMARD tests
# ---------------------------------------------------------------------------


def test_select_smard_chunk_timestamps_modes() -> None:
    week_ms = 7 * 24 * 60 * 60 * 1000
    base_2021 = int(datetime(2021, 11, 1, tzinfo=UTC).timestamp() * 1000)
    # 30 weekly timestamps spanning late 2021 into mid-2022.
    timestamps = [base_2021 + i * week_ms for i in range(30)]

    assert len(select_smard_chunk_timestamps(timestamps, mode="daily")) == 2
    assert select_smard_chunk_timestamps(timestamps, mode="daily") == timestamps[-2:]

    v0_90d = select_smard_chunk_timestamps(timestamps, mode="v0_90d")
    assert len(v0_90d) == 15
    assert v0_90d == timestamps[-15:]

    backfill = select_smard_chunk_timestamps(timestamps, mode="backfill", start_year=2022)
    jan_2022_ms = int(datetime(2022, 1, 1, tzinfo=UTC).timestamp() * 1000)
    assert all(ts >= jan_2022_ms - week_ms for ts in backfill)
    assert backfill[0] <= jan_2022_ms
    assert backfill[-1] == timestamps[-1]

    with pytest.raises(ValueError, match="Unsupported SMARD mode"):
        select_smard_chunk_timestamps(timestamps, mode=cast(Any, "invalid"))


def test_parse_merge_and_align_smard_series() -> None:
    t0 = 1766016000000  # 2025-12-18T00:00:00Z
    t1 = t0 + 900_000
    t2 = t1 + 900_000
    t3 = t2 + 900_000

    chunk1 = {"meta_data": {"version": 1}, "series": [[t0, -12.5], [t1, 45.0], [t2, None]]}
    chunk2 = {"meta_data": {"version": 1}, "series": [[t1, 46.25], [t2, 55.0], [t3, None]]}

    assert parse_smard_chunk_series(chunk1) == [(t0, -12.5), (t1, 45.0)]
    merged = merge_smard_chunks({t0: chunk1, t1: chunk2})
    # Later chunk overwrites duplicate t1, and trailing None values are stripped.
    assert merged == [(t0, -12.5), (t1, 46.25), (t2, 55.0)]

    aligned = align_smard_series_by_timestamp(
        {
            "de_lu_da_price": [(t0, -12.5), (t1, 46.25)],
            "fr_da_price": [(t1, 40.0), (t2, 50.0)],
        }
    )
    assert len(aligned) == 3
    assert aligned[0]["timestamp_utc"] == utc_ms_to_iso(t0)
    assert aligned[0]["de_lu_da_price"] == pytest.approx(-12.5)
    assert aligned[0]["fr_da_price"] is None
    assert aligned[1]["de_lu_da_price"] == pytest.approx(46.25)
    assert aligned[1]["fr_da_price"] == pytest.approx(40.0)
    assert aligned[2]["de_lu_da_price"] is None
    assert aligned[2]["fr_da_price"] == pytest.approx(50.0)


def test_fetch_smard_filter_and_bundle_all_six_filters_preserve_attribution() -> None:
    week_ms = 7 * 24 * 60 * 60 * 1000
    base_ts = int(datetime(2026, 9, 1, tzinfo=UTC).timestamp() * 1000)
    all_ts = [base_ts + i * week_ms for i in range(20)]
    requested_urls: list[str] = []

    def fake_fetch_json(url: str, **_: Any) -> Any:
        requested_urls.append(url)
        if url.endswith("index_quarterhour.json"):
            return {"timestamps": all_ts}
        ts_str = url.rsplit("_", 1)[-1].removesuffix(".json")
        chunk_ts = int(ts_str)
        return {
            "meta_data": {"version": 1, "created": chunk_ts + 1000},
            "series": [
                [chunk_ts, 35.5],
                [chunk_ts + 900_000, -5.0],
                [chunk_ts + 1_800_000, None],
            ],
        }

    single = fetch_smard_filter(
        4169,
        mode="v0_90d",
        sleep_seconds=0.0,
        fetch_json_fn=fake_fetch_json,
    )
    assert len(single.chunk_timestamps) == 15
    assert len(single.points) == 30
    assert single.isp_minutes == 15
    assert single.license == LICENSE_CC_BY_4_0
    assert single.attribution == SMARD_ATTRIBUTION
    assert single.provenance["license"] == LICENSE_CC_BY_4_0
    assert single.provenance["attribution_text"] == "Bundesnetzagentur | SMARD.de"
    assert single.to_summary_dict()["points_count"] == 30

    bundle = fetch_smard_bundle(
        mode="daily",
        sleep_seconds=0.0,
        fetch_json_fn=fake_fetch_json,
    )
    assert tuple(bundle.keys()) == DEFAULT_SMARD_FILTER_IDS
    for fid in (4169, 254, 410, 4067, 1225, 4068):
        assert len(bundle[fid].chunk_timestamps) == 2
        assert bundle[fid].license == LICENSE_CC_BY_4_0
        assert bundle[fid].attribution == "Bundesnetzagentur | SMARD.de"


# ---------------------------------------------------------------------------
# ODRÉ tests
# ---------------------------------------------------------------------------


def test_normalize_postesource_code_and_dataset_selection() -> None:
    assert normalize_postesource_code("  dogne ") == "DOGNE"
    assert normalize_postesource_code("Aveli") == "AVELI"
    assert normalize_postesource_code("") is None
    assert normalize_postesource_code("N/A") is None
    assert normalize_postesource_code(None) is None

    assert select_odre_registre_datasets("daily") == ODRE_REGISTRE_DEFAULT_DATASETS
    assert select_odre_registre_datasets("v0_90d") == ODRE_REGISTRE_DEFAULT_DATASETS
    backfill_ds = select_odre_registre_datasets("backfill")
    assert backfill_ds == ODRE_REGISTRE_BACKFILL_DATASETS
    assert len(backfill_ds) == 9
    assert backfill_ds[-1].endswith("311217")


def test_parse_odre_storage_and_raccordement_records() -> None:
    raw_storage = {
        "codeeicresourceobject": "17W000002013885V",
        "nominstallation": "SANDO-STOCKAGE N0 02 DE SANDOUVILLE",
        "postesource": " sando ",
        "technologie": "Batterie",
        "puismaxinstallee": 12500.0,
        "puismaxrac": 12000.0,
        "energiestockable": 25000.0,
        "tensionraccordement": "HTB1",
        "gestionnaire": "RTE",
        "regime": "En service",
        "datemiseenservice": "03/08/2023",
        "commune": "Sandouville",
        "departement": "Seine-Maritime",
        "region": "Normandie",
    }
    asset = parse_odre_storage_record(
        raw_storage,
        dataset_id="registre-national-installation-production-stockage-electricite-agrege-311225",
    )
    assert asset.snapshot_year == 2025
    assert asset.postesource == "SANDO"
    assert asset.puismaxinstallee_kw == pytest.approx(12500.0)
    assert asset.puismaxinstallee_mw == pytest.approx(12.5)
    assert asset.puismaxrac_mw == pytest.approx(12.0)
    assert asset.energiestockable_kwh == pytest.approx(25000.0)
    assert asset.energiestockable_mwh == pytest.approx(25.0)
    assert asset.datemiseenservice == "2023-08-03"
    assert asset.gestionnaire == "RTE"
    assert asset.to_dict()["postesource"] == "SANDO"

    raw_queue = {
        "code_insee_region": "28",
        "region": "Normandie",
        "code_insee_ancienne_region": "25",
        "ancienne_region": "BASSE-NORMANDIE",
        "filiere": "Solaire",
        "reseau": "Réseau public de transport",
        "projets_en_developpement_au_31_12_2025_mw": 412.5,
    }
    queue = parse_odre_raccordement_record(raw_queue)
    assert queue.region == "Normandie"
    assert queue.projects_in_development_mw == pytest.approx(412.5)
    assert queue.reference_field == "projets_en_developpement_au_31_12_2025_mw"


def test_fetch_odre_pagination_and_storage_bundle() -> None:
    seen_queries: list[dict[str, list[str]]] = []
    sleeps: list[float] = []

    def fake_fetch_json(url: str, **_: Any) -> Any:
        parsed_url = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed_url.query)
        seen_queries.append(qs)
        offset = int(qs["offset"][0])
        limit = int(qs["limit"][0])

        if ODRE_SUIVI_RACCORDEMENT_DATASET in parsed_url.path:
            return {
                "total_count": 1,
                "results": [
                    {
                        "code_insee_region": "32",
                        "region": "Hauts-de-France",
                        "filiere": "Eolien",
                        "reseau": "RPT",
                        "projets_en_developpement_au_31_12_2024_mw": 310.0,
                    }
                ],
            }

        # Simulate 2 pages (2 + 1 = 3 records) when limit=2.
        all_rows = [
            {
                "codeeicresourceobject": f"17W000{i}",
                "nominstallation": f"BESS SITE {i}",
                "postesource": f"pst{i}",
                "technologie": "Batterie",
                "puismaxinstallee": 2000.0 * (i + 1),
                "puismaxrac": 2000.0 * (i + 1),
                "energiestockable": 4000.0 * (i + 1),
                "tensionraccordement": "HTA",
                "gestionnaire": "Enedis",
                "regime": "En service",
                "datemiseenservice_date": "2024-06-01",
                "commune": "Lille",
                "departement": "Nord",
                "region": "Hauts-de-France",
            }
            for i in range(3)
        ]
        return {"total_count": len(all_rows), "results": all_rows[offset : offset + limit]}

    pages = fetch_odre_dataset_records(
        ODRE_REGISTRE_DEFAULT_DATASETS[0],
        where=ODRE_STORAGE_WHERE_CLAUSE,
        limit=2,
        sleep_seconds=0.1,
        fetch_json_fn=fake_fetch_json,
        sleep_fn=sleeps.append,
    )
    assert len(pages) == 3
    assert len(sleeps) == 1
    assert seen_queries[0]["where"] == [ODRE_STORAGE_WHERE_CLAUSE]
    assert seen_queries[0]["offset"] == ["0"]
    assert seen_queries[1]["offset"] == ["2"]

    bundle = fetch_odre_storage_registry(
        mode="daily",
        limit=2,
        sleep_seconds=0.0,
        fetch_json_fn=fake_fetch_json,
    )
    assert bundle.datasets_fetched == ODRE_REGISTRE_DEFAULT_DATASETS
    assert len(bundle.assets_by_dataset[ODRE_REGISTRE_DEFAULT_DATASETS[0]]) == 3
    assert bundle.assets_by_dataset[ODRE_REGISTRE_DEFAULT_DATASETS[0]][0].postesource == "PST0"
    assert len(bundle.raccordement_enr) == 1
    assert all(p["license"] == LICENSE_ETALAB_V2 for p in bundle.provenance)


# ---------------------------------------------------------------------------
# MaStR tests
# ---------------------------------------------------------------------------


def test_parse_mastr_date_and_build_filter() -> None:
    assert parse_mastr_date("/Date(1704067200000)/") == "2024-01-01"
    assert parse_mastr_date("/Date(1704067200000+0100)/") == "2024-01-01"
    assert parse_mastr_date("2025-05-15T00:00:00Z") == "2025-05-15"
    assert parse_mastr_date("") is None
    assert parse_mastr_date(None) is None

    flt = build_mastr_filter(status_id=MASTR_STATUS_IN_BETRIEB, min_net_power_kw=1000.0)
    assert "Betriebs-Status~eq~'35'" in flt
    assert "Energieträger~eq~'2496'" in flt
    assert "Nettonennleistung der Einheit~gt~'999.999'" in flt


def test_mastr_strict_zero_pii_gate() -> None:
    assert is_natural_person_record({"AnlagenbetreiberPersonenArt": 518}) is True
    assert is_natural_person_record({"AnlagenbetreiberPersonenArt": "518"}) is True
    assert (
        is_natural_person_record(
            {
                "AnlagenbetreiberPersonenArt": 517,
                "AnlagenbetreiberMaskedName": "natürliche Person (ABR123)",
            }
        )
        is True
    )
    assert (
        is_natural_person_record(
            {
                "AnlagenbetreiberPersonenArt": 517,
                "AnlagenbetreiberName": "Natuerliche Person",
            }
        )
        is True
    )
    assert is_natural_person_record({"AnlagenbetreiberName": "Herr Max Mustermann"}) is True
    assert is_natural_person_record({"AnlagenbetreiberName": "Frau Erika Muster"}) is True
    assert is_natural_person_record({"AnlagenbetreiberName": "Dr. Hans Beispiel"}) is True
    assert is_natural_person_record({"AnlagenbetreiberName": "contact@solar-private.de"}) is True
    assert is_natural_person_record({"EinheitName": "BESS contact@example.de"}) is True

    # Clean corporate and German municipality names must NOT trigger false positives.
    for clean_name in (
        "STEAG Energy Services GmbH",
        "Fraunhofer ISE",
        "Stadtwerke Herrenberg GmbH",
        "Frauenfeld Speicher GmbH",
        "RWE Generation SE",
    ):
        assert contains_personal_pii(clean_name) is False
        assert (
            is_natural_person_record(
                {
                    "AnlagenbetreiberPersonenArt": 517,
                    "AnlagenbetreiberName": clean_name,
                    "EinheitName": f"BESS {clean_name}",
                }
            )
            is False
        )


def test_fetch_mastr_storage_snapshot_paginates_and_enforces_zero_pii() -> None:
    sleeps: list[float] = []

    def fake_fetch_json(url: str, **_: Any) -> Any:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        page = int(qs["page"][0])
        flt = qs["filter"][0]

        if "'35'" in flt:
            if page == 1:
                return {
                    "Total": 3,
                    "Data": [
                        {
                            "MaStRNummer": "SEE900000000001",
                            "EinheitName": "Grossspeicher Nord 1",
                            "AnlagenbetreiberName": "NordGrid BESS GmbH",
                            "AnlagenbetreiberPersonenArt": 517,
                            "BetriebsStatusId": 35,
                            "BetriebsStatusName": "In Betrieb",
                            "EnergietraegerId": 2496,
                            "Nettonennleistung": 5000.0,
                            "Bruttoleistung": 5200.0,
                            "NutzbareSpeicherkapazitaet": 10000.0,
                            "Bundesland": "Schleswig-Holstein",
                            "Gemeindeschluessel": "01051044",
                            "InbetriebnahmeDatum": "/Date(1704067200000)/",
                        },
                        {
                            # Must be excluded by PersonenArt == 518.
                            "MaStRNummer": "SEE900000000002",
                            "EinheitName": "Privat Speicher",
                            "AnlagenbetreiberName": "Privatperson",
                            "AnlagenbetreiberPersonenArt": 518,
                            "BetriebsStatusId": 35,
                            "EnergietraegerId": 2496,
                            "Nettonennleistung": 1500.0,
                        },
                    ],
                }
            return {
                "Total": 3,
                "Data": [
                    {
                        # Must be excluded by civility title even if PersonenArt == 517.
                        "MaStRNummer": "SEE900000000003",
                        "EinheitName": "Speicher Beta",
                        "AnlagenbetreiberName": "Herr Klaus Mueller",
                        "AnlagenbetreiberPersonenArt": 517,
                        "BetriebsStatusId": 35,
                        "EnergietraegerId": 2496,
                        "Nettonennleistung": 2000.0,
                    }
                ],
            }

        # Status 31 (In Planung)
        return {
            "Total": 2,
            "Data": [
                {
                    "MaStRNummer": "SEE900000000010",
                    "EinheitName": "BESS Projekt Sued",
                    "AnlagenbetreiberName": "SuedPower Storage AG",
                    "AnlagenbetreiberPersonenArt": 517,
                    "BetriebsStatusId": 31,
                    "BetriebsStatusName": "In Planung",
                    "EnergietraegerId": 2496,
                    "Nettonennleistung": 12000.0,
                    "NutzbareSpeicherkapazitaet": 24000.0,
                    "Bundesland": "Bayern",
                    "GeplantesInbetriebsnahmeDatum": "/Date(1798761600000)/",
                },
                {
                    # Sub-1 MW unit excluded by client-side capacity floor.
                    "MaStRNummer": "SEE900000000011",
                    "EinheitName": "Small Commercial BESS",
                    "AnlagenbetreiberName": "KleinGewerbe GmbH",
                    "AnlagenbetreiberPersonenArt": 517,
                    "BetriebsStatusId": 31,
                    "EnergietraegerId": 2496,
                    "Nettonennleistung": 500.0,
                },
            ],
        }

    snapshot = fetch_mastr_storage_snapshot(
        status_ids=MASTR_DEFAULT_STATUS_IDS,
        page_size=2,
        sleep_seconds=0.05,
        fetch_json_fn=fake_fetch_json,
        sleep_fn=sleeps.append,
    )

    assert list(snapshot.units_by_id.keys()) == ["SEE900000000001", "SEE900000000010"]
    assert snapshot.excluded_pii_count == 2
    assert snapshot.excluded_non_storage_or_small_count == 1
    assert len(sleeps) == 2  # 3 total requests -> 2 polite sleeps
    assert snapshot.provenance["license"] == LICENSE_DL_DE_BY_2_0

    op_unit = snapshot.units_by_id["SEE900000000001"]
    assert op_unit.status_code == "OPERATING"
    assert op_unit.net_power_mw == pytest.approx(5.0)
    assert op_unit.usable_energy_mwh == pytest.approx(10.0)
    assert op_unit.commissioning_date == "2024-01-01"

    serialized = json.dumps({k: v.to_dict() for k, v in snapshot.units_by_id.items()})
    assert "Klaus" not in serialized
    assert "Privatperson" not in serialized

    with pytest.raises(UpstreamFetchError, match="error envelope"):
        fetch_mastr_storage_snapshot(
            status_ids=(MASTR_STATUS_IN_BETRIEB,),
            sleep_seconds=0.0,
            fetch_json_fn=lambda _url: {"Error": True, "Message": "Bad filter"},
        )


def test_diff_mastr_snapshots_emits_all_four_event_types() -> None:
    unit_a_prev = parse_mastr_unit(
        {
            "MaStRNummer": "SEE001",
            "EinheitName": "BESS Alpha",
            "AnlagenbetreiberName": "Alpha Energy GmbH",
            "AnlagenbetreiberPersonenArt": 517,
            "BetriebsStatusId": MASTR_STATUS_IN_PLANUNG,
            "EnergietraegerId": 2496,
            "Nettonennleistung": 10000.0,
            "NutzbareSpeicherkapazitaet": 20000.0,
            "Bundesland": "Bayern",
        }
    )
    unit_a_curr = parse_mastr_unit(
        {
            "MaStRNummer": "SEE001",
            "EinheitName": "BESS Alpha",
            "AnlagenbetreiberName": "Alpha Energy GmbH",
            "AnlagenbetreiberPersonenArt": 517,
            "BetriebsStatusId": MASTR_STATUS_IN_BETRIEB,
            "EnergietraegerId": 2496,
            "Nettonennleistung": 12000.0,
            "NutzbareSpeicherkapazitaet": 24000.0,
            "Bundesland": "Bayern",
        }
    )
    unit_removed = parse_mastr_unit(
        {
            "MaStRNummer": "SEE002",
            "EinheitName": "BESS Removed",
            "AnlagenbetreiberName": "Beta Storage GmbH",
            "AnlagenbetreiberPersonenArt": 517,
            "BetriebsStatusId": MASTR_STATUS_IN_PLANUNG,
            "EnergietraegerId": 2496,
            "Nettonennleistung": 5000.0,
            "Bundesland": "Hessen",
        }
    )
    unit_new_planned = parse_mastr_unit(
        {
            "MaStRNummer": "SEE003",
            "EinheitName": "BESS Gamma",
            "AnlagenbetreiberName": "Gamma Grid AG",
            "AnlagenbetreiberPersonenArt": 517,
            "BetriebsStatusId": MASTR_STATUS_IN_PLANUNG,
            "EnergietraegerId": 2496,
            "Nettonennleistung": 25000.0,
            "NutzbareSpeicherkapazitaet": 50000.0,
            "Bundesland": "Niedersachsen",
        }
    )
    assert unit_a_prev is not None and unit_a_curr is not None
    assert unit_removed is not None and unit_new_planned is not None

    prev_map = {"SEE001": unit_a_prev, "SEE002": unit_removed}
    curr_map = {"SEE001": unit_a_curr, "SEE003": unit_new_planned}

    events = diff_mastr_snapshots(
        prev_map,
        curr_map,
        prev_date="2026-12-17",
        curr_date="2026-12-18",
    )
    event_types = {(e["mastr_id"], e["event_type"], e["field"]): e for e in events}

    assert ("SEE001", "STATUS_TRANSITION", "status_code") in event_types
    assert (
        event_types[("SEE001", "STATUS_TRANSITION", "status_code")]["previous_value"] == "PLANNED"
    )
    assert (
        event_types[("SEE001", "STATUS_TRANSITION", "status_code")]["current_value"] == "OPERATING"
    )
    assert event_types[("SEE001", "CAPACITY_CHANGE", "net_power_mw")]["delta_mw"] == pytest.approx(
        2.0
    )
    assert event_types[("SEE001", "CAPACITY_CHANGE", "usable_energy_mwh")][
        "delta"
    ] == pytest.approx(4.0)
    assert ("SEE002", "UNIT_REMOVED", "status_code") in event_types
    assert ("SEE003", "NEW_PLANNED_BESS", "status_code") in event_types
    assert event_types[("SEE003", "NEW_PLANNED_BESS", "status_code")]["delta_mw"] == pytest.approx(
        25.0
    )

    # Serialized dict snapshots yield identical diff output.
    dict_events = diff_mastr_snapshots(
        {k: v.to_dict() for k, v in prev_map.items()},
        {k: v.to_dict() for k, v in curr_map.items()},
        prev_date="2026-12-17",
        curr_date="2026-12-18",
    )
    assert dict_events == events


# ---------------------------------------------------------------------------
# Optional feeds (Netztransparenz & ENTSO-E) tests
# ---------------------------------------------------------------------------


def test_netztransparenz_skips_cleanly_when_credentials_missing() -> None:
    def _must_not_call(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("HTTP fetcher must not be called when credentials are absent")

    for env_map, expected_missing in (
        ({}, (ENV_NETZTRANSPARENZ_CLIENT_ID, ENV_NETZTRANSPARENZ_CLIENT_SECRET)),
        ({ENV_NETZTRANSPARENZ_CLIENT_ID: "id-only"}, (ENV_NETZTRANSPARENZ_CLIENT_SECRET,)),
        ({ENV_NETZTRANSPARENZ_CLIENT_SECRET: "secret-only"}, (ENV_NETZTRANSPARENZ_CLIENT_ID,)),
        (
            {ENV_NETZTRANSPARENZ_CLIENT_ID: "  ", ENV_NETZTRANSPARENZ_CLIENT_SECRET: ""},
            (ENV_NETZTRANSPARENZ_CLIENT_ID, ENV_NETZTRANSPARENZ_CLIENT_SECRET),
        ),
    ):
        result = fetch_netztransparenz_redispatch(
            env=env_map,
            fetch_json_fn=_must_not_call,
            fetch_text_fn=_must_not_call,
        )
        assert result.source == "netztransparenz_redispatch"
        assert result.status == "SKIPPED_NO_CREDENTIALS"
        assert result.missing_env_vars == expected_missing
        assert result.record_count == 0


def test_netztransparenz_oauth2_token_and_data_fetch_json_and_csv() -> None:
    token_calls: list[tuple[str, str | None]] = []
    data_headers: list[dict[str, str]] = []

    def fake_token_post(
        url: str, *, method: str = "GET", data: bytes | None = None, **_: Any
    ) -> Any:
        token_calls.append((url, method))
        assert data is not None and b"client_credentials" in data
        return {"access_token": "ntp-token-xyz", "expires_in": 3600}

    def fake_data_get_json(_url: str, *, headers: dict[str, str] | None = None, **_: Any) -> str:
        assert headers is not None
        data_headers.append(headers)
        return json.dumps([{"measureId": "RD-1", "mw": 150.0}, {"measureId": "RD-2", "mw": 75.0}])

    start = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
    end = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    creds = {
        ENV_NETZTRANSPARENZ_CLIENT_ID: "client-123",
        ENV_NETZTRANSPARENZ_CLIENT_SECRET: "super-secret",
    }

    res_json = fetch_netztransparenz_redispatch(
        start_utc=start,
        end_utc=end,
        env=creds,
        fetch_json_fn=fake_token_post,
        fetch_text_fn=fake_data_get_json,
    )
    assert res_json.status == "OK"
    assert res_json.record_count == 2
    assert token_calls[0][1] == "POST"
    assert data_headers[0]["Authorization"] == "Bearer ntp-token-xyz"
    assert res_json.endpoint is not None and "Redispatch" in res_json.endpoint

    res_csv = fetch_netztransparenz_redispatch(
        start_utc=start,
        end_utc=end,
        env=creds,
        fetch_json_fn=fake_token_post,
        fetch_text_fn=lambda _u, **_: "MeasureId;PowerMW\nRD-1;120.5\n",
    )
    assert res_csv.status == "OK"
    assert res_csv.record_count == 1
    assert res_csv.payload == [{"MeasureId": "RD-1", "PowerMW": "120.5"}]


def test_entsoe_skips_without_token_and_parses_afrr_mfrr_xml_with_redaction() -> None:
    def _must_not_call(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("ENTSO-E fetcher must not run without API token")

    skipped = fetch_entsoe_balancing(
        reserve_type="aFRR",
        env={},
        fetch_text_fn=_must_not_call,
    )
    assert skipped.source == "entsoe_afrr"
    assert skipped.status == "SKIPPED_NO_CREDENTIALS"
    assert skipped.missing_env_vars == (ENV_ENTSOE_API_TOKEN,)

    sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <Balancing_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-6:balancingdocument:3:0">
      <TimeSeries>
        <businessType>A96</businessType>
        <flowDirection.direction>A01</flowDirection.direction>
        <currency_Unit.name>EUR</currency_Unit.name>
        <quantity_Measure_Unit.name>MAW</quantity_Measure_Unit.name>
        <Period>
          <timeInterval>
            <start>2026-12-17T00:00Z</start>
            <end>2026-12-17T00:30Z</end>
          </timeInterval>
          <resolution>PT15M</resolution>
          <Point>
            <position>1</position>
            <quantity>42.5</quantity>
            <activation_Price.amount>115.20</activation_Price.amount>
          </Point>
          <Point>
            <position>2</position>
            <quantity>30.0</quantity>
            <activation_Price.amount>98.50</activation_Price.amount>
          </Point>
        </Period>
      </TimeSeries>
    </Balancing_MarketDocument>
    """
    parsed_xml = parse_entsoe_balancing_xml(sample_xml)
    assert len(parsed_xml) == 1
    assert parsed_xml[0]["business_type"] == "A96"
    assert len(parsed_xml[0]["periods"][0]["points"]) == 2
    assert parsed_xml[0]["periods"][0]["points"][0]["price_eur_mwh"] == pytest.approx(115.20)

    captured_urls: list[str] = []

    def fake_fetch_xml(url: str, **_: Any) -> str:
        captured_urls.append(url)
        return sample_xml

    res_afrr = fetch_entsoe_balancing(
        reserve_type="aFRR",
        start_utc=datetime(2026, 12, 17, 0, 0, tzinfo=UTC),
        end_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        env={ENV_ENTSOE_API_TOKEN: "secret-entsoe-token-999"},
        fetch_text_fn=fake_fetch_xml,
    )
    assert res_afrr.status == "OK"
    assert res_afrr.record_count == 2
    assert "securityToken=secret-entsoe-token-999" in captured_urls[0]
    assert res_afrr.endpoint is not None
    assert "secret-entsoe-token-999" not in res_afrr.endpoint
    assert "securityToken=%2A%2A%2A" in res_afrr.endpoint

    res_mfrr = fetch_entsoe_balancing(
        reserve_type="mFRR",
        start_utc=datetime(2026, 12, 17, 0, 0, tzinfo=UTC),
        end_utc=datetime(2026, 12, 18, 0, 0, tzinfo=UTC),
        env={ENV_ENTSOE_API_TOKEN: "secret-entsoe-token-999"},
        fetch_text_fn=fake_fetch_xml,
    )
    assert res_mfrr.source == "entsoe_mfrr"
    assert "businessType=A97" in captured_urls[1]
    assert "processType=A47" in captured_urls[1]

    all_skipped = fetch_all_optional_feeds(
        env={},
        fetch_json_fn=_must_not_call,
        fetch_text_fn=_must_not_call,
    )
    assert set(all_skipped.keys()) == {"netztransparenz_redispatch", "entsoe_afrr", "entsoe_mfrr"}
    assert all(item.status == "SKIPPED_NO_CREDENTIALS" for item in all_skipped.values())


def test_edge_cases_and_error_handling_across_all_sources() -> None:
    # Capareseau: posts_key fallback when regionPostUrl is omitted, and missing CSV error.
    html_posts_key = "<script>window.posts_key = '0CEB0643-0D7F-23C9-874F-DC532AEA35B5';</script>"
    disc = discover_region_media("24", html_posts_key)
    assert disc.regional_json_uuid == "0CEB0643-0D7F-23C9-874F-DC532AEA35B5"
    assert disc.national_csv_url is None

    with pytest.raises(UpstreamFetchError, match="Unable to discover Capareseau national CSV"):
        fetch_capareseau_snapshot(
            region_ids=("11",),
            sleep_seconds=0.0,
            fetch_text_fn=lambda _u, **_: "<html>no csv link</html>",
        )

    # SMARD: backfill filters out pre-start_year timestamps from the boundary week.
    jan_2022_ms = int(datetime(2022, 1, 1, 0, 0, tzinfo=UTC).timestamp() * 1000)
    dec_2021_chunk = jan_2022_ms - (3 * 24 * 60 * 60 * 1000)

    def fake_smard_boundary(url: str, **_: Any) -> Any:
        if url.endswith("index_quarterhour.json"):
            return {"timestamps": [dec_2021_chunk]}
        return {
            "meta_data": {"version": 1},
            "series": [
                [dec_2021_chunk, 10.0],
                [jan_2022_ms, 25.0],
                [jan_2022_ms + 900_000, None],
            ],
        }

    bf = fetch_smard_filter(
        4169,
        mode="backfill",
        start_year=2022,
        sleep_seconds=0.0,
        fetch_json_fn=fake_smard_boundary,
    )
    assert bf.points == ((jan_2022_ms, 25.0),)

    with pytest.raises(UpstreamFetchError, match="Malformed SMARD"):
        parse_smard_chunk_series({"unexpected": []})

    # ODRÉ: exact multiple of limit stops after 1 page with zero extra calls.
    odre_calls = 0

    def fake_odre_exact(_url: str, **_: Any) -> Any:
        nonlocal odre_calls
        odre_calls += 1
        return {"total_count": 2, "results": [{"postesource": "a"}, {"postesource": "b"}]}

    exact_rows = fetch_odre_dataset_records(
        ODRE_REGISTRE_DEFAULT_DATASETS[0],
        limit=2,
        sleep_seconds=0.0,
        fetch_json_fn=fake_odre_exact,
    )
    assert len(exact_rows) == 2
    assert odre_calls == 1

    # MaStR: float 518.0 rejected by PII gate, and epsilon suppresses sub-threshold drift.
    assert is_natural_person_record({"AnlagenbetreiberPersonenArt": 518.0}) is True
    assert is_natural_person_record({"AnlagenbetreiberName": "Herrn Peter Example"}) is True
    no_drift_events = diff_mastr_snapshots(
        {"SEE1": {"status_code": "OPERATING", "net_power_mw": 10.0, "usable_energy_mwh": 20.0}},
        {"SEE1": {"status_code": "OPERATING", "net_power_mw": 10.005, "usable_energy_mwh": 20.0}},
        prev_date="2026-12-17",
        curr_date="2026-12-18",
        capacity_epsilon_mw=0.01,
    )
    assert no_drift_events == []

    # Optional feeds: error branches for malformed XML, missing access_token, invalid reserve_type.
    with pytest.raises(UpstreamFetchError, match="Malformed ENTSO-E XML"):
        parse_entsoe_balancing_xml("<broken><xml>")

    with pytest.raises(ValueError, match="Unsupported ENTSO-E reserve_type"):
        fetch_entsoe_balancing(reserve_type=cast(Any, "FCR"), env={})

    with pytest.raises(UpstreamFetchError, match="missing access_token"):
        fetch_netztransparenz_redispatch(
            env={
                ENV_NETZTRANSPARENZ_CLIENT_ID: "id",
                ENV_NETZTRANSPARENZ_CLIENT_SECRET: "secret",
            },
            fetch_json_fn=lambda _u, **_: {"token_type": "Bearer"},
        )
