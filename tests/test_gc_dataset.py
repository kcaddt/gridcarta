"""Mocked unit tests for GridCarta V0 gold dataset builder (build_dataset.py)."""

from __future__ import annotations

import json
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from gridcarta_v0 import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    LICENSE_ETALAB_V2,
    PiiLeakError,
    SchemaValidationError,
)
from gridcarta_v0.build_dataset import (
    build_grid_dataset_bundle,
    build_market_heatmap_bundle,
    main,
    serialize_bundle_json,
)
from gridcarta_v0.storage_sink import LocalArchiveSink
from gridcarta_v0.validation import assert_zero_pii, validate_dataset_bundle


@pytest.fixture(autouse=True)
def _block_live_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee zero live network requests occur during unit tests."""

    def _forbid_urlopen(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Live network calls are forbidden in unit tests")

    monkeypatch.setattr(urllib.request, "urlopen", _forbid_urlopen)


def _seed_mock_lakehouse(root_dir: Path) -> LocalArchiveSink:
    """Populate a deterministic local archive sink with FR/DE bronze and silver fixtures."""
    sink = LocalArchiveSink(root_dir)

    # 1. Capareseau bronze across 2 days (t0 and t1) so days_tracked == 2.
    capa_t0 = {
        "fetched_at_utc": "2026-12-17T06:15:00Z",
        "substations_by_code": {
            "AVELI": {
                "code": "AVELI",
                "name": "AVELIN",
                "s3renr_zone": "HAUTS-DE-FRANCE",
                "territory_name": "Hauts-de-France",
                "lat": 50.541,
                "lon": 3.084,
                "updated_date": "2026-12-17",
                "htb_type": "HTB2",
                "grd1_name": "Enedis",
                "grdhtb_name": "RTE",
                "info_cr_mw": 200.0,
                "info_na_mw": 15.0,
                "info_fas3r_mw": 45.0,
                "info_tx_pct": 92.5,
                "info_qp_keur_mw": 82.22,
                "rte_cdr_mw": 10.0,
                "grd1_cdr_mw": 5.0,
                "rte_tvx": "Création travée 225/20 kV",
                "grd1_tvx": None,
            }
        },
        "provenance": {
            "source_id": "capareseau_s3renr",
            "dataset_name": "Caparéseau S3REnR Substation Hosting Capacity",
            "publisher": "RTE / Enedis / ADEeF (Caparéseau)",
            "source_url": "https://www.capareseau.fr/medias/3FA40F56-1695-1B57-4F72-FFC502D0E0F7",
            "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
            "fetched_at_utc": "2026-12-17T06:15:00Z",
            "attribution_text": "Source: Caparéseau (RTE, Enedis, ADEeF)",
        },
    }
    capa_t1 = {
        "fetched_at_utc": "2026-12-18T06:15:00Z",
        "substations_by_code": {
            "AVELI": {
                "code": "AVELI",
                "name": "AVELIN",
                "s3renr_zone": "HAUTS-DE-FRANCE",
                "territory_name": "Hauts-de-France",
                "lat": 50.541,
                "lon": 3.084,
                "updated_date": "2026-12-18",
                "htb_type": "HTB2",
                "grd1_name": "Enedis",
                "grdhtb_name": "RTE",
                "info_cr_mw": 200.0,
                "info_na_mw": 8.0,
                "info_fas3r_mw": 52.0,
                "info_tx_pct": 96.0,
                "info_qp_keur_mw": 82.22,
                "rte_cdr_mw": 5.0,
                "grd1_cdr_mw": 3.0,
                "rte_tvx": "Création travée 225/20 kV",
                "grd1_tvx": "Ajout transformateur 40 MVA",
            },
            "DOGNE": {
                "code": "DOGNE",
                "name": "DOGNEVILLE",
                "s3renr_zone": "GRAND EST",
                "territory_name": "Grand Est",
                "lat": 48.221,
                "lon": 6.458,
                "updated_date": "2026-12-18",
                "htb_type": "HTA",
                "grd1_name": "Enedis",
                "grdhtb_name": None,
                "info_cr_mw": 120.0,
                "info_na_mw": 70.0,
                "info_fas3r_mw": 5.0,
                "info_tx_pct": 41.7,
                "info_qp_keur_mw": 65.4,
                "rte_cdr_mw": 0.0,
                "grd1_cdr_mw": 70.0,
                "rte_tvx": None,
                "grd1_tvx": None,
            },
        },
        "provenance": {
            "source_id": "capareseau_s3renr",
            "dataset_name": "Caparéseau S3REnR Substation Hosting Capacity",
            "publisher": "RTE / Enedis / ADEeF (Caparéseau)",
            "source_url": "https://www.capareseau.fr/medias/3FA40F56-1695-1B57-4F72-FFC502D0E0F7",
            "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
            "fetched_at_utc": "2026-12-18T06:15:00Z",
            "attribution_text": "Source: Caparéseau (RTE, Enedis, ADEeF)",
        },
    }
    sink.write_gzip_bytes(
        "bronze/capareseau/dt=2026-12-17/snapshot.json.gz",
        json.dumps(capa_t0).encode("utf-8"),
    )
    sink.write_gzip_bytes(
        "bronze/capareseau/dt=2026-12-18/snapshot.json.gz",
        json.dumps(capa_t1).encode("utf-8"),
    )

    # Capareseau silver delta log
    capa_delta = {
        "event_type": "HEADROOM_CHANGE",
        "source": "capareseau",
        "code": "AVELI",
        "field": "INFO_NA",
        "prev_date": "2026-12-17",
        "curr_date": "2026-12-18",
        "previous_value": 15.0,
        "current_value": 8.0,
        "delta": -7.0,
        "unit": "MW",
        "summary": "AVELI INFO_NA decreased by 7.0 MW (2026-12-17 -> 2026-12-18)",
    }
    sink.write_gzip_bytes(
        "silver/deltas/capareseau/dt=2026-12-18.jsonl.gz",
        (json.dumps(capa_delta) + "\n").encode("utf-8"),
    )

    # 2. SMARD bronze with 3 full UTC days of 15-min prices (96 intervals/day).
    day0_ms = int(datetime(2026, 12, 15, 0, 0, tzinfo=UTC).timestamp() * 1000)
    fr_pts: list[list[float | int]] = []
    de_pts: list[list[float | int]] = []
    for day_offset in range(3):
        base = day0_ms + day_offset * 86_400_000
        for step in range(96):
            ts = base + step * 900_000
            # Deterministic intraday curve with negative midday hours and evening peak.
            if 40 <= step < 48:
                fr_p, de_p = -10.0, -20.0
            elif 72 <= step < 80:
                fr_p, de_p = 110.0, 140.0
            else:
                fr_p, de_p = 40.0, 50.0
            fr_pts.append([ts, fr_p])
            de_pts.append([ts, de_p])

    smard_bronze = {
        "fetched_at_utc": "2026-12-18T06:16:00Z",
        "series": {
            "254": {
                "filter_id": 254,
                "series_key": "fr_da_price",
                "points": fr_pts,
                "provenance": {
                    "source_id": "smard_fr_da_price",
                    "dataset_name": "SMARD 15-min FR Day-Ahead Wholesale Price (Filter 254)",
                    "publisher": "Bundesnetzagentur (SMARD.de)",
                    "source_url": "https://www.smard.de/app/chart_data/254/DE/index_quarterhour.json",
                    "license": LICENSE_CC_BY_4_0,
                    "fetched_at_utc": "2026-12-18T06:16:00Z",
                    "attribution_text": "Bundesnetzagentur | SMARD.de",
                },
            },
            "4169": {
                "filter_id": 4169,
                "series_key": "de_lu_da_price",
                "points": de_pts,
                "provenance": {
                    "source_id": "smard_de_lu_da_price",
                    "dataset_name": "SMARD 15-min DE-LU Day-Ahead Wholesale Price (Filter 4169)",
                    "publisher": "Bundesnetzagentur (SMARD.de)",
                    "source_url": "https://www.smard.de/app/chart_data/4169/DE/index_quarterhour.json",
                    "license": LICENSE_CC_BY_4_0,
                    "fetched_at_utc": "2026-12-18T06:16:00Z",
                    "attribution_text": "Bundesnetzagentur | SMARD.de",
                },
            },
        },
    }
    sink.write_gzip_bytes(
        "bronze/smard/dt=2026-12-18/series.json.gz",
        json.dumps(smard_bronze).encode("utf-8"),
    )

    # 3. ODRÉ bronze with 311225 and 311224 vintages (verifies 1:1 postesource join & YoY delta).
    odre_bronze = {
        "fetched_at_utc": "2026-12-18T06:17:00Z",
        "assets_by_dataset": {
            "registre-national-installation-production-stockage-electricite-agrege-311225": [
                {
                    "codeeicresourceobject": "17W000001000001A",
                    "nominstallation": "AVELIN BESS PHASE 1",
                    "postesource": " aveli ",
                    "puismaxinstallee_mw": 25.0,
                    "energiestockable_mwh": 50.0,
                    "gestionnaire": "RTE",
                    "regime": "En service",
                    "datemiseenservice": "2025-05-01",
                },
                {
                    "codeeicresourceobject": "17W000001000002B",
                    "nominstallation": "AVELIN BESS SMALL",
                    "postesource": "AVELI",
                    "puismaxinstallee_mw": 0.4,  # Sub-1 MW excluded from top_bess_assets
                    "energiestockable_mwh": 0.8,
                    "gestionnaire": "Enedis",
                    "regime": "En service",
                    "datemiseenservice": "2024-03-01",
                },
                {
                    "codeeicresourceobject": "17W000001000003C",
                    "nominstallation": "Confidentiel",
                    "postesource": "DOGNE",
                    "puismaxinstallee_mw": 1.25,
                    "energiestockable_mwh": 2.5,
                    "gestionnaire": "Enedis",
                    "regime": "En service",
                    "datemiseenservice": "2023-11-07",
                },
            ],
            "registre-national-installation-production-stockage-electricite-agrege-311224": [
                {
                    "codeeicresourceobject": "17W000001000001A",
                    "nominstallation": "AVELIN BESS PHASE 1",
                    "postesource": "AVELI",
                    "puismaxinstallee_mw": 10.0,
                    "energiestockable_mwh": 20.0,
                    "gestionnaire": "RTE",
                    "regime": "En service",
                    "datemiseenservice": "2024-05-01",
                }
            ],
        },
        "provenance": [
            {
                "source_id": "odre_storage_311225",
                "dataset_name": (
                    "registre-national-installation-production-stockage-electricite-agrege-311225"
                ),
                "publisher": "ODRÉ (RTE / Enedis / Open Data Réseaux Énergies)",
                "source_url": (
                    "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/"
                    "registre-national-installation-production-stockage-electricite-agrege-311225/"
                    "records"
                ),
                "license": LICENSE_ETALAB_V2,
                "fetched_at_utc": "2026-12-18T06:17:00Z",
                "attribution_text": "Source: ODRÉ (Licence Ouverte / Etalab v2.0)",
            }
        ],
    }
    sink.write_gzip_bytes(
        "bronze/odre/dt=2026-12-18/registry.json.gz",
        json.dumps(odre_bronze).encode("utf-8"),
    )

    # 4. MaStR bronze with corporate BESS units across TSOs + one stray natural-person record.
    mastr_bronze = {
        "fetched_at_utc": "2026-12-18T06:18:00Z",
        "units_by_id": {
            "SEE900000000001": {
                "mastr_id": "SEE900000000001",
                "unit_name": "BESS Brunsbuettel 1",
                "operator_name": "NordGrid BESS GmbH",
                "operator_person_type": 517,
                "status_code": "OPERATING",
                "net_power_mw": 45.0,
                "usable_energy_mwh": 90.0,
                "bundesland": "Schleswig-Holstein",
                "landkreis": "Dithmarschen",
                "gemeinde": "Brunsbüttel",
                "ags": "01051011",
                "lat": 53.896,
                "lon": 9.139,
                "grid_operator_names": "TenneT TSO GmbH (SNB980000001)",
                "control_area": "TenneT",
                "voltage_level": "Höchstspannung (380 kV)",
                "commissioning_date": "2025-09-01",
            },
            "SEE900000000002": {
                "mastr_id": "SEE900000000002",
                "unit_name": "BESS Brunsbuettel 2",
                "operator_name": "KuestenSpeicher AG",
                "operator_person_type": 517,
                "status_code": "PLANNED",
                "net_power_mw": 180.0,
                "usable_energy_mwh": 360.0,
                "bundesland": "Schleswig-Holstein",
                "landkreis": "Dithmarschen",
                "gemeinde": "Brunsbüttel",
                "ags": "01051011",
                "lat": 53.900,
                "lon": 9.145,
                "grid_operator_names": "TenneT TSO GmbH (SNB980000001)",
                "control_area": "TenneT",
                "voltage_level": "Höchstspannung (380 kV)",
                "planned_commissioning_date": "2027-06-01",
            },
            "SEE900000000003": {
                "mastr_id": "SEE900000000003",
                "unit_name": "BESS Lausitz",
                "operator_name": "OstSpeicher GmbH",
                "operator_person_type": 517,
                "status_code": "PLANNED",
                "net_power_mw": 100.0,
                "usable_energy_mwh": 200.0,
                "bundesland": "Brandenburg",
                "landkreis": "Spree-Neiße",
                "gemeinde": "Spremberg",
                "ags": "12071372",
                "lat": None,  # Triggers Bundesland REGION_CENTROID fallback
                "lon": None,
                "grid_operator_names": "50Hertz Transmission GmbH",
                "control_area": "50Hertz",
                "voltage_level": "Hochspannung (110 kV)",
                "planned_commissioning_date": "2027-10-01",
            },
            "SEE900000000999": {
                # Defense-in-depth: stray natural person record MUST be filtered out.
                "mastr_id": "SEE900000000999",
                "unit_name": "Privat BESS",
                "AnlagenbetreiberPersonenArt": 518,
                "AnlagenbetreiberName": "Herr Max Mustermann",
                "status_code": "OPERATING",
                "net_power_mw": 5.0,
                "bundesland": "Bayern",
                "ags": "09162000",
            },
            "SEE900000000888": {
                # Pumped hydro (Pumpspeicher) must be excluded from BESS hubs.
                "mastr_id": "SEE900000000888",
                "unit_name": "PSW Goldisthal",
                "operator_name": "Hydro Power AG",
                "operator_person_type": 517,
                "storage_technology": "Pumpspeicher",
                "status_code": "OPERATING",
                "net_power_mw": 1060.0,
                "bundesland": "Thüringen",
                "ags": "16072000",
            },
        },
        "provenance": {
            "source_id": "mastr_bess",
            "dataset_name": "MaStR Public Electricity Storage Registry (>= 1 MW)",
            "publisher": "Bundesnetzagentur (Marktstammdatenregister / MaStR)",
            "source_url": (
                "https://www.marktstammdatenregister.de/MaStR/Einheit/EinheitJson/"
                "GetErweiterteOeffentlicheEinheitStromerzeugung"
            ),
            "license": LICENSE_DL_DE_BY_2_0,
            "fetched_at_utc": "2026-12-18T06:18:00Z",
            "attribution_text": "Datenquelle: Bundesnetzagentur | MaStR, dl-de/by-2-0",
        },
    }
    sink.write_gzip_bytes(
        "bronze/mastr/dt=2026-12-18/storage_ge_1mw.json.gz",
        json.dumps(mastr_bronze).encode("utf-8"),
    )

    mastr_delta = {
        "event_type": "NEW_PLANNED_BESS",
        "source": "mastr",
        "mastr_id": "SEE900000000002",
        "field": "status_code",
        "prev_date": "2026-12-11",
        "curr_date": "2026-12-18",
        "previous_value": None,
        "current_value": "PLANNED",
        "delta_mw": 180.0,
        "unit": "MW",
        "summary": "New planned BESS SEE900000000002 (180 MW) registered in Dithmarschen",
    }
    sink.write_gzip_bytes(
        "silver/deltas/mastr_bess/dt=2026-12-18.jsonl.gz",
        (json.dumps(mastr_delta) + "\n").encode("utf-8"),
    )

    return sink


def test_build_grid_dataset_bundle_joins_fr_odre_de_mastr_and_validates(tmp_path: Path) -> None:
    sink = _seed_mock_lakehouse(tmp_path / "lakehouse")
    bundle = build_grid_dataset_bundle(
        sink,
        generated_at_utc="2026-12-18T07:00:00Z",
    )

    # Strict schema + zero-PII gates pass with zero errors.
    assert validate_dataset_bundle(bundle) == []
    assert_zero_pii(bundle)
    assert len(serialize_bundle_json(bundle)) <= 1_800_000

    summary = bundle["summary"]
    assert summary["days_tracked"] == 2
    assert summary["fr_substations_total"] == 2
    assert summary["fr_odre_matched_substations"] == 2
    assert summary["de_mastr_bess_operating_mw_total"] == pytest.approx(45.0)
    assert summary["de_mastr_bess_planned_mw_total"] == pytest.approx(280.0)
    assert summary["de_mastr_bess_units_total"] == 3  # Natural person SEE900000000999 excluded
    assert summary["capareseau_delta_events_count"] == 1
    assert summary["mastr_delta_events_count"] == 1

    # Verify 90d spreads & compact daily sparkline rows.
    assert len(bundle["daily_spreads_90d"]["FR"]) == 3
    assert len(bundle["daily_spreads_90d"]["DE-LU"]) == 3
    assert bundle["market_signals_90d"]["FR"]["mean_daily_2h_bess_spread_eur_mwh"] == pytest.approx(
        120.0
    )
    assert bundle["market_signals_90d"]["DE-LU"][
        "mean_daily_2h_bess_spread_eur_mwh"
    ] == pytest.approx(160.0)
    assert bundle["market_signals_90d"]["FR"]["negative_price_hours"] == pytest.approx(6.0)

    nodes_by_id = {n["node_id"]: n for n in bundle["nodes"]}
    assert set(nodes_by_id.keys()) == {
        "FR-POSTE-AVELI",
        "FR-POSTE-DOGNE",
        "DE-AGS-01051",
        "DE-AGS-12071",
    }

    # Verify FR Capareseau + ODRÉ 1:1 join and YoY storage delta (25 MW - 10 MW = +15 MW).
    aveli = nodes_by_id["FR-POSTE-AVELI"]
    assert aveli["voltage_kv"] == pytest.approx(225.0)
    assert aveli["hosting_capacity"]["remaining_allocatable_mw"] == pytest.approx(8.0)
    assert aveli["hosting_capacity"]["remaining_available_mw"] == pytest.approx(8.0)
    assert aveli["storage_pipeline"]["operating_bess_mw"] == pytest.approx(25.0)
    assert aveli["storage_pipeline"]["operating_bess_count"] == 1
    assert aveli["storage_pipeline"]["yoy_storage_delta_mw"] == pytest.approx(15.0)
    assert aveli["storage_pipeline"]["congestion_tier"] == "CRITICAL"
    assert len(aveli["top_bess_assets"]) == 1  # Sub-1 MW unit excluded
    assert aveli["top_bess_assets"][0]["asset_id"] == "17W000001000001A"
    assert aveli["observed_deltas"]["days_tracked"] == 2
    assert len(aveli["observed_deltas"]["recent_events"]) == 1
    assert aveli["observed_deltas"]["recent_events"][0]["event_type"] == "HEADROOM_CHANGE"

    # Verify DE MaStR AGS aggregation, null hosting_capacity, and coordinate precision.
    dith = nodes_by_id["DE-AGS-01051"]
    assert dith["hosting_capacity"] is None
    assert dith["grid_level"] == "TSO_EHV"
    assert dith["operator_name"] == "TenneT TSO GmbH"
    assert dith["coordinates"]["precision"] == "MUNICIPALITY_CENTROID"
    assert dith["storage_pipeline"]["operating_bess_mw"] == pytest.approx(45.0)
    assert dith["storage_pipeline"]["planned_bess_mw"] == pytest.approx(180.0)
    assert dith["storage_pipeline"]["congestion_tier"] == "HIGH"
    assert len(dith["top_bess_assets"]) == 2
    assert dith["top_bess_assets"][0]["power_mw"] == pytest.approx(180.0)
    assert len(dith["observed_deltas"]["recent_events"]) == 1
    assert dith["observed_deltas"]["recent_events"][0]["event_type"] == "NEW_PLANNED_BESS"

    lausitz = nodes_by_id["DE-AGS-12071"]
    assert lausitz["coordinates"]["precision"] == "REGION_CENTROID"
    assert lausitz["coordinates"]["lat"] == pytest.approx(52.4125)

    raw_json = serialize_bundle_json(bundle).decode("utf-8")
    assert "Mustermann" not in raw_json


def test_build_dataset_enforces_size_limit_missing_bronze_and_pii_gate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_sink = LocalArchiveSink(tmp_path / "empty")
    with pytest.raises(SchemaValidationError, match="Missing required bronze snapshots"):
        build_grid_dataset_bundle(empty_sink)

    sink = _seed_mock_lakehouse(tmp_path / "lakehouse")
    with pytest.raises(SchemaValidationError, match="exceeds size budget"):
        build_grid_dataset_bundle(sink, max_bundle_bytes=128)

    # Verify zero-PII gate fires if any PII slips through into final bundle.
    def _inject_pii_bundle(bundle: dict[str, Any]) -> list[str]:
        bundle["nodes"][0]["node_name"] = "Herr Klaus Leak"
        return []

    monkeypatch.setattr("gridcarta_v0.build_dataset.validate_dataset_bundle", _inject_pii_bundle)
    with pytest.raises(PiiLeakError):
        build_grid_dataset_bundle(sink)


def test_build_dataset_cli_writes_validated_json_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    lakehouse_dir = tmp_path / "lakehouse"
    _seed_mock_lakehouse(lakehouse_dir)
    out_file = tmp_path / "sandbox" / "data" / "sample_grid_v0.json"

    exit_code = main(
        [
            "--lakehouse-dir",
            str(lakehouse_dir),
            "--output",
            str(out_file),
        ]
    )
    assert exit_code == 0
    assert out_file.exists()
    heatmap_file = out_file.with_name("market_heatmap_v0.json")
    assert heatmap_file.exists()

    written = json.loads(out_file.read_text(encoding="utf-8"))
    assert validate_dataset_bundle(written) == []
    assert_zero_pii(written)

    written_heatmap = json.loads(heatmap_file.read_text(encoding="utf-8"))
    assert_zero_pii(written_heatmap)
    assert set(written_heatmap["heatmaps"].keys()) == {"FR", "DE-LU"}

    stdout_summary = json.loads(capsys.readouterr().out)
    assert stdout_summary["status"] == "OK"
    assert stdout_summary["bytes"] == out_file.stat().st_size
    assert stdout_summary["heatmap_output"] == str(heatmap_file)
    assert stdout_summary["heatmap_bytes"] == heatmap_file.stat().st_size
    assert stdout_summary["summary"]["selected_nodes_total"] == 4


def test_selection_caps_preserve_region_tso_diversity_and_top_bess_max_8(
    tmp_path: Path,
) -> None:
    sink = _seed_mock_lakehouse(tmp_path / "lakehouse")

    # Overwrite Capareseau with 24 substations across 12 regions (1 congested + 1 open each).
    regions = [
        ("Île-de-France", 48.85, 2.35),
        ("Hauts-de-France", 50.63, 3.06),
        ("Grand Est", 48.58, 7.75),
        ("Normandie", 49.44, 1.09),
        ("Bretagne", 48.11, -1.67),
        ("Pays de la Loire", 47.22, -1.55),
        ("Centre-Val de Loire", 47.90, 1.90),
        ("Bourgogne-Franche-Comté", 47.32, 5.04),
        ("Nouvelle-Aquitaine", 44.84, -0.58),
        ("Occitanie", 43.60, 1.44),
        ("Auvergne-Rhône-Alpes", 45.76, 4.83),
        ("Provence-Alpes-Côte d'Azur", 43.30, 5.37),
    ]
    subs: dict[str, dict[str, Any]] = {}
    for idx, (reg, lat, lon) in enumerate(regions):
        subs[f"CONG{idx:02d}"] = {
            "code": f"CONG{idx:02d}",
            "name": f"Congested {idx}",
            "s3renr_zone": reg.upper(),
            "territory_name": reg,
            "lat": lat,
            "lon": lon,
            "updated_date": "2026-12-18",
            "htb_type": "HTB1",
            "grd1_name": "Enedis",
            "info_cr_mw": 100.0,
            "info_na_mw": 2.0,
            "info_fas3r_mw": 60.0 + idx,
            "info_tx_pct": 98.0,
            "info_qp_keur_mw": 70.0,
        }
        subs[f"OPEN{idx:02d}"] = {
            "code": f"OPEN{idx:02d}",
            "name": f"Open {idx}",
            "s3renr_zone": reg.upper(),
            "territory_name": reg,
            "lat": lat + 0.1,
            "lon": lon + 0.1,
            "updated_date": "2026-12-18",
            "htb_type": "HTA",
            "grd1_name": "Enedis",
            "info_cr_mw": 150.0,
            "info_na_mw": 90.0 + idx,
            "info_fas3r_mw": 0.0,
            "info_tx_pct": 25.0,
            "info_qp_keur_mw": 50.0,
        }
    sink.write_gzip_bytes(
        "bronze/capareseau/dt=2026-12-18/snapshot.json.gz",
        json.dumps({"fetched_at_utc": "2026-12-18T06:15:00Z", "substations_by_code": subs}).encode(
            "utf-8"
        ),
    )

    # Overwrite MaStR with 12 units in one hub (to test top_bess_assets <= 8) + hubs across 4 TSOs.
    mastr_units: dict[str, dict[str, Any]] = {}
    for i in range(12):
        mastr_units[f"SEE9900000000{i:02d}"] = {
            "mastr_id": f"SEE9900000000{i:02d}",
            "unit_name": f"Cluster Unit {i}",
            "operator_name": "TenneT Cluster BESS GmbH",
            "operator_person_type": 517,
            "status_code": "PLANNED",
            "net_power_mw": float(10 + i),
            "usable_energy_mwh": float(20 + 2 * i),
            "bundesland": "Bayern",
            "landkreis": "München",
            "gemeinde": "München",
            "ags": "09162000",
            "lat": 48.137,
            "lon": 11.576,
            "control_area": "TenneT",
            "grid_operator_names": "TenneT TSO GmbH",
        }
    for idx, (ca, bl, ags, lat, lon) in enumerate(
        [
            ("50Hertz", "Brandenburg", "12071000", 51.75, 14.33),
            ("Amprion", "Nordrhein-Westfalen", "05111000", 51.22, 6.77),
            ("TransnetBW", "Baden-Württemberg", "08111000", 48.77, 9.18),
        ]
    ):
        mastr_units[f"SEE88000000000{idx}"] = {
            "mastr_id": f"SEE88000000000{idx}",
            "unit_name": f"{ca} Hub Unit",
            "operator_name": f"{ca} Storage GmbH",
            "operator_person_type": 517,
            "status_code": "OPERATING",
            "net_power_mw": 25.0,
            "usable_energy_mwh": 50.0,
            "bundesland": bl,
            "landkreis": bl,
            "gemeinde": bl,
            "ags": ags,
            "lat": lat,
            "lon": lon,
            "control_area": ca,
            "grid_operator_names": f"{ca} Grid GmbH",
        }
    sink.write_gzip_bytes(
        "bronze/mastr/dt=2026-12-18/storage_ge_1mw.json.gz",
        json.dumps({"fetched_at_utc": "2026-12-18T06:18:00Z", "units_by_id": mastr_units}).encode(
            "utf-8"
        ),
    )

    bundle = build_grid_dataset_bundle(sink, max_fr_nodes=16, max_de_nodes=4)
    assert validate_dataset_bundle(bundle) == []
    assert_zero_pii(bundle)

    fr_nodes = [n for n in bundle["nodes"] if n["country"] == "FR"]
    de_nodes = [n for n in bundle["nodes"] if n["country"] == "DE"]
    assert len(fr_nodes) == 16
    assert len({n["region_name"] for n in fr_nodes}) == 12
    # Must include open-headroom diversity alongside congested hubs.
    assert any(n["storage_pipeline"]["congestion_tier"] == "LOW" for n in fr_nodes)

    assert len(de_nodes) == 4
    by_de_id = {n["node_id"]: n for n in de_nodes}
    assert set(by_de_id.keys()) == {"DE-AGS-09162", "DE-AGS-12071", "DE-AGS-05111", "DE-AGS-08111"}
    assert len(by_de_id["DE-AGS-09162"]["top_bess_assets"]) == 8
    assert by_de_id["DE-AGS-09162"]["top_bess_assets"][0]["power_mw"] == pytest.approx(21.0)


def test_smard_multi_partition_merge_preserves_backfill_history(tmp_path: Path) -> None:
    """Daily SMARD partitions must merge onto historical backfill without truncating depth."""
    sink = _seed_mock_lakehouse(tmp_path / "lakehouse")

    # Add a newer daily partition with 1 day (2026-12-18) plus 1 revised point on Dec 17.
    day_18_start = int(datetime(2026, 12, 18, 0, 0, tzinfo=UTC).timestamp() * 1000)
    dec17_ts = int(datetime(2026, 12, 17, 0, 0, tzinfo=UTC).timestamp() * 1000)
    daily_fr_pts: list[list[float | int]] = [[dec17_ts, 42.5]]
    daily_de_pts: list[list[float | int]] = [[dec17_ts, 55.5]]
    for q in range(96):
        ts = day_18_start + q * 15 * 60 * 1000
        daily_fr_pts.append([ts, 60.0 + (q % 24)])
        daily_de_pts.append([ts, 70.0 + (q % 24)])

    daily_payload = {
        "fetched_at_utc": "2026-12-19T06:20:00Z",
        "series": {
            "254": {"filter_id": 254, "points": daily_fr_pts},
            "4169": {"filter_id": 4169, "points": daily_de_pts},
        },
    }
    sink.write_gzip_bytes(
        "bronze/smard/dt=2026-12-19/series.json.gz",
        json.dumps(daily_payload).encode("utf-8"),
    )

    bundle = build_grid_dataset_bundle(sink)
    assert validate_dataset_bundle(bundle) == []
    # Must retain all 3 original backfill days (Dec 15, 16, 17) + new Dec 18 = 4 days.
    fr_dates = [row["date_utc"] for row in bundle["daily_spreads_90d"]["FR"]]
    de_dates = [row["date_utc"] for row in bundle["daily_spreads_90d"]["DE-LU"]]
    assert fr_dates == ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    assert de_dates == ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]

    heatmap = build_market_heatmap_bundle(sink, dataset_bundle=bundle)
    assert_zero_pii(heatmap)
    # 4 days * 96 quarter-hours per zone * 2 zones = 768 unique intervals.
    assert heatmap["coverage"]["smard_total_intervals"] == 768
    assert heatmap["coverage"]["smard_earliest_date"] == "2026-12-15"
    assert heatmap["coverage"]["smard_latest_date"] == "2026-12-18"
    for zone in ("FR", "DE-LU"):
        matrix = heatmap["heatmaps"][zone]["matrix_eur_mwh"]
        assert len(matrix) == 12
        assert all(len(row) == 24 for row in matrix)
        assert len(heatmap["heatmaps"][zone]["hourly_profile_eur_mwh"]) == 24
    assert len(heatmap["recent_deltas"]) == 1
    assert heatmap["recent_deltas"][0]["asset_id"] == "SEE900000000002"
