"""Unit and edge-case tests for the GridCarta trilingual SEO autocomplete probe."""

from __future__ import annotations

import csv
import http.client
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import gc_seo_probe as gsp
import pytest


class _FakeTrilingualFetcher:
    """Deterministic in-memory SuggestFetcher keyed by (language, country, query)."""

    def __init__(
        self,
        responses: dict[tuple[str, str, str], list[str]],
        failing: set[tuple[str, str, str]] | None = None,
    ) -> None:
        self._responses = responses
        self._failing = failing or set()

    def fetch(self, query: str, *, language: str = "en", country: str = "gb") -> list[str]:
        key = (language, country, query)
        if key in self._failing:
            raise gsp.SuggestProbeError(f"Simulated timeout for {key}")
        return list(self._responses.get(key, []))


def test_build_suggest_url_enforces_host_and_locales() -> None:
    """Generated URLs strictly target suggestqueries.google.com with requested locale."""
    en_url = gsp.build_suggest_url("entso-e api", language="en", country="gb")
    assert en_url.startswith("https://suggestqueries.google.com/complete/search?")
    assert "hl=en" in en_url
    assert "gl=gb" in en_url
    assert "client=firefox" in en_url

    de_url = gsp.build_suggest_url("großspeicher netzanschluss", language="DE", country="DE")
    assert "hl=de" in de_url
    assert "gl=de" in de_url

    fr_url = gsp.build_suggest_url("poste source rte", language="fr", country="fr")
    assert "hl=fr" in fr_url
    assert "gl=fr" in fr_url


def test_build_suggest_url_rejects_empty_seed_and_invalid_locales() -> None:
    """Empty queries and non-two-letter locale codes must raise SuggestProbeError."""
    with pytest.raises(gsp.SuggestProbeError):
        gsp.build_suggest_url("   ")
    with pytest.raises(gsp.SuggestProbeError):
        gsp.build_suggest_url("smard api", language="de\r\nX-Bad: 1", country="de")
    with pytest.raises(gsp.SuggestProbeError):
        gsp.build_suggest_url("capareseau", language="fr", country="france")


def test_parse_suggest_payload_handles_utf8_latin1_and_errors() -> None:
    """Parser decodes German/French UTF-8, falls back to Latin-1, and rejects bad JSON."""
    valid = json.dumps(
        ["großspeicher", ["Großspeicher  Netzanschluss", "  capacité d'accueil  ", ""]]
    ).encode("utf-8")
    assert gsp.parse_suggest_payload(valid) == [
        "Großspeicher Netzanschluss",
        "capacité d'accueil",
    ]

    latin1_payload = b'["smard", ["Umspannwerk Kapazit\xe4t"]]'
    assert gsp.parse_suggest_payload(latin1_payload) == ["Umspannwerk Kapazität"]

    assert gsp.parse_suggest_payload(b"") == []

    with pytest.raises(gsp.SuggestProbeError):
        gsp.parse_suggest_payload(b"{broken-json")

    with pytest.raises(gsp.SuggestProbeError):
        gsp.parse_suggest_payload(b'{"unexpected": true}')


def test_normalize_text_folds_german_french_and_separators() -> None:
    """Normalization expands German ß, French ligatures, umlauts, accents, and hyphens."""
    assert (
        gsp.normalize_text("Großspeicher — Kapazität d'accueil / ENTSO-E 2.0 œuvre")
        == "grossspeicher — kapazitat d accueil entso e 2.0 oeuvre"
    )
    assert gsp.normalize_text("Redispatch Maßnahmen") == "redispatch massnahmen"


@pytest.mark.parametrize(
    ("query", "expected_reason"),
    [
        # Careers / jobs
        ("technicien poste source rte", "careers"),
        ("technicien poste source enedis", "careers"),
        ("bess projektentwickler gehalt", "careers"),
        ("grid engineer salary europe", "careers"),
        ("offres d'emploi poste source", "careers"),
        # Residential home solar/battery & DIY home automation
        ("Hausbatterie 10 kWh", "residential_home_solar_battery"),
        ("Heimspeicher Netzanschluss", "residential_home_solar_battery"),
        ("Balkonkraftwerk Speicher", "residential_home_solar_battery"),
        ("autoconsommation batterie", "residential_home_solar_battery"),
        ("api enedis autoconsommation collective", "residential_home_solar_battery"),
        ("raccordement batterie domestique", "residential_home_solar_battery"),
        ("raccordement batterie zendure", "residential_home_solar_battery"),
        ("raccordement batterie enphase", "residential_home_solar_battery"),
        ("raccordement batterie plug and play", "residential_home_solar_battery"),
        ("raccordement batterie panneau solaire", "residential_home_solar_battery"),
        ("api rte home assistant", "residential_home_solar_battery"),
        ("energy charts api home assistant", "residential_home_solar_battery"),
        ("epex spot api home assistant", "residential_home_solar_battery"),
        ("api enedis linky", "residential_home_solar_battery"),
        ("api enedis particulier", "residential_home_solar_battery"),
        ("api enedis pdl", "residential_home_solar_battery"),
        ("enedis api conso", "residential_home_solar_battery"),
        ("enedis api acc", "residential_home_solar_battery"),
        ("batteriespeicher ohne netzanschluss", "residential_home_solar_battery"),
        ("tesla powerwall home battery", "residential_home_solar_battery"),
        # Residential homeowner MaStR chores
        ("marktstammdatenregister speicher anmelden", "residential_mastr_chore"),
        ("marktstammdatenregister speichererweiterung melden", "residential_mastr_chore"),
        ("marktstammdatenregister speicher registrieren", "residential_mastr_chore"),
        ("marktstammdatenregister pdf download", "residential_mastr_chore"),
        # Consumer EV / car battery
        ("wallbox netzanschluss", "consumer_ev_automotive"),
        ("borne de recharge voiture électrique", "consumer_ev_automotive"),
        ("raccordement batterie voiture", "consumer_ev_automotive"),
        ("montage batterie voiture", "consumer_ev_automotive"),
        ("evcc energy charts api", "consumer_ev_automotive"),
        # Consumer tariff comparisons / household bills
        ("api rte tempo", "consumer_tariff_bills"),
        ("prix negatif edf", "consumer_tariff_bills"),
        ("stromtarif vergleich check24", "consumer_tariff_bills"),
        ("tarif bleu heures creuses", "consumer_tariff_bills"),
        ("why is electricity so expensive in germany", "consumer_tariff_bills"),
        ("is electricity cheap in france", "consumer_tariff_bills"),
        # Non-European utilities
        ("ercot data center grid connection", "non_europe_utility"),
        ("data centers grid connection pjm", "non_europe_utility"),
        ("hosting capacity map comed", "non_europe_utility"),
        ("national grid hosting capacity map ny", "non_europe_utility"),
        ("substation seattle capacity", "non_europe_utility"),
        ("negative power prices australia", "non_europe_utility"),
        ("transpower grid connection queue", "non_europe_utility"),
        # Off-topic & acronym/entity collisions
        ("bess armstrong frances mcdormand", "off_topic_collision"),
        ("bess spreadsheet library", "off_topic_collision"),
        ("data centres rte investigates", "off_topic_collision"),
        ("is highgate in congestion zone", "off_topic_collision"),
        ("can you put a grid on google maps", "off_topic_collision"),
        ("data center power plug types", "off_topic_collision"),
        ("germany after prices", "off_topic_collision"),
        ("ordre api", "off_topic_collision"),
        ("ordre rte", "off_topic_collision"),
        ("smard1 gene therapy", "off_topic_collision"),
        ("que es el eap", "off_topic_collision"),
        # Navigational URL / app junk
        ("https www capareseau fr", "navigational_url_junk"),
        # Clean B2B queries that must NOT trigger noise filters (word-boundary safety)
        ("marktstammdatenregister api", None),
        ("marktstammdatenregister daten download", None),
        ("marktstammdatenregister speicher", None),
        ("pv negative strompreise 2026", None),
        ("temporary grid connection europe", None),
        ("european grid congestion", None),
        ("bess arbitrage", None),
        ("caparéseau poste source", None),
        ("smard api python", None),
    ],
)
def test_classify_noise_and_negative_patterns(query: str, expected_reason: str | None) -> None:
    """NEGATIVE_NOISE_PATTERNS rejects consumer/off-topic noise without false positives."""
    assert len(gsp.NEGATIVE_NOISE_PATTERNS) >= 8
    assert gsp.classify_noise(query) == expected_reason


def test_clean_suggestions_deduplicates_and_splits_noise() -> None:
    """clean_suggestions deduplicates by normalized key and separates B2B vs noise."""
    raw = [
        "  ENTSO-E  API  ",
        "entso e api",
        "Großspeicher Netzanschluss",
        "grossspeicher netzanschluss",
        "API RTE Tempo",
        "Hausbatterie 10 kWh",
        "bess armstrong frances mcdormand",
        "   ",
    ]
    clean, rejected = gsp.clean_suggestions(raw)
    assert clean == ["ENTSO-E API", "Großspeicher Netzanschluss"]
    assert rejected == [
        ("API RTE Tempo", "consumer_tariff_bills"),
        ("Hausbatterie 10 kWh", "residential_home_solar_battery"),
        ("bess armstrong frances mcdormand", "off_topic_collision"),
    ]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("how to check grid capacity", True),
        ("what is redispatch 2.0", True),
        ("was ist redispatch 2.0", True),
        ("was kostet redispatch 2.0", True),
        ("redispatch 2.0 was ist das", True),
        ("redispatch 2.0 welche anlagen sind betroffen", True),
        ("qu'est ce que le s3renr", True),
        ("comment connaître capacité poste source", True),
        ("Capacité d'accueil poste source ?", True),
        ("entso-e api python", False),
        ("redispatch 2.0 daten", False),
        ("caparéseau poste source", False),
        ("", False),
    ],
)
def test_is_question_query_trilingual(query: str, expected: bool) -> None:
    """Question detection works across English, German, and French interrogatives."""
    assert gsp.is_question_query(query) is expected


@pytest.mark.parametrize(
    ("query", "fallback", "expected"),
    [
        ("redispatch 2.0 einfach erklärt", "en", "de"),
        ("redispatch 2.0 germany", "de", "en"),
        ("quote part s3renr 2026", "en", "fr"),
        ("negative strompreise deutschland 2026", "en", "de"),
        ("prix négatifs électricité france", "en", "fr"),
        ("grid connection queue europe", "fr", "en"),
        ("api rte python", "fr", "fr"),
        ("api rte france", "fr", "fr"),
        ("smard api python", "de", "de"),
        ("energy charts api", "de", "de"),
        ("rte afrr prices", "fr", "en"),
        ("rte afrr prix", "fr", "fr"),
        ("redispatch 2.0", "de", "de"),
        ("afrr", "fr", "fr"),
    ],
)
def test_detect_language_cross_locale(query: str, fallback: str, expected: str) -> None:
    """Language detection resolves cross-locale Suggest spillover accurately."""
    assert gsp.detect_language(query, fallback) == expected


@pytest.mark.parametrize(
    ("query", "fallback", "expected"),
    [
        # Questions precede all domain buckets
        ("how to check grid capacity", "hosting_capacity_substations", "question_informational"),
        ("was ist redispatch 2.0", "redispatch_curtailment", "question_informational"),
        ("qu'est ce que le s3renr", "hosting_capacity_substations", "question_informational"),
        # Strong API / CSV / Python / bulk download
        ("entso-e api python", "queues_bess_datacenter", "api_data_mcp"),
        ("smard rest api", "bess_spreads_negative_prices", "api_data_mcp"),
        ("redispatch 2.0 csv", "redispatch_curtailment", "api_data_mcp"),
        ("netztransparenz web api", "redispatch_curtailment", "api_data_mcp"),
        ("marktstammdatenregister api python", "queues_bess_datacenter", "api_data_mcp"),
        ("marktstammdatenregister daten download", "queues_bess_datacenter", "api_data_mcp"),
        ("epex spot api", "bess_spreads_negative_prices", "api_data_mcp"),
        # MCP disambiguation: Model Context Protocol vs Market Clearing Price
        ("entso e mcp", "queues_bess_datacenter", "api_data_mcp"),
        ("gridcarta mcp server", "queues_bess_datacenter", "api_data_mcp"),
        ("serveur mcp odre", "queues_bess_datacenter", "api_data_mcp"),
        ("epex mcp", "api_data_mcp", "bess_spreads_negative_prices"),
        ("day ahead market clearing price mcp", "api_data_mcp", "bess_spreads_negative_prices"),
        # Word-boundary collision guards (api in capacite, sig in signal, bess in bessere)
        (
            "capacité d'accueil réseau électrique",
            "api_data_mcp",
            "hosting_capacity_substations",
        ),
        (
            "grid price signal europe",
            "bess_spreads_negative_prices",
            "bess_spreads_negative_prices",
        ),
        (
            "bessere netzauslastung",
            "hosting_capacity_substations",
            "hosting_capacity_substations",
        ),
        # Redispatch / curtailment beats soft portal tokens (smard/netztransparenz)
        ("netztransparenz redispatch daten", "api_data_mcp", "redispatch_curtailment"),
        ("smard redispatch daten", "api_data_mcp", "redispatch_curtailment"),
        ("curtailment data germany", "api_data_mcp", "redispatch_curtailment"),
        ("abregelung windkraftanlagen", "queues_bess_datacenter", "redispatch_curtailment"),
        ("europe grid congestion map", "hosting_capacity_substations", "redispatch_curtailment"),
        ("redispatch 2.0 was ist das", "redispatch_curtailment", "question_informational"),
        # Spreads / negative prices / balancing
        (
            "negative electricity prices europe",
            "queues_bess_datacenter",
            "bess_spreads_negative_prices",
        ),
        (
            "negative strompreise 2026 tabelle",
            "queues_bess_datacenter",
            "bess_spreads_negative_prices",
        ),
        (
            "prix négatifs électricité france",
            "queues_bess_datacenter",
            "bess_spreads_negative_prices",
        ),
        (
            "bess revenue stack germany",
            "queues_bess_datacenter",
            "bess_spreads_negative_prices",
        ),
        ("afrr preise deutschland", "queues_bess_datacenter", "bess_spreads_negative_prices"),
        ("rte afrr prix", "queues_bess_datacenter", "bess_spreads_negative_prices"),
        # Hosting capacity & substations
        ("caparéseau poste source", "queues_bess_datacenter", "hosting_capacity_substations"),
        ("poste source enedis carte", "queues_bess_datacenter", "hosting_capacity_substations"),
        ("quote part s3renr 2026", "queues_bess_datacenter", "hosting_capacity_substations"),
        ("batteriespeicher umspannwerk", "queues_bess_datacenter", "hosting_capacity_substations"),
        ("umspannwerk karte deutschland", "queues_bess_datacenter", "hosting_capacity_substations"),
        # Queues / BESS pipeline / data centers
        ("bess netzanschluss", "hosting_capacity_substations", "queues_bess_datacenter"),
        (
            "großspeicher deutschland 2026",
            "hosting_capacity_substations",
            "queues_bess_datacenter",
        ),
        (
            "file d attente raccordement rte",
            "hosting_capacity_substations",
            "queues_bess_datacenter",
        ),
        (
            "data center grid connection queue",
            "hosting_capacity_substations",
            "queues_bess_datacenter",
        ),
        ("rechenzentrum netzanschluss", "hosting_capacity_substations", "queues_bess_datacenter"),
        # Soft data portal fallback
        ("smard datenbank", "queues_bess_datacenter", "api_data_mcp"),
        ("open data réseaux énergies", "queues_bess_datacenter", "api_data_mcp"),
    ],
)
def test_classify_intent_precedence_and_word_boundaries(
    query: str, fallback: str, expected: str
) -> None:
    """Intent classifier respects precedence and avoids substring collisions."""
    assert gsp.classify_intent(query, fallback) == expected


@pytest.mark.parametrize(
    ("query", "must_include", "must_exclude"),
    [
        (
            "batteriespeicher umspannwerk",
            ("bess_developers", "datacenter_siting", "enr_origination"),
            (),
        ),
        (
            "data center grid connection queue",
            ("datacenter_siting", "bess_developers"),
            (),
        ),
        (
            "bess revenue stack germany",
            ("bess_developers", "infra_funds_saas", "vpp_aggregators"),
            ("datacenter_siting",),
        ),
        (
            "quote part s3renr 2026",
            ("bess_developers", "enr_origination"),
            ("vpp_aggregators",),
        ),
        (
            "entso e mcp",
            ("infra_funds_saas", "vpp_aggregators"),
            (),
        ),
        (
            "epex mcp",
            ("vpp_aggregators",),
            ("datacenter_siting", "enr_origination"),
        ),
        (
            "capacité d'accueil réseau électrique",
            ("bess_developers", "datacenter_siting", "enr_origination"),
            ("infra_funds_saas",),
        ),
        (
            "european grid capacity map",
            ("bess_developers", "datacenter_siting", "enr_origination"),
            (),
        ),
        (
            "prix électricité négatifs europe",
            ("bess_developers", "enr_origination", "vpp_aggregators"),
            (),
        ),
        # Noisy queries must always yield zero buyer archetypes
        ("api rte tempo home assistant", (), gsp.ALL_ARCHETYPES),
        ("bess armstrong frances mcdormand", (), gsp.ALL_ARCHETYPES),
        ("technicien poste source rte", (), gsp.ALL_ARCHETYPES),
        ("ercot data center grid connection", (), gsp.ALL_ARCHETYPES),
    ],
)
def test_detect_archetypes_mapping_and_noise_suppression(
    query: str, must_include: tuple[str, ...], must_exclude: tuple[str, ...]
) -> None:
    """Archetype detector maps multi-buyer queries and blanks out noisy queries."""
    actual = set(gsp.detect_archetypes(query))
    assert set(must_include).issubset(actual)
    assert actual.isdisjoint(set(must_exclude))


def test_run_probe_deduplicates_across_locales_and_isolates_errors() -> None:
    """run_probe merges cross-locale duplicates, keeps clean before noise, and isolates errors."""
    seeds = (
        gsp.SeedSpec("redispatch 2.0", "en", "de", "redispatch_curtailment"),
        gsp.SeedSpec("redispatch 2.0", "de", "de", "redispatch_curtailment"),
        gsp.SeedSpec("api rte", "fr", "fr", "api_data_mcp"),
        gsp.SeedSpec("timeout seed", "en", "gb", "api_data_mcp"),
    )
    fetcher = _FakeTrilingualFetcher(
        responses={
            ("en", "de", "redispatch 2.0"): ["Redispatch 2.0", "redispatch 2.0 einfach erklärt"],
            ("de", "de", "redispatch 2.0"): ["redispatch 2.0", "redispatch 2.0 daten"],
            ("fr", "fr", "api rte"): ["api rte", "api rte tempo home assistant"],
        },
        failing={("en", "gb", "timeout seed")},
    )
    records, errors = gsp.run_probe(seeds, fetcher=fetcher, delay_seconds=0.0)
    assert len(errors) == 1
    assert "timeout seed" in errors[0]

    by_norm = {rec.normalized: rec for rec in records}
    assert len(by_norm) == 5

    rd_rec = by_norm["redispatch 2.0"]
    assert rd_rec.locales == ("de-de", "en-de")
    assert rd_rec.language == "de"
    assert len(rd_rec.matched_seeds) == 2
    assert rd_rec.noise_reason is None

    # Cross-locale spillover: German phrase surfaced in en-de resolves to "de".
    de_spill = by_norm["redispatch 2.0 einfach erklart"]
    assert de_spill.language == "de"
    assert de_spill.locales == ("en-de",)

    # Noise record is sorted after clean records and carries empty archetypes.
    noise_rec = by_norm["api rte tempo home assistant"]
    assert noise_rec.noise_reason == "residential_home_solar_battery"
    assert noise_rec.archetypes == ()
    assert records[-1].normalized == "api rte tempo home assistant"


def test_fetcher_wraps_http_exception_and_oversized_response() -> None:
    """GoogleSuggestFetcher wraps HTTP exceptions and oversized bodies as SuggestProbeError."""
    fetcher = gsp.GoogleSuggestFetcher(timeout=2.0)

    with patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"partial")):
        with pytest.raises(gsp.SuggestProbeError):
            fetcher.fetch("entso-e api", language="en", country="gb")

    fake_response = MagicMock()
    fake_response.__enter__.return_value.read.return_value = b"x" * (gsp.MAX_RESPONSE_BYTES + 1)
    with patch("urllib.request.urlopen", return_value=fake_response):
        with pytest.raises(gsp.SuggestProbeError):
            fetcher.fetch("smard api", language="de", country="de")


def test_write_outputs_emits_schema_and_neutralizes_csv_formulas(tmp_path: Path) -> None:
    """JSON emits all canonical intent/language keys; CSV neutralizes formula cells with BOM."""
    records = [
        gsp.SuggestionRecord(
            suggestion='=HYPERLINK("http://evil","click")',
            normalized="=hyperlink",
            language="en",
            locales=("en-gb",),
            intent="api_data_mcp",
            is_question=False,
            noise_reason=None,
            archetypes=("infra_funds_saas",),
            matched_seeds=("+[en-gb] entso-e api",),
        ),
        gsp.SuggestionRecord(
            suggestion="api rte tempo",
            normalized="api rte tempo",
            language="fr",
            locales=("fr-fr",),
            intent="api_data_mcp",
            is_question=False,
            noise_reason="consumer_tariff_bills",
            archetypes=(),
            matched_seeds=("[fr-fr] api rte",),
        ),
    ]
    json_path, csv_path = gsp.write_outputs(
        records=records,
        errors=[],
        output_dir=tmp_path,
        seed_count=2,
    )
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["unique_suggestions"] == 2
    assert payload["clean_suggestions"] == 1
    assert payload["noise_suggestions"] == 1
    assert set(payload["intent_breakdown"].keys()) == set(gsp.ALL_INTENTS)
    assert payload["intent_breakdown"]["api_data_mcp"] == 2
    assert payload["clean_intent_breakdown"]["api_data_mcp"] == 1
    assert payload["language_breakdown"]["en"] == {"total": 1, "clean": 1, "noise": 0}
    assert payload["language_breakdown"]["de"] == {"total": 0, "clean": 0, "noise": 0}
    assert payload["language_breakdown"]["fr"] == {"total": 1, "clean": 0, "noise": 1}
    assert payload["noise_breakdown"] == {"consumer_tariff_bills": 1}

    raw_csv = csv_path.read_bytes()
    assert raw_csv.startswith(b"\xef\xbb\xbf")
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[1][0].startswith("'=HYPERLINK")
    assert rows[1][9].startswith("'+[en-gb]")
    assert rows[2][4] == "noise"
    assert rows[2][5] == "consumer_tariff_bills"


def test_default_seeds_integrity_and_cli_validation() -> None:
    """DEFAULT_SEEDS covers EN/DE/FR with unique (language, normalized) keys; CLI validates."""
    assert len(gsp.DEFAULT_SEEDS) == 80
    seen_keys = [(seed.language, gsp.normalize_text(seed.query)) for seed in gsp.DEFAULT_SEEDS]
    assert len(set(seen_keys)) == len(seen_keys)
    assert all(seed.language in gsp.SUPPORTED_LANGUAGES for seed in gsp.DEFAULT_SEEDS)
    assert all(seed.intent_bucket in gsp.ALL_INTENTS for seed in gsp.DEFAULT_SEEDS)

    by_lang = {lang: 0 for lang in gsp.SUPPORTED_LANGUAGES}
    for seed in gsp.DEFAULT_SEEDS:
        by_lang[seed.language] += 1
    assert by_lang["en"] >= 20
    assert by_lang["de"] >= 20
    assert by_lang["fr"] >= 20

    parsed = gsp.parse_args(["--languages", "en", "de", "--delay", "0"])
    assert parsed.languages == ["en", "de"]
    assert parsed.delay == 0.0

    for bad_argv in (
        ["--timeout", "0"],
        ["--timeout", "-2"],
        ["--timeout", "nan"],
        ["--timeout", "inf"],
        ["--delay", "-1"],
        ["--delay", "nan"],
        ["--delay", "inf"],
        ["--languages", "es"],
    ):
        with pytest.raises(SystemExit):
            gsp.parse_args(bad_argv)
