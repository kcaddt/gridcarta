"""100% mocked unit tests for ``gridcarta_v0.collector`` CLI and archival orchestration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from gridcarta_v0 import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    LICENSE_ETALAB_V2,
    LICENSE_NESO_OPEN_DATA,
    UpstreamFetchError,
)
from gridcarta_v0.collector import CollectorFetchers, main, run_collector
from gridcarta_v0.sources.capareseau import CapareseauSnapshot, CapareseauSubstation
from gridcarta_v0.sources.mastr import MastrSnapshot, MastrStorageUnit
from gridcarta_v0.sources.neso_gb import NesoGbSnapshot, NesoProjectRecord
from gridcarta_v0.sources.odre import OdreRaccordementRecord, OdreStorageAsset, OdreStorageBundle
from gridcarta_v0.sources.optional_feeds import OptionalFeedResult
from gridcarta_v0.sources.smard import SmardMode, SmardSeriesResult
from gridcarta_v0.storage_sink import LocalArchiveSink


@pytest.fixture(autouse=True)
def _block_live_network() -> Any:
    """Guarantee zero live network requests can ever occur during collector unit tests."""
    with mock.patch(
        "urllib.request.urlopen",
        side_effect=AssertionError("Live HTTP calls are forbidden in unit tests"),
    ):
        yield


def _make_substation(
    code: str,
    *,
    name: str = "Avelin",
    info_na_mw: float = 40.0,
    info_fas3r_mw: float = 120.0,
    info_tx_pct: float = 80.0,
) -> CapareseauSubstation:
    return CapareseauSubstation(
        code=code,
        name=name,
        s3renr_zone="S3REnR Hauts-de-France",
        region_id="32",
        territory_name="Hauts-de-France",
        lat=50.54,
        lon=3.08,
        x_l93=705000.0,
        y_l93=7049000.0,
        updated_date="2026-12-17",
        htb_type="HTB2",
        grd1_name="Enedis",
        grd2_name=None,
        grdhtb_name="RTE",
        txa_pct=50.0,
        info_tx_pct=info_tx_pct,
        info_ess3r_mw=10.0,
        info_na_mw=info_na_mw,
        info_cr_mw=200.0,
        info_trf="OK",
        info_qp_keur_mw=45.0,
        info_fas3r_mw=info_fas3r_mw,
        rte_cdr_mw=info_na_mw,
        rte_tvx=None,
        rte_ess3r_mw=10.0,
        rte_fas3r_mw=info_fas3r_mw,
        grd1_fas3r_mw=0.0,
        grd1_cdr_mw=15.0,
        grd1_ess3r_mw=0.0,
        grd1_ptre_mva=40.0,
        grd1_tre_count=2.0,
        grd1_tvx=None,
        grd2_fas3r_mw=None,
        grd2_cdr_mw=None,
        grd2_ess3r_mw=None,
        grd2_ptre_mva=None,
        grd2_tre_count=None,
        grd2_tvx=None,
        grdhtb_tvx=None,
        grdhtb_ess3r_mw=None,
        grdhtb_fas3r_mw=None,
        grdhtb_cdr_mw=None,
        raw_metrics={
            "INFO_NA": info_na_mw,
            "INFO_FAS3R": info_fas3r_mw,
            "INFO_TX": info_tx_pct,
            "INFO_QP": 45.0,
            "RTE_CDR": info_na_mw,
            "RTE_FAS3R": info_fas3r_mw,
            "GRD1_CDR": 15.0,
            "GRD1_FAS3R": 0.0,
            "RTE_TVX": None,
            "GRD1_TVX": None,
        },
    )


def _make_capareseau_snapshot(info_na_mw: float = 40.0) -> CapareseauSnapshot:
    sub = _make_substation("AVELI", info_na_mw=info_na_mw)
    return CapareseauSnapshot(
        fetched_at_utc="2026-12-18T06:15:00Z",
        national_csv_url="https://www.capareseau.fr/medias/test-uuid",
        raw_csv_bytes=b"\xef\xbb\xbfCode;Nom;INFO_NA\nAVELI;Avelin;40\n",
        region_urls={"32": "https://www.capareseau.fr/medias/reg-32"},
        raw_region_payloads={"32": [{"code": "AVELI"}]},
        substations_by_code={"AVELI": sub},
        provenance={
            "source_id": "capareseau_s3renr",
            "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
            "fetched_at_utc": "2026-12-18T06:15:00Z",
        },
    )


def _make_smard_bundle(mode: SmardMode = "daily") -> dict[int, SmardSeriesResult]:
    return {
        4169: SmardSeriesResult(
            filter_id=4169,
            series_key="de_lu_da_price",
            label="DE-LU Day-Ahead Wholesale Price",
            bidding_zone="DE-LU",
            unit="EUR/MWh",
            resolution="quarterhour",
            isp_minutes=15,
            mode=mode,
            fetched_at_utc="2026-12-18T06:16:00Z",
            index_url="https://www.smard.de/app/chart_data/4169/DE/index_quarterhour.json",
            chunk_timestamps=(1765756800000,),
            points=((1765756800000, 82.5), (1765757700000, -5.0)),
            first_timestamp_utc="2025-12-15T00:00:00Z",
            last_timestamp_utc="2025-12-15T00:15:00Z",
            license=LICENSE_CC_BY_4_0,
            attribution="Bundesnetzagentur | SMARD.de",
            raw_chunks={1765756800000: {"series": [[1765756800000, 82.5]]}},
            provenance={"source_id": "smard_de_lu_da_price", "license": LICENSE_CC_BY_4_0},
        ),
        254: SmardSeriesResult(
            filter_id=254,
            series_key="fr_da_price",
            label="FR Day-Ahead Wholesale Price",
            bidding_zone="FR",
            unit="EUR/MWh",
            resolution="quarterhour",
            isp_minutes=15,
            mode=mode,
            fetched_at_utc="2026-12-18T06:16:00Z",
            index_url="https://www.smard.de/app/chart_data/254/DE/index_quarterhour.json",
            chunk_timestamps=(1765756800000,),
            points=((1765756800000, 70.0),),
            first_timestamp_utc="2025-12-15T00:00:00Z",
            last_timestamp_utc="2025-12-15T00:00:00Z",
            license=LICENSE_CC_BY_4_0,
            attribution="Bundesnetzagentur | SMARD.de",
            raw_chunks={1765756800000: {"series": [[1765756800000, 70.0]]}},
            provenance={"source_id": "smard_fr_da_price", "license": LICENSE_CC_BY_4_0},
        ),
    }


def _make_mastr_unit(
    mastr_id: str,
    *,
    status_code: str = "PLANNED",
    net_power_mw: float = 20.0,
    operator_name: str = "Nordsee Speicher GmbH",
) -> MastrStorageUnit:
    return MastrStorageUnit(
        mastr_id=mastr_id,
        unit_name="Heide Grossspeicher",
        operator_name=operator_name,
        operator_mastr_id="ABR900000000001",
        operator_person_type=517,
        status_id=31 if status_code == "PLANNED" else 35,
        status_code=status_code,
        status_label_de="In Planung" if status_code == "PLANNED" else "In Betrieb",
        net_power_kw=net_power_mw * 1000.0,
        net_power_mw=net_power_mw,
        gross_power_kw=net_power_mw * 1000.0,
        gross_power_mw=net_power_mw,
        usable_energy_kwh=net_power_mw * 2000.0,
        usable_energy_mwh=net_power_mw * 2.0,
        storage_technology="Batterie",
        bundesland="Schleswig-Holstein",
        landkreis="Dithmarschen",
        gemeinde="Heide",
        ags="01051044",
        postal_code="25746",
        lat=54.19,
        lon=9.09,
        grid_operator_names="Schleswig-Holstein Netz AG",
        control_area="TenneT",
        voltage_level="Hochspannung",
        commissioning_date=None,
        planned_commissioning_date="2027-06-01",
        last_updated_date="2026-12-17",
    )


def _make_mastr_snapshot(units: dict[str, MastrStorageUnit]) -> MastrSnapshot:
    return MastrSnapshot(
        fetched_at_utc="2026-12-18T06:17:00Z",
        status_ids=(35, 31),
        min_net_power_kw=1000.0,
        total_raw_fetched=len(units) + 2,
        excluded_pii_count=2,
        excluded_non_storage_or_small_count=0,
        units_by_id=units,
        provenance={"source_id": "mastr_bess", "license": LICENSE_DL_DE_BY_2_0},
    )


def _make_odre_bundle(mode: str = "daily") -> OdreStorageBundle:
    ds_id = "registre-national-installation-production-stockage-electricite-agrege-311225"
    asset = OdreStorageAsset(
        dataset_id=ds_id,
        snapshot_year=2025,
        codeeicresourceobject="17W000000001",
        nominstallation="Avelin Stockage 1",
        postesource="AVELI",
        technologie="Batterie",
        puismaxinstallee_kw=30000.0,
        puismaxinstallee_mw=30.0,
        puismaxrac_kw=30000.0,
        puismaxrac_mw=30.0,
        energiestockable_kwh=60000.0,
        energiestockable_mwh=60.0,
        tensionraccordement="HTB",
        gestionnaire="RTE",
        regime="En service",
        datemiseenservice="2025-11-01",
        commune="Avelin",
        departement="Nord",
        region="Hauts-de-France",
    )
    racc = OdreRaccordementRecord(
        code_insee_region="32",
        region="Hauts-de-France",
        code_insee_ancienne_region=None,
        ancienne_region=None,
        filiere="Stockage",
        reseau="RTE",
        projects_in_development_mw=420.0,
        reference_field="projets_en_developpement_2025_mw",
    )
    typed_mode: Any = mode
    return OdreStorageBundle(
        fetched_at_utc="2026-12-18T06:18:00Z",
        mode=typed_mode,
        datasets_fetched=(ds_id,),
        assets_by_dataset={ds_id: [asset]},
        raw_records_by_dataset={ds_id: [{"postesource": "AVELI"}]},
        raccordement_enr=[racc],
        raw_raccordement_records=[{"region": "Hauts-de-France"}],
        provenance=[{"source_id": f"odre_{ds_id}", "license": LICENSE_ETALAB_V2}],
    )


def _make_neso_gb_snapshot(
    *,
    effective_date: str = "2029-10-31",
    gate: str = "1",
    customer_name: str = "AGS Storage Limited",
) -> NesoGbSnapshot:
    rec = NesoProjectRecord(
        record_key="TEC:PRO-002752-1",
        register="TEC",
        project_id="a0l8e0000010wexAAA",
        project_number="PRO-002752-1",
        project_name="AGS Calderside BESS",
        customer_name=customer_name,
        connection_site="Wishaw 275kV",
        stage="1",
        mw_connected=0.0,
        mw_delta=300.0,
        cumulative_total_mw=300.0,
        mw_effective_from=effective_date,
        project_status="Scoping",
        agreement_type="Bilateral",
        host_to="SPT",
        plant_type="Energy Storage System",
        gate=gate,
        is_bess=True,
    )
    return NesoGbSnapshot(
        fetched_at_utc="2026-12-18T06:15:30Z",
        tec_csv_url="https://api.neso.energy/download/tec.csv",
        embedded_csv_url="https://api.neso.energy/download/embedded.csv",
        tec_last_modified="2026-12-18T18:10:11Z",
        embedded_last_modified="2026-12-18T19:45:46Z",
        raw_tec_csv_bytes=b"Project Name,Customer Name\nAGS Calderside BESS,AGS Storage Limited\n",
        raw_embedded_csv_bytes=b"Project Name,Customer Name\n",
        tec_row_count=1,
        embedded_row_count=0,
        bess_row_count=1,
        records_by_key={"TEC:PRO-002752-1": rec},
        provenance={"source_id": "neso_gb_tec_embedded", "license": LICENSE_NESO_OPEN_DATA},
    )


def _make_optional_skipped(*, env: Any = None) -> dict[str, OptionalFeedResult]:
    del env
    return {
        "netztransparenz_redispatch": OptionalFeedResult(
            source="netztransparenz_redispatch",
            status="SKIPPED_NO_CREDENTIALS",
            missing_env_vars=(
                "GRIDCARTA_NETZTRANSPARENZ_CLIENT_ID",
                "GRIDCARTA_NETZTRANSPARENZ_CLIENT_SECRET",
            ),
        ),
        "entsoe_afrr": OptionalFeedResult(
            source="entsoe_afrr",
            status="SKIPPED_NO_CREDENTIALS",
            missing_env_vars=("GRIDCARTA_ENTSOE_API_TOKEN",),
        ),
        "entsoe_mfrr": OptionalFeedResult(
            source="entsoe_mfrr",
            status="SKIPPED_NO_CREDENTIALS",
            missing_env_vars=("GRIDCARTA_ENTSOE_API_TOKEN",),
        ),
    }


def _make_optional_ok(*, env: Any = None) -> dict[str, OptionalFeedResult]:
    del env
    return {
        "netztransparenz_redispatch": OptionalFeedResult(
            source="netztransparenz_redispatch",
            status="OK",
            endpoint="https://ds.netztransparenz.de/api/v1/data/Redispatch/start/end",
            fetched_at_utc="2026-12-18T06:19:00Z",
            record_count=2,
            payload=[{"id": 1}, {"id": 2}],
            message="Fetched 2 records",
        ),
    }


class TestCollectorModesAndDeltas:
    """Tests for ``daily``, ``weekly``, ``v0_init``, ``backfill``, and ``--dry-run``."""

    def test_daily_t0_to_t1_writes_capareseau_deltas_and_manifest_sha256(
        self,
        tmp_path: Path,
    ) -> None:
        """Daily runs across t0 -> t1 produce bronze snapshots, silver deltas, and exact SHA-256."""
        sink = LocalArchiveSink(tmp_path)
        smard_modes_seen: list[str] = []

        def fake_smard(*, mode: SmardMode = "daily", start_year: int = 2022) -> Any:
            del start_year
            smard_modes_seen.append(mode)
            return _make_smard_bundle(mode)

        # Day 0 (t0)
        f_t0 = CollectorFetchers(
            capareseau=lambda: _make_capareseau_snapshot(info_na_mw=40.0),
            smard=fake_smard,
            neso_gb=lambda: _make_neso_gb_snapshot(effective_date="2029-10-31", gate="1"),
            optional_feeds=_make_optional_skipped,
        )
        m0, code0 = run_collector(mode="daily", sink=sink, run_date="2026-12-17", fetchers=f_t0)
        assert code0 == 0
        assert m0["overall_status"] == "OK"
        assert m0["sources"]["capareseau"]["previous_snapshot_date"] is None
        assert m0["sources"]["capareseau"]["delta_events_count"] == 0
        assert m0["sources"]["neso_gb"]["record_count"] == 1
        assert m0["sources"]["neso_gb"]["delta_events_count"] == 0
        assert m0["sources"]["entsoe_afrr"]["status"] == "SKIPPED_NO_CREDENTIALS"
        assert sink.list_keys("silver/deltas/capareseau/") == []
        assert sink.list_keys("silver/deltas/neso_gb/") == []

        # Verify SHA-256 of raw CSV artifact matches persisted decompressed bytes
        csv_art = m0["sources"]["capareseau"]["artifacts"][1]
        assert csv_art["key"] == "bronze/capareseau/dt=2026-12-17/national.csv.gz"
        persisted_csv = sink.read_gzip_bytes(csv_art["key"])
        assert csv_art["sha256"] == hashlib.sha256(persisted_csv).hexdigest()

        # Day 1 (t1): headroom drops 40 -> 25 MW + NESO connection date shifts + optional feed OK
        f_t1 = CollectorFetchers(
            capareseau=lambda: _make_capareseau_snapshot(info_na_mw=25.0),
            smard=fake_smard,
            neso_gb=lambda: _make_neso_gb_snapshot(effective_date="2030-10-31", gate="2"),
            optional_feeds=_make_optional_ok,
        )
        m1, code1 = run_collector(mode="daily", sink=sink, run_date="2026-12-18", fetchers=f_t1)
        assert code1 == 0
        assert smard_modes_seen == ["daily", "daily"]
        assert m1["sources"]["capareseau"]["previous_snapshot_date"] == "2026-12-17"
        assert m1["sources"]["capareseau"]["delta_events_count"] >= 1
        assert m1["sources"]["neso_gb"]["previous_snapshot_date"] == "2026-12-17"
        assert m1["sources"]["neso_gb"]["delta_events_count"] == 2
        assert m1["sources"]["netztransparenz_redispatch"]["status"] == "OK"
        assert (
            "bronze/optional/netztransparenz_redispatch/dt=2026-12-18/feed.json.gz"
            in sink.list_keys("bronze/optional/")
        )

        delta_raw = sink.read_gzip_bytes("silver/deltas/capareseau/dt=2026-12-18.jsonl.gz")
        events = [json.loads(line) for line in delta_raw.decode("utf-8").splitlines() if line]
        assert any(e["event_type"] == "HEADROOM_CHANGE" and e["delta"] == -15.0 for e in events)
        neso_delta_raw = sink.read_gzip_bytes("silver/deltas/neso_gb/dt=2026-12-18.jsonl.gz")
        neso_events = [
            json.loads(line) for line in neso_delta_raw.decode("utf-8").splitlines() if line
        ]
        assert {e["event_type"] for e in neso_events} == {
            "CONNECTION_DATE_SHIFT",
            "GATE_TRANSITION",
        }
        assert "bronze/_manifests/dt=2026-12-18_daily.json" in sink.list_keys("bronze/_manifests/")

    def test_weekly_t0_to_t1_writes_mastr_deltas_and_blocks_pii(self, tmp_path: Path) -> None:
        """Weekly mode archives MaStR + ODRE, computes MaStR deltas, and blocks PII leaks."""
        sink = LocalArchiveSink(tmp_path)
        u0 = {"SEE001": _make_mastr_unit("SEE001", status_code="PLANNED", net_power_mw=20.0)}
        u1 = {
            "SEE001": _make_mastr_unit("SEE001", status_code="OPERATING", net_power_mw=25.0),
            "SEE002": _make_mastr_unit("SEE002", status_code="PLANNED", net_power_mw=50.0),
        }

        m0, code0 = run_collector(
            mode="weekly",
            sink=sink,
            run_date="2026-12-11",
            fetchers=CollectorFetchers(
                mastr=lambda: _make_mastr_snapshot(u0),
                odre=lambda mode="daily": _make_odre_bundle(mode),
            ),
        )
        assert code0 == 0
        assert "capareseau" not in m0["sources"]
        assert "smard" not in m0["sources"]

        m1, code1 = run_collector(
            mode="weekly",
            sink=sink,
            run_date="2026-12-18",
            fetchers=CollectorFetchers(
                mastr=lambda: _make_mastr_snapshot(u1),
                odre=lambda mode="daily": _make_odre_bundle(mode),
            ),
        )
        assert code1 == 0
        assert m1["sources"]["mastr"]["previous_snapshot_date"] == "2026-12-11"
        delta_raw = sink.read_gzip_bytes("silver/deltas/mastr_bess/dt=2026-12-18.jsonl.gz")
        events = [json.loads(line) for line in delta_raw.decode("utf-8").splitlines() if line]
        event_types = {e["event_type"] for e in events}
        assert {"STATUS_TRANSITION", "CAPACITY_CHANGE", "NEW_PLANNED_BESS"}.issubset(event_types)

        # Inject natural-person PII into MaStR snapshot -> collector must fail & NOT persist it
        pii_units = {
            "SEE999": _make_mastr_unit("SEE999", operator_name="Herr Max Mustermann"),
        }
        m_pii, code_pii = run_collector(
            mode="weekly",
            sink=sink,
            run_date="2026-12-25",
            fetchers=CollectorFetchers(
                mastr=lambda: _make_mastr_snapshot(pii_units),
                odre=lambda mode="daily": _make_odre_bundle(mode),
            ),
        )
        assert code_pii == 1
        assert m_pii["overall_status"] == "FAILED"
        assert "mastr" in m_pii["required_failures"]
        assert "bronze/mastr/dt=2026-12-25/storage_ge_1mw.json.gz" not in sink.list_keys(
            "bronze/mastr/"
        )

    def test_v0_init_and_backfill_modes_and_dry_run(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """v0_init runs all sources with SMARD v0_90d; backfill runs SMARD>=2022 + ODRE backfill."""
        calls: list[tuple[str, Any]] = []

        def fake_cap() -> CapareseauSnapshot:
            calls.append(("capareseau", None))
            return _make_capareseau_snapshot()

        def fake_smard(
            *,
            mode: SmardMode = "daily",
            start_year: int = 2022,
        ) -> dict[int, SmardSeriesResult]:
            calls.append(("smard", (mode, start_year)))
            return _make_smard_bundle(mode)

        def fake_odre(*, mode: str = "daily") -> OdreStorageBundle:
            calls.append(("odre", mode))
            return _make_odre_bundle(mode)

        def fake_mastr() -> MastrSnapshot:
            calls.append(("mastr", None))
            return _make_mastr_snapshot({"SEE001": _make_mastr_unit("SEE001")})

        fetchers = CollectorFetchers(
            capareseau=fake_cap,
            smard=fake_smard,
            odre=fake_odre,
            mastr=fake_mastr,
            neso_gb=lambda: _make_neso_gb_snapshot(),
            optional_feeds=_make_optional_skipped,
        )

        # Dry-run v0_init writes zero files to disk
        dry_dir = tmp_path / "dry"
        exit_dry = main(
            ["--mode=v0_init", f"--local-dir={dry_dir}", "--date=2026-12-18", "--dry-run"],
            fetchers=fetchers,
            env={},
        )
        assert exit_dry == 0
        stdout_payload = json.loads(capsys.readouterr().out)
        assert stdout_payload["dry_run"] is True
        assert stdout_payload["overall_status"] == "OK"
        assert ("smard", ("v0_90d", 2022)) in calls
        assert ("odre", "daily") in calls
        assert LocalArchiveSink(dry_dir).list_keys() == []

        # Backfill mode invokes SMARD backfill (start_year=2022) and ODRE backfill only
        calls.clear()
        bf_dir = tmp_path / "backfill"
        exit_bf = main(
            ["--mode=backfill", f"--local-dir={bf_dir}", "--date=2026-12-18"],
            fetchers=fetchers,
            env={},
        )
        assert exit_bf == 0
        bf_manifest = json.loads(capsys.readouterr().out)
        assert set(bf_manifest["sources"].keys()) == {"smard", "odre"}
        assert calls == [("smard", ("backfill", 2022)), ("odre", "backfill")]

    def test_required_upstream_failure_returns_nonzero_exit_code(self, tmp_path: Path) -> None:
        """Critical upstream error returns exit code 1 while recording manifest details."""
        sink = LocalArchiveSink(tmp_path)

        def fail_capareseau() -> CapareseauSnapshot:
            raise UpstreamFetchError("Capareseau HTTP 503", status_code=503)

        manifest, code = run_collector(
            mode="daily",
            sink=sink,
            run_date="2026-12-18",
            fetchers=CollectorFetchers(
                capareseau=fail_capareseau,
                smard=lambda *, mode="daily", start_year=2022: _make_smard_bundle(mode),
                neso_gb=lambda: _make_neso_gb_snapshot(),
                optional_feeds=_make_optional_skipped,
            ),
        )
        assert code == 1
        assert manifest["overall_status"] == "FAILED"
        assert manifest["required_failures"] == ["capareseau"]
        # SMARD still succeeded and persisted cleanly despite Capareseau failure
        assert manifest["sources"]["smard"]["status"] == "OK"
        assert "bronze/_manifests/dt=2026-12-18_daily.json" in sink.list_keys("bronze/_manifests/")

    def test_optional_feed_error_is_nonfatal_and_env_bucket_wires_gcs_sink(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Optional feed outage exits 0; GRIDCARTA_GCS_BUCKET wires GcsArchiveSink cleanly."""
        sink = LocalArchiveSink(tmp_path)

        def fail_optional(*, env: Any = None) -> dict[str, OptionalFeedResult]:
            del env
            raise UpstreamFetchError("Netztransparenz maintenance window", status_code=503)

        manifest, code = run_collector(
            mode="daily",
            sink=sink,
            run_date="2026-12-18",
            fetchers=CollectorFetchers(
                capareseau=lambda: _make_capareseau_snapshot(),
                smard=lambda *, mode="daily", start_year=2022: _make_smard_bundle(mode),
                neso_gb=lambda: _make_neso_gb_snapshot(),
                optional_feeds=fail_optional,
            ),
        )
        assert code == 0
        assert manifest["overall_status"] == "OK"
        assert manifest["sources"]["optional_feeds"]["status"] == "ERROR"

        # Verify CLI resolves GRIDCARTA_GCS_BUCKET from env (matching Cloud Run Job runbook)
        fake_gcs = LocalArchiveSink(tmp_path / "gcs_stub")
        with mock.patch(
            "gridcarta_v0.collector.create_archive_sink",
            return_value=fake_gcs,
        ) as factory_mock:
            exit_code = main(
                ["--mode=daily", "--date=2026-12-18", "--dry-run"],
                fetchers=CollectorFetchers(
                    capareseau=lambda: _make_capareseau_snapshot(),
                    smard=lambda *, mode="daily", start_year=2022: _make_smard_bundle(mode),
                    neso_gb=lambda: _make_neso_gb_snapshot(),
                    optional_feeds=_make_optional_skipped,
                ),
                env={"GRIDCARTA_GCS_BUCKET": "gridcarta-lakehouse-marble-fund"},
            )
        assert exit_code == 0
        _ = capsys.readouterr()
        factory_mock.assert_called_once_with(
            gcs_bucket="gridcarta-lakehouse-marble-fund",
            local_root="data/02-gridcarta-grid/lakehouse",
            prefix="",
        )

        with pytest.raises(ValueError):
            run_collector(mode="daily", sink=sink, run_date="2026-02-30")
