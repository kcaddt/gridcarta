"""100% mocked unit tests for the GB NESO TEC & Embedded Register connector."""

from __future__ import annotations

from typing import Any
from unittest import mock

import pytest
from gridcarta_v0 import LICENSE_NESO_OPEN_DATA, PiiLeakError, UpstreamFetchError
from gridcarta_v0.sources.neso_gb import (
    NESO_EMBEDDED_PACKAGE_ID,
    NESO_TEC_PACKAGE_ID,
    NesoProjectRecord,
    diff_neso_snapshots,
    fetch_neso_gb_snapshot,
    parse_neso_register_csv,
)


@pytest.fixture(autouse=True)
def _block_live_network() -> Any:
    """Guarantee zero live network requests occur during NESO GB unit tests."""
    with mock.patch(
        "urllib.request.urlopen",
        side_effect=AssertionError("Live HTTP calls are forbidden in unit tests"),
    ):
        yield


_TEC_CSV_SAMPLE = (
    "\ufeffProject Name,Customer Name,Connection Site,Stage,MW Connected,"
    "MW Increase / Decrease,Cumulative Total Capacity (MW),MW Effective From,"
    "Project Status,Agreement Type,HOST TO,Plant Type,Project ID,Project Number,Gate\n"
    "AGS Calderside BESS,AGS Storage Limited,Wishaw 275kV,1,0,300,300,31/10/2029,"
    "Scoping,Bilateral,SPT,Energy Storage System,a0l8e0000010wexAAA,PRO-002752-1,1\n"
    "AGS Calderside BESS,AGS Storage Limited,Wishaw 275kV,2,0,200,500,31/10/2033,"
    "Scoping,Bilateral,SPT,Energy Storage System,a0l8e0000010wexAAA,PRO-002752-2,1\n"
    "North Sea Wind Farm,Orsted Wind UK Limited,Hornsea 400kV,,400,0,400,01/05/2024,"
    "Built,Bilateral,NGET,Wind Offshore,a0l4L0000005windAA,PRO-000101,\n"
).encode("utf-8")

_EMBEDDED_CSV_SAMPLE = (
    b"Project Name,Customer Name,Connection Site,Stage,MW Connected,"
    b"MW Increase / Decrease,Cumulative Total Capacity (MW),MW Effective From,"
    b"Project Status,HOST TO,Plant Type,Project ID,Project Number,Gate\n"
    b"Clynelish Muir BESS,Opdenergy UK 19 Limited,Brora 132/33kV GSP,,0,50,50,31/10/2030,"
    b"Scoping,SHET,Energy Storage System;PV Array (Photo Voltaic/solar),"
    b"a0l8e0000011zr5AAA,PRO-003597,2\n"
)


def _make_record(
    record_key: str,
    *,
    register: str = "TEC",
    project_id: str = "a0l8e0000010wexAAA",
    project_number: str = "PRO-002752-1",
    project_name: str = "AGS Calderside BESS",
    customer_name: str = "AGS Storage Limited",
    connection_site: str = "Wishaw 275kV",
    stage: str | None = "1",
    mw_connected: float | None = 0.0,
    mw_delta: float | None = 300.0,
    cumulative_total_mw: float | None = 300.0,
    mw_effective_from: str | None = "2029-10-31",
    project_status: str | None = "Scoping",
    agreement_type: str | None = "Bilateral",
    host_to: str | None = "SPT",
    plant_type: str | None = "Energy Storage System",
    gate: str | None = "1",
    is_bess: bool = True,
) -> NesoProjectRecord:
    return NesoProjectRecord(
        record_key=record_key,
        register=register,
        project_id=project_id,
        project_number=project_number,
        project_name=project_name,
        customer_name=customer_name,
        connection_site=connection_site,
        stage=stage,
        mw_connected=mw_connected,
        mw_delta=mw_delta,
        cumulative_total_mw=cumulative_total_mw,
        mw_effective_from=mw_effective_from,
        project_status=project_status,
        agreement_type=agreement_type,
        host_to=host_to,
        plant_type=plant_type,
        gate=gate,
        is_bess=is_bess,
    )


def test_parse_neso_register_csv_preserves_phased_stages_dates_and_bess_flag() -> None:
    """Phased projects sharing a Project ID remain distinct via register + Project Number."""
    records = parse_neso_register_csv(_TEC_CSV_SAMPLE, register="TEC")
    assert len(records) == 3
    assert set(records.keys()) == {
        "TEC:PRO-002752-1",
        "TEC:PRO-002752-2",
        "TEC:PRO-000101",
    }

    stage1 = records["TEC:PRO-002752-1"]
    stage2 = records["TEC:PRO-002752-2"]
    wind = records["TEC:PRO-000101"]

    assert stage1.project_id == stage2.project_id == "a0l8e0000010wexAAA"
    assert stage1.stage == "1"
    assert stage2.stage == "2"
    assert stage1.mw_effective_from == "2029-10-31"
    assert stage2.mw_effective_from == "2033-10-31"
    assert stage1.cumulative_total_mw == pytest.approx(300.0)
    assert stage2.cumulative_total_mw == pytest.approx(500.0)
    assert stage1.gate == "1"
    assert stage1.is_bess is True
    assert wind.is_bess is False
    assert wind.gate is None
    assert wind.mw_connected == pytest.approx(400.0)


def test_fetch_neso_gb_snapshot_downloads_both_registers_and_attaches_provenance() -> None:
    """fetch_neso_gb_snapshot fetches CKAN metadata + raw CSVs for TEC and Embedded registers."""

    def fake_json(url: str, **kwargs: Any) -> Any:
        del kwargs
        if NESO_TEC_PACKAGE_ID in url:
            return {
                "success": True,
                "result": {
                    "name": NESO_TEC_PACKAGE_ID,
                    "license_title": LICENSE_NESO_OPEN_DATA,
                    "resources": [
                        {
                            "id": "tec-res-id",
                            "format": "CSV",
                            "last_modified": "2026-12-18T18:10:11Z",
                            "url": "https://api.neso.energy/download/tec-17-dec-2026.csv",
                        }
                    ],
                },
            }
        if NESO_EMBEDDED_PACKAGE_ID in url:
            return {
                "success": True,
                "result": {
                    "name": NESO_EMBEDDED_PACKAGE_ID,
                    "license_title": LICENSE_NESO_OPEN_DATA,
                    "resources": [
                        {
                            "id": "emb-res-id",
                            "format": "CSV",
                            "last_modified": "2026-12-18T19:45:46Z",
                            "url": "https://api.neso.energy/download/embedded-17-dec-2026.csv",
                        }
                    ],
                },
            }
        raise AssertionError(f"Unexpected CKAN URL: {url}")

    def fake_bytes(url: str, **kwargs: Any) -> bytes:
        del kwargs
        if "tec-17-dec-2026.csv" in url:
            return _TEC_CSV_SAMPLE
        if "embedded-17-dec-2026.csv" in url:
            return _EMBEDDED_CSV_SAMPLE
        raise AssertionError(f"Unexpected CSV URL: {url}")

    snapshot = fetch_neso_gb_snapshot(json_fetcher=fake_json, bytes_fetcher=fake_bytes)
    assert snapshot.tec_row_count == 3
    assert snapshot.embedded_row_count == 1
    assert snapshot.bess_row_count == 3
    assert len(snapshot.records_by_key) == 4
    assert "EMBEDDED:PRO-003597" in snapshot.records_by_key
    assert snapshot.records_by_key["EMBEDDED:PRO-003597"].is_bess is True
    assert snapshot.records_by_key["EMBEDDED:PRO-003597"].gate == "2"
    assert snapshot.raw_tec_csv_bytes == _TEC_CSV_SAMPLE
    assert snapshot.raw_embedded_csv_bytes == _EMBEDDED_CSV_SAMPLE
    assert snapshot.provenance["license"] == LICENSE_NESO_OPEN_DATA
    assert snapshot.tec_last_modified == "2026-12-18T18:10:11Z"
    assert snapshot.embedded_last_modified == "2026-12-18T19:45:46Z"


def test_fetch_neso_gb_snapshot_rejects_malformed_ckan_and_pii_leaks() -> None:
    """Malformed CKAN metadata raises UpstreamFetchError; PII in CSV triggers PiiLeakError."""
    with pytest.raises(UpstreamFetchError, match="CKAN"):
        fetch_neso_gb_snapshot(
            json_fetcher=lambda url, **kw: {"success": False, "result": {}},
            bytes_fetcher=lambda url, **kw: b"",
        )

    pii_csv = _TEC_CSV_SAMPLE.replace(b"AGS Storage Limited", b"Herr Max Mustermann")
    with pytest.raises(PiiLeakError):
        fetch_neso_gb_snapshot(
            json_fetcher=lambda url, **kw: {
                "success": True,
                "result": {
                    "resources": [
                        {
                            "format": "CSV",
                            "last_modified": "2026-12-21T00:00:00Z",
                            "url": "https://api.neso.energy/download/file.csv",
                        }
                    ]
                },
            },
            bytes_fetcher=lambda url, **kw: pii_csv,
        )


def test_diff_neso_snapshots_emits_all_six_queue_transition_events() -> None:
    """diff_neso_snapshots detects additions, removals, date shifts, gates, status, and MW."""
    prev = {
        "TEC:PRO-001": _make_record(
            "TEC:PRO-001",
            project_number="PRO-001",
            mw_effective_from="2029-10-31",
            gate="1",
            project_status="Scoping",
            cumulative_total_mw=100.0,
            mw_connected=0.0,
        ).to_dict(),
        "TEC:PRO-002": _make_record(
            "TEC:PRO-002",
            project_number="PRO-002",
            project_name="Withdrawn Battery Site",
            cumulative_total_mw=50.0,
        ).to_dict(),
    }
    curr = {
        "TEC:PRO-001": _make_record(
            "TEC:PRO-001",
            project_number="PRO-001",
            mw_effective_from="2030-10-31",
            gate="2",
            project_status="Awaiting Consents",
            cumulative_total_mw=150.0,
            mw_connected=25.0,
        ),
        "EMBEDDED:PRO-003": _make_record(
            "EMBEDDED:PRO-003",
            register="EMBEDDED",
            project_number="PRO-003",
            project_name="New Kent BESS",
            cumulative_total_mw=80.0,
        ),
    }

    events = diff_neso_snapshots(prev, curr, prev_date="2026-12-18", curr_date="2026-12-21")
    by_type = {e["event_type"]: e for e in events}

    assert set(by_type.keys()) == {
        "NEW_PROJECT",
        "REMOVED_PROJECT",
        "CONNECTION_DATE_SHIFT",
        "GATE_TRANSITION",
        "STATUS_TRANSITION",
        "CAPACITY_CHANGE",
    }

    date_evt = by_type["CONNECTION_DATE_SHIFT"]
    assert date_evt["record_key"] == "TEC:PRO-001"
    assert date_evt["previous_value"] == "2029-10-31"
    assert date_evt["current_value"] == "2030-10-31"
    assert date_evt["shift_days"] == 365

    gate_evt = by_type["GATE_TRANSITION"]
    assert gate_evt["previous_value"] == "1"
    assert gate_evt["current_value"] == "2"

    status_evt = by_type["STATUS_TRANSITION"]
    assert status_evt["previous_value"] == "Scoping"
    assert status_evt["current_value"] == "Awaiting Consents"

    new_evt = by_type["NEW_PROJECT"]
    assert new_evt["record_key"] == "EMBEDDED:PRO-003"
    assert new_evt["delta_mw"] == pytest.approx(80.0)

    rem_evt = by_type["REMOVED_PROJECT"]
    assert rem_evt["record_key"] == "TEC:PRO-002"
    assert rem_evt["delta_mw"] == pytest.approx(-50.0)

    cap_events = [e for e in events if e["event_type"] == "CAPACITY_CHANGE"]
    cap_fields = {e["field"]: e["delta"] for e in cap_events}
    assert cap_fields["cumulative_total_mw"] == pytest.approx(50.0)
    assert cap_fields["mw_connected"] == pytest.approx(25.0)
