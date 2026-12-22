"""Deterministic static SEO page generator and open-data exporter for GridCarta.

Reads committed repository inputs only (``sample/sandbox/data/sample_grid_v0.json``,
``sample/schema.json``, ``sample/seo_content/{verticals,guides}.json``, and
``sample/sandbox/schemas/{openapi,mcp-tools}.json``) and deterministically generates:

1. Four English BOFU vertical solution pages (``/en/solutions/*/``) and two
   developer PLG pages (``/api/``, ``/mcp/``) from ``verticals.json``.
2. Five trilingual pillar guides (``/en/guides/*/``, ``/de/redispatch/``,
   ``/de/umspannwerke/``, ``/fr/postes-sources/``) from ``guides.json``.
3. Flagship empirical study (``/en/studies/fr-de-bess-spread-congestion-2026/``)
   with two CSP-safe inline SVG horizontal bar charts and ``Article`` +
   ``Dataset`` JSON-LD.
4. Master Observatory hubs (``/en/substations/``, ``/en/queues/bess/``) plus
   French regional hubs (``/fr/postes-sources/<region-slug>/``) and German
   Bundesland hubs (``/de/umspannwerke/<zone-slug>/``) gated strictly by
   ``MIN_HUB_NODES = 5`` and ``MIN_INDEXABLE_HUB_NODES = 8``.
5. Four single-grain tidy open-data CSVs (UTF-8 without BOM, LF, ASCII
   ``snake_case <= 63B`` headers), ``study_fr_de_bess_2026_aggregate.json``,
   and a byte-identical public copy of ``grid-node-telemetry.schema.json``.
6. Deterministic ``sitemap.xml`` (indexable canonical URLs only), ``robots.txt``
   (explicit search and AI crawler allow rules), and ``llms.txt``.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SITE_BASE_URL = "https://gridcarta.com"
DEFAULT_PUBLISHED_DATE = "2026-12-18"
MIN_HUB_NODES = 5
MIN_INDEXABLE_HUB_NODES = 8
MAX_TITLE_LENGTH = 65
MAX_DESCRIPTION_LENGTH = 160
INDEX_ROBOTS = "index, follow, max-image-preview:large"
NOINDEX_ROBOTS = "noindex, follow"
OG_IMAGE_URL = f"{SITE_BASE_URL}/assets/og-image.png"
STUDY_COVER_URL = f"{SITE_BASE_URL}/assets/study-cover.png"

# frame-ancestors is enforced strictly via Cloudflare HTTP _headers + X-Frame-Options: DENY;
# omitting it from <meta http-equiv="Content-Security-Policy"> avoids browser console warnings.
SUBPAGE_CSP = (
    "default-src 'self'; "
    "script-src 'self' https://static.cloudflareinsights.com; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self' https://cloudflareinsights.com; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'none';"
)

ALLOWED_CONTENT_SCHEMA_TYPES = frozenset({"WebPage", "Article", "TechArticle"})

# Bidirectional hreflang triad linking true cross-language substation observatory equivalents.
SUBSTATIONS_HREFLANG_MAP: tuple[tuple[str, str], ...] = (
    ("en", f"{SITE_BASE_URL}/en/substations/"),
    ("fr", f"{SITE_BASE_URL}/fr/postes-sources/"),
    ("de", f"{SITE_BASE_URL}/de/umspannwerke/"),
    ("x-default", f"{SITE_BASE_URL}/en/substations/"),
)
SUBSTATIONS_HREFLANG_SLUGS = frozenset({"en/substations", "fr/postes-sources", "de/umspannwerke"})

AI_CRAWLER_AGENTS: tuple[str, ...] = (
    "Bingbot",
    "OAI-SearchBot",
    "GPTBot",
    "PerplexityBot",
    "ClaudeBot",
    "Claude-SearchBot",
    "Google-Extended",
    "Applebot-Extended",
)

_TOKEN_RE = re.compile(r"\{\{([a-z0-9_]+)\}\}")
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_INLINE_STYLE_RE = re.compile(r"\sstyle\s*=", flags=re.IGNORECASE)
_INLINE_HANDLER_RE = re.compile(r"\son[a-z]+\s*=", flags=re.IGNORECASE)
_UNSAFE_AMP_RE = re.compile(r"&(?!(?:lt|gt|quot|#x27);)")
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_ASCII_SNAKE_HEADER_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


class SeoBuildError(ValueError):
    """Raised when content validation or security/SEO invariants fail during generation."""


@dataclass(frozen=True)
class BreadcrumbItem:
    """Single breadcrumb trail element."""

    label: str
    href: str | None


@dataclass(frozen=True)
class KpiItem:
    """Single KPI metric card rendered in the hero top band."""

    value: str
    label: str


@dataclass(frozen=True)
class FaqItem:
    """Single visible FAQ item paired 1:1 with FAQPage JSON-LD."""

    question: str
    answer: str


@dataclass(frozen=True)
class RelatedLink:
    """Internal navigation card linking to a related GridCarta page."""

    label: str
    href: str
    description: str


@dataclass(frozen=True)
class CtaBlock:
    """Bottom-of-page conversion band."""

    eyebrow: str
    heading: str
    copy: str
    primary_label: str
    primary_href: str
    secondary_label: str
    secondary_href: str


@dataclass(frozen=True)
class BarDatum:
    """Single row inside a CSP-safe inline SVG horizontal bar chart."""

    label: str
    value: float
    value_text: str
    bar_class: str = "bar-svg-fill"


@dataclass(frozen=True)
class PageMeta:
    """Metadata and JSON-LD contract for one generated static HTML page."""

    slug: str
    lang: str
    title: str
    meta_description: str
    schema_type: str
    published_date: str
    breadcrumbs: tuple[BreadcrumbItem, ...]
    json_ld_graph: tuple[dict[str, Any], ...]
    canonical_url: str
    indexable: bool = True
    og_image_url: str = OG_IMAGE_URL
    hreflang_links: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SitemapEntry:
    """Single canonical URL entry in sitemap.xml."""

    loc: str
    lastmod: str
    changefreq: str
    priority: str


@dataclass(frozen=True)
class RegionRollup:
    """Aggregated telemetry statistics for one French region or German Bundesland."""

    country: str
    name: str
    slug: str
    nodes_count: int
    operating_bess_mw: float
    planned_bess_mw: float
    operating_bess_count: int
    planned_bess_count: int
    reserved_mw: float
    queue_mw: float
    remaining_available_mw: float
    mean_fill_rate_pct: float | None
    mean_quote_part_keur_mw: float | None
    critical_or_high_count: int
    top_operators: tuple[tuple[str, int], ...]
    top_nodes: tuple[dict[str, Any], ...]


@dataclass(frozen=True)
class ObservatoryData:
    """Computed metrics, token substitutions, and regional rollups from sample_grid_v0.json."""

    snapshot_date: str
    snapshot_utc: str
    days_tracked: int
    summary: dict[str, Any]
    market_signals_90d: dict[str, dict[str, Any]]
    daily_spreads_90d: dict[str, list[dict[str, Any]]]
    nodes: tuple[dict[str, Any], ...]
    tokens: dict[str, str]
    fr_regions: tuple[RegionRollup, ...]
    de_regions: tuple[RegionRollup, ...]
    heatmaps: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass(frozen=True)
class BuildReport:
    """Summary of all files emitted by ``build_all``."""

    generated_html_paths: tuple[Path, ...]
    indexed_slugs: tuple[str, ...]
    noindex_slugs: tuple[str, ...]
    sitemap_entries: tuple[SitemapEntry, ...]
    opendata_csv_paths: tuple[Path, ...]
    aggregate_json_path: Path
    schema_copy_path: Path
    robots_path: Path
    llms_path: Path


def _esc_text(value: str) -> str:
    """Escape plain text for HTML body output without producing ``&amp;`` on clean prose."""
    return html.escape(value, quote=False)


def _esc_attr(value: str) -> str:
    """Escape a double-quoted HTML attribute value without mangling apostrophes."""
    return html.escape(value, quote=False).replace('"', "&quot;")


def _sanitize_amp_for_lang(text: str, lang: str) -> str:
    """Replace raw ASCII or full-width ampersands with clean localized conjunctions."""
    conj = {"fr": "et", "de": "und"}.get(lang, "and")
    cleaned = text.replace("＆", f" {conj} ").replace("&", f" {conj} ")
    return " ".join(cleaned.split())


def _render_inline_text(text: str) -> str:
    """Escape text and convert inline backtick spans into ``<code>`` elements."""
    parts: list[str] = []
    pos = 0
    for match in _INLINE_CODE_RE.finditer(text):
        parts.append(_esc_text(text[pos : match.start()]))
        parts.append(f"<code>{_esc_text(match.group(1))}</code>")
        pos = match.end()
    parts.append(_esc_text(text[pos:]))
    return "".join(parts)


def slugify(label: str) -> str:
    """Convert an arbitrary FR/DE/EN region name into an ASCII lowercase URL slug."""
    folded = (
        label.strip()
        .lower()
        .replace("ß", "ss")
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("œ", "oe")
        .replace("æ", "ae")
    )
    decomposed = unicodedata.normalize("NFKD", folded)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _NON_SLUG_RE.sub("-", ascii_only).strip("-")


def sanitize_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula triggers in string CSV cells while preserving numbers."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    text = str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _fmt_int(value: int | float) -> str:
    """Format an integer with ASCII thousands separators."""
    return f"{int(round(value)):,}"


def _fmt_mw(value: float, decimals: int = 1) -> str:
    """Format a megawatt figure consistently."""
    return f"{value:,.{decimals}f}"


def _fmt_eur(value: float) -> str:
    """Format a EUR/MWh figure to two decimal places."""
    return f"{value:.2f}"


def compute_token_map(bundle: Mapping[str, Any]) -> dict[str, str]:
    """Compute all 18 canonical ``{{...}}`` placeholder tokens from ``sample_grid_v0.json``.

    Args:
        bundle: Parsed ``sample_grid_v0.json`` dictionary.

    Returns:
        Mapping of placeholder token names to formatted empirical values.

    Raises:
        SeoBuildError: If required summary or market_signals_90d keys are missing.
    """
    summary = bundle.get("summary")
    market = bundle.get("market_signals_90d")
    if not isinstance(summary, Mapping) or not isinstance(market, Mapping):
        raise SeoBuildError("Dataset bundle must contain 'summary' and 'market_signals_90d'.")
    fr_mkt = market.get("FR")
    de_mkt = market.get("DE-LU")
    if not isinstance(fr_mkt, Mapping) or not isinstance(de_mkt, Mapping):
        raise SeoBuildError("market_signals_90d must contain both 'FR' and 'DE-LU' entries.")

    snapshot_utc = str(summary.get("snapshot_utc") or bundle.get("generated_at_utc") or "")
    if len(snapshot_utc) < 10:
        raise SeoBuildError("Missing ISO snapshot_utc in dataset summary.")

    # de_bess_pipeline_mw represents planned corporate utility BESS (>= 1 MW) in narrative copy
    # so operating + planned counts are never double-counted when shown side by side.
    return {
        "snapshot_date": snapshot_utc[:10],
        "fr_substations_total": _fmt_int(summary["fr_substations_total"]),
        "fr_available_mw_total": _fmt_mw(float(summary["fr_s3renr_remaining_mw_total"]), 1),
        "fr_queue_s3renr_mw_total": _fmt_mw(float(summary["fr_s3renr_queue_mw_total"]), 1),
        "fr_bess_operating_mw": _fmt_mw(float(summary["fr_odre_storage_mw_total"]), 1),
        "de_bess_operating_mw": _fmt_mw(float(summary["de_mastr_bess_operating_mw_total"]), 1),
        "de_bess_pipeline_mw": _fmt_mw(float(summary["de_mastr_bess_planned_mw_total"]), 1),
        "de_bess_pipeline_count": _fmt_int(summary["de_mastr_bess_planned_count"]),
        "fr_neg_hours_90d": _fmt_eur(float(summary["fr_neg_hours_90d"])),
        "de_neg_hours_90d": _fmt_eur(float(summary["de_neg_hours_90d"])),
        "fr_neg_intervals_90d": _fmt_int(fr_mkt["negative_price_intervals_count"]),
        "de_neg_intervals_90d": _fmt_int(de_mkt["negative_price_intervals_count"]),
        "de_spread_2h": _fmt_eur(float(summary["de_spread_2h"])),
        "fr_spread_2h": _fmt_eur(float(summary["fr_spread_2h"])),
        "de_spread_4h": _fmt_eur(float(summary["de_spread_4h"])),
        "fr_spread_4h": _fmt_eur(float(summary["fr_spread_4h"])),
        "de_minus_fr_spread": f"{float(summary['de_minus_fr_mean_spread_eur_mwh']):+.2f}",
        "days_tracked": str(int(summary["days_tracked"])),
    }


def substitute_tokens(value: Any, tokens: Mapping[str, str]) -> Any:
    """Recursively substitute ``{{token}}`` placeholders and fail loudly on unknown keys.

    Args:
        value: Arbitrary JSON-compatible string, list, or dictionary.
        tokens: Mapping of allowed placeholder names to string replacements.

    Returns:
        Structure with all placeholders resolved.

    Raises:
        SeoBuildError: If an unknown or unresolved ``{{...}}`` token is encountered.
    """
    if isinstance(value, str):
        missing: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in tokens:
                missing.append(key)
                return match.group(0)
            return tokens[key]

        resolved = _TOKEN_RE.sub(_replace, value)
        if missing:
            raise SeoBuildError(f"Unresolved placeholder token(s): {sorted(set(missing))}")
        if "{{" in resolved or "}}" in resolved:
            raise SeoBuildError(f"Malformed placeholder syntax remaining in: {resolved[:120]!r}")
        return resolved
    if isinstance(value, list):
        return [substitute_tokens(item, tokens) for item in value]
    if isinstance(value, dict):
        return {key: substitute_tokens(item, tokens) for key, item in value.items()}
    return value


def _build_region_rollups(
    nodes: Sequence[dict[str, Any]],
    country: str,
) -> tuple[RegionRollup, ...]:
    """Aggregate normalized node telemetry by administrative region or Bundesland."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for node in nodes:
        if node.get("country") == country:
            region = str(node.get("region_name") or "").strip()
            if region:
                grouped[region].append(node)

    rollups: list[RegionRollup] = []
    for region_name, region_nodes in grouped.items():
        op_mw = sum(float(n["storage_pipeline"]["operating_bess_mw"]) for n in region_nodes)
        pl_mw = sum(float(n["storage_pipeline"]["planned_bess_mw"]) for n in region_nodes)
        op_cnt = sum(int(n["storage_pipeline"]["operating_bess_count"]) for n in region_nodes)
        pl_cnt = sum(int(n["storage_pipeline"]["planned_bess_count"]) for n in region_nodes)
        crit_high = sum(
            1
            for n in region_nodes
            if n["storage_pipeline"].get("congestion_tier") in {"CRITICAL", "HIGH"}
        )

        reserved_mw = 0.0
        queue_mw = 0.0
        rem_mw = 0.0
        fill_vals: list[float] = []
        qp_vals: list[float] = []
        for n in region_nodes:
            hc = n.get("hosting_capacity")
            if isinstance(hc, Mapping):
                if hc.get("reserved_capacity_mw") is not None:
                    reserved_mw += float(hc["reserved_capacity_mw"])
                if hc.get("queue_s3renr_mw") is not None:
                    queue_mw += float(hc["queue_s3renr_mw"])
                if hc.get("remaining_available_mw") is not None:
                    rem_mw += float(hc["remaining_available_mw"])
                if hc.get("fill_rate_pct") is not None:
                    fill_vals.append(float(hc["fill_rate_pct"]))
                if hc.get("quote_part_keur_mw") is not None:
                    qp_vals.append(float(hc["quote_part_keur_mw"]))

        op_counter = Counter(str(n.get("operator_name") or "Unknown") for n in region_nodes)
        if country == "FR":
            ordered_nodes = sorted(
                region_nodes,
                key=lambda n: (
                    -(float((n.get("hosting_capacity") or {}).get("queue_s3renr_mw") or 0.0)),
                    -(
                        float(n["storage_pipeline"]["operating_bess_mw"])
                        + float(n["storage_pipeline"]["planned_bess_mw"])
                    ),
                    str(n["node_id"]),
                ),
            )
        else:
            ordered_nodes = sorted(
                region_nodes,
                key=lambda n: (
                    -(
                        float(n["storage_pipeline"]["planned_bess_mw"])
                        + float(n["storage_pipeline"]["operating_bess_mw"])
                    ),
                    str(n["node_id"]),
                ),
            )

        rollups.append(
            RegionRollup(
                country=country,
                name=region_name,
                slug=slugify(region_name),
                nodes_count=len(region_nodes),
                operating_bess_mw=round(op_mw, 2),
                planned_bess_mw=round(pl_mw, 2),
                operating_bess_count=op_cnt,
                planned_bess_count=pl_cnt,
                reserved_mw=round(reserved_mw, 2),
                queue_mw=round(queue_mw, 2),
                remaining_available_mw=round(rem_mw, 2),
                mean_fill_rate_pct=(
                    round(sum(fill_vals) / len(fill_vals), 1) if fill_vals else None
                ),
                mean_quote_part_keur_mw=(
                    round(sum(qp_vals) / len(qp_vals), 2) if qp_vals else None
                ),
                critical_or_high_count=crit_high,
                top_operators=tuple(op_counter.most_common(4)),
                top_nodes=tuple(ordered_nodes[:8]),
            )
        )

    rollups.sort(
        key=lambda r: (
            -r.nodes_count,
            -(r.planned_bess_mw + r.operating_bess_mw + r.queue_mw),
            r.slug,
        )
    )
    return tuple(rollups)


def compute_observatory_data(
    bundle: Mapping[str, Any],
    *,
    heatmaps: Mapping[str, Any] | None = None,
) -> ObservatoryData:
    """Compute all token maps and regional rollups from ``sample_grid_v0.json``."""
    tokens = compute_token_map(bundle)
    summary = dict(bundle["summary"])
    market_signals_90d = {str(k): dict(v) for k, v in dict(bundle["market_signals_90d"]).items()}
    daily_spreads_90d = {
        str(k): [dict(row) for row in rows]
        for k, rows in dict(bundle.get("daily_spreads_90d", {})).items()
    }
    nodes = tuple(dict(node) for node in bundle["nodes"])
    snapshot_utc = str(summary["snapshot_utc"])
    normalized_heatmaps: dict[str, dict[str, Any]] = {
        str(zone): dict(payload)
        for zone, payload in (heatmaps or {}).items()
        if isinstance(payload, Mapping)
    }
    return ObservatoryData(
        snapshot_date=snapshot_utc[:10],
        snapshot_utc=snapshot_utc,
        days_tracked=int(summary["days_tracked"]),
        summary=summary,
        market_signals_90d=market_signals_90d,
        daily_spreads_90d=daily_spreads_90d,
        nodes=nodes,
        tokens=tokens,
        fr_regions=_build_region_rollups(nodes, "FR"),
        de_regions=_build_region_rollups(nodes, "DE"),
        heatmaps=normalized_heatmaps,
    )


def _organization_ld_node() -> dict[str, Any]:
    """Return the canonical GridCarta Organization JSON-LD node."""
    return {
        "@type": "Organization",
        "@id": f"{SITE_BASE_URL}/#organization",
        "name": "GRIDCARTA",
        "alternateName": ["GridCarta", "gridcarta.com"],
        "url": f"{SITE_BASE_URL}/",
        "logo": f"{SITE_BASE_URL}/favicon.svg",
    }


def _breadcrumb_ld_node(
    breadcrumbs: Sequence[BreadcrumbItem], canonical_url: str
) -> dict[str, Any]:
    """Return a Schema.org BreadcrumbList node."""
    items: list[dict[str, Any]] = []
    for idx, crumb in enumerate(breadcrumbs, start=1):
        item_url = (
            canonical_url
            if crumb.href is None
            else (
                crumb.href if crumb.href.startswith("https://") else f"{SITE_BASE_URL}{crumb.href}"
            )
        )
        items.append(
            {
                "@type": "ListItem",
                "position": idx,
                "name": crumb.label,
                "item": item_url,
            }
        )
    return {
        "@type": "BreadcrumbList",
        "@id": f"{canonical_url}#breadcrumb",
        "itemListElement": items,
    }


def _faq_ld_node(faqs: Sequence[FaqItem]) -> dict[str, Any]:
    """Return a Schema.org FAQPage node paired 1:1 with visible FAQ accordions."""
    return {
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": faq.question,
                "acceptedAnswer": {
                    "@type": "Answer",
                    "text": faq.answer,
                },
            }
            for faq in faqs
        ],
    }


def _in_language_code(lang: str) -> str:
    """Map two-letter page language code to BCP-47 JSON-LD inLanguage."""
    return {"en": "en", "de": "de-DE", "fr": "fr-FR"}.get(lang, "en")


def _render_breadcrumbs(breadcrumbs: Sequence[BreadcrumbItem], lang: str) -> str:
    """Render an accessible breadcrumb trail."""
    aria_label = {"fr": "Fil d'Ariane", "de": "Brotkrümelnavigation"}.get(lang, "Breadcrumb")
    items_html: list[str] = []
    for idx, crumb in enumerate(breadcrumbs):
        if idx > 0:
            items_html.append('        <li class="breadcrumb-sep" aria-hidden="true">/</li>')
        if crumb.href is None:
            items_html.append(
                f'        <li class="breadcrumb-item">'
                f'<span aria-current="page">{_esc_text(crumb.label)}</span></li>'
            )
        else:
            items_html.append(
                f'        <li class="breadcrumb-item">'
                f'<a href="{_esc_attr(crumb.href)}">{_esc_text(crumb.label)}</a></li>'
            )
    return (
        f'      <nav class="breadcrumb-nav" aria-label="{_esc_attr(aria_label)}">\n'
        '        <ol class="breadcrumb-list">\n' + "\n".join(items_html) + "\n        </ol>\n"
        "      </nav>"
    )


def _render_hero(
    *,
    eyebrow: str,
    h1: str,
    lead: str,
    published_date: str,
    meta_extra: str,
    lang: str,
) -> str:
    """Render the page hero header block."""
    date_label = {"fr": "Mis à jour le", "de": "Stand"}.get(lang, "Updated")
    return (
        '        <header class="seo-hero">\n'
        f'          <p class="eyebrow">{_esc_text(eyebrow)}</p>\n'
        f'          <h1 class="seo-title">{_esc_text(h1)}</h1>\n'
        f'          <p class="seo-lead">{_esc_text(lead)}</p>\n'
        '          <div class="seo-meta-row">\n'
        f'            <span>{date_label} <time datetime="{_esc_attr(published_date)}">'
        f"{_esc_text(published_date)}</time></span>\n"
        '            <span aria-hidden="true">·</span>\n'
        f"            <span>{_esc_text(meta_extra)}</span>\n"
        "          </div>\n"
        "        </header>"
    )


def _render_kpi_strip(kpis: Sequence[KpiItem]) -> str:
    """Render the 2x2 KPI strip when KPIs are supplied (omitted when empty)."""
    if not kpis:
        return ""
    cells = [
        (
            '          <div class="seo-kpi-cell">\n'
            f'            <span class="seo-kpi-value">{_esc_text(kpi.value)}</span>\n'
            f'            <span class="seo-kpi-label">{_esc_text(kpi.label)}</span>\n'
            "          </div>"
        )
        for kpi in kpis
    ]
    return '        <div class="seo-kpi-strip">\n' + "\n".join(cells) + "\n        </div>"


def _render_top_band(hero_html: str, kpi_html: str) -> str:
    """Render either the 2-column hero+KPI top band or a standalone hero."""
    if not kpi_html:
        return hero_html
    return f'      <div class="seo-top-band">\n{hero_html}\n{kpi_html}\n      </div>'


def _render_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    raw_html_cells: bool = False,
) -> str:
    """Render a clean architectural hairline data table."""
    head_cells = "".join(f"<th>{_esc_text(h)}</th>" for h in headers)
    body_rows: list[str] = []
    for row in rows:
        if raw_html_cells:
            cells = "".join(f"<td>{cell}</td>" for cell in row)
        else:
            cells = "".join(f"<td>{_render_inline_text(cell)}</td>" for cell in row)
        body_rows.append(f"              <tr>{cells}</tr>")
    return (
        '          <div class="table-wrap">\n'
        '            <table class="data-table">\n'
        f"              <thead><tr>{head_cells}</tr></thead>\n"
        "              <tbody>\n" + "\n".join(body_rows) + "\n              </tbody>\n"
        "            </table>\n"
        "          </div>"
    )


def _render_bar_chart(title: str, data: Sequence[BarDatum]) -> str:
    """Render a CSP-safe inline SVG horizontal bar chart with zero inline ``style=``."""
    if not data:
        return ""
    max_val = max((d.value for d in data), default=1.0)
    if max_val <= 0:
        max_val = 1.0
    row_height = 30
    top_pad = 8
    bottom_pad = 8
    svg_width = 760
    label_x = 0
    track_x = 240
    track_width = 390
    val_x = 642
    svg_height = top_pad + bottom_pad + len(data) * row_height

    svg_rows: list[str] = []
    for idx, item in enumerate(data):
        y = top_pad + idx * row_height
        bar_w = max(2, round((item.value / max_val) * track_width)) if item.value > 0 else 0
        bar_y = y + 6
        text_y = y + 18
        label_clipped = item.label if len(item.label) <= 32 else f"{item.label[:31]}..."
        svg_rows.append(
            f"            <g>\n"
            f'              <text class="bar-svg-label" x="{label_x}" y="{text_y}">'
            f"{_esc_text(label_clipped)}</text>\n"
            f'              <rect class="bar-svg-track" x="{track_x}" y="{bar_y}" '
            f'width="{track_width}" height="14" rx="2" />\n'
            f'              <rect class="{_esc_attr(item.bar_class)}" x="{track_x}" '
            f'y="{bar_y}" width="{bar_w}" height="14" rx="2" />\n'
            f'              <text class="bar-svg-val" x="{val_x}" y="{text_y}">'
            f"{_esc_text(item.value_text)}</text>\n"
            f"            </g>"
        )

    return (
        '          <figure class="bar-chart-card">\n'
        f'            <figcaption class="bar-chart-title">{_esc_text(title)}</figcaption>\n'
        f'            <svg class="bar-chart-svg" viewBox="0 0 {svg_width} {svg_height}" '
        f'role="img" aria-label="{_esc_attr(title)}">\n'
        + "\n".join(svg_rows)
        + "\n            </svg>\n"
        "          </figure>"
    )


def _heatmap_fill_rgb(value: float | None, min_val: float, max_val: float) -> str:
    """Map a wholesale price (EUR/MWh) onto the locked 5-stop Navy-Silver-Coral color scale."""
    if value is None:
        return "#0b172b"
    span = max(1.0, max_val - min_val)
    t = max(0.0, min(1.0, (value - min_val) / span))
    stops: tuple[tuple[float, tuple[int, int, int]], ...] = (
        (0.0, (13, 39, 77)),
        (0.28, (29, 78, 216)),
        (0.56, (96, 165, 250)),
        (0.80, (203, 213, 225)),
        (1.0, (251, 113, 133)),
    )
    for idx in range(len(stops) - 1):
        t0, c0 = stops[idx]
        t1, c1 = stops[idx + 1]
        if t0 <= t <= t1:
            u = (t - t0) / max(0.0001, t1 - t0)
            r = round(c0[0] + (c1[0] - c0[0]) * u)
            g = round(c0[1] + (c1[1] - c0[1]) * u)
            b = round(c0[2] + (c1[2] - c0[2]) * u)
            return f"rgb({r}, {g}, {b})"
    return "rgb(251, 113, 133)"


def _render_study_heatmap_svg(title: str, hm_data: Mapping[str, Any]) -> str:
    """Render a zero-JS, CSP-safe 12-month by 24-hour UTC wholesale price heatmap SVG."""
    months = [str(m) for m in hm_data.get("months", ())]
    matrix = hm_data.get("matrix_eur_mwh", ())
    min_val = float(hm_data.get("min_cell_eur_mwh", 30.0))
    max_val = float(hm_data.get("max_cell_eur_mwh", 240.0))

    pad_left = 40.0
    pad_top = 24.0
    cell_w = 26.5
    cell_h = 20.0
    gap = 1.5

    parts: list[str] = []
    for hour in range(0, 24, 2):
        cx = pad_left + hour * cell_w + cell_w * 0.5
        parts.append(
            f'              <text x="{cx:.1f}" y="14" text-anchor="middle" '
            f'class="hm-axis-label">{hour:02d}h</text>'
        )

    for m_idx, month_label in enumerate(months):
        y = pad_top + m_idx * cell_h
        parts.append(
            f'              <text x="{pad_left - 8:.1f}" y="{y + cell_h * 0.68:.1f}" '
            f'text-anchor="end" class="hm-axis-label">{_esc_text(month_label)}</text>'
        )
        row = matrix[m_idx] if m_idx < len(matrix) else ()
        for hour in range(24):
            raw_val = row[hour] if hour < len(row) else None
            val = float(raw_val) if isinstance(raw_val, (int, float)) else None
            fill = _heatmap_fill_rgb(val, min_val, max_val)
            x = pad_left + hour * cell_w
            tip = (
                f"{month_label} · {hour:02d}:00–{hour:02d}:59 UTC: {val:.1f} EUR/MWh"
                if val is not None
                else f"{month_label} · {hour:02d}:00 UTC: n/a"
            )
            parts.append(
                f'              <rect x="{x:.1f}" y="{y:.1f}" '
                f'width="{cell_w - gap:.1f}" height="{cell_h - gap:.1f}" rx="2" '
                f'fill="{fill}" class="hm-cell"><title>{_esc_text(tip)}</title></rect>'
            )

    return (
        '          <figure class="bar-chart-card">\n'
        f'            <figcaption class="bar-chart-title">{_esc_text(title)}</figcaption>\n'
        '            <svg class="heatmap-svg" viewBox="0 0 700 292" role="img" '
        f'aria-label="{_esc_attr(title)}">\n' + "\n".join(parts) + "\n            </svg>\n"
        '            <div class="heatmap-legend-bar tabular">\n'
        f"              <span>{min_val:.1f} EUR/MWh (solar trough)</span>\n"
        '              <span class="heatmap-gradient-swatch" aria-hidden="true"></span>\n'
        f"              <span>{max_val:.1f} EUR/MWh (evening peak)</span>\n"
        "            </div>\n"
        "          </figure>"
    )


def _render_code_card(label: str, code: str) -> str:
    """Render a framed dark monospace code card."""
    return (
        '          <div class="code-card">\n'
        f'            <div class="code-card-head"><span>{_esc_text(label)}</span></div>\n'
        f'            <pre class="code-block"><code>{_esc_text(code)}</code></pre>\n'
        "          </div>"
    )


def _render_faqs(faqs: Sequence[FaqItem], lang: str) -> str:
    """Render visible zero-JS FAQ accordions matching FAQPage JSON-LD 1:1."""
    if not faqs:
        return ""
    heading = {
        "fr": "Questions fréquentes",
        "de": "Häufige Fragen",
    }.get(lang, "Frequently asked questions")
    items = [
        (
            '          <details class="faq-item">\n'
            f'            <summary class="faq-summary">{_esc_text(faq.question)}</summary>\n'
            '            <div class="faq-answer">\n'
            f"              <p>{_render_inline_text(faq.answer)}</p>\n"
            "            </div>\n"
            "          </details>"
        )
        for faq in faqs
    ]
    return (
        '      <section class="seo-section">\n'
        f'        <h2 class="seo-section-heading">{_esc_text(heading)}</h2>\n'
        '        <div class="faq-list">\n' + "\n".join(items) + "\n        </div>\n"
        "      </section>"
    )


def _render_related_links(links: Sequence[RelatedLink], lang: str) -> str:
    """Render internal mesh cards linking related GridCarta hubs and guides."""
    if not links:
        return ""
    heading = {
        "fr": "Ressources associées",
        "de": "Weiterführende Ressourcen",
    }.get(lang, "Related resources")
    cards = [
        (
            f'          <a class="related-link-card" href="{_esc_attr(item.href)}">\n'
            f"            <strong>{_esc_text(item.label)}</strong>\n"
            f"            <span>{_esc_text(item.description)}</span>\n"
            "          </a>"
        )
        for item in links
    ]
    return (
        '      <section class="seo-section">\n'
        f'        <h2 class="seo-section-heading">{_esc_text(heading)}</h2>\n'
        '        <div class="related-links-grid">\n' + "\n".join(cards) + "\n        </div>\n"
        "      </section>"
    )


def _render_cta(cta: CtaBlock) -> str:
    """Render the bottom conversion call-to-action band."""
    return (
        '    <section class="seo-cta-band">\n'
        '      <div class="container">\n'
        '        <div class="seo-cta-box">\n'
        '          <div class="seo-cta-copy">\n'
        f'            <p class="eyebrow">{_esc_text(cta.eyebrow)}</p>\n'
        f"            <h2>{_esc_text(cta.heading)}</h2>\n"
        f"            <p>{_esc_text(cta.copy)}</p>\n"
        "          </div>\n"
        '          <div class="seo-cta-actions">\n'
        f'            <a class="btn-primary" href="{_esc_attr(cta.primary_href)}">'
        f"{_esc_text(cta.primary_label)}</a>\n"
        f'            <a class="btn-secondary" href="{_esc_attr(cta.secondary_href)}">'
        f"{_esc_text(cta.secondary_label)}</a>\n"
        "          </div>\n"
        "        </div>\n"
        "      </div>\n"
        "    </section>"
    )


def _validate_rendered_html(meta: PageMeta, html_doc: str) -> None:
    """Enforce strict SEO, CSP, security, and language hygiene invariants before writing."""
    if len(meta.title) > MAX_TITLE_LENGTH:
        raise SeoBuildError(
            f"Page {meta.slug!r} <title> exceeds {MAX_TITLE_LENGTH} chars ({len(meta.title)}): "
            f"{meta.title!r}"
        )
    if len(meta.meta_description) > MAX_DESCRIPTION_LENGTH:
        raise SeoBuildError(
            f"Page {meta.slug!r} meta description exceeds {MAX_DESCRIPTION_LENGTH} chars "
            f"({len(meta.meta_description)})."
        )
    if "{{" in html_doc or "}}" in html_doc:
        raise SeoBuildError(f"Unresolved placeholder token detected in {meta.slug!r}.")
    if _INLINE_STYLE_RE.search(html_doc):
        raise SeoBuildError(f"Forbidden inline style= detected in {meta.slug!r}.")
    if _INLINE_HANDLER_RE.search(html_doc):
        raise SeoBuildError(f"Forbidden inline event handler detected in {meta.slug!r}.")
    if _EMAIL_RE.search(html_doc):
        raise SeoBuildError(f"Raw email address leaked in {meta.slug!r}.")
    if "frame-ancestors" in html_doc or "unsafe-inline" in html_doc:
        raise SeoBuildError(f"Forbidden CSP directive inside HTML meta on {meta.slug!r}.")
    if meta.lang == "fr":
        # Strip JSON-LD script blocks before checking visible French HTML for ampersands.
        visible_only = re.sub(
            r'<script type="application/ld\+json">.*?</script>', "", html_doc, flags=re.DOTALL
        )
        if _UNSAFE_AMP_RE.search(visible_only):
            raise SeoBuildError(f"Forbidden '&' detected in French HTML on {meta.slug!r}.")


def _render_lang_flag_svg(lang: str) -> str:
    """Render a decorative CSP-safe 15x10 inline SVG flag for FR or DE.

    Flags are strictly ``aria-hidden="true"`` and must always accompany a visible
    high-contrast ISO code (WCAG 1.4.1 non-color-only cue; avoids Windows emoji gaps).
    """
    if lang == "fr":
        return (
            '<svg class="lang-flag-svg" width="15" height="10" viewBox="0 0 15 10" '
            'aria-hidden="true" focusable="false">'
            '<rect class="flag-fr-blue" x="0" y="0" width="5" height="10" />'
            '<rect class="flag-fr-white" x="5" y="0" width="5" height="10" />'
            '<rect class="flag-fr-red" x="10" y="0" width="5" height="10" />'
            "</svg>"
        )
    if lang == "de":
        return (
            '<svg class="lang-flag-svg" width="15" height="10" viewBox="0 0 15 10" '
            'aria-hidden="true" focusable="false">'
            '<rect class="flag-de-black" x="0" y="0" width="15" height="3.34" />'
            '<rect class="flag-de-red" x="0" y="3.33" width="15" height="3.34" />'
            '<rect class="flag-de-gold" x="0" y="6.66" width="15" height="3.34" />'
            "</svg>"
        )
    return ""


def _render_lang_chip(lang: str, *, inline: bool = False, sr_label: str = "") -> str:
    """Render an architectural language chip pairing a decorative SVG flag with ISO text."""
    flag_svg = _render_lang_flag_svg(lang)
    cls = "lang-chip lang-chip-inline" if inline else "lang-chip"
    sr_html = f'<span class="sr-only"> {_esc_text(sr_label)}</span>' if sr_label else ""
    return f'<span class="{cls}">{flag_svg}<span>{_esc_text(lang.upper())}</span>{sr_html}</span>'


def _english_overview_for_slug(slug: str, lang: str) -> tuple[str, str, str] | None:
    """Map a localized FR/DE page slug to its honest closest English overview target."""
    if lang == "en":
        return None
    if slug == "fr/postes-sources" or slug.startswith("fr/postes-sources/"):
        return (
            "French regional page (Caparéseau and S3REnR terminology).",
            "English overview: European Substations Directory →",
            "/en/substations/",
        )
    if slug == "de/redispatch":
        return (
            "German technical guide (Redispatch 2.0 and Netztransparenz).",
            "English overview: 2026 FR–DE Spread and Congestion Study →",
            "/en/studies/fr-de-bess-spread-congestion-2026/",
        )
    if slug == "de/umspannwerke":
        return (
            "German regional guide (MaStR and German substation terminology).",
            "English overview: European Substations Directory →",
            "/en/substations/",
        )
    if slug.startswith("de/umspannwerke/"):
        return (
            "German regional hub (MaStR utility BESS pipeline).",
            "English overview: FR and DE BESS Queues →",
            "/en/queues/bess/",
        )
    return (
        "Localized regional edition.",
        "English overview: European Substations Directory →",
        "/en/substations/",
    )


def _render_language_banner(meta: PageMeta) -> str:
    """Render a compact ``data-nosnippet`` language banner on localized FR/DE pages."""
    target = _english_overview_for_slug(meta.slug, meta.lang)
    if target is None:
        return ""
    notice_text, link_label, href = target
    chip_html = _render_lang_chip(meta.lang)
    return (
        '      <aside class="lang-banner" data-nosnippet lang="en" aria-label="Language notice">\n'
        '        <div class="lang-banner-main">\n'
        f"          {chip_html}\n"
        f'          <span class="lang-banner-text">{_esc_text(notice_text)}</span>\n'
        "        </div>\n"
        f'        <a class="lang-banner-link" href="{_esc_attr(href)}" hreflang="en">'
        f"{_esc_text(link_label)}</a>\n"
        "      </aside>"
    )


def _render_footer_links(lang: str) -> str:
    """Render localized footer navigation links with ``hreflang`` on cross-language jumps."""
    if lang == "fr":
        items: tuple[tuple[str, str, str | None], ...] = (
            ("Postes sources", "/fr/postes-sources/", None),
            ("Files BESS (EN)", "/en/queues/bess/", "en"),
            ("Étude 2026 (EN)", "/en/studies/fr-de-bess-spread-congestion-2026/", "en"),
            ("API (EN)", "/api/", "en"),
            ("MCP (EN)", "/mcp/", "en"),
            ("Confidentialité (EN)", "/privacy", "en"),
            ("Sources (EN)", "/sources", "en"),
        )
    elif lang == "de":
        items = (
            ("Umspannwerke", "/de/umspannwerke/", None),
            ("Redispatch 2.0", "/de/redispatch/", None),
            ("BESS-Warteschlangen (EN)", "/en/queues/bess/", "en"),
            ("Studie 2026 (EN)", "/en/studies/fr-de-bess-spread-congestion-2026/", "en"),
            ("API (EN)", "/api/", "en"),
            ("MCP (EN)", "/mcp/", "en"),
            ("Datenschutz (EN)", "/privacy", "en"),
            ("Quellen (EN)", "/sources", "en"),
        )
    else:
        items = (
            ("Substations", "/en/substations/", None),
            ("BESS Queues", "/en/queues/bess/", None),
            ("2026 Study", "/en/studies/fr-de-bess-spread-congestion-2026/", None),
            ("API", "/api/", None),
            ("MCP", "/mcp/", None),
            ("Privacy", "/privacy", None),
            ("Sources", "/sources", None),
        )

    parts: list[str] = []
    for idx, (label, href, target_lang) in enumerate(items):
        if idx > 0:
            parts.append('            <span class="footer-sep" aria-hidden="true">·</span>')
        hl_attr = f' hreflang="{_esc_attr(target_lang)}"' if target_lang else ""
        parts.append(f'            <a href="{_esc_attr(href)}"{hl_attr}>{_esc_text(label)}</a>')
    return "\n".join(parts)


def render_page_shell(meta: PageMeta, body_html: str, *, cta_html: str = "") -> str:
    """Wrap page content in GridCarta's shared zero-JS ``.seo-page`` HTML5 document."""
    robots_value = INDEX_ROBOTS if meta.indexable else NOINDEX_ROBOTS
    ld_payload = json.dumps(
        {"@context": "https://schema.org", "@graph": list(meta.json_ld_graph)},
        ensure_ascii=False,
        indent=2,
    ).replace("</", "<\\/")

    hreflang_lines = "\n".join(
        f'    <link rel="alternate" hreflang="{_esc_attr(code)}" href="{_esc_attr(url)}" />'
        for code, url in meta.hreflang_links
    )
    hreflang_block = f"\n{hreflang_lines}" if hreflang_lines else ""

    brand_tagline = {
        "fr": "Télémétrie réseau et capacités d'accueil UE",
        "de": "EU-Netzkapazitäten und Marktdaten",
    }.get(meta.lang, "EU Grid Capacity and Market Telemetry")
    back_label = {
        "fr": "← Retour à l'explorateur",
        "de": "← Zurück zum Explorer",
    }.get(meta.lang, "← Back to Explorer")
    footer_aria = {
        "fr": "Liens légaux et sources",
        "de": "Rechtliches und Datenquellen",
    }.get(meta.lang, "Legal and provenance links")
    copyright_text = {
        "fr": "© 2026 GRIDCARTA. Tous droits réservés.",
        "de": "© 2026 GRIDCARTA. Alle Rechte vorbehalten.",
    }.get(meta.lang, "© 2026 GRIDCARTA. All rights reserved.")
    footer_links_html = _render_footer_links(meta.lang)
    footer_note_html = {
        "fr": (
            "Données publiques européennes réutilisées sous licences "
            "<strong>CC BY 4.0</strong> (Bundesnetzagentur | SMARD.de), "
            "<strong>DL-DE-BY-2.0</strong> (MaStR), <strong>Etalab v2.0</strong> (ODRÉ) "
            "et <strong>Caparéseau</strong>.<br />\n"
            "          Télémétrie automatisée destinée au pré-screening uniquement. "
            "Seule une offre officielle du gestionnaire de réseau compétent "
            "(RTE, Enedis, ELD) fait foi."
        ),
        "de": (
            "Öffentliche europäische Energiedaten weiterverwendet unter "
            "<strong>CC BY 4.0</strong> (Bundesnetzagentur | SMARD.de), "
            "<strong>DL-DE-BY-2.0</strong> (MaStR), <strong>Etalab v2.0</strong> (ODRÉ) "
            "und <strong>Caparéseau</strong>.<br />\n"
            "          Automatisierte Telemetrie ausschließlich für das Vor-Screening. "
            "Verbindliche Netzanschlusszusagen erteilt allein der zuständige ÜNB oder VNB."
        ),
    }.get(
        meta.lang,
        (
            "Public EU energy datasets reused under <strong>CC BY 4.0</strong> "
            "(Bundesnetzagentur |\n"
            "          SMARD.de), <strong>DL-DE-BY-2.0</strong> (MaStR), "
            "<strong>Etalab v2.0</strong> (ODRÉ),\n"
            "          and <strong>Caparéseau Public Reuse</strong>.<br />\n"
            "          Automated telemetry for screening only. Binding grid-connection offers "
            "are issued solely\n"
            "          by the competent TSO or DSO."
        ),
    )
    lang_banner_html = _render_language_banner(meta)
    main_content_html = f"{lang_banner_html}\n\n{body_html}" if lang_banner_html else body_html

    og_type = "article" if meta.schema_type in {"Article", "TechArticle"} else "website"
    doc = f"""<!DOCTYPE html>
<html lang="{_esc_attr(meta.lang)}">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <meta
      http-equiv="Content-Security-Policy"
      content="{_esc_attr(SUBPAGE_CSP)}"
    />
    <meta
      name="description"
      content="{_esc_attr(meta.meta_description)}"
    />
    <meta name="robots" content="{_esc_attr(robots_value)}" />
    <meta name="theme-color" content="#07111f" />
    <meta property="og:type" content="{og_type}" />
    <meta property="og:site_name" content="GRIDCARTA" />
    <meta property="og:title" content="{_esc_attr(meta.title)}" />
    <meta property="og:description" content="{_esc_attr(meta.meta_description)}" />
    <meta property="og:url" content="{_esc_attr(meta.canonical_url)}" />
    <meta property="og:image" content="{_esc_attr(meta.og_image_url)}" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="{_esc_attr(meta.title)}" />
    <meta name="twitter:description" content="{_esc_attr(meta.meta_description)}" />
    <link rel="canonical" href="{_esc_attr(meta.canonical_url)}" />{hreflang_block}
    <link rel="icon" type="image/svg+xml" href="/favicon.svg" />
    <title>{_esc_text(meta.title)}</title>
    <link rel="stylesheet" href="/styles.css" />
    <script type="application/ld+json">
{ld_payload}
    </script>
  </head>
  <body class="seo-page">
    <header class="topbar">
      <div class="container topbar-inner">
        <div class="topbar-brand">
          <a class="brand-wordmark" href="/">
            <svg
              class="brand-mark"
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden="true"
            >
              <polygon
                points="12,2.5 21.5,12 12,21.5 2.5,12"
                stroke="#F8FAFC"
                stroke-width="1.6"
                stroke-linejoin="round"
              />
              <line
                x1="12"
                y1="3.8"
                x2="12"
                y2="20.2"
                stroke="#93B4DC"
                stroke-opacity="0.35"
                stroke-width="1"
              />
              <line
                x1="3.8"
                y1="12"
                x2="20.2"
                y2="12"
                stroke="#93B4DC"
                stroke-opacity="0.35"
                stroke-width="1"
              />
              <circle cx="12" cy="12" r="2.6" fill="#60A5FA" />
            </svg>
            <span>GRIDCARTA</span>
          </a>
          <span class="brand-sep" aria-hidden="true">·</span>
          <span class="brand-tagline">{_esc_text(brand_tagline)}</span>
        </div>
        <a class="topbar-contact-link" href="/">{_esc_text(back_label)}</a>
      </div>
    </header>

    <main class="seo-main">
      <div class="container">
{main_content_html}
      </div>
    </main>
{cta_html}
    <footer class="site-footer">
      <div class="container footer-inner">
        <div class="footer-top">
          <div class="footer-copy">
            <svg
              class="footer-mark"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden="true"
            >
              <polygon
                points="12,2.5 21.5,12 12,21.5 2.5,12"
                stroke="#F8FAFC"
                stroke-width="1.8"
                stroke-linejoin="round"
              />
              <circle cx="12" cy="12" r="2.8" fill="#60A5FA" />
            </svg>
            <span>{_esc_text(copyright_text)}</span>
          </div>
          <nav class="footer-links" aria-label="{_esc_attr(footer_aria)}">
{footer_links_html}
          </nav>
        </div>
        <p class="footer-note">
          {footer_note_html}
        </p>
      </div>
    </footer>
  </body>
</html>
"""
    _validate_rendered_html(meta, doc)
    return doc


def render_content_page(
    raw_page: Mapping[str, Any],
    obs: ObservatoryData,
) -> tuple[PageMeta, str]:
    """Render one structured content entry from ``verticals.json`` or ``guides.json``."""
    page: dict[str, Any] = substitute_tokens(dict(raw_page), obs.tokens)
    slug = str(page["slug"]).strip("/")
    lang = str(page.get("lang", "en")).lower()
    schema_type = str(page.get("schema_type", "WebPage"))
    if schema_type not in ALLOWED_CONTENT_SCHEMA_TYPES:
        raise SeoBuildError(f"Unsupported schema_type {schema_type!r} on {slug!r}.")

    title = str(page["title"])
    meta_description = str(page["meta_description"])
    published_date = str(page.get("published_date", obs.snapshot_date))
    canonical_url = f"{SITE_BASE_URL}/{slug}/"

    parent = page.get("breadcrumb_parent") or {"label": "Home", "href": "/"}
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem(str(parent["label"]), str(parent["href"])),
        BreadcrumbItem(str(page["breadcrumb_label"]), None),
    )

    kpis = tuple(KpiItem(str(item["value"]), str(item["label"])) for item in page.get("kpis", []))
    faqs = tuple(
        FaqItem(str(item["question"]), str(item["answer"])) for item in page.get("faqs", [])
    )
    related_links = tuple(
        RelatedLink(str(item["label"]), str(item["href"]), str(item["description"]))
        for item in page.get("related_links", [])
    )

    section_blocks: list[str] = []
    for sec in page.get("sections", []):
        parts: list[str] = [
            f'          <h2 class="seo-section-heading">{_esc_text(str(sec["heading"]))}</h2>'
        ]
        for para in sec.get("paragraphs", []):
            parts.append(f"          <p>{_render_inline_text(str(para))}</p>")
        bullets = sec.get("bullets") or []
        if bullets:
            bullet_lis = "\n".join(
                f"            <li>{_render_inline_text(str(item))}</li>" for item in bullets
            )
            parts.append(f'          <ul class="prose-list">\n{bullet_lis}\n          </ul>')
        table_spec = sec.get("table")
        if isinstance(table_spec, Mapping):
            parts.append(
                _render_table(
                    [str(h) for h in table_spec.get("headers", [])],
                    [[str(c) for c in row] for row in table_spec.get("rows", [])],
                )
            )
        if "code_block" in sec and isinstance(sec["code_block"], Mapping):
            parts.append(
                _render_code_card(str(sec["code_block"]["label"]), str(sec["code_block"]["code"]))
            )
        for cb in sec.get("code_blocks", []):
            parts.append(_render_code_card(str(cb["label"]), str(cb["code"])))
        if sec.get("callout"):
            parts.append(
                f'          <aside class="callout-rail"><p>'
                f"{_render_inline_text(str(sec['callout']))}</p></aside>"
            )
        sec_links = sec.get("links") or []
        if sec_links:
            link_lis = "\n".join(
                f'            <li><a href="{_esc_attr(str(lk["href"]))}">'
                f"{_esc_text(str(lk['label']))}</a></li>"
                for lk in sec_links
            )
            parts.append(f'          <ul class="prose-list">\n{link_lis}\n          </ul>')
        section_blocks.append(
            '        <section class="seo-section">\n' + "\n".join(parts) + "\n        </section>"
        )

    # Append live regional hub directory cards on /fr/postes-sources/ and /de/umspannwerke/.
    if slug == "fr/postes-sources":
        fr_hub_cards = _render_region_hub_cards(obs.fr_regions, country="FR", lang="fr")
        if fr_hub_cards:
            section_blocks.append(fr_hub_cards)
    elif slug == "de/umspannwerke":
        de_hub_cards = _render_region_hub_cards(obs.de_regions, country="DE", lang="de")
        if de_hub_cards:
            section_blocks.append(de_hub_cards)

    article_html = (
        '      <article class="prose-article">\n'
        + "\n\n".join(section_blocks)
        + "\n      </article>"
    )

    if lang == "fr":
        meta_extra = f"Instantané {obs.snapshot_date} · FR + DE"
    elif lang == "de":
        meta_extra = f"Archiv {obs.snapshot_date} · DE + FR"
    else:
        meta_extra = f"Snapshot {obs.snapshot_date} · FR + DE"
    body_html = "\n\n".join(
        block
        for block in (
            _render_breadcrumbs(breadcrumbs, lang),
            _render_top_band(
                _render_hero(
                    eyebrow=str(page["eyebrow"]),
                    h1=str(page["h1"]),
                    lead=str(page["lead"]),
                    published_date=published_date,
                    meta_extra=meta_extra,
                    lang=lang,
                ),
                _render_kpi_strip(kpis),
            ),
            article_html,
            _render_faqs(faqs, lang),
            _render_related_links(related_links, lang),
        )
        if block
    )

    cta_raw = page.get("cta")
    cta_html = ""
    if isinstance(cta_raw, Mapping):
        cta_html = _render_cta(
            CtaBlock(
                eyebrow=str(cta_raw["eyebrow"]),
                heading=str(cta_raw["heading"]),
                copy=str(cta_raw["copy"]),
                primary_label=str(cta_raw["primary_label"]),
                primary_href=str(cta_raw["primary_href"]),
                secondary_label=str(cta_raw["secondary_label"]),
                secondary_href=str(cta_raw["secondary_href"]),
            )
        )

    main_node: dict[str, Any] = {
        "@type": schema_type,
        "@id": f"{canonical_url}#page",
        "url": canonical_url,
        "name": title,
        "headline": str(page["h1"]),
        "description": meta_description,
        "inLanguage": _in_language_code(lang),
        "datePublished": published_date,
        "dateModified": obs.snapshot_date,
        "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
    }
    graph_nodes: list[dict[str, Any]] = [
        _organization_ld_node(),
        main_node,
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
    ]
    if faqs:
        graph_nodes.append(_faq_ld_node(faqs))

    hreflang = SUBSTATIONS_HREFLANG_MAP if slug in SUBSTATIONS_HREFLANG_SLUGS else ()
    meta = PageMeta(
        slug=slug,
        lang=lang,
        title=title,
        meta_description=meta_description,
        schema_type=schema_type,
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=tuple(graph_nodes),
        canonical_url=canonical_url,
        indexable=True,
        hreflang_links=hreflang,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def _render_region_hub_cards(
    regions: Sequence[RegionRollup],
    *,
    country: str,
    lang: str,
) -> str:
    """Render regional hub directory cards for regions meeting ``MIN_HUB_NODES``."""
    eligible = [r for r in regions if r.nodes_count >= MIN_HUB_NODES]
    if not eligible:
        return ""
    if country == "FR":
        heading = "Hubs régionaux Caparéseau et S3REnR"
        intro = (
            "Explorez les synthèses régionales agrégées pour les régions comptant au moins "
            f"{MIN_HUB_NODES} postes sources dans l'échantillon public (indexation complète "
            f"à partir de {MIN_INDEXABLE_HUB_NODES} postes)."
        )
        prefix = "/fr/postes-sources"
    else:
        heading = "Regionale MaStR-Großspeicher-Hubs nach Bundesland"
        intro = (
            "Aggregierte regionale Auswertungen für Bundesländer mit mindestens "
            f"{MIN_HUB_NODES} erfassten Netzknoten im öffentlichen Datensatz (Indexierung ab "
            f"{MIN_INDEXABLE_HUB_NODES} Knoten)."
        )
        prefix = "/de/umspannwerke"

    cards: list[str] = []
    for reg in eligible:
        if country == "FR":
            eyebrow = f"{reg.nodes_count} POSTES SUIVIS"
            meta_txt = (
                f"File S3REnR : {_fmt_mw(reg.queue_mw, 0)} MW · "
                f"Dispo : {_fmt_mw(reg.remaining_available_mw, 0)} MW"
            )
        else:
            eyebrow = f"{reg.nodes_count} NETZKNOTEN"
            meta_txt = (
                f"Geplant: {_fmt_mw(reg.planned_bess_mw, 0)} MW · "
                f"Aktiv: {_fmt_mw(reg.operating_bess_mw, 0)} MW"
            )
        cards.append(
            f'            <a class="hub-card" href="{prefix}/{_esc_attr(reg.slug)}/">\n'
            f'              <span class="hub-card-eyebrow">{_esc_text(eyebrow)}</span>\n'
            f'              <span class="hub-card-title">{_esc_text(reg.name)}</span>\n'
            f'              <span class="hub-card-meta">{_esc_text(meta_txt)}</span>\n'
            "            </a>"
        )
    return (
        '        <section class="seo-section">\n'
        f'          <h2 class="seo-section-heading">{_esc_text(heading)}</h2>\n'
        f"          <p>{_esc_text(intro)}</p>\n"
        '          <div class="hub-card-grid">\n' + "\n".join(cards) + "\n          </div>\n"
        "        </section>"
    )


def render_flagship_study_page(
    obs: ObservatoryData,
    published_date: str = DEFAULT_PUBLISHED_DATE,
) -> tuple[PageMeta, str]:
    """Render ``/en/studies/fr-de-bess-spread-congestion-2026/`` with two inline SVG charts."""
    slug = "en/studies/fr-de-bess-spread-congestion-2026"
    canonical_url = f"{SITE_BASE_URL}/{slug}/"
    title = "FR vs DE BESS Spreads and Grid Congestion 2026 · GRIDCARTA"
    meta_description = (
        f"Empirical FR vs DE grid study ({obs.snapshot_date}): "
        f"{obs.tokens['fr_substations_total']} FR substations, "
        f"{obs.tokens['de_bess_pipeline_mw']} MW planned DE BESS, and 15-min spreads."
    )
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem("Substations Observatory", "/en/substations/"),
        BreadcrumbItem("FR vs DE BESS Study 2026", None),
    )
    kpis = (
        KpiItem(
            f"{obs.tokens['fr_substations_total']}",
            f"French Capareseau substations ({obs.tokens['fr_queue_s3renr_mw_total']} MW queue)",
        ),
        KpiItem(
            f"{obs.tokens['de_bess_pipeline_mw']} MW",
            f"Planned DE corporate BESS (>= 1 MW, {obs.tokens['de_bess_pipeline_count']} units)",
        ),
        KpiItem(
            f"{obs.tokens['de_spread_2h']} / {obs.tokens['fr_spread_2h']} EUR",
            "90-day mean daily 2h BESS spread (DE-LU vs FR, 15-min SMARD)",
        ),
        KpiItem(
            f"{obs.tokens['de_neg_hours_90d']} h / {obs.tokens['fr_neg_hours_90d']} h",
            "90-day negative Day-Ahead hours (DE-LU vs FR, 15-min intervals)",
        ),
    )

    # Chart 1: Top French regions by sampled S3REnR queue MW.
    fr_by_queue = sorted(obs.fr_regions, key=lambda r: (-r.queue_mw, r.slug))[:8]
    chart_fr = _render_bar_chart(
        "Sampled French Capareseau S3REnR Queue Pressure by Region (MW, 120-Node Cohort)",
        [
            BarDatum(
                label=r.name,
                value=r.queue_mw,
                value_text=f"{_fmt_mw(r.queue_mw, 0)} MW",
                bar_class="bar-svg-fill-queue",
            )
            for r in fr_by_queue
        ],
    )

    # Chart 2: Top German Bundeslaender by sampled corporate BESS pipeline (operating + planned).
    de_by_bess = sorted(
        obs.de_regions, key=lambda r: (-(r.planned_bess_mw + r.operating_bess_mw), r.slug)
    )[:8]
    chart_de = _render_bar_chart(
        "Sampled German Corporate BESS Fleet by Bundesland (>= 1 MW, Operating + Planned MW)",
        [
            BarDatum(
                label=r.name,
                value=r.planned_bess_mw + r.operating_bess_mw,
                value_text=f"{_fmt_mw(r.planned_bess_mw + r.operating_bess_mw, 0)} MW",
                bar_class="bar-svg-fill-spread",
            )
            for r in de_by_bess
        ],
    )

    study_heatmaps_html = ""
    hm_cards: list[str] = []
    for zone_key, zone_title in (
        ("FR", "France (FR) · 12×24h UTC Mean Day-Ahead Price (2022–2026)"),
        ("DE-LU", "Germany (DE-LU) · 12×24h UTC Mean Day-Ahead Price (2022–2026)"),
    ):
        hm_payload = obs.heatmaps.get(zone_key)
        if hm_payload:
            hm_cards.append(_render_study_heatmap_svg(zone_title, hm_payload))
    if hm_cards:
        study_heatmaps_html = (
            '          <div class="study-heatmap-grid">\n'
            + "\n".join(hm_cards)
            + "\n          </div>\n"
        )

    fr_mkt = obs.market_signals_90d["FR"]
    de_mkt = obs.market_signals_90d["DE-LU"]
    spread_table = _render_table(
        headers=("Rolling 90-Day Metric (15-Min SMARD UTC)", "France (FR)", "Germany (DE-LU)"),
        rows=(
            (
                "Observation window (UTC)",
                f"{str(fr_mkt['window_start_utc'])[:10]} to {str(fr_mkt['window_end_utc'])[:10]}",
                f"{str(de_mkt['window_start_utc'])[:10]} to {str(de_mkt['window_end_utc'])[:10]}",
            ),
            (
                "Negative 15-min intervals (< 0 EUR/MWh)",
                obs.tokens["fr_neg_intervals_90d"],
                obs.tokens["de_neg_intervals_90d"],
            ),
            (
                "Equivalent negative hours",
                f"{obs.tokens['fr_neg_hours_90d']} h",
                f"{obs.tokens['de_neg_hours_90d']} h",
            ),
            (
                "Min / Max Day-Ahead price (EUR/MWh)",
                f"{float(fr_mkt['min_price_eur_mwh']):.2f} / "
                f"{float(fr_mkt['max_price_eur_mwh']):.2f}",
                f"{float(de_mkt['min_price_eur_mwh']):.2f} / "
                f"{float(de_mkt['max_price_eur_mwh']):.2f}",
            ),
            (
                "Mean daily 2h BESS spread (EUR/MWh)",
                f"{obs.tokens['fr_spread_2h']} EUR/MWh",
                f"{obs.tokens['de_spread_2h']} EUR/MWh",
            ),
            (
                "Mean daily 4h BESS spread (EUR/MWh)",
                f"{obs.tokens['fr_spread_4h']} EUR/MWh",
                f"{obs.tokens['de_spread_4h']} EUR/MWh",
            ),
            (
                "Mean DE-LU minus FR wholesale spread",
                "Baseline zone",
                f"{obs.tokens['de_minus_fr_spread']} EUR/MWh",
            ),
        ),
    )

    de_total_bess_mw = _fmt_mw(
        float(obs.summary["de_mastr_bess_operating_mw_total"])
        + float(obs.summary["de_mastr_bess_planned_mw_total"]),
        1,
    )
    fr_reserved_mw = _fmt_mw(float(obs.summary["fr_s3renr_reserved_mw_total"]), 1)

    faqs = (
        FaqItem(
            "What upstream datasets back the GridCarta 2026 FR vs DE study?",
            "All figures derive strictly from four official open datasets archived on "
            f"{obs.snapshot_date}: Capareseau ({obs.tokens['fr_substations_total']} French "
            "substations), ODRE national storage registry (Etalab v2.0), Bundesnetzagentur MaStR "
            "(DL-DE-BY-2.0, strictly corporate units >= 1.0 MW with zero natural-person PII), and "
            "Bundesnetzagentur SMARD.de 15-minute Day-Ahead series (CC BY 4.0).",
        ),
        FaqItem(
            "Why are autumn/winter negative price hours lower than full-year totals?",
            "Rolling 90-day metrics ending in December capture the autumn and early-winter period "
            "when solar midday surpluses are seasonally lower and evening thermal ramps are "
            "steeper, driving high daily 2-hour spreads ("
            f"{obs.tokens['fr_spread_2h']} EUR/MWh FR and "
            f"{obs.tokens['de_spread_2h']} EUR/MWh DE-LU) "
            "alongside fewer negative hours than spring/summer peaks.",
        ),
        FaqItem(
            "Can I download the raw aggregated CSV tables for independent verification?",
            "Yes. Four single-grain UTF-8 tidy CSVs (global KPIs, French regions S3REnR, German "
            "Bundeslaender BESS pipeline, and 90-day daily FR/DE spreads) plus the full JSON "
            "aggregate are published directly under /data/opendata/ with open-license provenance.",
        ),
    )

    related = (
        RelatedLink(
            "European Substations Observatory",
            "/en/substations/",
            "Cross-border FR Capareseau and DE MaStR regional directory.",
        ),
        RelatedLink(
            "FR and DE Utility BESS Queues",
            "/en/queues/bess/",
            "Top corporate German BESS clusters and French ODRE/S3REnR queue rankings.",
        ),
        RelatedLink(
            "GridCarta REST API and OpenAPI 3.1",
            "/api/",
            "Programmatic JSON access to nodes, daily deltas, spreads, and BESS queues.",
        ),
    )

    body_html = "\n\n".join(
        (
            _render_breadcrumbs(breadcrumbs, "en"),
            _render_top_band(
                _render_hero(
                    eyebrow="EMPIRICAL STUDY · FR AND DE POWER GRIDS 2026",
                    h1="France vs Germany BESS Arbitrage Spreads and Grid Congestion (2026 Study)",
                    lead=(
                        f"Empirical cross-border benchmark archived {obs.snapshot_date} combining "
                        f"{obs.tokens['fr_substations_total']} French Capareseau substations, "
                        f"{de_total_bess_mw} MW of corporate German MaStR batteries (>= 1 MW), "
                        "and native 15-minute SMARD Day-Ahead price spreads."
                    ),
                    published_date=published_date,
                    meta_extra=f"Snapshot {obs.snapshot_date} · Open-Data Exports Included",
                    lang="en",
                ),
                _render_kpi_strip(kpis),
            ),
            (
                '      <article class="prose-article">\n'
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "1. National Structural Baseline: France S3REnR vs Germany MaStR</h2>\n"
                "          <p>"
                f"Across France's {obs.tokens['fr_substations_total']} archived Capareseau "
                f"substations, S3REnR schemes represent {fr_reserved_mw} MW of reserved hosting "
                f"capacity, {obs.tokens['fr_queue_s3renr_mw_total']} MW currently in the S3REnR "
                f"connection queue, and {obs.tokens['fr_available_mw_total']} MW of remaining "
                "available headroom. Joining the ODRE national production and storage registry on "
                "normalized substation codes identifies "
                f"{_fmt_int(obs.summary['fr_odre_storage_units_total'])} storage units totaling "
                f"{obs.tokens['fr_bess_operating_mw']} MW across "
                f"{_fmt_int(obs.summary['fr_odre_matched_substations'])} matched substations."
                "</p>\n"
                "          <p>"
                "In Germany, where roughly 850 DSOs prevent a single federal substation headroom "
                "feed, filtering the Bundesnetzagentur MaStR strictly to corporate battery storage "
                "units &gt;= 1.0 MW (excluding pumped hydro and natural-person records) surfaces "
                f"{obs.tokens['de_bess_operating_mw']} MW operating across "
                f"{_fmt_int(obs.summary['de_mastr_bess_operating_count'])} units and "
                f"{obs.tokens['de_bess_pipeline_mw']} MW planned across "
                f"{obs.tokens['de_bess_pipeline_count']} units ({de_total_bess_mw} MW combined "
                f"across {_fmt_int(obs.summary['de_mastr_hubs_total'])} regional hubs)."
                "</p>\n"
                f"{chart_fr}\n"
                f"{chart_de}\n"
                "        </section>\n\n"
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "2. Rolling 90-Day 15-Minute Day-Ahead Spreads (FR vs DE-LU)</h2>\n"
                "          <p>"
                "Using native 15-minute SMARD quarterhour series aligned in UTC, both markets "
                "posted steep gross daily arbitrage spreads over the 90-day autumn/winter window "
                f"ending {obs.snapshot_date}. France averaged {obs.tokens['fr_spread_2h']} EUR/MWh "
                f"(2-hour top-8 minus bottom-8 intervals) and {obs.tokens['fr_spread_4h']} EUR/MWh "
                f"(4-hour), closely matching Germany/Luxembourg at {obs.tokens['de_spread_2h']} "
                f"EUR/MWh (2-hour) and {obs.tokens['de_spread_4h']} EUR/MWh (4-hour), while "
                f"DE-LU traded {obs.tokens['de_minus_fr_spread']} EUR/MWh above FR on average."
                "</p>\n"
                f"{study_heatmaps_html}"
                f"{spread_table}\n"
                '          <aside class="callout-rail"><p>'
                "Methodology note: daily spreads measure gross wholesale Day-Ahead potential "
                "before round-trip efficiency losses, grid tariffs, or battery degradation. "
                "Capareseau daily delta history accumulates forward from archival start ("
                f"{obs.tokens['days_tracked']} snapshot day(s) recorded as of {obs.snapshot_date})."
                "</p></aside>\n"
                "        </section>\n\n"
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "3. Downloadable Open-Data Tidy CSVs and JSON Aggregate</h2>\n"
                "          <p>"
                "All four single-grain tidy CSV files use UTF-8 without BOM, LF line endings, "
                "comma delimiters, period decimals, and ASCII snake_case headers under 63 bytes "
                "for immediate ingestion into DuckDB, pandas, R, or data.gouv.fr Tabular Explorer."
                "</p>\n"
                '          <ul class="prose-list">\n'
                '            <li><a href="/data/opendata/gridcarta_fr_de_global_kpis_2026.csv">'
                "Global FR and DE KPIs CSV (gridcarta_fr_de_global_kpis_2026.csv)</a></li>\n"
                '            <li><a href="/data/opendata/gridcarta_fr_regions_s3renr_2026.csv">'
                "French Regional S3REnR Summary CSV (gridcarta_fr_regions_s3renr_2026.csv)"
                "</a></li>\n"
                '            <li><a href="/data/opendata/gridcarta_de_bundeslaender_bess_2026.csv">'
                "German Bundeslaender Corporate BESS CSV (gridcarta_de_bundeslaender_bess_2026.csv)"
                "</a></li>\n"
                '            <li><a href="/data/opendata/gridcarta_fr_de_daily_spreads_90d.csv">'
                "90-Day Daily 15-Min FR vs DE Spreads CSV (gridcarta_fr_de_daily_spreads_90d.csv)"
                "</a></li>\n"
                '            <li><a href="/data/study_fr_de_bess_2026_aggregate.json">'
                "Complete JSON Study Aggregate (study_fr_de_bess_2026_aggregate.json)</a></li>\n"
                "          </ul>\n"
                "        </section>\n"
                "      </article>"
            ),
            _render_faqs(faqs, "en"),
            _render_related_links(related, "en"),
        )
    )

    cta_html = _render_cta(
        CtaBlock(
            eyebrow="OPEN-DATA BENCHMARK · FR AND DE",
            heading="Automate daily FR and DE grid-delta and spread tracking",
            copy=(
                "Request credentials for daily Capareseau and MaStR diffs, 15-minute SMARD "
                "backfills since 2022, REST API endpoints, and read-only MCP tools."
            ),
            primary_label="Request access",
            primary_href="/?from=study-2026#pilot-request-box",
            secondary_label="Explore live data",
            secondary_href="/#preview",
        )
    )

    graph: tuple[dict[str, Any], ...] = (
        _organization_ld_node(),
        {
            "@type": "Article",
            "@id": f"{canonical_url}#article",
            "url": canonical_url,
            "headline": "France vs Germany BESS Arbitrage Spreads and Grid Congestion (2026 Study)",
            "name": title,
            "description": meta_description,
            "inLanguage": "en",
            "datePublished": published_date,
            "dateModified": obs.snapshot_date,
            "image": STUDY_COVER_URL,
            "author": {"@id": f"{SITE_BASE_URL}/#organization"},
            "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
        },
        {
            "@type": "Dataset",
            "@id": f"{canonical_url}#dataset",
            "name": "GridCarta FR and DE Grid Congestion and 15-Minute BESS Spreads (2026)",
            "description": meta_description,
            "url": canonical_url,
            "license": "https://creativecommons.org/licenses/by/4.0/",
            "creator": {"@id": f"{SITE_BASE_URL}/#organization"},
            "distribution": [
                {
                    "@type": "DataDownload",
                    "encodingFormat": "text/csv",
                    "contentUrl": (
                        f"{SITE_BASE_URL}/data/opendata/gridcarta_fr_de_global_kpis_2026.csv"
                    ),
                },
                {
                    "@type": "DataDownload",
                    "encodingFormat": "text/csv",
                    "contentUrl": (
                        f"{SITE_BASE_URL}/data/opendata/gridcarta_fr_regions_s3renr_2026.csv"
                    ),
                },
                {
                    "@type": "DataDownload",
                    "encodingFormat": "text/csv",
                    "contentUrl": (
                        f"{SITE_BASE_URL}/data/opendata/gridcarta_de_bundeslaender_bess_2026.csv"
                    ),
                },
                {
                    "@type": "DataDownload",
                    "encodingFormat": "text/csv",
                    "contentUrl": (
                        f"{SITE_BASE_URL}/data/opendata/gridcarta_fr_de_daily_spreads_90d.csv"
                    ),
                },
                {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": f"{SITE_BASE_URL}/data/study_fr_de_bess_2026_aggregate.json",
                },
            ],
        },
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
        _faq_ld_node(faqs),
    )

    meta = PageMeta(
        slug=slug,
        lang="en",
        title=title,
        meta_description=meta_description,
        schema_type="Article",
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=graph,
        canonical_url=canonical_url,
        indexable=True,
        og_image_url=STUDY_COVER_URL,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def render_master_substations_page(
    obs: ObservatoryData,
    published_date: str = DEFAULT_PUBLISHED_DATE,
) -> tuple[PageMeta, str]:
    """Render ``/en/substations/`` (x-default hub in the EN/FR/DE hreflang triad)."""
    slug = "en/substations"
    canonical_url = f"{SITE_BASE_URL}/{slug}/"
    title = "European Substation Hosting Capacity Directory · GRIDCARTA"
    meta_description = (
        f"Cross-border FR and DE grid directory: {obs.tokens['fr_substations_total']} French "
        f"Capareseau substations and {obs.tokens['de_bess_pipeline_mw']} MW German BESS clusters."
    )
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem("European Substations", None),
    )
    kpis = (
        KpiItem(obs.tokens["fr_substations_total"], "French Capareseau substations tracked daily"),
        KpiItem(f"{obs.tokens['fr_available_mw_total']} MW", "Aggregate FR remaining S3REnR MW"),
        KpiItem(
            f"{obs.tokens['de_bess_pipeline_mw']} MW",
            "German planned corporate BESS (>= 1 MW)",
        ),
        KpiItem(f"{len(obs.nodes)}", "High-signal FR and DE nodes in live explorer"),
    )

    fr_flag = _render_lang_flag_svg("fr")
    de_flag = _render_lang_flag_svg("de")
    fr_cards = "\n".join(
        f'            <a class="hub-card" href="/fr/postes-sources/{_esc_attr(r.slug)}/" '
        f'hreflang="fr">\n'
        f'              <span class="hub-card-eyebrow">{fr_flag}FR · {r.nodes_count} SUBSTATIONS'
        '<span class="sr-only"> (page in French)</span></span>\n'
        f'              <span class="hub-card-title">{_esc_text(r.name)}</span>\n'
        f'              <span class="hub-card-meta">Queue {_fmt_mw(r.queue_mw, 0)} MW · '
        f"Avail {_fmt_mw(r.remaining_available_mw, 0)} MW</span>\n"
        "            </a>"
        for r in obs.fr_regions
        if r.nodes_count >= MIN_HUB_NODES
    )
    de_cards = "\n".join(
        f'            <a class="hub-card" href="/de/umspannwerke/{_esc_attr(r.slug)}/" '
        f'hreflang="de">\n'
        f'              <span class="hub-card-eyebrow">{de_flag}DE · {r.nodes_count} HUBS'
        '<span class="sr-only"> (page in German)</span></span>\n'
        f'              <span class="hub-card-title">{_esc_text(r.name)}</span>\n'
        f'              <span class="hub-card-meta">Planned {_fmt_mw(r.planned_bess_mw, 0)} MW · '
        f"Op {_fmt_mw(r.operating_bess_mw, 0)} MW</span>\n"
        "            </a>"
        for r in obs.de_regions
        if r.nodes_count >= MIN_HUB_NODES
    )

    faqs = (
        FaqItem(
            "How are French substations and German hubs selected in the Observatory?",
            "GridCarta archives all "
            f"{obs.tokens['fr_substations_total']} French Capareseau substations and "
            f"{_fmt_int(obs.summary['de_mastr_hubs_total'])} German MaStR corporate BESS hubs "
            "nationally, then surfaces 200 highest-signal nodes (120 FR across all 12 mainland "
            "regions and 80 DE across all 16 Bundeslaender) in the live explorer.",
        ),
        FaqItem(
            "Why do some smaller French regions or German states carry noindex tags?",
            f"Regional hubs with {MIN_HUB_NODES} to {MIN_INDEXABLE_HUB_NODES - 1} sampled nodes "
            "remain navigable for analysts but carry noindex, follow tags to avoid thin-content "
            f"index bloat. Only hubs with >= {MIN_INDEXABLE_HUB_NODES} sampled nodes enter "
            "sitemap.xml.",
        ),
        FaqItem(
            "Does GridCarta publish German per-substation free MW capacity?",
            "No. Germany lacks a unified federal substation headroom API across its ~850 DSOs. "
            "German nodes explicitly carry hosting_capacity: null paired with corporate MaStR "
            ">= 1 MW utility BESS density and 15-minute DE-LU wholesale spreads.",
        ),
    )

    related = (
        RelatedLink(
            "FR and DE Utility BESS Queues",
            "/en/queues/bess/",
            "Ranking planned and operating corporate utility BESS clusters across both countries.",
        ),
        RelatedLink(
            "2026 FR vs DE BESS Spread Study",
            "/en/studies/fr-de-bess-spread-congestion-2026/",
            "Inline SVG charts, 90-day 15-min spread analysis, and tidy CSV downloads.",
        ),
        RelatedLink(
            "Guide: European Grid Hosting Capacity Data",
            "/en/guides/eu-grid-hosting-capacity-data/",
            "EU Electricity Market Design rules, Capareseau S3REnR, and German DSO architecture.",
        ),
    )

    body_html = "\n\n".join(
        (
            _render_breadcrumbs(breadcrumbs, "en"),
            _render_top_band(
                _render_hero(
                    eyebrow="EUROPEAN GRID OBSERVATORY · FR AND DE",
                    h1="European Substation Hosting Capacity and Grid-Node Directory",
                    lead=(
                        "Cross-border directory harmonizing French Capareseau S3REnR substation "
                        "headroom with German corporate MaStR utility BESS clusters (>= 1 MW) "
                        "and native 15-minute wholesale spreads."
                    ),
                    published_date=published_date,
                    meta_extra=f"Snapshot {obs.snapshot_date} · 12 FR Regions · 16 DE States",
                    lang="en",
                ),
                _render_kpi_strip(kpis),
            ),
            (
                '      <article class="prose-article">\n'
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "1. France Regional S3REnR Hubs (Capareseau + ODRE)</h2>\n"
                "          <p>"
                "French regional hubs aggregate S3REnR reserved capacity, queue MW, remaining "
                "available headroom, fill rates, and ODRE storage assets by mainland region. "
                "Regional cards below open in French to preserve official Caparéseau and S3REnR "
                "terminology. Read the full French technical reference on "
                '<a href="/fr/postes-sources/" hreflang="fr">Postes sources et Capareseau (FR)</a>.'
                "</p>\n"
                f'          <div class="hub-card-grid">\n{fr_cards}\n          </div>\n'
                "        </section>\n\n"
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "2. Germany Regional BESS Hubs (MaStR &gt;= 1 MW + SMARD)</h2>\n"
                "          <p>"
                "German state hubs aggregate corporate-only utility BESS (&gt;= 1 MW, zero natural "
                "persons) across operating and planned MaStR units. State cards below open in "
                "German to preserve official MaStR terminology. Read the German-language "
                'reference on <a href="/de/umspannwerke/" hreflang="de">'
                "Umspannwerke und BESS-Netzanschluss (DE)</a>."
                "</p>\n"
                f'          <div class="hub-card-grid">\n{de_cards}\n          </div>\n'
                "        </section>\n"
                "      </article>"
            ),
            _render_faqs(faqs, "en"),
            _render_related_links(related, "en"),
        )
    )

    cta_html = _render_cta(
        CtaBlock(
            eyebrow="UNIFIED FR AND DE TELEMETRY",
            heading=(
                f"Query all {obs.tokens['fr_substations_total']} FR substations "
                "and German BESS hubs via API"
            ),
            copy="Download the live sample JSON or request API, Python SDK, and MCP credentials.",
            primary_label="Request access",
            primary_href="/?from=obs-substations#pilot-request-box",
            secondary_label="Explore live data",
            secondary_href="/#preview",
        )
    )

    graph: tuple[dict[str, Any], ...] = (
        _organization_ld_node(),
        {
            "@type": "CollectionPage",
            "@id": f"{canonical_url}#page",
            "url": canonical_url,
            "name": title,
            "description": meta_description,
            "inLanguage": "en",
            "datePublished": published_date,
            "dateModified": obs.snapshot_date,
            "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
        },
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
        _faq_ld_node(faqs),
    )

    meta = PageMeta(
        slug=slug,
        lang="en",
        title=title,
        meta_description=meta_description,
        schema_type="CollectionPage",
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=graph,
        canonical_url=canonical_url,
        indexable=True,
        hreflang_links=SUBSTATIONS_HREFLANG_MAP,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def render_bess_queues_page(
    obs: ObservatoryData,
    published_date: str = DEFAULT_PUBLISHED_DATE,
) -> tuple[PageMeta, str]:
    """Render ``/en/queues/bess/`` tracking corporate FR and DE utility BESS pipelines."""
    slug = "en/queues/bess"
    canonical_url = f"{SITE_BASE_URL}/{slug}/"
    title = "FR and DE Utility BESS Connection Queues 2026 · GRIDCARTA"
    meta_description = (
        f"Track {obs.tokens['de_bess_pipeline_mw']} MW planned German corporate BESS (>= 1 MW) "
        f"and {obs.tokens['fr_queue_s3renr_mw_total']} MW French S3REnR queues across FR and DE."
    )
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem("Substations Observatory", "/en/substations/"),
        BreadcrumbItem("BESS Connection Queues", None),
    )
    kpis = (
        KpiItem(
            f"{obs.tokens['de_bess_pipeline_mw']} MW",
            f"German planned corporate BESS (>= 1 MW, {obs.tokens['de_bess_pipeline_count']} u.)",
        ),
        KpiItem(
            f"{obs.tokens['de_bess_operating_mw']} MW",
            "German operating corporate BESS "
            f"({_fmt_int(obs.summary['de_mastr_bess_operating_count'])} units)",
        ),
        KpiItem(
            f"{obs.tokens['fr_bess_operating_mw']} MW",
            "French ODRE storage capacity "
            f"({_fmt_int(obs.summary['fr_odre_storage_units_total'])} units)",
        ),
        KpiItem(
            f"{obs.tokens['fr_queue_s3renr_mw_total']} MW",
            f"French S3REnR total queue across {obs.tokens['fr_substations_total']} substations",
        ),
    )

    de_nodes = sorted(
        (n for n in obs.nodes if n["country"] == "DE"),
        key=lambda n: (-float(n["storage_pipeline"]["planned_bess_mw"]), str(n["node_id"])),
    )[:10]
    de_chart = _render_bar_chart(
        "Top 10 German Corporate BESS Planned Pipeline Hubs (MaStR >= 1 MW, Planned MW)",
        [
            BarDatum(
                label=str(n.get("node_name") or n["node_id"]),
                value=float(n["storage_pipeline"]["planned_bess_mw"]),
                value_text=f"{_fmt_mw(float(n['storage_pipeline']['planned_bess_mw']), 0)} MW",
                bar_class="bar-svg-fill-congested",
            )
            for n in de_nodes
        ],
    )
    de_table = _render_table(
        headers=("German Hub", "Bundesland", "Planned BESS (MW)", "Operating BESS (MW)", "Units"),
        rows=[
            (
                str(n.get("node_name") or n["node_id"]),
                str(n["region_name"]),
                _fmt_mw(float(n["storage_pipeline"]["planned_bess_mw"]), 1),
                _fmt_mw(float(n["storage_pipeline"]["operating_bess_mw"]), 1),
                f"{int(n['storage_pipeline']['planned_bess_count'])} pl / "
                f"{int(n['storage_pipeline']['operating_bess_count'])} op",
            )
            for n in de_nodes
        ],
    )

    fr_chip_inline = _render_lang_chip("fr", inline=True, sr_label="(in French)")
    fr_table = _render_table(
        headers=(
            "French Region",
            "Sampled Substations",
            "S3REnR Queue (MW)",
            "Remaining Avail. (MW)",
            "Mean Quote-Part (kEUR/MW)",
        ),
        rows=[
            (
                (
                    f'<a class="inline-lang-link" href="/fr/postes-sources/{_esc_attr(r.slug)}/" '
                    f'hreflang="fr">{_esc_text(r.name)} {fr_chip_inline}</a>'
                    if r.nodes_count >= MIN_HUB_NODES
                    else _esc_text(r.name)
                ),
                _esc_text(str(r.nodes_count)),
                _esc_text(_fmt_mw(r.queue_mw, 1)),
                _esc_text(_fmt_mw(r.remaining_available_mw, 1)),
                _esc_text(
                    f"{r.mean_quote_part_keur_mw:.2f}"
                    if r.mean_quote_part_keur_mw is not None
                    else "n/a"
                ),
            )
            for r in sorted(obs.fr_regions, key=lambda x: (-x.queue_mw, x.slug))
        ],
        raw_html_cells=True,
    )

    faqs = (
        FaqItem(
            "Are pumped-hydro plants or home solar batteries included in German BESS totals?",
            "No. GridCarta filters Bundesnetzagentur MaStR strictly to battery storage units "
            "(Batterie) with net nominal power >= 1.0 MW operated by legal entities, explicitly "
            "excluding pumped-hydro stations and natural-person residential batteries.",
        ),
        FaqItem(
            "How does GridCarta detect newly filed utility BESS projects in Germany?",
            "Weekly and daily archival runs diff consecutive MaStR >= 1 MW snapshots to emit "
            "NEW_PLANNED_BESS, STATUS_TRANSITION (In Planung to In Betrieb), CAPACITY_CHANGE, "
            "and UNIT_REMOVED events.",
        ),
        FaqItem(
            "How are French storage queues measured across Capareseau and ODRE?",
            "Capareseau tracks aggregate S3REnR connection queue MW per substation, while ODRE "
            "publishes installed production and storage registries joined 1:1 on normalized "
            "postesource codes.",
        ),
    )

    related = (
        RelatedLink(
            "2026 FR vs DE BESS Spread Study",
            "/en/studies/fr-de-bess-spread-congestion-2026/",
            "Cross-border 15-minute spreads paired with regional congestion charts.",
        ),
        RelatedLink(
            "Solution: BESS Developers",
            "/en/solutions/bess-developers/",
            "Siting workflow combining Capareseau deltas, MaStR queues, and 15-min spreads.",
        ),
        RelatedLink(
            "GridCarta API /v1/queues/bess",
            "/api/",
            "Query corporate FR and DE utility-scale BESS installations programmatically.",
        ),
    )

    body_html = "\n\n".join(
        (
            _render_breadcrumbs(breadcrumbs, "en"),
            _render_top_band(
                _render_hero(
                    eyebrow="UTILITY STORAGE PIPELINE · FR AND DE",
                    h1="France and Germany Utility BESS Connection Queues (2026)",
                    lead=(
                        "Harmonized tracking of corporate utility-scale battery pipelines "
                        "(>= 1.0 MW, zero natural-person PII) across German MaStR clusters "
                        "and French Capareseau S3REnR and ODRE substations."
                    ),
                    published_date=published_date,
                    meta_extra=f"Snapshot {obs.snapshot_date} · Corporate >= 1 MW Filter",
                    lang="en",
                ),
                _render_kpi_strip(kpis),
            ),
            (
                '      <article class="prose-article">\n'
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "1. Top German Utility BESS Pipeline Clusters (MaStR &gt;= 1 MW)</h2>\n"
                "          <p>"
                "Large-scale German battery projects cluster around major regional hubs "
                "including "
                f"{', '.join(str(n.get('node_name') or n['node_id']) for n in de_nodes[:5])}. "
                "Every asset below is strictly a corporate battery unit &gt;= 1.0 MW from "
                "Bundesnetzagentur MaStR (DL-DE-BY-2.0)."
                "</p>\n"
                f"{de_chart}\n"
                f"{de_table}\n"
                "        </section>\n\n"
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                "2. French S3REnR Regional Queue Pressure (Capareseau Cohort)</h2>\n"
                "          <p>"
                "Regional S3REnR queue pressure and quote-part levels across the 120 sampled "
                "French substations (drawn from the "
                f"{obs.tokens['fr_substations_total']}-substation national Capareseau archive)."
                "</p>\n"
                f"{fr_table}\n"
                "        </section>\n"
                "      </article>"
            ),
            _render_faqs(faqs, "en"),
            _render_related_links(related, "en"),
        )
    )

    cta_html = _render_cta(
        CtaBlock(
            eyebrow="BESS PIPELINE FEED · FR AND DE",
            heading="Monitor newly filed utility BESS units automatically",
            copy="Subscribe to weekly MaStR and daily Capareseau queue diffs via REST API or MCP.",
            primary_label="Request access",
            primary_href="/?from=obs-queues-bess#pilot-request-box",
            secondary_label="Inspect /v1/queues/bess spec",
            secondary_href="/api/",
        )
    )

    graph: tuple[dict[str, Any], ...] = (
        _organization_ld_node(),
        {
            "@type": "CollectionPage",
            "@id": f"{canonical_url}#page",
            "url": canonical_url,
            "name": title,
            "description": meta_description,
            "inLanguage": "en",
            "datePublished": published_date,
            "dateModified": obs.snapshot_date,
            "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
        },
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
        _faq_ld_node(faqs),
    )

    meta = PageMeta(
        slug=slug,
        lang="en",
        title=title,
        meta_description=meta_description,
        schema_type="CollectionPage",
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=graph,
        canonical_url=canonical_url,
        indexable=True,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def _render_fr_region_hub(
    region: RegionRollup,
    obs: ObservatoryData,
    published_date: str,
) -> tuple[PageMeta, str]:
    """Render one French regional S3REnR hub under ``/fr/postes-sources/<slug>/``."""
    slug = f"fr/postes-sources/{region.slug}"
    canonical_url = f"{SITE_BASE_URL}/{slug}/"
    indexable = region.nodes_count >= MIN_INDEXABLE_HUB_NODES
    title = f"Postes sources {region.name} S3REnR · GRIDCARTA"
    if len(title) > MAX_TITLE_LENGTH:
        title = f"S3REnR {region.name} · GRIDCARTA"
    qp_str = (
        f"{region.mean_quote_part_keur_mw:.2f} kEUR/MW"
        if region.mean_quote_part_keur_mw is not None
        else "n/d"
    )
    fill_str = (
        f"{region.mean_fill_rate_pct:.1f} %" if region.mean_fill_rate_pct is not None else "n/d"
    )
    meta_description = (
        f"Postes sources {region.name} ({region.nodes_count} suivis) : file S3REnR "
        f"{_fmt_mw(region.queue_mw, 0)} MW, dispo {_fmt_mw(region.remaining_available_mw, 0)} MW, "
        f"quote-part {qp_str}."
    )
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem("Postes sources France", "/fr/postes-sources/"),
        BreadcrumbItem(region.name, None),
    )
    kpis = (
        KpiItem(str(region.nodes_count), "Postes sources suivis dans la sélection régionale"),
        KpiItem(f"{_fmt_mw(region.queue_mw, 1)} MW", "Puissance cumulée en file d'attente S3REnR"),
        KpiItem(
            f"{_fmt_mw(region.remaining_available_mw, 1)} MW",
            "Capacité restante disponible cumulée",
        ),
        KpiItem(qp_str, f"Quote-part S3REnR moyenne (taux moyen : {fill_str})"),
    )

    chart_fr_bars: list[BarDatum] = []
    for n in region.top_nodes[:8]:
        q_mw = float((n.get("hosting_capacity") or {}).get("queue_s3renr_mw") or 0.0)
        chart_fr_bars.append(
            BarDatum(
                label=_sanitize_amp_for_lang(str(n.get("node_name") or n["node_id"]), "fr"),
                value=q_mw,
                value_text=f"{_fmt_mw(q_mw, 1)} MW",
                bar_class="bar-svg-fill-queue",
            )
        )
    chart = _render_bar_chart(
        f"Principaux postes sources en file d'attente S3REnR ({region.name}, MW)",
        chart_fr_bars,
    )

    node_rows: list[tuple[str, str, str, str, str]] = []
    for n in region.top_nodes[:8]:
        hc = n.get("hosting_capacity") or {}
        node_rows.append(
            (
                _sanitize_amp_for_lang(str(n.get("node_name") or n["node_id"]), "fr"),
                _sanitize_amp_for_lang(str(n.get("operator_name") or ""), "fr"),
                _fmt_mw(float(hc.get("queue_s3renr_mw") or 0.0), 1),
                _fmt_mw(float(hc.get("remaining_available_mw") or 0.0), 1),
                (
                    f"{float(hc['fill_rate_pct']):.1f} %"
                    if hc.get("fill_rate_pct") is not None
                    else "n/d"
                ),
            )
        )
    node_table = _render_table(
        headers=("Poste source", "Gestionnaire", "File S3REnR (MW)", "Dispo (MW)", "Remplissage"),
        rows=node_rows,
    )

    faqs = (
        FaqItem(
            f"Quelle est la quote-part S3REnR moyenne observée en région {region.name} ?",
            f"Sur les {region.nodes_count} postes sources suivis en région {region.name} au "
            f"{obs.snapshot_date}, la quote-part S3REnR moyenne s'établit à {qp_str} pour une "
            f"file d'attente cumulée de {_fmt_mw(region.queue_mw, 1)} MW et une capacité "
            f"restante disponible de {_fmt_mw(region.remaining_available_mw, 1)} MW.",
        ),
        FaqItem(
            f"Comment suivre les capacités des postes sources en région {region.name} ?",
            "Caparéseau écrasant quotidiennement son instantané public, GridCarta archive les "
            "snapshots journaliers pour détecter automatiquement les événements "
            "HEADROOM_CHANGE, QUEUE_CHANGE et QUOTE_PART_CHANGE. Seule une PTF officielle RTE "
            "ou Enedis engage le gestionnaire de réseau.",
        ),
    )

    related = (
        RelatedLink(
            "Guide national Postes sources et S3REnR",
            "/fr/postes-sources/",
            "Méthodologie Caparéseau, croisement ODRÉ et accès API.",
        ),
        RelatedLink(
            "Observatoire européen des postes",
            "/en/substations/",
            "Comparaison transfrontalière France et Allemagne.",
        ),
        RelatedLink(
            "Étude spreads BESS FR vs DE 2026",
            "/en/studies/fr-de-bess-spread-congestion-2026/",
            "Spreads 15 minutes SMARD et exports CSV open data.",
        ),
    )

    body_html = "\n\n".join(
        (
            _render_breadcrumbs(breadcrumbs, "fr"),
            _render_top_band(
                _render_hero(
                    eyebrow=f"CAPARÉSEAU S3RENR · {region.name.upper()}",
                    h1=f"Postes sources et capacité d'accueil S3REnR : {region.name}",
                    lead=(
                        f"Synthèse régionale de {region.nodes_count} postes sources suivis pour "
                        f"la région {region.name} : {_fmt_mw(region.queue_mw, 1)} MW en file "
                        f"d'attente S3REnR, {_fmt_mw(region.remaining_available_mw, 1)} MW "
                        f"disponibles et {_fmt_mw(region.operating_bess_mw, 1)} MW de stockage "
                        "ODRÉ raccordé."
                    ),
                    published_date=published_date,
                    meta_extra=f"Instantané {obs.snapshot_date} · Caparéseau et ODRÉ",
                    lang="fr",
                ),
                _render_kpi_strip(kpis),
            ),
            (
                '      <article class="prose-article">\n'
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                f"1. Profil de saturation S3REnR : {region.name}</h2>\n"
                "          <p>"
                f"Dans la sélection de {region.nodes_count} postes sources priorisés en "
                f"région {region.name} (issu de l'archive nationale de "
                f"{obs.tokens['fr_substations_total']} postes Caparéseau), la capacité réservée "
                f"S3REnR atteint {_fmt_mw(region.reserved_mw, 1)} MW pour un taux de remplissage "
                f"moyen de {fill_str}. Le croisement ODRÉ identifie "
                f"{_fmt_mw(region.operating_bess_mw, 1)} MW de stockage batterie déjà raccordé "
                f"({region.operating_bess_count} unités)."
                "</p>\n"
                f"{chart}\n"
                f"{node_table}\n"
                '          <aside class="callout-rail"><p>'
                "Indicateurs issus des sources publiques Caparéseau (RTE, Enedis, ELD) et ODRÉ "
                "(Licence Ouverte Etalab v2.0). Données destinées au pré-screening territorial : "
                "seule une étude ou PTF officielle RTE ou Enedis fait foi."
                "</p></aside>\n"
                "        </section>\n"
                "      </article>"
            ),
            _render_faqs(faqs, "fr"),
            _render_related_links(related, "fr"),
        )
    )

    cta_html = _render_cta(
        CtaBlock(
            eyebrow=f"SUIVI S3RENR · {region.name.upper()}",
            heading=f"Suivre les deltas Caparéseau : {region.name}",
            copy="Demandez l'accès aux flux quotidiens REST JSON, CSV, Python SDK et MCP.",
            primary_label="Demander l'accès",
            primary_href=f"/?from=obs-fr-{region.slug}#pilot-request-box",
            secondary_label="Explorer les données",
            secondary_href="/#preview",
        )
    )

    graph: tuple[dict[str, Any], ...] = (
        _organization_ld_node(),
        {
            "@type": "CollectionPage",
            "@id": f"{canonical_url}#page",
            "url": canonical_url,
            "name": title,
            "description": meta_description,
            "inLanguage": "fr-FR",
            "datePublished": published_date,
            "dateModified": obs.snapshot_date,
            "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
        },
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
        _faq_ld_node(faqs),
    )

    meta = PageMeta(
        slug=slug,
        lang="fr",
        title=title,
        meta_description=meta_description,
        schema_type="CollectionPage",
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=graph,
        canonical_url=canonical_url,
        indexable=indexable,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def _render_de_region_hub(
    region: RegionRollup,
    obs: ObservatoryData,
    published_date: str,
) -> tuple[PageMeta, str]:
    """Render one German Bundesland hub under ``/de/umspannwerke/<slug>/``."""
    slug = f"de/umspannwerke/{region.slug}"
    canonical_url = f"{SITE_BASE_URL}/{slug}/"
    indexable = region.nodes_count >= MIN_INDEXABLE_HUB_NODES
    title = f"Umspannwerke {region.name} BESS Pipeline · GRIDCARTA"
    if len(title) > MAX_TITLE_LENGTH:
        title = f"BESS Pipeline {region.name} · GRIDCARTA"
    meta_description = (
        f"Großspeicher (>= 1 MW) in {region.name} ({region.nodes_count} Knoten) : "
        f"{_fmt_mw(region.planned_bess_mw, 0)} MW geplant, "
        f"{_fmt_mw(region.operating_bess_mw, 0)} MW in Betrieb (MaStR)."
    )
    breadcrumbs = (
        BreadcrumbItem("GridCarta", "/"),
        BreadcrumbItem("Umspannwerke Deutschland", "/de/umspannwerke/"),
        BreadcrumbItem(region.name, None),
    )
    kpis = (
        KpiItem(str(region.nodes_count), "Erfasste Netzknoten im regionalen Datensatz"),
        KpiItem(
            f"{_fmt_mw(region.planned_bess_mw, 1)} MW",
            f"Geplante Großspeicher-Leistung ({region.planned_bess_count} Einheiten >= 1 MW)",
        ),
        KpiItem(
            f"{_fmt_mw(region.operating_bess_mw, 1)} MW",
            f"Installierte Großspeicher-Leistung ({region.operating_bess_count} Einheiten)",
        ),
        KpiItem(
            f"{obs.tokens['de_spread_2h']} EUR/MWh",
            f"90-Tage-2h-Spread DE-LU ({obs.tokens['de_neg_hours_90d']} Negativstunden)",
        ),
    )

    chart_de_bars: list[BarDatum] = []
    for n in region.top_nodes[:8]:
        sp = n["storage_pipeline"]
        total_bess_mw = float(sp["planned_bess_mw"]) + float(sp["operating_bess_mw"])
        chart_de_bars.append(
            BarDatum(
                label=_sanitize_amp_for_lang(str(n.get("node_name") or n["node_id"]), "de"),
                value=total_bess_mw,
                value_text=f"{_fmt_mw(total_bess_mw, 1)} MW",
                bar_class="bar-svg-fill-spread",
            )
        )
    chart = _render_bar_chart(
        f"Top-Großspeicher-Cluster in {region.name} (MaStR >= 1 MW, Geplant + Aktiv MW)",
        chart_de_bars,
    )

    node_rows: list[tuple[str, str, str, str, str]] = []
    for n in region.top_nodes[:8]:
        sp = n["storage_pipeline"]
        node_rows.append(
            (
                _sanitize_amp_for_lang(str(n.get("node_name") or n["node_id"]), "de"),
                _sanitize_amp_for_lang(str(n.get("operator_name") or ""), "de"),
                _fmt_mw(float(sp["planned_bess_mw"]), 1),
                _fmt_mw(float(sp["operating_bess_mw"]), 1),
                str(sp["congestion_tier"]),
            )
        )
    node_table = _render_table(
        headers=("Netzknoten", "Dominanter Netzbetreiber", "Geplant (MW)", "Aktiv (MW)", "Tier"),
        rows=node_rows,
    )

    top_ops = (
        ", ".join(_sanitize_amp_for_lang(op, "de") for op, _ in region.top_operators[:3])
        or "regionale VNB/ÜNB"
    )

    faqs = (
        FaqItem(
            f"Wie groß ist die erfasste Großspeicher-Pipeline (>= 1 MW) in {region.name}?",
            f"Die {region.nodes_count} erfassten Cluster in {region.name} bündeln "
            f"{_fmt_mw(region.planned_bess_mw, 1)} MW geplante Leistung "
            f"({region.planned_bess_count} Einheiten) und {_fmt_mw(region.operating_bess_mw, 1)} "
            "MW in Betrieb aus dem Bundesnetzagentur MaStR (DL-DE-BY-2.0, ohne natürliche "
            "Personen).",
        ),
        FaqItem(
            f"Enthält GridCarta freie Transformator-MW für Umspannwerke in {region.name}?",
            "Nein. Da kein bundesweites Open-Data-Register für freie Transformator-MW existiert, "
            "bleibt hosting_capacity für deutsche Knoten explizit null. Verbindliche Zusagen "
            "erfolgen ausschließlich über ein Netzanschlussbegehren beim zuständigen Netzbetreiber "
            f"(u. a. {top_ops}).",
        ),
    )

    related = (
        RelatedLink(
            "Leitfaden Umspannwerke und BESS DE",
            "/de/umspannwerke/",
            "§ 35 BauGB, Reifegradverfahren und MaStR-Filterung >= 1 MW.",
        ),
        RelatedLink(
            "Leitfaden Redispatch 2.0 Daten",
            "/de/redispatch/",
            "Netztransparenz OAuth2-API, SMARD-Zeitreihen und Windkraft-Abregelung.",
        ),
        RelatedLink(
            "FR vs DE BESS Spread Study 2026",
            "/en/studies/fr-de-bess-spread-congestion-2026/",
            "15-Minuten-Day-Ahead-Spreads und Open-Data-CSV-Exporte.",
        ),
    )

    body_html = "\n\n".join(
        (
            _render_breadcrumbs(breadcrumbs, "de"),
            _render_top_band(
                _render_hero(
                    eyebrow=f"MASTR GROSSSPEICHER · {region.name.upper()}",
                    h1=f"Umspannwerke und BESS-Pipeline in {region.name} (>= 1 MW)",
                    lead=(
                        f"Regionale Auswertung von {region.nodes_count} Großspeicher-Clustern in "
                        f"{region.name}: {_fmt_mw(region.planned_bess_mw, 1)} MW geplant, "
                        f"{_fmt_mw(region.operating_bess_mw, 1)} MW in Betrieb (MaStR, juristische "
                        "Personen, ohne Heimspeicher)."
                    ),
                    published_date=published_date,
                    meta_extra=f"Archiv {obs.snapshot_date} · MaStR und SMARD",
                    lang="de",
                ),
                _render_kpi_strip(kpis),
            ),
            (
                '      <article class="prose-article">\n'
                '        <section class="seo-section">\n'
                '          <h2 class="seo-section-heading">'
                f"1. Großspeicher-Konzentration und Netzbetreiber in {region.name}</h2>\n"
                "          <p>"
                f"Im Datensatz für {region.name} dominieren unter den erfassten Netzknoten "
                f"insbesondere {top_ops}. Alle Speicherwerte beruhen auf der strikt gewerblichen "
                "MaStR-Filterung (Batteriespeicher &gt;= 1,0 MW, Ausschluss von Pumpspeichern und "
                "natürlichen Personen) kombiniert mit dem 90-Tage-DE-LU-Spread von "
                f"{obs.tokens['de_spread_2h']} EUR/MWh."
                "</p>\n"
                f"{chart}\n"
                f"{node_table}\n"
                '          <aside class="callout-rail"><p>'
                "Methodik-Hinweis: Für deutsche Knoten wird hosting_capacity bewusst als null "
                "ausgewiesen. Datenquellen: Bundesnetzagentur MaStR (DL-DE-BY-2.0) und SMARD.de "
                "(CC BY 4.0)."
                "</p></aside>\n"
                "        </section>\n"
                "      </article>"
            ),
            _render_faqs(faqs, "de"),
            _render_related_links(related, "de"),
        )
    )

    cta_html = _render_cta(
        CtaBlock(
            eyebrow=f"BESS-PIPELINE · {region.name.upper()}",
            heading=f"Neue MaStR-Großspeicher in {region.name} automatisch verfolgen",
            copy=(
                "Zugang für wöchentliche MaStR-Diffs, 15-Min.-Spreads sowie REST-API und MCP "
                "anfragen."
            ),
            primary_label="Zugang anfragen",
            primary_href=f"/?from=obs-de-{region.slug}#pilot-request-box",
            secondary_label="Live-Daten öffnen",
            secondary_href="/#preview",
        )
    )

    graph: tuple[dict[str, Any], ...] = (
        _organization_ld_node(),
        {
            "@type": "CollectionPage",
            "@id": f"{canonical_url}#page",
            "url": canonical_url,
            "name": title,
            "description": meta_description,
            "inLanguage": "de-DE",
            "datePublished": published_date,
            "dateModified": obs.snapshot_date,
            "publisher": {"@id": f"{SITE_BASE_URL}/#organization"},
        },
        _breadcrumb_ld_node(breadcrumbs, canonical_url),
        _faq_ld_node(faqs),
    )

    meta = PageMeta(
        slug=slug,
        lang="de",
        title=title,
        meta_description=meta_description,
        schema_type="CollectionPage",
        published_date=published_date,
        breadcrumbs=breadcrumbs,
        json_ld_graph=graph,
        canonical_url=canonical_url,
        indexable=indexable,
    )
    return meta, render_page_shell(meta, body_html, cta_html=cta_html)


def _write_tidy_csv(
    out_path: Path,
    fieldnames: Sequence[str],
    rows: Sequence[Mapping[str, object]],
) -> Path:
    """Write a UTF-8 (no BOM), LF-terminated, comma-delimited, ASCII-header tidy CSV."""
    for col_name in fieldnames:
        if len(col_name.encode("ascii")) > 63 or not _ASCII_SNAKE_HEADER_RE.fullmatch(col_name):
            raise SeoBuildError(
                f"Invalid tidy CSV header (must be ASCII snake_case <= 63B): {col_name!r}"
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: sanitize_csv_cell(row.get(key)) for key in fieldnames})
    return out_path


def export_open_data(
    obs: ObservatoryData,
    data_dir: Path,
) -> tuple[tuple[Path, ...], Path]:
    """Emit four single-grain tidy CSVs and ``study_fr_de_bess_2026_aggregate.json``."""
    opendata_dir = data_dir / "opendata"
    opendata_dir.mkdir(parents=True, exist_ok=True)
    snap = obs.snapshot_date
    fr_mkt = obs.market_signals_90d["FR"]
    de_mkt = obs.market_signals_90d["DE-LU"]

    # 1. Global FR + DE KPIs CSV
    kpi_rows: list[dict[str, object]] = [
        {
            "metric_code": "FR_SUBSTATIONS_TOTAL",
            "country": "FR",
            "value": int(obs.summary["fr_substations_total"]),
            "unit": "substations",
            "snapshot_date": snap,
            "source_id": "capareseau_s3renr",
        },
        {
            "metric_code": "FR_S3RENR_RESERVED_MW",
            "country": "FR",
            "value": round(float(obs.summary["fr_s3renr_reserved_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "capareseau_s3renr",
        },
        {
            "metric_code": "FR_S3RENR_QUEUE_MW",
            "country": "FR",
            "value": round(float(obs.summary["fr_s3renr_queue_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "capareseau_s3renr",
        },
        {
            "metric_code": "FR_S3RENR_REMAINING_MW",
            "country": "FR",
            "value": round(float(obs.summary["fr_s3renr_remaining_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "capareseau_s3renr",
        },
        {
            "metric_code": "FR_ODRE_STORAGE_MW",
            "country": "FR",
            "value": round(float(obs.summary["fr_odre_storage_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "odre_storage",
        },
        {
            "metric_code": "DE_MASTR_BESS_OPERATING_MW",
            "country": "DE",
            "value": round(float(obs.summary["de_mastr_bess_operating_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "mastr_bess",
        },
        {
            "metric_code": "DE_MASTR_BESS_PLANNED_MW",
            "country": "DE",
            "value": round(float(obs.summary["de_mastr_bess_planned_mw_total"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "mastr_bess",
        },
        {
            "metric_code": "DE_MASTR_BESS_TOTAL_PIPELINE_MW",
            "country": "DE",
            "value": round(float(obs.summary["de_bess_pipeline_mw"]), 2),
            "unit": "mw",
            "snapshot_date": snap,
            "source_id": "mastr_bess",
        },
        {
            "metric_code": "FR_NEG_PRICE_HOURS_90D",
            "country": "FR",
            "value": round(float(fr_mkt["negative_price_hours"]), 2),
            "unit": "hours",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "DE_NEG_PRICE_HOURS_90D",
            "country": "DE",
            "value": round(float(de_mkt["negative_price_hours"]), 2),
            "unit": "hours",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "FR_MEAN_2H_BESS_SPREAD_90D",
            "country": "FR",
            "value": round(float(fr_mkt["mean_daily_2h_bess_spread_eur_mwh"]), 2),
            "unit": "eur_per_mwh",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "DE_MEAN_2H_BESS_SPREAD_90D",
            "country": "DE",
            "value": round(float(de_mkt["mean_daily_2h_bess_spread_eur_mwh"]), 2),
            "unit": "eur_per_mwh",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "FR_MEAN_4H_BESS_SPREAD_90D",
            "country": "FR",
            "value": round(float(fr_mkt["mean_daily_4h_bess_spread_eur_mwh"]), 2),
            "unit": "eur_per_mwh",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "DE_MEAN_4H_BESS_SPREAD_90D",
            "country": "DE",
            "value": round(float(de_mkt["mean_daily_4h_bess_spread_eur_mwh"]), 2),
            "unit": "eur_per_mwh",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
        {
            "metric_code": "DE_MINUS_FR_MEAN_SPREAD_90D",
            "country": "EU",
            "value": round(float(obs.summary["de_minus_fr_mean_spread_eur_mwh"]), 2),
            "unit": "eur_per_mwh",
            "snapshot_date": snap,
            "source_id": "smard_da_prices",
        },
    ]
    csv_global = _write_tidy_csv(
        opendata_dir / "gridcarta_fr_de_global_kpis_2026.csv",
        ("metric_code", "country", "value", "unit", "snapshot_date", "source_id"),
        kpi_rows,
    )

    # 2. French Regions S3REnR CSV
    fr_rows = [
        {
            "region_slug": r.slug,
            "region_name": r.name,
            "sampled_substations_count": r.nodes_count,
            "s3renr_reserved_mw": r.reserved_mw,
            "s3renr_queue_mw": r.queue_mw,
            "s3renr_remaining_available_mw": r.remaining_available_mw,
            "mean_fill_rate_pct": (
                r.mean_fill_rate_pct if r.mean_fill_rate_pct is not None else ""
            ),
            "mean_quote_part_keur_mw": (
                r.mean_quote_part_keur_mw if r.mean_quote_part_keur_mw is not None else ""
            ),
            "odre_operating_bess_mw": r.operating_bess_mw,
            "snapshot_date": snap,
        }
        for r in obs.fr_regions
    ]
    csv_fr = _write_tidy_csv(
        opendata_dir / "gridcarta_fr_regions_s3renr_2026.csv",
        (
            "region_slug",
            "region_name",
            "sampled_substations_count",
            "s3renr_reserved_mw",
            "s3renr_queue_mw",
            "s3renr_remaining_available_mw",
            "mean_fill_rate_pct",
            "mean_quote_part_keur_mw",
            "odre_operating_bess_mw",
            "snapshot_date",
        ),
        fr_rows,
    )

    # 3. German Bundeslaender Corporate BESS CSV
    de_rows = [
        {
            "bundesland_slug": r.slug,
            "bundesland_name": r.name,
            "sampled_hubs_count": r.nodes_count,
            "operating_bess_mw": r.operating_bess_mw,
            "planned_bess_mw": r.planned_bess_mw,
            "total_bess_mw": round(r.operating_bess_mw + r.planned_bess_mw, 2),
            "operating_bess_count": r.operating_bess_count,
            "planned_bess_count": r.planned_bess_count,
            "critical_or_high_hubs_count": r.critical_or_high_count,
            "snapshot_date": snap,
        }
        for r in obs.de_regions
    ]
    csv_de = _write_tidy_csv(
        opendata_dir / "gridcarta_de_bundeslaender_bess_2026.csv",
        (
            "bundesland_slug",
            "bundesland_name",
            "sampled_hubs_count",
            "operating_bess_mw",
            "planned_bess_mw",
            "total_bess_mw",
            "operating_bess_count",
            "planned_bess_count",
            "critical_or_high_hubs_count",
            "snapshot_date",
        ),
        de_rows,
    )

    # 4. Daily 90-Day FR vs DE-LU Spreads CSV
    spread_rows: list[dict[str, object]] = []
    for zone in ("FR", "DE-LU"):
        for row in obs.daily_spreads_90d.get(zone, []):
            spread_rows.append(
                {
                    "date_utc": row.get("date_utc", ""),
                    "bidding_zone": zone,
                    "negative_hours": row.get("negative_hours", ""),
                    "min_eur_mwh": row.get("min_eur_mwh", ""),
                    "max_eur_mwh": row.get("max_eur_mwh", ""),
                    "mean_eur_mwh": row.get("mean_eur_mwh", ""),
                    "spread_2h_eur_mwh": row.get("spread_2h_eur_mwh", ""),
                    "spread_4h_eur_mwh": row.get("spread_4h_eur_mwh", ""),
                }
            )
    csv_spreads = _write_tidy_csv(
        opendata_dir / "gridcarta_fr_de_daily_spreads_90d.csv",
        (
            "date_utc",
            "bidding_zone",
            "negative_hours",
            "min_eur_mwh",
            "max_eur_mwh",
            "mean_eur_mwh",
            "spread_2h_eur_mwh",
            "spread_4h_eur_mwh",
        ),
        spread_rows,
    )

    # 5. Aggregate Study JSON
    aggregate_json_path = data_dir / "study_fr_de_bess_2026_aggregate.json"
    aggregate_payload = {
        "schema_version": "1.0.0",
        "snapshot_date": snap,
        "snapshot_utc": obs.snapshot_utc,
        "days_tracked": obs.days_tracked,
        "summary": obs.summary,
        "market_signals_90d": obs.market_signals_90d,
        "fr_regions": fr_rows,
        "de_bundeslaender": de_rows,
        "open_data_csvs": [
            f"{SITE_BASE_URL}/data/opendata/{p.name}"
            for p in (csv_global, csv_fr, csv_de, csv_spreads)
        ],
        "licenses": [
            "CC BY 4.0 (Bundesnetzagentur | SMARD.de)",
            "DL-DE-BY-2.0 (Bundesnetzagentur MaStR, corporate >= 1 MW, zero PII)",
            "Etalab v2.0 (ODRE)",
            "Capareseau Public Reuse (RTE, Enedis, ELD)",
        ],
    }
    aggregate_json_path.write_text(
        json.dumps(aggregate_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return (csv_global, csv_fr, csv_de, csv_spreads), aggregate_json_path


def sync_public_schema(schema_src: Path, sandbox_dir: Path) -> Path:
    """Copy ``sample/schema.json`` byte-identically into ``sandbox/schemas/v1/``."""
    raw_bytes = schema_src.read_bytes()
    json.loads(raw_bytes.decode("utf-8"))
    dest = sandbox_dir / "schemas" / "v1" / "grid-node-telemetry.schema.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw_bytes)
    return dest


def _sitemap_priority_and_freq(slug: str) -> tuple[str, str]:
    """Return ``(priority, changefreq)`` for one generated canonical slug."""
    if slug.startswith("en/solutions/") or slug == "en/studies/fr-de-bess-spread-congestion-2026":
        return ("0.9", "weekly")
    if slug in {"en/substations", "en/queues/bess", "fr/postes-sources", "de/umspannwerke"}:
        return ("0.9", "daily")
    if slug in {"api", "mcp", "de/redispatch"} or slug.startswith("en/guides/"):
        return ("0.8", "monthly")
    return ("0.7", "weekly")


def write_sitemap_xml(entries: Sequence[SitemapEntry], out_path: Path) -> Path:
    """Write deterministic, XML-valid ``sitemap.xml`` sorted by priority and URL."""
    ordered = sorted(entries, key=lambda e: (-float(e.priority), e.loc))
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for entry in ordered:
        lines.extend(
            (
                "  <url>",
                f"    <loc>{_esc_text(entry.loc)}</loc>",
                f"    <lastmod>{_esc_text(entry.lastmod)}</lastmod>",
                f"    <changefreq>{_esc_text(entry.changefreq)}</changefreq>",
                f"    <priority>{_esc_text(entry.priority)}</priority>",
                "  </url>",
            )
        )
    lines.append("</urlset>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def write_robots_txt(out_path: Path) -> Path:
    """Write ``robots.txt`` explicitly welcoming major search and AI retrieval crawlers."""
    lines = [
        "# GridCarta - Crawler and AI Search Indexing Policy",
        "User-agent: *",
        "Allow: /",
        "",
        "# Explicitly welcome search and AI retrieval crawlers",
    ]
    for agent in AI_CRAWLER_AGENTS:
        lines.extend((f"User-agent: {agent}", "Allow: /", ""))
    lines.append(f"Sitemap: {SITE_BASE_URL}/sitemap.xml")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def write_llms_txt(
    obs: ObservatoryData,
    sitemap_entries: Sequence[SitemapEntry],
    out_path: Path,
) -> Path:
    """Write ``llms.txt`` with API, Webhooks, CSV/JSON Schema v1, and MCP in the top 5 lines."""
    loc_set = {e.loc for e in sitemap_entries}
    fr_indexed = sum(1 for r in obs.fr_regions if r.nodes_count >= MIN_INDEXABLE_HUB_NODES)
    de_indexed = sum(1 for r in obs.de_regions if r.nodes_count >= MIN_INDEXABLE_HUB_NODES)

    lines: list[str] = [
        "# GRIDCARTA",
        "",
        (
            "> European electrical grid capacity, utility BESS pipeline, and 15-minute wholesale "
            "spread intelligence (France and Germany), delivered via REST JSON API "
            "(OpenAPI 3.1), HMAC-SHA256 Webhooks, CSV/JSON Schema v1, and a read-only MCP server."
        ),
        "",
        (
            "GridCarta harmonizes French Capareseau S3REnR substation hosting capacity, daily "
            "forward archival deltas, French ODRE and German MaStR corporate utility BESS "
            "pipelines (>= 1.0 MW, zero natural-person PII), and native 15-minute SMARD "
            "Day-Ahead spreads into one open schema (`GridNodeTelemetry` v1)."
        ),
        "",
        f"## Empirical Snapshot ({obs.snapshot_date})",
        "",
        (
            f"- **France (Capareseau + ODRE):** {obs.tokens['fr_substations_total']} archived "
            f"substations ({obs.tokens['fr_queue_s3renr_mw_total']} MW S3REnR queue, "
            f"{obs.tokens['fr_available_mw_total']} MW remaining available); "
            f"{_fmt_int(obs.summary['fr_odre_storage_units_total'])} ODRE storage units "
            f"({obs.tokens['fr_bess_operating_mw']} MW)."
        ),
        (
            f"- **Germany (MaStR >= 1 MW, zero PII):** {obs.tokens['de_bess_operating_mw']} MW "
            f"operating ({_fmt_int(obs.summary['de_mastr_bess_operating_count'])} units) and "
            f"{obs.tokens['de_bess_pipeline_mw']} MW planned "
            f"({obs.tokens['de_bess_pipeline_count']} units); `hosting_capacity` explicitly `null` "
            "(no unified federal DSO headroom API)."
        ),
        (
            f"- **90-Day 15-Min Day-Ahead Spreads (SMARD CC BY 4.0):** "
            f"FR {obs.tokens['fr_spread_2h']} EUR/MWh 2h spread "
            f"({obs.tokens['fr_neg_hours_90d']} neg h) vs DE-LU {obs.tokens['de_spread_2h']} "
            f"EUR/MWh 2h spread ({obs.tokens['de_neg_hours_90d']} neg h); "
            f"DE-LU minus FR mean {obs.tokens['de_minus_fr_spread']} EUR/MWh."
        ),
        (
            f"- **Archival Scope:** Daily Capareseau and MaStR diffs accumulate forward from "
            f"archival start (`days_tracked={obs.days_tracked}`); Netztransparenz Redispatch "
            "2.0 (OAuth2) and ENTSO-E balancing adapters activate on credential mount; "
            "machine-readable API and MCP specs carry `x-status: pilot-preview`."
        ),
        "",
        "## Developer API, MCP and Machine-Readable Schemas",
        "",
        f"- [REST JSON API (OpenAPI 3.1)]({SITE_BASE_URL}/api/)",
        f"- [Read-Only MCP Server (5 Tools)]({SITE_BASE_URL}/mcp/)",
        f"- [OpenAPI 3.1 Specification]({SITE_BASE_URL}/schemas/openapi.json)",
        f"- [MCP Tool Manifest]({SITE_BASE_URL}/schemas/mcp-tools.json)",
        (
            f"- [GridNodeTelemetry JSON Schema v1]"
            f"({SITE_BASE_URL}/schemas/v1/grid-node-telemetry.schema.json)"
        ),
        f"- [Live Sample Dataset (200 Nodes)]({SITE_BASE_URL}/data/sample_grid_v0.json)",
        "",
        "## Observatory Hubs, Flagship Study and Open-Data CSVs",
        "",
        (
            f"- [2026 FR vs DE BESS Spread and Congestion Study]"
            f"({SITE_BASE_URL}/en/studies/fr-de-bess-spread-congestion-2026/)"
        ),
        (
            f"- [European Substations Observatory (EN, x-default; {fr_indexed} indexed FR "
            f"regions, {de_indexed} indexed DE states)]({SITE_BASE_URL}/en/substations/)"
        ),
        f"- [FR and DE Utility BESS Connection Queues]({SITE_BASE_URL}/en/queues/bess/)",
        (
            f"- [Open-Data CSV: Global FR and DE KPIs]"
            f"({SITE_BASE_URL}/data/opendata/gridcarta_fr_de_global_kpis_2026.csv)"
        ),
        (
            f"- [Open-Data CSV: French Regional S3REnR]"
            f"({SITE_BASE_URL}/data/opendata/gridcarta_fr_regions_s3renr_2026.csv)"
        ),
        (
            f"- [Open-Data CSV: German Bundeslaender Corporate BESS]"
            f"({SITE_BASE_URL}/data/opendata/gridcarta_de_bundeslaender_bess_2026.csv)"
        ),
        (
            f"- [Open-Data CSV: 90-Day Daily FR vs DE Spreads]"
            f"({SITE_BASE_URL}/data/opendata/gridcarta_fr_de_daily_spreads_90d.csv)"
        ),
        "",
        "## Vertical Solutions and Trilingual Pillar Guides",
        "",
    ]

    catalog_links = (
        ("BESS Developers", f"{SITE_BASE_URL}/en/solutions/bess-developers/"),
        ("Data Center Siting", f"{SITE_BASE_URL}/en/solutions/data-center-siting/"),
        ("Renewable Origination", f"{SITE_BASE_URL}/en/solutions/renewable-origination/"),
        ("Energy Quants and VPP", f"{SITE_BASE_URL}/en/solutions/energy-quants-vpp/"),
        (
            "Guide (EN): EU Grid Hosting Capacity Data",
            f"{SITE_BASE_URL}/en/guides/eu-grid-hosting-capacity-data/",
        ),
        (
            "Guide (EN): Germany vs France BESS Arbitrage Spreads",
            f"{SITE_BASE_URL}/en/guides/germany-france-bess-arbitrage-spreads/",
        ),
        ("Guide (DE): Redispatch 2.0 Daten", f"{SITE_BASE_URL}/de/redispatch/"),
        ("Guide (DE): Umspannwerke und BESS", f"{SITE_BASE_URL}/de/umspannwerke/"),
        ("Guide (FR): Postes sources et Capareseau S3REnR", f"{SITE_BASE_URL}/fr/postes-sources/"),
    )
    for label, url in catalog_links:
        if url in loc_set:
            lines.append(f"- [{label}]({url})")

    lines.extend(
        (
            "",
            "## Provenance, Licensing and Legal",
            "",
            f"- [Official Sources and Open Licenses]({SITE_BASE_URL}/sources)",
            f"- [Privacy and GDPR Policy (Zero Natural-Person PII)]({SITE_BASE_URL}/privacy)",
            f"- Data and API access inquiries: {SITE_BASE_URL}/#pilot-request-box",
        )
    )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def _load_content_pages(content_file: Path) -> list[dict[str, Any]]:
    """Load and validate a JSON content bundle containing a non-empty ``pages`` array."""
    if not content_file.is_file():
        raise FileNotFoundError(f"Missing required SEO content file: {content_file}")
    raw = json.loads(content_file.read_text(encoding="utf-8"))
    pages = raw.get("pages") if isinstance(raw, dict) else None
    if not isinstance(pages, list) or not pages:
        raise SeoBuildError(f"Content file {content_file} must contain a non-empty 'pages' array.")
    return [page for page in pages if isinstance(page, dict)]


def build_all(
    *,
    sandbox_dir: Path,
    content_dir: Path,
    schema_path: Path,
    dataset_path: Path,
    published_date: str = DEFAULT_PUBLISHED_DATE,
) -> BuildReport:
    """Run the complete deterministic GridCarta static SEO and open-data build pipeline."""
    bundle = json.loads(dataset_path.read_text(encoding="utf-8"))
    # Verify OpenAPI and MCP schema files exist and parse cleanly as committed inputs.
    for schema_name in ("openapi.json", "mcp-tools.json"):
        spec_path = sandbox_dir / "schemas" / schema_name
        if not spec_path.is_file():
            raise FileNotFoundError(f"Missing required schema artifact: {spec_path}")
        json.loads(spec_path.read_text(encoding="utf-8"))

    heatmap_path = dataset_path.with_name("market_heatmap_v0.json")
    heatmaps_map: Mapping[str, Any] | None = None
    if heatmap_path.is_file():
        hm_raw = json.loads(heatmap_path.read_text(encoding="utf-8"))
        if isinstance(hm_raw, Mapping) and isinstance(hm_raw.get("heatmaps"), Mapping):
            heatmaps_map = hm_raw["heatmaps"]

    obs = compute_observatory_data(bundle, heatmaps=heatmaps_map)

    rendered_pages: list[tuple[PageMeta, str]] = []
    for filename in ("verticals.json", "guides.json"):
        for page_data in _load_content_pages(content_dir / filename):
            rendered_pages.append(render_content_page(page_data, obs))

    rendered_pages.append(render_flagship_study_page(obs, published_date=published_date))
    rendered_pages.append(render_master_substations_page(obs, published_date=published_date))
    rendered_pages.append(render_bess_queues_page(obs, published_date=published_date))

    for fr_reg in obs.fr_regions:
        if fr_reg.nodes_count >= MIN_HUB_NODES:
            rendered_pages.append(_render_fr_region_hub(fr_reg, obs, published_date))
    for de_reg in obs.de_regions:
        if de_reg.nodes_count >= MIN_HUB_NODES:
            rendered_pages.append(_render_de_region_hub(de_reg, obs, published_date))

    seen_slugs: set[str] = set()
    seen_titles: set[str] = set()
    seen_descriptions: set[str] = set()
    written_html_paths: list[Path] = []
    indexed_slugs: list[str] = []
    noindex_slugs: list[str] = []

    sitemap_entries: list[SitemapEntry] = [
        SitemapEntry(f"{SITE_BASE_URL}/", published_date, "daily", "1.0"),
        SitemapEntry(f"{SITE_BASE_URL}/sources", published_date, "monthly", "0.5"),
        SitemapEntry(f"{SITE_BASE_URL}/privacy", published_date, "monthly", "0.4"),
    ]

    for meta, html_doc in rendered_pages:
        if meta.slug in seen_slugs:
            raise SeoBuildError(f"Duplicate page slug detected: {meta.slug}")
        if meta.title in seen_titles:
            raise SeoBuildError(f"Duplicate <title> detected on {meta.slug}: {meta.title!r}")
        if meta.meta_description in seen_descriptions:
            raise SeoBuildError(f"Duplicate meta description detected on {meta.slug}")
        seen_slugs.add(meta.slug)
        seen_titles.add(meta.title)
        seen_descriptions.add(meta.meta_description)

        dest_path = sandbox_dir / meta.slug / "index.html"
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_text(html_doc, encoding="utf-8")
        written_html_paths.append(dest_path)

        if meta.indexable:
            indexed_slugs.append(meta.slug)
            priority, changefreq = _sitemap_priority_and_freq(meta.slug)
            sitemap_entries.append(
                SitemapEntry(
                    loc=meta.canonical_url,
                    lastmod=meta.published_date,
                    changefreq=changefreq,
                    priority=priority,
                )
            )
        else:
            noindex_slugs.append(meta.slug)

    opendata_csv_paths, aggregate_json_path = export_open_data(obs, sandbox_dir / "data")
    schema_copy_path = sync_public_schema(schema_path, sandbox_dir)
    sitemap_path = write_sitemap_xml(sitemap_entries, sandbox_dir / "sitemap.xml")
    robots_path = write_robots_txt(sandbox_dir / "robots.txt")
    llms_path = write_llms_txt(obs, sitemap_entries, sandbox_dir / "llms.txt")
    _ = sitemap_path

    return BuildReport(
        generated_html_paths=tuple(written_html_paths),
        indexed_slugs=tuple(indexed_slugs),
        noindex_slugs=tuple(noindex_slugs),
        sitemap_entries=tuple(sitemap_entries),
        opendata_csv_paths=opendata_csv_paths,
        aggregate_json_path=aggregate_json_path,
        schema_copy_path=schema_copy_path,
        robots_path=robots_path,
        llms_path=llms_path,
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser with repo-relative defaults."""
    sample_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(
        description="Generate GridCarta static SEO pages, Observatory hubs, and open-data exports."
    )
    parser.add_argument(
        "--sandbox-dir",
        type=Path,
        default=sample_root / "sandbox",
        help="Target Cloudflare Static Assets directory (default: sample/sandbox).",
    )
    parser.add_argument(
        "--content-dir",
        type=Path,
        default=sample_root / "seo_content",
        help="Directory holding verticals.json and guides.json.",
    )
    parser.add_argument(
        "--schema-path",
        type=Path,
        default=sample_root / "schema.json",
        help="Canonical JSON Schema source file to copy into sandbox/schemas/v1/.",
    )
    parser.add_argument(
        "--dataset-path",
        type=Path,
        default=sample_root / "sandbox" / "data" / "sample_grid_v0.json",
        help="Committed sample_grid_v0.json dataset path.",
    )
    parser.add_argument(
        "--published-date",
        default=DEFAULT_PUBLISHED_DATE,
        help="ISO YYYY-MM-DD date stamped on generated pages and sitemap.xml.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for regenerating all GridCarta static SEO assets."""
    parser = _build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    report = build_all(
        sandbox_dir=args.sandbox_dir,
        content_dir=args.content_dir,
        schema_path=args.schema_path,
        dataset_path=args.dataset_path,
        published_date=args.published_date,
    )
    print(
        f"[build_seo_pages] Generated {len(report.generated_html_paths)} HTML pages "
        f"({len(report.indexed_slugs)} indexed, {len(report.noindex_slugs)} noindex), "
        f"{len(report.sitemap_entries)} sitemap URLs, "
        f"{len(report.opendata_csv_paths)} tidy CSVs, "
        f"{report.aggregate_json_path.name}, {report.schema_copy_path.name}, "
        f"{report.robots_path.name}, and {report.llms_path.name}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
