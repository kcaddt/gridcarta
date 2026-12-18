"""Unit tests for GridCarta V0 HTTP client, archive sinks, validation, PII gate, and analytics."""

from __future__ import annotations

import copy
import datetime
import io
import json
import math
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from gridcarta_v0 import (
    LICENSE_CAPARESEAU_PUBLIC_REUSE,
    LICENSE_CC_BY_4_0,
    LICENSE_DL_DE_BY_2_0,
    ArchiveSinkError,
    PiiLeakError,
    UpstreamFetchError,
)
from gridcarta_v0.http_client import (
    DEFAULT_USER_AGENT,
    fetch_bytes,
    fetch_json,
    fetch_text,
)
from gridcarta_v0.storage_sink import (
    ArchiveSink,
    GcsArchiveSink,
    LocalArchiveSink,
    create_archive_sink,
)
from gridcarta_v0.validation import (
    assert_zero_pii,
    compute_daily_bess_spreads,
    summarize_market_signals_90d,
    validate_dataset_bundle,
    validate_node_record,
)


class _FakeHttpResponse:
    """Minimal context-manager stand-in for ``urllib.request.urlopen`` responses."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHttpResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _http_error(
    url: str,
    code: int,
    *,
    retry_after: str | None = None,
) -> urllib.error.HTTPError:
    """Build a synthetic ``urllib.error.HTTPError`` for mocked HTTP tests."""
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError(url, code, f"HTTP {code}", headers, io.BytesIO(b"error"))


@pytest.fixture
def valid_fr_node() -> dict[str, Any]:
    """Return a complete, schema-valid French substation telemetry record."""
    return {
        "schema_version": "1.0.0",
        "node_id": "FR-POSTE-AVELIN",
        "node_name": "Poste Source Avelin 400kV",
        "country": "FR",
        "bidding_zone": "FR",
        "grid_level": "TSO_EHV",
        "voltage_kv": 400.0,
        "operator_name": "RTE",
        "region_name": "Hauts-de-France",
        "coordinates": {
            "lat": 50.5402,
            "lon": 3.0819,
            "precision": "EXACT_SUBSTATION",
        },
        "hosting_capacity": {
            "s3renr_zone": "S3REnR Hauts-de-France",
            "reserved_capacity_mw": 240.0,
            "remaining_allocatable_mw": 45.5,
            "queue_s3renr_mw": 180.0,
            "remaining_available_mw": 12.5,
            "fill_rate_pct": 94.8,
            "quote_part_keur_mw": 48.2,
            "planned_works_note": "Transformer reinforcement planned Q4 2027",
            "capareseau_updated_date": "2026-12-15",
        },
        "storage_pipeline": {
            "operating_bess_mw": 30.0,
            "planned_bess_mw": 120.0,
            "operating_bess_count": 1,
            "planned_bess_count": 2,
            "yoy_storage_delta_mw": 50.0,
            "congestion_tier": "CRITICAL",
        },
        "market_signals_90d": {
            "window_start_utc": "2026-09-20T00:00:00Z",
            "window_end_utc": "2026-12-18T23:59:59Z",
            "isp_minutes": 15,
            "negative_price_intervals_count": 160,
            "negative_price_hours": 40.0,
            "min_price_eur_mwh": -35.5,
            "max_price_eur_mwh": 245.0,
            "mean_daily_2h_bess_spread_eur_mwh": 74.25,
            "mean_daily_4h_bess_spread_eur_mwh": 58.1,
            "de_minus_fr_mean_spread_eur_mwh": 14.8,
        },
        "observed_deltas": {
            "days_tracked": 14,
            "first_snapshot_utc": "2026-12-05T06:15:00Z",
            "latest_snapshot_utc": "2026-12-18T06:15:00Z",
            "recent_events": [
                {
                    "event_utc": "2026-12-18T06:15:00Z",
                    "event_type": "HEADROOM_CHANGE",
                    "field": "hosting_capacity.remaining_available_mw",
                    "previous_value": 25.0,
                    "current_value": 12.5,
                    "delta_mw": -12.5,
                    "summary": "Remaining available hosting capacity decreased by 12.5 MW.",
                }
            ],
        },
        "top_bess_assets": [
            {
                "asset_id": "ODRE-BESS-001",
                "asset_name": "Avelin Stockage Phase 1",
                "operator_entity_name": "Nord Grid Storage SAS",
                "power_mw": 30.0,
                "energy_mwh": 60.0,
                "status": "OPERATING",
                "commissioning_date": "2025-11-01",
                "source_system": "ODRE",
            }
        ],
        "provenance": {
            "generated_at_utc": "2026-12-18T06:30:00Z",
            "sources": [
                {
                    "source_id": "capareseau_s3renr",
                    "dataset_name": "Capareseau S3REnR Daily Substation Snapshot",
                    "publisher": "RTE / Enedis",
                    "source_url": "https://www.capareseau.fr/region/32",
                    "license": LICENSE_CAPARESEAU_PUBLIC_REUSE,
                    "fetched_at_utc": "2026-12-18T06:15:00Z",
                    "attribution_text": "Source: Capareseau (RTE, Enedis, ELD)",
                    "archive_key": "bronze/capareseau/2026-12-18/backup.csv.gz",
                },
                {
                    "source_id": "smard_da_prices",
                    "dataset_name": "SMARD 15-min Day-Ahead Prices",
                    "publisher": "Bundesnetzagentur",
                    "source_url": "https://www.smard.de/app/chart_data/254/DE/index_quarterhour.json",
                    "license": LICENSE_CC_BY_4_0,
                    "fetched_at_utc": "2026-12-18T06:16:00Z",
                    "attribution_text": "Bundesnetzagentur | SMARD.de (CC BY 4.0)",
                    "archive_key": "bronze/smard/2026-12-18/254.json.gz",
                },
            ],
        },
    }


@pytest.fixture
def valid_de_node(valid_fr_node: dict[str, Any]) -> dict[str, Any]:
    """Return a complete, schema-valid German regional grid node telemetry record."""
    node = copy.deepcopy(valid_fr_node)
    node.update(
        {
            "node_id": "DE-AGS-01051",
            "node_name": "Landkreis Dithmarschen (Tennet North)",
            "country": "DE",
            "bidding_zone": "DE-LU",
            "grid_level": "DSO_HV",
            "voltage_kv": 110.0,
            "operator_name": "Schleswig-Holstein Netz AG",
            "region_name": "Schleswig-Holstein",
            "coordinates": {
                "lat": 54.1301,
                "lon": 9.1052,
                "precision": "DISTRICT_CENTROID",
            },
            "hosting_capacity": None,
            "observed_deltas": {
                "days_tracked": 7,
                "first_snapshot_utc": "2026-12-12T06:15:00Z",
                "latest_snapshot_utc": "2026-12-18T06:15:00Z",
                "recent_events": [
                    {
                        "event_utc": "2026-12-18T06:15:00Z",
                        "event_type": "NEW_PLANNED_BESS",
                        "field": "storage_pipeline.planned_bess_mw",
                        "previous_value": 100.0,
                        "current_value": 150.0,
                        "delta_mw": 50.0,
                        "summary": "New 50 MW corporate BESS registered in MaStR.",
                    }
                ],
            },
            "top_bess_assets": [
                {
                    "asset_id": "SEE900000000001",
                    "asset_name": "Heide Grossspeicher 1",
                    "operator_entity_name": "Nordsee Speicher GmbH",
                    "power_mw": 50.0,
                    "energy_mwh": 100.0,
                    "status": "PLANNED",
                    "commissioning_date": "2027-06-01",
                    "source_system": "MASTR",
                }
            ],
        }
    )
    node["provenance"]["sources"] = [
        {
            "source_id": "mastr_bess",
            "dataset_name": "Marktstammdatenregister Utility-Scale Storage",
            "publisher": "Bundesnetzagentur",
            "source_url": "https://www.marktstammdatenregister.de/MaStR",
            "license": LICENSE_DL_DE_BY_2_0,
            "fetched_at_utc": "2026-12-18T06:17:00Z",
            "attribution_text": "Bundesnetzagentur | MaStR (DL-DE-BY-2.0)",
            "archive_key": "bronze/mastr/2026-12-18/bess.json.gz",
        }
    ]
    return node


class TestHttpClient:
    """Tests for ``gridcarta_v0.http_client``."""

    def test_fetch_json_retries_429_retry_after_and_urlerror(self) -> None:
        """Retries 429 (honoring bounded Retry-After) and URLError, then returns JSON."""
        captured: list[tuple[Any, float | None]] = []
        sleeps: list[float] = []

        def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeHttpResponse:
            captured.append((req, timeout))
            if len(captured) == 1:
                raise _http_error(req.full_url, 429, retry_after="12")
            if len(captured) == 2:
                raise urllib.error.URLError("connection reset")
            if len(captured) == 3:
                raise _http_error(req.full_url, 503)
            return _FakeHttpResponse(b'{"records": [1, 2]}')

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            payload = fetch_json(
                "https://api.gridcarta.test/v1/data",
                timeout=15.0,
                max_retries=3,
                backoff_base_seconds=1.0,
                backoff_max_seconds=5.0,
                sleep_fn=sleeps.append,
            )

        assert payload == {"records": [1, 2]}
        # Attempt 0: Retry-After=12 capped to max 5.0; attempt 1: 2.0; attempt 2: 4.0
        assert sleeps == [5.0, 2.0, 4.0]
        req, timeout = captured[0]
        assert timeout == 15.0
        assert req.get_header("User-agent") == DEFAULT_USER_AGENT
        assert req.get_header("Connection") == "close"
        assert req.get_header("Accept") == "application/json"

    def test_non_retryable_4xx_fails_fast_and_redacts_tokens(self) -> None:
        """Non-retryable 404 fails immediately without sleeping and redacts query secrets."""
        sleeps: list[float] = []
        secret_url = (
            "https://web-api.tp.entsoe.eu/api"
            "?securityToken=MY_TOP_SECRET_TOKEN&documentType=A44&api_key=RAW_KEY"
        )

        with mock.patch(
            "urllib.request.urlopen",
            side_effect=_http_error(secret_url, 404),
        ):
            with pytest.raises(UpstreamFetchError) as exc_info:
                fetch_bytes(secret_url, max_retries=3, sleep_fn=sleeps.append)

        assert sleeps == []
        assert exc_info.value.status_code == 404
        assert "MY_TOP_SECRET_TOKEN" not in str(exc_info.value)
        assert "RAW_KEY" not in str(exc_info.value)
        assert "MY_TOP_SECRET_TOKEN" not in (exc_info.value.url or "")
        assert "documentType=A44" in str(exc_info.value)

    def test_retry_exhaustion_raises_upstream_fetch_error(self) -> None:
        """Exhausting retryable 502 responses raises UpstreamFetchError with last status code."""
        sleeps: list[float] = []
        url = "https://www.smard.de/app/chart_data/4169/DE/index_quarterhour.json"

        with mock.patch(
            "urllib.request.urlopen",
            side_effect=_http_error(url, 502),
        ):
            with pytest.raises(UpstreamFetchError) as exc_info:
                fetch_bytes(url, max_retries=2, backoff_base_seconds=0.5, sleep_fn=sleeps.append)

        assert exc_info.value.status_code == 502
        assert sleeps == [0.5, 1.0]

    def test_rejects_disallowed_schemes_and_invalid_payloads(self) -> None:
        """Blocks file:// URLs and wraps malformed JSON or UTF-8 decode failures."""
        with pytest.raises(UpstreamFetchError):
            fetch_bytes("file:///etc/passwd")

        with pytest.raises(ValueError):
            fetch_bytes("https://example.com", timeout=0.0)

        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(b"\xff\xfe")):
            with pytest.raises(UpstreamFetchError):
                fetch_text("https://example.com/bad-utf8", max_retries=0)

        with mock.patch("urllib.request.urlopen", return_value=_FakeHttpResponse(b"{bad json")):
            with pytest.raises(UpstreamFetchError):
                fetch_json("https://example.com/bad-json", max_retries=0)


class TestStorageSinks:
    """Tests for ``LocalArchiveSink``, ``GcsArchiveSink``, and ``create_archive_sink``."""

    def test_local_archive_sink_roundtrip_listing_and_safety(self, tmp_path: Path) -> None:
        """LocalArchiveSink supports raw/gzip roundtrip, prefix listing, and traversal guards."""
        sink = LocalArchiveSink(tmp_path / "lakehouse")
        assert isinstance(sink, ArchiveSink)
        assert sink.list_keys() == []

        raw_path = sink.write_bytes("silver/meta.txt", b"hello")
        assert Path(raw_path).exists()
        assert sink.read_bytes("silver/meta.txt") == b"hello"

        sink.write_gzip_bytes("bronze/capareseau/2026-12-16/snap.json.gz", b'{"day":16}')
        sink.write_gzip_bytes("bronze/capareseau/2026-12-17/snap.json.gz", b'{"day":17}')
        sink.write_gzip_bytes("bronze/capareseau/2026-12-18/snap.json.gz", b'{"day":18}')

        assert sink.read_gzip_bytes("bronze/capareseau/2026-12-17/snap.json.gz") == b'{"day":17}'
        assert sink.list_keys("bronze/capareseau/") == [
            "bronze/capareseau/2026-12-16/snap.json.gz",
            "bronze/capareseau/2026-12-17/snap.json.gz",
            "bronze/capareseau/2026-12-18/snap.json.gz",
        ]
        assert (
            sink.find_latest_key_before("bronze/capareseau/", "bronze/capareseau/2026-12-18")
            == "bronze/capareseau/2026-12-17/snap.json.gz"
        )
        assert (
            sink.find_latest_key_before("bronze/capareseau/", "bronze/capareseau/2026-12-16")
            is None
        )

        with pytest.raises(ArchiveSinkError) as missing_exc:
            sink.read_bytes("bronze/capareseau/2026-12-01/missing.json.gz")
        assert missing_exc.value.status_code == 404

        sink.write_bytes("bronze/corrupt.gz", b"not-gzip-bytes")
        with pytest.raises(ArchiveSinkError):
            sink.read_gzip_bytes("bronze/corrupt.gz")

        for bad_key in ("../escape.txt", "bronze/../../escape.txt", "", "bronze/", "a\\b"):
            with pytest.raises(ArchiveSinkError):
                sink.write_bytes(bad_key, b"x")

    def test_gcs_archive_sink_metadata_401_refresh_and_paginated_list(self) -> None:
        """GcsArchiveSink caches metadata token, refreshes once on 401, and paginates list."""
        calls: list[tuple[str, str, str | None]] = []
        metadata_hits = 0

        def fake_urlopen(req: Any, timeout: float | None = None) -> _FakeHttpResponse:
            del timeout
            nonlocal metadata_hits
            url = req.full_url
            calls.append((req.get_method(), url, req.get_header("Authorization")))

            if "metadata.google.internal" in url:
                assert req.get_header("Metadata-flavor") == "Google"
                metadata_hits += 1
                token_body = json.dumps(
                    {"access_token": f"meta-token-{metadata_hits}", "expires_in": 3600}
                ).encode("utf-8")
                return _FakeHttpResponse(token_body)

            if "/upload/storage/v1/b/" in url:
                assert req.get_header("Content-type") == "application/gzip"
                return _FakeHttpResponse(b'{"name": "uploaded"}')

            if "alt=media" in url:
                if req.get_header("Authorization") == "Bearer meta-token-1":
                    raise _http_error(url, 401)
                return _FakeHttpResponse(b"raw-gcs-bytes")

            if "pageToken=page-2" in url:
                page2_body: dict[str, Any] = {
                    "items": [{"name": "v0/bronze/mastr/2026-12-18/bess.json.gz"}]
                }
                return _FakeHttpResponse(json.dumps(page2_body).encode("utf-8"))

            page1_body: dict[str, Any] = {
                "items": [
                    {"name": "v0/bronze/mastr/2026-12-16/bess.json.gz"},
                    {"name": "v0/bronze/mastr/2026-12-17/bess.json.gz"},
                ],
                "nextPageToken": "page-2",
            }
            return _FakeHttpResponse(json.dumps(page1_body).encode("utf-8"))

        sink = GcsArchiveSink(
            "gridcarta-lakehouse-marble-fund",
            prefix="v0",
            sleep_fn=lambda _: None,
        )
        assert isinstance(sink, ArchiveSink)

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            uri = sink.write_bytes(
                "bronze/mastr/2026-12-18/bess.json.gz",
                b"payload",
                content_type="application/gzip",
            )
            assert uri == (
                "gs://gridcarta-lakehouse-marble-fund/v0/bronze/mastr/2026-12-18/bess.json.gz"
            )
            assert sink.read_bytes("bronze/mastr/2026-12-18/bess.json.gz") == b"raw-gcs-bytes"
            assert metadata_hits == 2

            keys = sink.list_keys("bronze/mastr/")
            assert keys == [
                "bronze/mastr/2026-12-16/bess.json.gz",
                "bronze/mastr/2026-12-17/bess.json.gz",
                "bronze/mastr/2026-12-18/bess.json.gz",
            ]
            assert (
                sink.find_latest_key_before("bronze/mastr/", "bronze/mastr/2026-12-18")
                == "bronze/mastr/2026-12-17/bess.json.gz"
            )

        upload_urls = [u for m, u, _ in calls if m == "POST"]
        assert upload_urls == [
            "https://storage.googleapis.com/upload/storage/v1/b/"
            "gridcarta-lakehouse-marble-fund/o"
            "?uploadType=media&name=v0%2Fbronze%2Fmastr%2F2026-12-18%2Fbess.json.gz"
        ]
        download_urls = [u for m, u, _ in calls if m == "GET" and "alt=media" in u]
        assert download_urls[0] == (
            "https://storage.googleapis.com/storage/v1/b/"
            "gridcarta-lakehouse-marble-fund/o/"
            "v0%2Fbronze%2Fmastr%2F2026-12-18%2Fbess.json.gz?alt=media"
        )

    def test_gcs_archive_sink_gcloud_fallback_and_factory(self, tmp_path: Path) -> None:
        """Falls back to gcloud CLI when metadata fails, and raises if fallback is disabled."""
        sink_with_fallback = GcsArchiveSink(
            "gridcarta-lakehouse-marble-fund",
            allow_gcloud_fallback=True,
            sleep_fn=lambda _: None,
        )
        fake_proc = mock.Mock(returncode=0, stdout="local-cli-token\n", stderr="")

        with (
            mock.patch(
                "urllib.request.urlopen",
                side_effect=[
                    urllib.error.URLError("metadata unreachable"),
                    urllib.error.URLError("metadata unreachable"),
                    _FakeHttpResponse(b"from-gcs"),
                ],
            ),
            mock.patch("subprocess.run", return_value=fake_proc) as run_mock,
        ):
            assert sink_with_fallback.read_bytes("gold/nodes.json") == b"from-gcs"
            run_mock.assert_called_once()

        sink_no_fallback = GcsArchiveSink(
            "gridcarta-lakehouse-marble-fund",
            allow_gcloud_fallback=False,
            sleep_fn=lambda _: None,
        )
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError("metadata unreachable"),
        ):
            with pytest.raises(ArchiveSinkError):
                sink_no_fallback.read_bytes("gold/nodes.json")

        assert isinstance(create_archive_sink(local_root=tmp_path), LocalArchiveSink)
        assert isinstance(create_archive_sink(gcs_bucket="gridcarta-test"), GcsArchiveSink)
        with pytest.raises(ValueError):
            create_archive_sink()


class TestValidationAndPiiGate:
    """Tests for ``validate_node_record``, ``validate_dataset_bundle``, and ``assert_zero_pii``."""

    def test_valid_fr_and_de_nodes_and_bundle_pass(
        self,
        valid_fr_node: dict[str, Any],
        valid_de_node: dict[str, Any],
    ) -> None:
        """Valid FR and DE records and their combined dataset bundle return zero errors."""
        assert validate_node_record(valid_fr_node) == []
        assert validate_node_record(valid_de_node) == []

        bundle = {
            "schema_version": "1.0.0",
            "generated_at_utc": "2026-12-18T06:30:00Z",
            "market_signals_90d": {
                "FR": valid_fr_node["market_signals_90d"],
                "DE-LU": valid_de_node["market_signals_90d"],
            },
            "nodes": [valid_fr_node, valid_de_node],
        }
        assert validate_dataset_bundle(bundle) == []
        assert_zero_pii(bundle)

    def test_validate_node_record_catches_schema_violations(
        self,
        valid_fr_node: dict[str, Any],
    ) -> None:
        """Detects enum, coordinate bounds, asset cap, min power, license, and bool/NaN bugs."""
        broken = copy.deepcopy(valid_fr_node)
        broken["bidding_zone"] = "DE-LU"  # Mismatch with FR
        broken["coordinates"]["lat"] = 60.0  # Outside France bounds
        broken["observed_deltas"]["days_tracked"] = True  # bool is not valid int
        broken["market_signals_90d"]["min_price_eur_mwh"] = math.nan
        broken["provenance"]["sources"][0]["license"] = "Proprietary Closed License"
        broken["top_bess_assets"] = [
            {
                "asset_id": f"UNIT-{i}",
                "power_mw": 0.5 if i == 0 else 5.0,
                "status": "OPERATING",
                "source_system": "ODRE",
            }
            for i in range(9)
        ]

        errors = validate_node_record(broken)
        joined = "\n".join(errors)
        assert "does not match country" in joined
        assert "outside FR bounds" in joined
        assert "days_tracked" in joined
        assert "min_price_eur_mwh" in joined
        assert "exceeds maxItems" in joined
        assert "power_mw must be a number >= 1.0" in joined
        assert "license must be one of" in joined

    def test_validate_dataset_bundle_catches_duplicates_and_empty_nodes(
        self,
        valid_fr_node: dict[str, Any],
    ) -> None:
        """Rejects empty node lists and duplicate node_id values."""
        assert any("non-empty array" in e for e in validate_dataset_bundle({"nodes": []}))
        dup_errors = validate_dataset_bundle(
            {"nodes": [valid_fr_node, copy.deepcopy(valid_fr_node)]}
        )
        assert any("duplicate node_id" in e for e in dup_errors)

    @pytest.mark.parametrize(
        "clean_text",
        [
            "Fraunhofer ISE Energy Systems",
            "Stadtwerke Herrenberg GmbH",
            "Umspannwerk Frauenfeld Ost",
            "Dr. August Oetker Nahrungsmittel KG",
            "RTE / Enedis Poste Source 400kV",
            "100 m. underground cable reinforcement",
        ],
    )
    def test_assert_zero_pii_allows_clean_corporate_names(self, clean_text: str) -> None:
        """Corporate and geographic substrings like Fraunhofer or Herrenberg do not trigger."""
        assert_zero_pii({"operator_name": clean_text, "notes": [clean_text]})

    @pytest.mark.parametrize(
        "pii_payload,raw_secret",
        [
            (
                {"note": "Contact jean.dupont@example.com for grid access"},
                "jean.dupont@example.com",
            ),
            ({"operator_entity_name": "Herr Max Mustermann"}, "Mustermann"),
            ({"operator_entity_name": "Frau Erika Musterfrau"}, "Musterfrau"),
            ({"planned_works_note": "Monsieur Jean Martin"}, "Jean Martin"),
            ({"planned_works_note": "Madame Claire Lefevre"}, "Claire Lefevre"),
            ({"planned_works_note": "Mme. Sophie Bernard"}, "Sophie Bernard"),
            ({"planned_works_note": "Mr. John Smith"}, "John Smith"),
            ({"planned_works_note": "M. Laurent Moreau"}, "Laurent Moreau"),
            ({"operator_entity_name": "natürliche Person (anonymisiert)"}, "natürliche Person"),
            ({"assets": [{"owner": "personne physique"}]}, "personne physique"),
        ],
    )
    def test_assert_zero_pii_rejects_leaks_without_echoing_raw_pii(
        self,
        pii_payload: dict[str, Any],
        raw_secret: str,
    ) -> None:
        """Raises PiiLeakError on forbidden PII patterns and never echoes raw PII in message."""
        with pytest.raises(PiiLeakError) as exc_info:
            assert_zero_pii(pii_payload)
        assert exc_info.value.field is not None
        assert raw_secret not in str(exc_info.value)


class TestBessMarketAnalytics:
    """Hand-verified arithmetic tests for 15-min BESS spreads and 90-day summaries."""

    def test_compute_daily_bess_spreads_exact_15min_arithmetic(self) -> None:
        """Verifies exact negative hours, min/max/mean, and 2h/4h spreads on a 96-slot UTC day."""
        day1_start_ms = (
            int(datetime.datetime(2026, 12, 17, 0, 0, tzinfo=datetime.UTC).timestamp()) * 1000
        )
        step_ms = 15 * 60 * 1000

        # Construct 96 deterministic 15-min intervals:
        # - 8 intervals at -20.0 (bottom 8)
        # - 8 intervals at  10.0 (next lowest 8 -> bottom 16 mean = -5.0)
        # - 64 intervals at 50.0
        # - 8 intervals at 110.0 (next highest 8)
        # - 8 intervals at 150.0 (top 8 -> top 16 mean = 130.0)
        day1_prices = [-20.0] * 8 + [10.0] * 8 + [50.0] * 64 + [110.0] * 8 + [150.0] * 8
        series = [(day1_start_ms + i * step_ms, price) for i, price in enumerate(day1_prices)]
        # Add a duplicate timestamp to verify deterministic deduplication (last wins)
        series.append((day1_start_ms, -20.0))

        # Add a partial second day with 20 intervals (enough for 2h >= 16, not for 4h >= 32)
        day2_start_ms = (
            int(datetime.datetime(2026, 12, 18, 0, 0, tzinfo=datetime.UTC).timestamp()) * 1000
        )
        day2_prices = [-5.0] * 8 + [20.0] * 4 + [95.0] * 8
        series.extend((day2_start_ms + i * step_ms, price) for i, price in enumerate(day2_prices))

        rows = compute_daily_bess_spreads(series, isp_minutes=15)
        assert len(rows) == 2

        d1 = rows[0]
        assert d1["date_utc"] == "2026-12-17"
        assert d1["intervals_count"] == 96
        assert d1["negative_intervals_count"] == 8
        assert d1["negative_hours"] == 2.0
        assert d1["min_eur_mwh"] == -20.0
        assert d1["max_eur_mwh"] == 150.0
        # Mean = (-160 + 80 + 3200 + 880 + 1200) / 96 = 5200 / 96 = 54.1667
        assert d1["mean_eur_mwh"] == pytest.approx(54.1667, abs=1e-4)
        # 2h spread = top-8 mean (150) - bottom-8 mean (-20) = 170.0
        assert d1["spread_2h_eur_mwh"] == 170.0
        # 4h spread = top-16 mean (130) - bottom-16 mean (-5) = 135.0
        assert d1["spread_4h_eur_mwh"] == 135.0

        d2 = rows[1]
        assert d2["date_utc"] == "2026-12-18"
        assert d2["intervals_count"] == 20
        assert d2["negative_intervals_count"] == 8
        assert d2["negative_hours"] == 2.0
        assert d2["spread_2h_eur_mwh"] == 100.0
        assert d2["spread_4h_eur_mwh"] is None

        with pytest.raises(ValueError):
            compute_daily_bess_spreads(series, isp_minutes=10)

    def test_summarize_market_signals_90d_cross_border_and_schema_compliance(
        self,
        valid_fr_node: dict[str, Any],
        valid_de_node: dict[str, Any],
    ) -> None:
        """Computes exact 90-day zone summaries and DE-FR mean spread compliant with schema.json."""
        fr_daily = [
            {
                "date_utc": "2026-12-16",
                "intervals_count": 96,
                "negative_intervals_count": 4,
                "negative_hours": 1.0,
                "min_eur_mwh": -10.0,
                "max_eur_mwh": 120.0,
                "mean_eur_mwh": 50.0,
                "spread_2h_eur_mwh": 80.0,
                "spread_4h_eur_mwh": 60.0,
            },
            {
                "date_utc": "2026-12-17",
                "intervals_count": 96,
                "negative_intervals_count": 8,
                "negative_hours": 2.0,
                "min_eur_mwh": -20.0,
                "max_eur_mwh": 140.0,
                "mean_eur_mwh": 70.0,
                "spread_2h_eur_mwh": 100.0,
                "spread_4h_eur_mwh": 80.0,
            },
        ]
        de_daily = [
            {
                "date_utc": "2026-12-16",
                "intervals_count": 96,
                "negative_intervals_count": 12,
                "negative_hours": 3.0,
                "min_eur_mwh": -40.0,
                "max_eur_mwh": 180.0,
                "mean_eur_mwh": 65.0,
                "spread_2h_eur_mwh": 120.0,
                "spread_4h_eur_mwh": 95.0,
            },
            {
                "date_utc": "2026-12-17",
                "intervals_count": 96,
                "negative_intervals_count": 16,
                "negative_hours": 4.0,
                "min_eur_mwh": -50.0,
                "max_eur_mwh": 200.0,
                "mean_eur_mwh": 95.0,
                "spread_2h_eur_mwh": 140.0,
                "spread_4h_eur_mwh": 115.0,
            },
        ]

        summaries = summarize_market_signals_90d(fr_daily, de_daily, isp_minutes=15)
        assert set(summaries.keys()) == {"FR", "DE-LU"}

        fr_sig = summaries["FR"]
        de_sig = summaries["DE-LU"]

        assert fr_sig["window_start_utc"] == "2026-12-16T00:00:00Z"
        assert fr_sig["window_end_utc"] == "2026-12-17T23:59:59Z"
        assert fr_sig["negative_price_intervals_count"] == 12
        assert fr_sig["negative_price_hours"] == 3.0
        assert fr_sig["min_price_eur_mwh"] == -20.0
        assert fr_sig["max_price_eur_mwh"] == 140.0
        assert fr_sig["mean_daily_2h_bess_spread_eur_mwh"] == 90.0
        assert fr_sig["mean_daily_4h_bess_spread_eur_mwh"] == 70.0
        # Day 1 diff = 65 - 50 = 15, Day 2 diff = 95 - 70 = 25 -> mean = 20.0
        assert fr_sig["de_minus_fr_mean_spread_eur_mwh"] == 20.0
        assert de_sig["de_minus_fr_mean_spread_eur_mwh"] == 20.0
        assert de_sig["negative_price_intervals_count"] == 28
        assert de_sig["negative_price_hours"] == 7.0
        assert de_sig["mean_daily_2h_bess_spread_eur_mwh"] == 130.0
        assert de_sig["mean_daily_4h_bess_spread_eur_mwh"] == 105.0

        # Ensure generated summaries validate cleanly inside full FR/DE node records
        fr_node = copy.deepcopy(valid_fr_node)
        fr_node["market_signals_90d"] = fr_sig
        de_node = copy.deepcopy(valid_de_node)
        de_node["market_signals_90d"] = de_sig
        assert validate_node_record(fr_node) == []
        assert validate_node_record(de_node) == []
