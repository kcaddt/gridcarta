"""Unit and integration tests for the GridCarta static SEO page generator."""

from __future__ import annotations

import copy
import csv
import hashlib
import html
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from gridcarta_v0 import build_seo_pages as bsp

NICHE_DIR = Path(".")
SAMPLE_DIR = NICHE_DIR / "sample"
SANDBOX_DIR = SAMPLE_DIR / "sandbox"
SEO_CONTENT_DIR = SAMPLE_DIR / "seo_content"
SAMPLE_DATA_PATH = SANDBOX_DIR / "data" / "sample_grid_v0.json"
SOURCE_SCHEMA_PATH = SAMPLE_DIR / "schema.json"

_EXPECTED_CONTENT_SLUGS: frozenset[str] = frozenset(
    {
        "en/solutions/bess-developers",
        "en/solutions/data-center-siting",
        "en/solutions/renewable-origination",
        "en/solutions/energy-quants-vpp",
        "api",
        "mcp",
        "en/guides/eu-grid-hosting-capacity-data",
        "en/guides/germany-france-bess-arbitrage-spreads",
        "de/redispatch",
        "de/umspannwerke",
        "fr/postes-sources",
    }
)
_EXPECTED_OBSERVATORY_SLUGS: frozenset[str] = frozenset(
    {
        "en/studies/fr-de-bess-spread-congestion-2026",
        "en/substations",
        "en/queues/bess",
    }
)
_EXPECTED_INDEXED_FR_HUB_SLUGS: frozenset[str] = frozenset(
    {
        "fr/postes-sources/grand-est",
        "fr/postes-sources/nouvelle-aquitaine",
        "fr/postes-sources/auvergne-rhone-alpes",
        "fr/postes-sources/centre-val-de-loire",
        "fr/postes-sources/bourgogne-franche-comte",
        "fr/postes-sources/provence-alpes-cote-d-azur",
        "fr/postes-sources/hauts-de-france",
    }
)
_EXPECTED_NOINDEX_FR_HUB_SLUGS: frozenset[str] = frozenset(
    {
        "fr/postes-sources/occitanie",
        "fr/postes-sources/bretagne",
        "fr/postes-sources/pays-de-la-loire",
    }
)
_EXPECTED_INDEXED_DE_HUB_SLUGS: frozenset[str] = frozenset(
    {
        "de/umspannwerke/bayern",
        "de/umspannwerke/nordrhein-westfalen",
    }
)
_EXPECTED_NOINDEX_DE_HUB_SLUGS: frozenset[str] = frozenset(
    {
        "de/umspannwerke/baden-wuerttemberg",
        "de/umspannwerke/brandenburg",
        "de/umspannwerke/niedersachsen",
        "de/umspannwerke/sachsen",
        "de/umspannwerke/sachsen-anhalt",
    }
)
_EXPECTED_EMPTY_KPI_SLUGS: frozenset[str] = frozenset(
    {
        "en/solutions/energy-quants-vpp",
        "api",
        "mcp",
    }
)
_EXPECTED_OPENDATA_CSVS: tuple[str, ...] = (
    "gridcarta_fr_de_global_kpis_2026.csv",
    "gridcarta_fr_regions_s3renr_2026.csv",
    "gridcarta_de_bundeslaender_bess_2026.csv",
    "gridcarta_fr_de_daily_spreads_90d.csv",
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INLINE_STYLE_RE = re.compile(r"\sstyle\s*=", flags=re.IGNORECASE)
_INLINE_HANDLER_RE = re.compile(r"\son[a-z]+\s*=", flags=re.IGNORECASE)
_TITLE_RE = re.compile(r"<title>(.*?)</title>", flags=re.DOTALL)
_META_DESC_RE = re.compile(r'<meta\s+name="description"\s+content="([^"]*)"', flags=re.DOTALL)
_META_ROBOTS_RE = re.compile(r'<meta\s+name="robots"\s+content="([^"]*)"')
_META_CSP_RE = re.compile(
    r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"',
    flags=re.DOTALL,
)
_CANONICAL_RE = re.compile(r'<link\s+rel="canonical"\s+href="([^"]+)"')
_HREFLANG_RE = re.compile(r'<link\s+rel="alternate"\s+hreflang="([^"]+)"\s+href="([^"]+)"')
_JSON_LD_RE = re.compile(
    r'<script\s+type="application/ld\+json">(.*?)</script>',
    flags=re.DOTALL,
)
_FAQ_SUMMARY_RE = re.compile(
    r'<details\s+class="faq-item">\s*<summary\s+class="faq-summary">(.*?)</summary>',
    flags=re.DOTALL,
)
_HREF_RE = re.compile(r'href="(/[^"#?]*)"')
_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>.*?</script>", flags=re.DOTALL | re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>", flags=re.DOTALL)
_BODY_RE = re.compile(r"<body\b[^>]*>(.*)</body>", flags=re.DOTALL | re.IGNORECASE)
_ASCII_SNAKE_HEADER_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _hash_tree(root: Path) -> dict[str, str]:
    """Return relative-path -> SHA-256 hex digest map for all files under ``root``."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(p for p in root.rglob("*") if p.is_file())
    }


def _discover_generated_html(sandbox_dir: Path) -> list[Path]:
    """Discover all generated SEO HTML pages under en/, de/, fr/, api/, mcp/."""
    found: list[Path] = []
    for prefix in ("en", "de", "fr", "api", "mcp"):
        root = sandbox_dir / prefix
        if root.is_dir():
            found.extend(sorted(root.rglob("index.html")))
    return found


def _extract_visible_body_text(html_doc: str) -> str:
    """Strip ``<script>`` blocks and HTML tags from ``<body>`` for text-hygiene assertions."""
    body_match = _BODY_RE.search(html_doc)
    body = body_match.group(1) if body_match is not None else html_doc
    no_scripts = _SCRIPT_BLOCK_RE.sub(" ", body)
    return _HTML_TAG_RE.sub(" ", no_scripts)


def _seed_isolated_sandbox(tmp_path: Path, name: str = "sandbox") -> Path:
    """Create a minimal writable sandbox directory seeded with real input JSONs."""
    sandbox_dir = tmp_path / name
    (sandbox_dir / "data").mkdir(parents=True)
    (sandbox_dir / "schemas").mkdir(parents=True)
    (sandbox_dir / "data" / "sample_grid_v0.json").write_bytes(SAMPLE_DATA_PATH.read_bytes())
    heatmap_src = SANDBOX_DIR / "data" / "market_heatmap_v0.json"
    if heatmap_src.is_file():
        (sandbox_dir / "data" / "market_heatmap_v0.json").write_bytes(heatmap_src.read_bytes())
    (sandbox_dir / "schemas" / "openapi.json").write_bytes(
        (SANDBOX_DIR / "schemas" / "openapi.json").read_bytes()
    )
    (sandbox_dir / "schemas" / "mcp-tools.json").write_bytes(
        (SANDBOX_DIR / "schemas" / "mcp-tools.json").read_bytes()
    )
    return sandbox_dir


@pytest.fixture()
def real_bundle() -> dict[str, Any]:
    """Load the committed ``sample_grid_v0.json`` dataset."""
    loaded: dict[str, Any] = json.loads(SAMPLE_DATA_PATH.read_text(encoding="utf-8"))
    return loaded


def test_slugify_handles_german_umlauts_french_accents_and_eszett() -> None:
    """slugify transliterates DE umlauts/eszett and FR diacritics to clean ASCII slugs."""
    assert bsp.slugify("Baden-Württemberg") == "baden-wuerttemberg"
    assert bsp.slugify("Thüringen") == "thueringen"
    assert bsp.slugify("Provence-Alpes-Côte d’Azur") == "provence-alpes-cote-d-azur"
    assert bsp.slugify("Île-de-France") == "ile-de-france"
    assert bsp.slugify("Bourgogne-Franche-Comté") == "bourgogne-franche-comte"
    assert bsp.slugify("Großspeicher Österreich") == "grossspeicher-oesterreich"


def test_sanitize_csv_cell_neutralizes_formulas_and_preserves_negative_numbers() -> None:
    """CSV sanitization neutralizes string formula prefixes while keeping numeric floats intact."""
    assert bsp.sanitize_csv_cell(None) == ""
    assert bsp.sanitize_csv_cell(-2.03) == "-2.03"
    assert bsp.sanitize_csv_cell(-0.01) == "-0.01"
    assert bsp.sanitize_csv_cell(0.0) == "0.0"
    assert bsp.sanitize_csv_cell(3116) == "3116"
    assert bsp.sanitize_csv_cell("=SUM(A1:A5)") == "'=SUM(A1:A5)"
    assert bsp.sanitize_csv_cell("+cmd|' /C calc'!A0") == "'+cmd|' /C calc'!A0"
    assert bsp.sanitize_csv_cell("-1+1") == "'-1+1"
    assert bsp.sanitize_csv_cell("@SUM(1+1)") == "'@SUM(1+1)"
    assert bsp.sanitize_csv_cell("\tinjected") == "'\tinjected"
    assert bsp.sanitize_csv_cell("Grand Est") == "Grand Est"


def test_compute_token_map_populates_all_18_tokens_without_double_counting_de_bess(
    real_bundle: dict[str, Any],
) -> None:
    """compute_token_map returns all 18 canonical tokens with planned-only German BESS MW."""
    tokens = bsp.compute_token_map(real_bundle)
    expected_keys = {
        "snapshot_date",
        "days_tracked",
        "fr_substations_total",
        "fr_available_mw_total",
        "fr_queue_s3renr_mw_total",
        "fr_bess_operating_mw",
        "de_bess_operating_mw",
        "de_bess_pipeline_mw",
        "de_bess_pipeline_count",
        "fr_neg_hours_90d",
        "de_neg_hours_90d",
        "fr_neg_intervals_90d",
        "de_neg_intervals_90d",
        "fr_spread_2h",
        "de_spread_2h",
        "fr_spread_4h",
        "de_spread_4h",
        "de_minus_fr_spread",
    }
    assert set(tokens.keys()) == expected_keys
    assert all(val.strip() != "" for val in tokens.values())

    # de_bess_pipeline_mw must track planned corporate BESS (13,655.1), not operating + planned.
    planned_mw = float(real_bundle["summary"]["de_mastr_bess_planned_mw_total"])
    assert tokens["de_bess_pipeline_mw"] == f"{planned_mw:,.1f}"
    assert tokens["de_minus_fr_spread"].startswith("+")


def test_substitute_tokens_replaces_nested_structures_and_fails_loudly_on_unknown_token() -> None:
    """substitute_tokens expands valid nested placeholders and raises SeoBuildError on unknowns."""
    tokens = {"fr_substations_total": "3,116", "de_spread_2h": "161.73"}
    payload = {
        "title": "Count {{fr_substations_total}}",
        "items": ["Spread {{de_spread_2h}} EUR/MWh", {"nested": "{{fr_substations_total}}"}],
    }
    resolved = bsp.substitute_tokens(payload, tokens)
    assert resolved == {
        "title": "Count 3,116",
        "items": ["Spread 161.73 EUR/MWh", {"nested": "3,116"}],
    }

    with pytest.raises(bsp.SeoBuildError, match="Unresolved placeholder token"):
        bsp.substitute_tokens({"bad": "Value {{does_not_exist}}"}, tokens)


def test_validate_rendered_html_rejects_seo_security_and_french_ampersand_violations() -> None:
    """_validate_rendered_html enforces title/meta caps, CSP, XSS, PII, and French ampersands."""
    valid_meta = bsp.PageMeta(
        slug="fr/test-page",
        lang="fr",
        title="Postes sources S3REnR · GRIDCARTA",
        meta_description="Capacité d'accueil S3REnR des postes sources.",
        schema_type="WebPage",
        published_date="2026-12-18",
        breadcrumbs=(bsp.BreadcrumbItem("GridCarta", "/"),),
        json_ld_graph=(),
        canonical_url="https://gridcarta.com/fr/test-page/",
        indexable=True,
    )
    clean_html = (
        "<!DOCTYPE html><html lang='fr'><body><h1>Test</h1><p>RTE et Enedis</p></body></html>"
    )
    bsp._validate_rendered_html(valid_meta, clean_html)

    long_title_meta = bsp.PageMeta(
        **{**valid_meta.__dict__, "title": "A" * (bsp.MAX_TITLE_LENGTH + 1)}
    )
    with pytest.raises(bsp.SeoBuildError, match="<title> exceeds"):
        bsp._validate_rendered_html(long_title_meta, clean_html)

    long_desc_meta = bsp.PageMeta(
        **{**valid_meta.__dict__, "meta_description": "B" * (bsp.MAX_DESCRIPTION_LENGTH + 1)}
    )
    with pytest.raises(bsp.SeoBuildError, match="meta description exceeds"):
        bsp._validate_rendered_html(long_desc_meta, clean_html)

    for bad_doc, pattern in (
        ("<p>{{unresolved}}</p>", "Unresolved placeholder"),
        ('<p style="color:red">x</p>', "inline style="),
        ('<button onclick="alert(1)">x</button>', "inline event handler"),
        ("<p>Contact test@gridcarta.com</p>", "Raw email"),
        ("<meta content=\"frame-ancestors 'none'\">", "Forbidden CSP directive"),
        ("<meta content=\"style-src 'unsafe-inline'\">", "Forbidden CSP directive"),
        ("<p>RTE &amp; Enedis</p>", "Forbidden '&'"),
    ):
        with pytest.raises(bsp.SeoBuildError, match=pattern):
            bsp._validate_rendered_html(valid_meta, bad_doc)


def test_build_all_is_byte_identical_across_two_runs_in_tmp_path(tmp_path: Path) -> None:
    """Two independent build_all executions produce byte-identical outputs across every file."""
    sandbox_a = _seed_isolated_sandbox(tmp_path, "run_a")
    sandbox_b = _seed_isolated_sandbox(tmp_path, "run_b")

    report_a = bsp.build_all(
        dataset_path=sandbox_a / "data" / "sample_grid_v0.json",
        schema_path=SOURCE_SCHEMA_PATH,
        content_dir=SEO_CONTENT_DIR,
        sandbox_dir=sandbox_a,
    )
    report_b = bsp.build_all(
        dataset_path=sandbox_b / "data" / "sample_grid_v0.json",
        schema_path=SOURCE_SCHEMA_PATH,
        content_dir=SEO_CONTENT_DIR,
        sandbox_dir=sandbox_b,
    )

    assert len(report_a.generated_html_paths) == 31
    assert len(report_b.generated_html_paths) == 31
    assert _hash_tree(sandbox_a) == _hash_tree(sandbox_b)


def test_build_all_fails_loudly_when_content_contains_unresolved_token(tmp_path: Path) -> None:
    """An unknown {{...}} token inside seo_content JSON aborts build_all with SeoBuildError."""
    sandbox_dir = _seed_isolated_sandbox(tmp_path, "bad_token_sandbox")
    content_dir = tmp_path / "seo_content"
    content_dir.mkdir()

    verticals = json.loads((SEO_CONTENT_DIR / "verticals.json").read_text(encoding="utf-8"))
    first_page = verticals["pages"][0]
    first_page["lead"] = f"{first_page['lead']} {{{{undefined_metric_token}}}}"
    (content_dir / "verticals.json").write_text(json.dumps(verticals), encoding="utf-8")
    (content_dir / "guides.json").write_bytes((SEO_CONTENT_DIR / "guides.json").read_bytes())

    with pytest.raises(bsp.SeoBuildError, match="Unresolved placeholder token"):
        bsp.build_all(
            dataset_path=sandbox_dir / "data" / "sample_grid_v0.json",
            schema_path=SOURCE_SCHEMA_PATH,
            content_dir=content_dir,
            sandbox_dir=sandbox_dir,
        )


def test_regional_hub_gating_thresholds_5_and_8_with_synthetic_counts(
    tmp_path: Path,
    real_bundle: dict[str, Any],
) -> None:
    """Hubs follow MIN_HUB_NODES=5 and MIN_INDEXABLE_HUB_NODES=8 for FR and DE."""
    synthetic = copy.deepcopy(real_bundle)
    fr_template = next(n for n in real_bundle["nodes"] if n["country"] == "FR")
    de_template = next(n for n in real_bundle["nodes"] if n["country"] == "DE")

    nodes: list[dict[str, Any]] = []
    idx = 0
    for region_name, count in (("AlphaRegion", 8), ("BetaRegion", 7), ("GammaRegion", 4)):
        for _ in range(count):
            idx += 1
            node = copy.deepcopy(fr_template)
            node["node_id"] = f"FR-SYN-{idx:03d}"
            node["node_name"] = f"Poste Syn {idx}"
            node["region_name"] = region_name
            nodes.append(node)
    for state_name, count in (("AlphaLand", 9), ("BetaLand", 5), ("GammaLand", 4)):
        for _ in range(count):
            idx += 1
            node = copy.deepcopy(de_template)
            node["node_id"] = f"DE-SYN-{idx:03d}"
            node["node_name"] = f"Hub Syn {idx}"
            node["region_name"] = state_name
            nodes.append(node)
    synthetic["nodes"] = nodes

    sandbox_dir = _seed_isolated_sandbox(tmp_path, "gating_sandbox")
    dataset_path = sandbox_dir / "data" / "sample_grid_v0.json"
    dataset_path.write_text(json.dumps(synthetic), encoding="utf-8")

    report = bsp.build_all(
        dataset_path=dataset_path,
        schema_path=SOURCE_SCHEMA_PATH,
        content_dir=SEO_CONTENT_DIR,
        sandbox_dir=sandbox_dir,
    )

    assert "fr/postes-sources/alpharegion" in report.indexed_slugs
    assert "fr/postes-sources/betaregion" in report.noindex_slugs
    assert not (sandbox_dir / "fr/postes-sources/gammaregion/index.html").exists()

    assert "de/umspannwerke/alphaland" in report.indexed_slugs
    assert "de/umspannwerke/betaland" in report.noindex_slugs
    assert not (sandbox_dir / "de/umspannwerke/gammaland/index.html").exists()

    sitemap_locs = {entry.loc for entry in report.sitemap_entries}
    assert "https://gridcarta.com/fr/postes-sources/alpharegion/" in sitemap_locs
    assert "https://gridcarta.com/fr/postes-sources/betaregion/" not in sitemap_locs
    assert "https://gridcarta.com/de/umspannwerke/alphaland/" in sitemap_locs
    assert "https://gridcarta.com/de/umspannwerke/betaland/" not in sitemap_locs

    beta_fr_html = (sandbox_dir / "fr/postes-sources/betaregion/index.html").read_text(
        encoding="utf-8"
    )
    assert '<meta name="robots" content="noindex, follow" />' in beta_fr_html


def test_committed_generated_pages_match_exact_expected_counts_and_slugs() -> None:
    """Committed sandbox holds all 31 generated SEO pages (23 indexed, 8 noindex)."""
    generated = _discover_generated_html(SANDBOX_DIR)
    actual_slugs = {path.parent.relative_to(SANDBOX_DIR).as_posix() for path in generated}
    expected_all = (
        _EXPECTED_CONTENT_SLUGS
        | _EXPECTED_OBSERVATORY_SLUGS
        | _EXPECTED_INDEXED_FR_HUB_SLUGS
        | _EXPECTED_NOINDEX_FR_HUB_SLUGS
        | _EXPECTED_INDEXED_DE_HUB_SLUGS
        | _EXPECTED_NOINDEX_DE_HUB_SLUGS
    )
    assert actual_slugs == expected_all
    assert len(actual_slugs) == 31

    expected_noindex = _EXPECTED_NOINDEX_FR_HUB_SLUGS | _EXPECTED_NOINDEX_DE_HUB_SLUGS
    indexed_found: set[str] = set()
    noindex_found: set[str] = set()
    for page_path in generated:
        slug = page_path.parent.relative_to(SANDBOX_DIR).as_posix()
        html_doc = page_path.read_text(encoding="utf-8")
        robots_match = _META_ROBOTS_RE.search(html_doc)
        assert robots_match is not None, f"Missing robots meta on {slug}"
        if robots_match.group(1) == bsp.NOINDEX_ROBOTS:
            noindex_found.add(slug)
        else:
            assert robots_match.group(1) == bsp.INDEX_ROBOTS
            indexed_found.add(slug)

    assert noindex_found == expected_noindex
    assert len(noindex_found) == 8
    assert len(indexed_found) == 23


def test_every_generated_html_page_passes_seo_csp_security_jsonld_and_faq_parity() -> None:
    """Every generated HTML page obeys title/meta caps, CSP, XSS, JSON-LD, and FAQ 1:1 parity."""
    generated = _discover_generated_html(SANDBOX_DIR)
    assert len(generated) == 31

    for page_path in generated:
        slug = page_path.parent.relative_to(SANDBOX_DIR).as_posix()
        html_doc = page_path.read_text(encoding="utf-8")

        title_match = _TITLE_RE.search(html_doc)
        assert title_match is not None, f"Missing <title> on {slug}"
        assert len(title_match.group(1)) <= bsp.MAX_TITLE_LENGTH, f"<title> too long on {slug}"

        desc_match = _META_DESC_RE.search(html_doc)
        assert desc_match is not None, f"Missing meta description on {slug}"
        assert len(desc_match.group(1)) <= bsp.MAX_DESCRIPTION_LENGTH, (
            f"Meta description too long on {slug}"
        )

        canon_match = _CANONICAL_RE.search(html_doc)
        assert canon_match is not None, f"Missing canonical on {slug}"
        assert canon_match.group(1) == f"https://gridcarta.com/{slug}/"

        csp_match = _META_CSP_RE.search(html_doc)
        assert csp_match is not None, f"Missing meta CSP on {slug}"
        csp = csp_match.group(1)
        assert "default-src 'self'" in csp
        assert "frame-ancestors" not in csp
        assert "unsafe-inline" not in csp
        assert "unsafe-eval" not in csp

        assert html_doc.count("<h1") == 1, f"Expected exactly 1 <h1> on {slug}"
        assert "{{" not in html_doc and "}}" not in html_doc, f"Unresolved token on {slug}"
        assert not _INLINE_STYLE_RE.search(html_doc), f"Inline style= on {slug}"
        assert not _INLINE_HANDLER_RE.search(html_doc), f"Inline on*= handler on {slug}"
        assert _EMAIL_RE.findall(html_doc) == [], f"Email leaked on {slug}"
        assert "varacca" not in html_doc.lower()
        assert "lucien" not in html_doc.lower()

        ld_blocks = _JSON_LD_RE.findall(html_doc)
        assert len(ld_blocks) == 1, f"Expected single JSON-LD block on {slug}"
        parsed_ld = json.loads(ld_blocks[0])
        assert parsed_ld["@context"] == "https://schema.org"
        graph = parsed_ld["@graph"]
        assert isinstance(graph, list) and len(graph) >= 3

        # Visible FAQ items must match FAQPage JSON-LD 1:1.
        visible_faqs = [html.unescape(q) for q in _FAQ_SUMMARY_RE.findall(html_doc)]
        faq_nodes = [node for node in graph if node.get("@type") == "FAQPage"]
        assert len(faq_nodes) == 1, f"Missing FAQPage JSON-LD node on {slug}"
        ld_questions = [q["name"] for q in faq_nodes[0]["mainEntity"]]
        assert len(visible_faqs) >= 2
        assert visible_faqs == ld_questions, f"FAQ mismatch on {slug}"


def test_french_pages_contain_zero_visible_ampersands() -> None:
    """All generated French pages under /fr/ avoid ampersands in visible HTML copy."""
    fr_pages = sorted((SANDBOX_DIR / "fr").rglob("index.html"))
    assert len(fr_pages) == 11
    for page_path in fr_pages:
        visible = _extract_visible_body_text(page_path.read_text(encoding="utf-8"))
        assert "&amp;" not in visible, f"Visible '&amp;' in {page_path}"
        assert " & " not in visible, f"Visible ' & ' in {page_path}"


def test_localized_fr_and_de_pages_render_nosnippet_language_banner_and_localized_chrome() -> None:
    """All 20 FR/DE pages render an accessible data-nosnippet banner and localized chrome."""
    generated = _discover_generated_html(SANDBOX_DIR)
    assert len(generated) == 31

    fr_count = 0
    de_count = 0
    en_count = 0

    for page_path in generated:
        slug = page_path.parent.relative_to(SANDBOX_DIR).as_posix()
        html_doc = page_path.read_text(encoding="utf-8")

        if slug.startswith("fr/"):
            fr_count += 1
            assert (
                '<aside class="lang-banner" data-nosnippet lang="en" aria-label="Language notice">'
                in html_doc
            ), f"Missing accessible data-nosnippet lang-banner on {slug}"
            assert 'class="lang-flag-svg"' in html_doc
            assert 'aria-hidden="true"' in html_doc
            assert 'class="lang-banner-link" href="/en/substations/" hreflang="en"' in html_doc
            assert "Télémétrie réseau et capacités d'accueil UE" in html_doc
            assert "Tous droits réservés." in html_doc
            assert "All rights reserved." not in html_doc
            assert "EU Grid Capacity and Market Telemetry" not in html_doc
        elif slug.startswith("de/"):
            de_count += 1
            assert (
                '<aside class="lang-banner" data-nosnippet lang="en" aria-label="Language notice">'
                in html_doc
            ), f"Missing accessible data-nosnippet lang-banner on {slug}"
            assert 'class="lang-flag-svg"' in html_doc
            if slug == "de/redispatch":
                expected_en_href = "/en/studies/fr-de-bess-spread-congestion-2026/"
            elif slug == "de/umspannwerke":
                expected_en_href = "/en/substations/"
            else:
                expected_en_href = "/en/queues/bess/"
            assert f'class="lang-banner-link" href="{expected_en_href}" hreflang="en"' in html_doc
            assert "EU-Netzkapazitäten und Marktdaten" in html_doc
            assert "Alle Rechte vorbehalten." in html_doc
            assert "All rights reserved." not in html_doc
            assert "EU Grid Capacity and Market Telemetry" not in html_doc
        else:
            en_count += 1
            assert 'class="lang-banner"' not in html_doc, f"Unexpected lang-banner on {slug}"
            assert "All rights reserved." in html_doc

    assert fr_count == 11
    assert de_count == 9
    assert en_count == 11


def test_english_directory_pages_mark_cross_language_links_explicitly() -> None:
    """English substation and BESS queue directories label outgoing FR/DE links accessibly."""
    substations_html = (SANDBOX_DIR / "en/substations/index.html").read_text(encoding="utf-8")
    assert 'href="/fr/postes-sources/grand-est/" hreflang="fr"' in substations_html
    assert 'href="/de/umspannwerke/bayern/" hreflang="de"' in substations_html
    assert "(page in French)" in substations_html
    assert "(page in German)" in substations_html
    assert 'class="lang-flag-svg"' in substations_html

    queues_html = (SANDBOX_DIR / "en/queues/bess/index.html").read_text(encoding="utf-8")
    assert 'href="/fr/postes-sources/nouvelle-aquitaine/" hreflang="fr"' in queues_html
    assert "(in French)" in queues_html
    assert 'class="lang-chip lang-chip-inline"' in queues_html


def test_empty_kpis_pages_omit_kpi_strip_and_top_band() -> None:
    """Pages configured with kpis: [] omit .seo-kpi-strip cleanly without empty wrappers."""
    for slug in _EXPECTED_EMPTY_KPI_SLUGS:
        html_doc = (SANDBOX_DIR / slug / "index.html").read_text(encoding="utf-8")
        assert 'class="seo-kpi-strip"' not in html_doc, f"Unexpected KPI strip on {slug}"
        assert 'class="seo-top-band"' not in html_doc, f"Unexpected top band on {slug}"

    bess_html = (SANDBOX_DIR / "en/solutions/bess-developers/index.html").read_text(
        encoding="utf-8"
    )
    assert 'class="seo-kpi-strip"' in bess_html
    assert 'class="seo-top-band"' in bess_html


def test_hreflang_symmetry_strictly_reciprocal_triad_only() -> None:
    """Bidirectional hreflang links exist solely on the EN/FR/DE substation triad."""
    expected_triad_urls = {
        "en": "https://gridcarta.com/en/substations/",
        "fr": "https://gridcarta.com/fr/postes-sources/",
        "de": "https://gridcarta.com/de/umspannwerke/",
        "x-default": "https://gridcarta.com/en/substations/",
    }
    observed_hreflang: dict[str, dict[str, str]] = {}

    for page_path in _discover_generated_html(SANDBOX_DIR):
        slug = page_path.parent.relative_to(SANDBOX_DIR).as_posix()
        html_doc = page_path.read_text(encoding="utf-8")
        links = dict(_HREFLANG_RE.findall(html_doc))
        if links:
            observed_hreflang[slug] = links

    assert set(observed_hreflang.keys()) == {
        "en/substations",
        "fr/postes-sources",
        "de/umspannwerke",
    }
    for slug, links in observed_hreflang.items():
        assert links == expected_triad_urls, f"Non-reciprocal hreflang map on {slug}: {links}"


def test_flagship_study_has_two_svg_charts_article_dataset_jsonld_and_csv_links() -> None:
    """Flagship study renders 2 inline SVG charts, Article+Dataset JSON-LD, and all 4 CSV links."""
    study_html = (
        SANDBOX_DIR / "en/studies/fr-de-bess-spread-congestion-2026/index.html"
    ).read_text(encoding="utf-8")

    assert study_html.count('<svg class="bar-chart-svg"') == 2
    assert study_html.count('<svg class="heatmap-svg"') == 2
    assert study_html.count('class="hm-cell"') == 576
    assert (
        'property="og:image" content="https://gridcarta.com/assets/study-cover.png"' in study_html
    )

    ld_graph = json.loads(_JSON_LD_RE.findall(study_html)[0])["@graph"]
    ld_types = {node.get("@type") for node in ld_graph}
    assert {"Organization", "Article", "Dataset", "BreadcrumbList", "FAQPage"}.issubset(ld_types)

    dataset_node = next(node for node in ld_graph if node.get("@type") == "Dataset")
    dist_urls = {item["contentUrl"] for item in dataset_node["distribution"]}
    for csv_name in _EXPECTED_OPENDATA_CSVS:
        assert f"/data/opendata/{csv_name}" in study_html
        assert f"https://gridcarta.com/data/opendata/{csv_name}" in dist_urls
    assert "/data/study_fr_de_bess_2026_aggregate.json" in study_html
    assert "https://gridcarta.com/data/study_fr_de_bess_2026_aggregate.json" in dist_urls


def test_internal_hrefs_across_all_generated_pages_resolve_to_real_targets() -> None:
    """Every internal href across all 31 generated SEO pages resolves to a valid sandbox path."""
    for page_path in _discover_generated_html(SANDBOX_DIR):
        html_doc = page_path.read_text(encoding="utf-8")
        for href in set(_HREF_RE.findall(html_doc)):
            if href == "/":
                continue
            rel = href.lstrip("/")
            if rel in {"privacy", "sources", "request-api-key"}:
                assert (SANDBOX_DIR / f"{rel}.html").is_file(), f"Missing target for {href}"
            elif href.endswith("/"):
                assert (SANDBOX_DIR / rel / "index.html").is_file(), (
                    f"Broken directory link {href} in {page_path}"
                )
            else:
                assert (SANDBOX_DIR / rel).is_file(), f"Broken file link {href} in {page_path}"


def test_developer_api_and_mcp_pages_link_to_request_api_key_form() -> None:
    """Both /api/ and /mcp/ route their primary developer CTA to /request-api-key."""
    api_html = (SANDBOX_DIR / "api/index.html").read_text(encoding="utf-8")
    mcp_html = (SANDBOX_DIR / "mcp/index.html").read_text(encoding="utf-8")
    assert 'href="/request-api-key?interface=rest&amp;from=api"' in api_html
    assert ">Request API key<" in api_html
    assert 'href="/request-api-key?interface=mcp&amp;from=mcp"' in mcp_html
    assert ">Request API key<" in mcp_html


def test_tidy_opendata_csvs_obey_strict_hygiene_and_numeric_negative_prices() -> None:
    """All 4 tidy CSVs are UTF-8 without BOM, LF-only, ASCII snake_case <= 63B, clean floats."""
    opendata_dir = SANDBOX_DIR / "data" / "opendata"
    for csv_name in _EXPECTED_OPENDATA_CSVS:
        csv_path = opendata_dir / csv_name
        assert csv_path.is_file(), f"Missing tidy CSV: {csv_name}"
        raw = csv_path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"Unexpected UTF-8 BOM in {csv_name}"
        assert b"\r" not in raw, f"CRLF detected in {csv_name}; must be LF only"

        text = raw.decode("utf-8")
        rows = list(csv.DictReader(text.splitlines(), delimiter=","))
        assert len(rows) >= 1, f"Empty CSV: {csv_name}"
        assert rows[0] is not None
        for header in rows[0].keys():
            assert len(header.encode("ascii")) <= 63, f"Header > 63B in {csv_name}: {header}"
            assert _ASCII_SNAKE_HEADER_RE.fullmatch(header), (
                f"Header not ASCII snake_case in {csv_name}: {header}"
            )

    # Verify daily spreads CSV preserves genuine negative Day-Ahead prices as clean floats.
    spreads_rows = list(
        csv.DictReader(
            (opendata_dir / "gridcarta_fr_de_daily_spreads_90d.csv")
            .read_text(encoding="utf-8")
            .splitlines()
        )
    )
    assert len(spreads_rows) == 180
    min_prices = [float(row["min_eur_mwh"]) for row in spreads_rows]
    assert min(min_prices) < 0.0
    assert {row["bidding_zone"] for row in spreads_rows} == {"FR", "DE-LU"}


def test_study_aggregate_json_and_published_schema_v1_parity() -> None:
    """Study aggregate JSON covers all FR/DE regions and published schema matches schema.json."""
    agg_path = SANDBOX_DIR / "data" / "study_fr_de_bess_2026_aggregate.json"
    agg = json.loads(agg_path.read_text(encoding="utf-8"))
    assert agg["schema_version"] == "1.0.0"
    assert len(agg["fr_regions"]) == 12
    assert len(agg["de_bundeslaender"]) == 16
    assert set(agg["market_signals_90d"].keys()) == {"FR", "DE-LU"}

    published_schema = SANDBOX_DIR / "schemas" / "v1" / "grid-node-telemetry.schema.json"
    assert published_schema.read_bytes() == SOURCE_SCHEMA_PATH.read_bytes()


def test_sitemap_xml_robots_txt_and_llms_txt_contracts() -> None:
    """sitemap.xml, robots.txt, and llms.txt enforce canonical URLs and AI crawler contracts."""
    sitemap_path = SANDBOX_DIR / "sitemap.xml"
    root = ET.fromstring(sitemap_path.read_text(encoding="utf-8"))
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [el.text for el in root.findall("sm:url/sm:loc", ns) if el.text]

    assert len(locs) == 26
    assert len(locs) == len(set(locs))
    assert "https://gridcarta.com/" in locs
    assert "https://gridcarta.com/privacy" in locs
    assert "https://gridcarta.com/sources" in locs
    assert not any(loc.endswith(".html") for loc in locs)
    assert not any("404" in loc for loc in locs)
    for noindex_slug in _EXPECTED_NOINDEX_FR_HUB_SLUGS | _EXPECTED_NOINDEX_DE_HUB_SLUGS:
        assert f"https://gridcarta.com/{noindex_slug}/" not in locs

    robots_text = (SANDBOX_DIR / "robots.txt").read_text(encoding="utf-8")
    for agent in ("*", *bsp.AI_CRAWLER_AGENTS):
        assert re.search(
            rf"^User-agent:\s*{re.escape(agent)}\s*\nAllow:\s*/\s*$",
            robots_text,
            flags=re.MULTILINE,
        ), f"Missing explicit Allow: / rule for {agent}"
    assert "Sitemap: https://gridcarta.com/sitemap.xml" in robots_text

    llms_lines = (SANDBOX_DIR / "llms.txt").read_text(encoding="utf-8").splitlines()
    top_five = "\n".join(llms_lines[:5])
    for required_capability in (
        "REST JSON API (OpenAPI 3.1)",
        "HMAC-SHA256 Webhooks",
        "CSV/JSON Schema v1",
        "read-only MCP server",
    ):
        assert required_capability in top_five, (
            f"Missing '{required_capability}' in top 5 lines of llms.txt"
        )
    llms_full = "\n".join(llms_lines)
    assert "https://gridcarta.com/schemas/openapi.json" in llms_full
    assert "https://gridcarta.com/schemas/mcp-tools.json" in llms_full
    assert "https://gridcarta.com/schemas/v1/grid-node-telemetry.schema.json" in llms_full
    assert "pilot-preview" in llms_full
