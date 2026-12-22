"""Static security, CSP, design-system, dataset-integrity, and zero-PII tests for GridCarta."""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

from gridcarta_v0.validation import assert_zero_pii, validate_dataset_bundle

NICHE_DIR = Path(".")
SANDBOX_DIR = NICHE_DIR / "sample" / "sandbox"
WRANGLER_JSONC = NICHE_DIR / "wrangler.jsonc"
SOURCE_SCHEMA_JSON = NICHE_DIR / "sample" / "schema.json"

INDEX_HTML = SANDBOX_DIR / "index.html"
STYLES_CSS = SANDBOX_DIR / "styles.css"
APP_JS = SANDBOX_DIR / "app.js"
DATA_JSON = SANDBOX_DIR / "data" / "sample_grid_v0.json"
HEATMAP_JSON = SANDBOX_DIR / "data" / "market_heatmap_v0.json"
HEADERS_FILE = SANDBOX_DIR / "_headers"
REDIRECTS_FILE = SANDBOX_DIR / "_redirects"
ASSETS_IGNORE = SANDBOX_DIR / ".assetsignore"
PRIVACY_HTML = SANDBOX_DIR / "privacy.html"
SOURCES_HTML = SANDBOX_DIR / "sources.html"
REQUEST_API_KEY_HTML = SANDBOX_DIR / "request-api-key.html"
API_KEY_JS = SANDBOX_DIR / "api-key.js"
NOT_FOUND_HTML = SANDBOX_DIR / "404.html"
FAVICON_SVG = SANDBOX_DIR / "favicon.svg"
ROBOTS_TXT = SANDBOX_DIR / "robots.txt"
SITEMAP_XML = SANDBOX_DIR / "sitemap.xml"
LLMS_TXT = SANDBOX_DIR / "llms.txt"
OG_IMAGE_PNG = SANDBOX_DIR / "assets" / "og-image.png"
STUDY_COVER_PNG = SANDBOX_DIR / "assets" / "study-cover.png"
FONTS_DIR = SANDBOX_DIR / "assets" / "fonts"
INTER_WOFF2 = FONTS_DIR / "InterVariable.woff2"
JETBRAINS_WOFF2 = FONTS_DIR / "JetBrainsMono-Variable.woff2"
JAKARTA_WOFF2 = FONTS_DIR / "PlusJakartaSans-Variable.woff2"
OPENAPI_JSON = SANDBOX_DIR / "schemas" / "openapi.json"
MCP_TOOLS_JSON = SANDBOX_DIR / "schemas" / "mcp-tools.json"
PUBLISHED_SCHEMA_JSON = SANDBOX_DIR / "schemas" / "v1" / "grid-node-telemetry.schema.json"

_EXPECTED_ROOT_CSP_HOSTS: frozenset[str] = frozenset(
    {
        "api.web3forms.com",
        "static.cloudflareinsights.com",
        "cloudflareinsights.com",
    }
)
_EXPECTED_SUBPAGE_CSP_HOSTS: frozenset[str] = frozenset(
    {
        "static.cloudflareinsights.com",
        "cloudflareinsights.com",
    }
)
_FORBIDDEN_DOM_SINKS: tuple[str, ...] = (
    "innerHTML",
    "outerHTML",
    "document.write",
    "insertAdjacentHTML",
    "eval(",
    "new Function",
)
_FORBIDDEN_STORAGE_APIS: tuple[str, ...] = (
    "document.cookie",
    "localStorage",
    "sessionStorage",
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INLINE_HANDLER_RE = re.compile(r"\son[a-z]+\s*=", flags=re.IGNORECASE)
_INLINE_STYLE_RE = re.compile(r"\sstyle\s*=", flags=re.IGNORECASE)
_META_CSP_RE = re.compile(
    r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"',
    flags=re.DOTALL,
)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>.*?</script>", flags=re.DOTALL | re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>", flags=re.DOTALL)
_BODY_RE = re.compile(r"<body\b[^>]*>(.*)</body>", flags=re.DOTALL | re.IGNORECASE)
_SANDBOX_SHELL_NOSNIPPET_RE = re.compile(
    r'<div\b[^>]*?(?:class="[^"]*\bsandbox-shell\b[^"]*"[^>]*\bdata-nosnippet\b'
    r'|\bdata-nosnippet\b[^>]*class="[^"]*\bsandbox-shell\b[^"]*")',
    flags=re.DOTALL | re.IGNORECASE,
)


def _parse_headers_blocks(text: str) -> dict[str, list[str]]:
    """Parse a Cloudflare Workers Static Assets ``_headers`` file into route -> header lines."""
    blocks: dict[str, list[str]] = {}
    current_route: str | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith("#"):
            continue
        if not raw_line[0].isspace():
            current_route = raw_line.strip()
            blocks.setdefault(current_route, [])
        else:
            assert current_route is not None, f"Indented header without route: {raw_line!r}"
            blocks[current_route].append(raw_line.strip())
    return blocks


def _parse_jsonc(text: str) -> dict[str, object]:
    """Strip ``//`` line comments from a JSONC file and parse it as JSON."""
    cleaned_lines = [line for line in text.splitlines() if not line.lstrip().startswith("//")]
    parsed = json.loads("\n".join(cleaned_lines))
    assert isinstance(parsed, dict)
    return parsed


def _extract_meta_csp(html: str, path: Path) -> str:
    """Return the content string of ``<meta http-equiv="Content-Security-Policy">``."""
    match = _META_CSP_RE.search(html)
    assert match is not None, f"Missing <meta http-equiv='Content-Security-Policy'> in {path}"
    return match.group(1)


def _extract_visible_body_text(html: str) -> str:
    """Extract visible body text with ``<script>`` blocks and HTML tags stripped."""
    body_match = _BODY_RE.search(html)
    body = body_match.group(1) if body_match is not None else html
    no_scripts = _SCRIPT_BLOCK_RE.sub(" ", body)
    return _HTML_TAG_RE.sub(" ", no_scripts)


def _find_node_binary() -> str | None:
    """Locate ``node`` on PATH or inside a local nvm installation."""
    on_path = shutil.which("node")
    if on_path is not None:
        return on_path
    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        candidates = sorted(nvm_root.glob("*/bin/node"))
        if candidates:
            return str(candidates[-1])
    return None


def _strip_js_comments(js: str) -> str:
    """Remove ``/* ... */`` block comments and full-line ``//`` comments for static checks."""
    no_block = re.sub(r"/\*.*?\*/", "", js, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", no_block)


def _discover_generated_subpages() -> list[Path]:
    """Discover all static HTML subpages under ``en/``, ``de/``, ``fr/``, ``api/``, ``mcp/``."""
    pages: list[Path] = []
    for subdir in ("en", "de", "fr", "api", "mcp"):
        root = SANDBOX_DIR / subdir
        if root.is_dir():
            pages.extend(sorted(root.rglob("*.html")))
    return pages


def test_required_sandbox_files_and_wrangler_config_exist() -> None:
    """All core GridCarta sandbox, SEO, schema, and Cloudflare config files must exist."""
    required_files = (
        INDEX_HTML,
        STYLES_CSS,
        APP_JS,
        DATA_JSON,
        HEATMAP_JSON,
        HEADERS_FILE,
        REDIRECTS_FILE,
        ASSETS_IGNORE,
        PRIVACY_HTML,
        SOURCES_HTML,
        REQUEST_API_KEY_HTML,
        API_KEY_JS,
        NOT_FOUND_HTML,
        FAVICON_SVG,
        ROBOTS_TXT,
        SITEMAP_XML,
        LLMS_TXT,
        OG_IMAGE_PNG,
        STUDY_COVER_PNG,
        OPENAPI_JSON,
        MCP_TOOLS_JSON,
        PUBLISHED_SCHEMA_JSON,
        WRANGLER_JSONC,
    )
    for path in required_files:
        assert path.is_file(), f"Missing required GridCarta sandbox file: {path}"

    wrangler = _parse_jsonc(WRANGLER_JSONC.read_text(encoding="utf-8"))
    assert wrangler["name"] == "gridcarta"
    assets_cfg = wrangler["assets"]
    assert isinstance(assets_cfg, dict)
    assert assets_cfg["directory"] == "./sample/sandbox"
    assert assets_cfg["html_handling"] == "auto-trailing-slash"
    assert assets_cfg["not_found_handling"] == "404-page"

    ignore_text = ASSETS_IGNORE.read_text(encoding="utf-8")
    assert "DESIGN_SYSTEM.md" in ignore_text
    assert "README.md" in ignore_text

    # Published schema must remain byte-identical to canonical sample/schema.json
    assert PUBLISHED_SCHEMA_JSON.read_bytes() == SOURCE_SCHEMA_JSON.read_bytes()


def test_index_html_enforces_strict_csp_nosnippet_and_zero_pii() -> None:
    """index.html enforces strict CSP allow-list, single h1, data-nosnippet, and zero PII."""
    html = INDEX_HTML.read_text(encoding="utf-8")
    csp = _extract_meta_csp(html, INDEX_HTML)

    for required_directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
    ):
        assert required_directive in csp, (
            f"Missing CSP directive in index.html: {required_directive}"
        )

    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "frame-ancestors" not in csp
    assert "frame-ancestors" not in html

    csp_hosts = set(re.findall(r"https://([^/\s;'\"]+)", csp))
    assert csp_hosts == _EXPECTED_ROOT_CSP_HOSTS, (
        f"Unexpected remote hosts in index.html CSP: {sorted(csp_hosts)}"
    )

    # Zero remote <script src> or <link rel="stylesheet"> tags, zero inline JS/CSS
    assert not re.search(r'<script[^>]+src="https?://', html, flags=re.IGNORECASE)
    assert not re.search(
        r'<link[^>]+rel="stylesheet"[^>]+href="https?://', html, flags=re.IGNORECASE
    )
    assert not _INLINE_HANDLER_RE.search(html), "Forbidden inline on*= handler in index.html"
    assert not _INLINE_STYLE_RE.search(html), "Forbidden inline style= attribute in index.html"
    assert html.count("<h1") == 1, "index.html must contain exactly one <h1>"
    assert _SANDBOX_SHELL_NOSNIPPET_RE.search(html) is not None, (
        "index.html must wrap the interactive sandbox in <div class='sandbox-shell' data-nosnippet>"
    )

    # Zero personal names or raw email addresses anywhere in index.html
    assert _EMAIL_RE.findall(html) == [], "Raw email address leaked in index.html"
    assert "varacca" not in html.lower(), "Personal surname leaked in index.html"
    assert "lucien" not in html.lower(), "Personal first name leaked in index.html"

    # Zero trailing periods on h1/h2/h3 headings (locked Navy & Silver typographic standard)
    for heading_html in re.findall(
        r"<h[123]\b[^>]*>(.*?)</h[123]>", html, flags=re.DOTALL | re.IGNORECASE
    ):
        clean_heading = " ".join(_HTML_TAG_RE.sub(" ", heading_html).split())
        assert not clean_heading.endswith("."), (
            f"Trailing period forbidden in heading: {clean_heading!r}"
        )

    # Zero premature "pilot", "60-day", or "V0" labels in visible homepage copy
    visible_home = _extract_visible_body_text(html).lower()
    assert "pilot" not in visible_home, "Visible 'pilot' mention forbidden in index.html"
    assert "60-day" not in visible_home, "Visible '60-day' mention forbidden in index.html"
    assert not re.search(r"\bv0\b", visible_home), "Visible 'V0' mention forbidden in index.html"

    # Heatmap lives exclusively in the 2026 study; homepage exposes single-key Freemium vs Full
    assert 'id="spreads"' not in html, "Homepage must not embed the 12x24h heatmap section"
    assert 'id="heatmap-svg"' not in html, "Homepage must not embed #heatmap-svg"
    assert 'id="access"' in html, "Homepage must expose the API access tiers section"
    assert "Free API key or full archive access" not in html
    assert "API access tiers" in html
    assert "Freemium tier" in html
    assert "Free API Key" not in html
    assert "API Key (Freemium Tier" not in html
    assert 'href="/request-api-key?from=home-access"' in html
    assert 'href="/request-api-key?from=home-uc3"' in html

    # Cross-language footer links must explicitly announce German/French destinations
    assert 'href="/de/redispatch/" hreflang="de"' in html
    assert 'href="/fr/postes-sources/" hreflang="fr"' in html
    assert "(in German)" in html
    assert "(in French)" in html
    assert 'class="lang-flag-svg"' in html

    # Valid Schema.org JSON-LD graph
    ld_matches = re.findall(
        r'<script type="application/ld\+json">(.*?)</script>',
        html,
        flags=re.DOTALL,
    )
    assert ld_matches, "Missing JSON-LD structured data in index.html"
    graph_types: set[str] = set()
    for block in ld_matches:
        parsed = json.loads(block)
        if isinstance(parsed, dict) and "@graph" in parsed:
            for node in parsed["@graph"]:
                if isinstance(node, dict) and isinstance(node.get("@type"), str):
                    graph_types.add(node["@type"])
        elif isinstance(parsed, dict) and isinstance(parsed.get("@type"), str):
            graph_types.add(parsed["@type"])
    assert {"Organization", "WebSite", "Dataset"}.issubset(graph_types)


def test_cloudflare_headers_enforce_global_security_single_csp_and_font_cache() -> None:
    """_headers sets frame-ancestors 'none' ONLY on /* and immutable cache on /assets/fonts/*."""
    blocks = _parse_headers_blocks(HEADERS_FILE.read_text(encoding="utf-8"))
    global_headers = blocks.get("/*", [])

    for required_header in (
        "X-Frame-Options: DENY",
        "X-Content-Type-Options: nosniff",
        "Referrer-Policy: strict-origin-when-cross-origin",
        "Permissions-Policy: camera=(), microphone=(), geolocation=()",
        "Strict-Transport-Security: max-age=31536000; includeSubDomains",
    ):
        assert required_header in global_headers, f"Missing global header: {required_header}"

    global_csp = [h for h in global_headers if h.startswith("Content-Security-Policy:")]
    assert global_csp == ["Content-Security-Policy: frame-ancestors 'none'"]

    # Zero per-route CSP overrides (Cloudflare intersects exact + wildcard CSP headers)
    for route, headers in blocks.items():
        if route == "/*":
            continue
        assert not any(h.startswith("Content-Security-Policy:") for h in headers), (
            f"Route {route} must not emit a duplicate Content-Security-Policy header"
        )

    for html_or_data_route in (
        "/",
        "/index.html",
        "/en/*",
        "/de/*",
        "/fr/*",
        "/api/*",
        "/mcp/*",
        "/privacy",
        "/privacy.html",
        "/sources",
        "/sources.html",
        "/request-api-key",
        "/request-api-key.html",
        "/404.html",
        "/data/*",
    ):
        assert "Cache-Control: public, max-age=3600, must-revalidate" in blocks.get(
            html_or_data_route, []
        ), f"Missing 3600s must-revalidate Cache-Control on {html_or_data_route}"

    assert "Cache-Control: public, max-age=86400" in blocks.get("/assets/*", [])
    assert "Cache-Control: public, max-age=86400" in blocks.get("/schemas/*", [])

    font_headers = blocks.get("/assets/fonts/*", [])
    assert "! Cache-Control" in font_headers
    assert "Cache-Control: public, max-age=31536000, immutable" in font_headers


def test_app_js_is_safe_cookieless_and_passes_node_syntax_check() -> None:
    """app.js avoids unsafe DOM sinks, guards URLs/CSV, avoids cookies, and parses cleanly."""
    js = APP_JS.read_text(encoding="utf-8")
    executable_js = _strip_js_comments(js)

    for sink in _FORBIDDEN_DOM_SINKS:
        assert sink not in js, f"Forbidden DOM/execution sink found in app.js: {sink}"
    for storage_api in _FORBIDDEN_STORAGE_APIS:
        assert storage_api not in executable_js, (
            f"Forbidden persistent storage API in app.js: {storage_api}"
        )

    for required_symbol in (
        "sanitizeUpstreamUrl",
        "sanitizeCsvCell",
        "renderActiveView",
        "api.web3forms.com/submit",
        "noopener noreferrer",
    ):
        assert required_symbol in js, (
            f"Missing required security/UX symbol in app.js: {required_symbol}"
        )
    assert "varacca" not in js.lower(), "Personal surname leaked in app.js"
    assert "lucien" not in js.lower(), "Personal first name leaked in app.js"

    node_bin = _find_node_binary()
    assert node_bin is not None, "node binary required to run syntax check on app.js"
    proc = subprocess.run(
        [node_bin, "--check", str(APP_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed on app.js: {proc.stderr}"


def test_request_api_key_page_and_script_enforce_csp_noindex_and_security() -> None:
    """request-api-key.html and api-key.js enforce strict CSP, noindex, zero PII, and safe DOM."""
    html = REQUEST_API_KEY_HTML.read_text(encoding="utf-8")
    csp = _extract_meta_csp(html, REQUEST_API_KEY_HTML)

    for required_directive in (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "font-src 'self'",
    ):
        assert required_directive in csp
    assert "unsafe-inline" not in csp
    assert "unsafe-eval" not in csp
    assert "frame-ancestors" not in csp
    assert "frame-ancestors" not in html

    csp_hosts = set(re.findall(r"https://([^/\s;'\"]+)", csp))
    assert csp_hosts == _EXPECTED_ROOT_CSP_HOSTS, (
        f"Unexpected remote hosts in request-api-key.html CSP: {sorted(csp_hosts)}"
    )

    assert '<meta name="robots" content="noindex, follow" />' in html
    assert '<link rel="canonical" href="https://gridcarta.com/request-api-key" />' in html
    assert html.count("<h1") == 1
    assert not _INLINE_HANDLER_RE.search(html)
    assert not _INLINE_STYLE_RE.search(html)
    assert _EMAIL_RE.findall(html) == []
    assert "varacca" not in html.lower()
    assert "lucien" not in html.lower()

    for heading_html in re.findall(
        r"<h[123]\b[^>]*>(.*?)</h[123]>", html, flags=re.DOTALL | re.IGNORECASE
    ):
        clean_heading = " ".join(_HTML_TAG_RE.sub(" ", heading_html).split())
        assert not clean_heading.endswith("."), (
            f"Trailing period forbidden in heading: {clean_heading!r}"
        )

    visible = _extract_visible_body_text(html).lower()
    assert not re.search(r"\bpilot(?:e|en|zugang)?\b", visible)
    assert "60-day" not in visible
    assert not re.search(r"\bv0\b", visible)
    assert "freemium" in visible
    assert 'id="api-key-form"' in html
    assert 'name="botcheck"' in html
    assert 'name="interfaces"' not in html
    assert '<script type="module" src="/api-key.js"></script>' in html

    js = API_KEY_JS.read_text(encoding="utf-8")
    executable_js = _strip_js_comments(js)
    for sink in _FORBIDDEN_DOM_SINKS:
        assert sink not in js, f"Forbidden DOM/execution sink found in api-key.js: {sink}"
    for storage_api in _FORBIDDEN_STORAGE_APIS:
        assert storage_api not in executable_js, (
            f"Forbidden persistent storage API in api-key.js: {storage_api}"
        )
    assert "api.web3forms.com/submit" in js
    assert "WEB3FORMS_ACCESS_KEY" in js
    assert "varacca" not in js.lower()
    assert "lucien" not in js.lower()

    node_bin = _find_node_binary()
    assert node_bin is not None, "node binary required to run syntax check on api-key.js"
    proc = subprocess.run(
        [node_bin, "--check", str(API_KEY_JS)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed on api-key.js: {proc.stderr}"


def test_styles_css_fonts_favicon_and_social_png_assets() -> None:
    """styles.css locks Navy & Silver tokens, local WOFF2 fonts, and valid 1200x630 PNGs."""
    css = STYLES_CSS.read_text(encoding="utf-8")
    assert not re.search(r"url\s*\(\s*['\"]?https?://", css, flags=re.IGNORECASE)
    assert "@import" not in css
    assert "999px" not in css
    assert "--shadow-card" not in css
    assert "#f5d08a" not in css.lower()

    for required_token in (
        "--bg-canvas: #07111f;",
        "--accent: #f8fafc;",
        "--ink-silver: #93b4dc;",
        "--border-hairline: rgba(255, 255, 255, 0.085);",
        "overflow-x: clip;",
        "prefers-reduced-motion",
        "InterVariable.woff2",
        "JetBrainsMono-Variable.woff2",
        "PlusJakartaSans-Variable.woff2",
        ".lang-banner",
        ".lang-chip",
        ".lang-flag-svg",
    ):
        assert required_token in css, (
            f"Missing locked CSS rule/token in styles.css: {required_token}"
        )

    for font_path in (INTER_WOFF2, JETBRAINS_WOFF2, JAKARTA_WOFF2):
        assert font_path.is_file(), f"Missing bundled WOFF2 font: {font_path}"
        assert font_path.read_bytes()[:4] == b"wOF2", f"Invalid WOFF2 header in {font_path.name}"

    favicon_svg = FAVICON_SVG.read_text(encoding="utf-8")
    assert "<svg" in favicon_svg
    assert "<polygon" in favicon_svg

    for png_path in (OG_IMAGE_PNG, STUDY_COVER_PNG):
        raw = png_path.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG signature in {png_path}"
        width, height = struct.unpack(">II", raw[16:24])
        assert (width, height) == (1200, 630), (
            f"Expected 1200x630 PNG in {png_path.name}, got {width}x{height}"
        )


def test_market_heatmap_v0_integrity_size_and_zero_pii() -> None:
    """market_heatmap_v0.json is <= 100 KB, zero-PII, and holds 12x24h FR/DE-LU matrices."""
    assert HEATMAP_JSON.stat().st_size <= 100_000, (
        f"market_heatmap_v0.json exceeds 100 KB budget ({HEATMAP_JSON.stat().st_size} bytes)"
    )
    raw_text = HEATMAP_JSON.read_text(encoding="utf-8")
    assert _EMAIL_RE.findall(raw_text) == [], "Email leaked inside market_heatmap_v0.json"

    payload = json.loads(raw_text)
    assert_zero_pii(payload)
    assert set(payload["heatmaps"].keys()) == {"FR", "DE-LU"}
    for zone in ("FR", "DE-LU"):
        hm = payload["heatmaps"][zone]
        assert len(hm["matrix_eur_mwh"]) == 12
        assert all(len(row) == 24 for row in hm["matrix_eur_mwh"])
        assert len(hm["hourly_profile_eur_mwh"]) == 24
        assert hm["intervals_count"] >= 100_000
    assert payload["coverage"]["smard_total_intervals"] >= 1_000_000
    assert len(payload["recent_deltas"]) >= 10


def test_sample_grid_v0_dataset_integrity_size_and_zero_pii() -> None:
    """sample_grid_v0.json is <= 1.8 MB, schema-valid, zero-PII, and covers >= 150 FR+DE nodes."""
    assert DATA_JSON.stat().st_size <= 1_800_000, (
        f"sample_grid_v0.json exceeds 1.8 MB budget ({DATA_JSON.stat().st_size} bytes)"
    )
    raw_text = DATA_JSON.read_text(encoding="utf-8")
    assert _EMAIL_RE.findall(raw_text) == [], "Email leaked inside sample_grid_v0.json"

    bundle = json.loads(raw_text)
    assert validate_dataset_bundle(bundle) == []
    assert_zero_pii(bundle)

    nodes = bundle["nodes"]
    assert len(nodes) >= 150, f"Expected >= 150 nodes in sample_grid_v0.json, got {len(nodes)}"
    countries = {node["country"] for node in nodes}
    assert countries == {"FR", "DE"}
    fr_count = sum(1 for node in nodes if node["country"] == "FR")
    de_count = sum(1 for node in nodes if node["country"] == "DE")
    assert fr_count >= 50
    assert de_count >= 40


def test_all_static_and_generated_subpages_enforce_csp_zero_pii_and_french_ampersand_lock() -> None:
    """All legal and generated SEO subpages enforce strict CSP, zero PII, and clean FR copy."""
    generated_pages = _discover_generated_subpages()
    assert len(generated_pages) >= 10, (
        "Expected generated Wave 1 SEO subpages under en/de/fr/api/mcp, "
        f"found {len(generated_pages)}"
    )

    all_subpages = [PRIVACY_HTML, SOURCES_HTML, NOT_FOUND_HTML, *generated_pages]
    for page_path in all_subpages:
        html = page_path.read_text(encoding="utf-8")
        csp = _extract_meta_csp(html, page_path)

        assert "default-src 'self'" in csp, f"Missing default-src 'self' in {page_path}"
        assert "style-src 'self'" in csp, f"Missing style-src 'self' in {page_path}"
        assert "font-src 'self'" in csp, f"Missing font-src 'self' in {page_path}"
        assert "frame-ancestors" not in csp, f"Forbidden <meta> frame-ancestors in {page_path}"
        assert "frame-ancestors" not in html, f"Forbidden frame-ancestors string in {page_path}"
        assert "unsafe-inline" not in csp, f"Forbidden unsafe-inline in {page_path}"
        assert "unsafe-eval" not in csp, f"Forbidden unsafe-eval in {page_path}"

        csp_hosts = set(re.findall(r"https://([^/\s;'\"]+)", csp))
        assert csp_hosts.issubset(_EXPECTED_SUBPAGE_CSP_HOSTS), (
            f"Unexpected remote CSP hosts in {page_path}: {sorted(csp_hosts)}"
        )

        assert not _INLINE_HANDLER_RE.search(html), f"Inline on*= handler found in {page_path}"
        assert not _INLINE_STYLE_RE.search(html), f"Inline style= attribute found in {page_path}"
        assert html.count("<h1") == 1, f"Expected single <h1> in {page_path}"
        assert _EMAIL_RE.findall(html) == [], f"Raw email address leaked in {page_path}"
        assert "varacca" not in html.lower(), f"Personal surname leaked in {page_path}"
        assert "lucien" not in html.lower(), f"Personal first name leaked in {page_path}"

        # Zero visible "pilot" / "pilote" / "Pilot-Zugang", "60-day", or "V0" labels on public pages
        visible_sub = _extract_visible_body_text(html).lower()
        assert not re.search(r"\bpilot(?:e|en|zugang)?\b", visible_sub), (
            f"Visible 'pilot' mention forbidden in {page_path}"
        )
        assert "60-day" not in visible_sub, f"Visible '60-day' mention forbidden in {page_path}"
        assert not re.search(r"\bv0\b", visible_sub), (
            f"Visible 'V0' mention forbidden in {page_path}"
        )

        # Enforce zero ampersands in French /fr/ visible copy (prefer plain French 'et')
        rel_posix = page_path.relative_to(SANDBOX_DIR).as_posix()
        if rel_posix.startswith("fr/"):
            visible_text = _extract_visible_body_text(html)
            assert "&amp;" not in visible_text, f"Visible '&amp;' found in French page {rel_posix}"
            assert " & " not in visible_text, f"Visible '&' found in French page {rel_posix}"


def test_robots_sitemap_and_llms_discovery_contracts() -> None:
    """robots.txt, sitemap.xml, and llms.txt enforce AI crawler allow-lists and canonical URLs."""
    robots_text = ROBOTS_TXT.read_text(encoding="utf-8")
    for bot in (
        "*",
        "Bingbot",
        "OAI-SearchBot",
        "GPTBot",
        "PerplexityBot",
        "ClaudeBot",
        "Claude-SearchBot",
        "Google-Extended",
        "Applebot-Extended",
    ):
        assert re.search(
            rf"^User-agent:\s*{re.escape(bot)}\s*\nAllow:\s*/\s*$",
            robots_text,
            flags=re.MULTILINE,
        ), f"Missing explicit Allow: / rule for {bot} in robots.txt"
    assert "Sitemap: https://gridcarta.com/sitemap.xml" in robots_text

    sitemap_text = SITEMAP_XML.read_text(encoding="utf-8")
    assert "<loc>https://gridcarta.com/</loc>" in sitemap_text
    assert "<loc>https://gridcarta.com/privacy</loc>" in sitemap_text
    assert "<loc>https://gridcarta.com/sources</loc>" in sitemap_text
    assert "404.html" not in sitemap_text
    assert "request-api-key" not in sitemap_text

    llms_text = LLMS_TXT.read_text(encoding="utf-8")
    top_five = "\n".join(llms_text.splitlines()[:5]).lower()
    assert "api" in top_five
    assert "mcp" in top_five
    assert "https://gridcarta.com/" in llms_text
    assert "varacca" not in llms_text.lower()
