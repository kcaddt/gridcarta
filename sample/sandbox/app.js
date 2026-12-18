/**
 * GridCarta V0 Static Sandbox — Pure Vanilla ES Module.
 *
 * Security & architecture invariants enforced throughout this file:
 * - Zero unsafe DOM sinks (strictly createElement / createElementNS / textContent / replaceChildren).
 * - Strict allow-list validation on every upstream portal URL (sanitizeUpstreamUrl).
 * - CSV formula-injection neutralization before client-side file download (sanitizeCsvCell).
 * - Lazy active-tab rendering (renderResultCount + renderActiveView) keeps hidden tabs empty on load.
 * - Cookieless in-memory attribution (zero cookies, zero localStorage).
 */

const CONTACT_EMAIL = "lucien@gridcarta.com";
const WEB3FORMS_ENDPOINT = "https://api.web3forms.com/submit";
// Populate with GridCarta's public Web3Forms access key once provisioned; falls back to mailto: cleanly.
const WEB3FORMS_ACCESS_KEY = "";
const DATA_URL = "./data/sample_grid_v0.json";
const SVG_NS = "http://www.w3.org/2000/svg";

const ALLOWED_UPSTREAM_HOSTS = new Set([
  "www.capareseau.fr",
  "capareseau.fr",
  "odre.opendatasoft.com",
  "www.marktstammdatenregister.de",
  "marktstammdatenregister.de",
  "www.smard.de",
  "smard.de",
  "www.netztransparenz.de",
  "netztransparenz.de",
  "ds.netztransparenz.de",
  "transparency.entsoe.eu",
  "web-api.tp.entsoe.eu",
  "gridcarta.com",
  "www.gridcarta.com",
]);

// Public keyless CARTO Positron Retina (@2x) XYZ hosts (no domain-locked key required).
const CARTO_HOSTS = [
  "a.basemaps.cartocdn.com",
  "b.basemaps.cartocdn.com",
  "c.basemaps.cartocdn.com",
  "d.basemaps.cartocdn.com",
];

// Simplified WGS84 polygons for offline-resilient France, Corsica, and Germany vector underlay (lon, lat).
const FRANCE_MAINLAND_POLY = [
  [2.38, 51.05],
  [3.25, 50.72],
  [4.85, 50.15],
  [6.36, 49.47],
  [8.23, 48.97],
  [7.58, 47.6],
  [6.14, 46.23],
  [7.05, 45.85],
  [6.73, 45.08],
  [7.53, 43.78],
  [6.65, 43.2],
  [5.37, 43.28],
  [3.88, 43.52],
  [3.17, 42.44],
  [0.1, 42.7],
  [-1.78, 43.37],
  [-1.25, 44.65],
  [-1.16, 46.15],
  [-2.22, 47.27],
  [-4.77, 48.42],
  [-2.02, 48.65],
  [-1.94, 49.72],
  [0.1, 49.49],
  [1.58, 50.22],
  [1.58, 50.87],
];

const CORSICA_POLY = [
  [9.4, 43.0],
  [9.55, 42.2],
  [9.26, 41.38],
  [8.72, 41.78],
  [8.56, 42.45],
  [9.1, 42.75],
];

const GERMANY_MAINLAND_POLY = [
  [8.66, 54.91],
  [9.45, 54.83],
  [10.0, 54.4],
  [11.1, 54.45],
  [12.7, 54.45],
  [13.68, 54.5],
  [14.22, 53.9],
  [14.42, 53.05],
  [14.68, 52.08],
  [15.04, 51.27],
  [14.3, 50.82],
  [12.9, 50.42],
  [12.15, 50.25],
  [12.6, 49.5],
  [13.84, 48.77],
  [13.45, 48.55],
  [12.95, 47.62],
  [11.3, 47.42],
  [10.2, 47.28],
  [9.6, 47.55],
  [8.5, 47.65],
  [7.58, 47.6],
  [8.23, 48.97],
  [6.36, 49.47],
  [6.15, 50.15],
  [6.02, 50.78],
  [6.18, 51.85],
  [7.05, 52.38],
  [7.15, 53.25],
  [8.15, 53.75],
  [8.65, 53.92],
];

const PRESET_QUERIES = [
  { label: "Spree-Neiße", query: "Spree-Neiße" },
  { label: "Hamm", query: "Hamm" },
  { label: "VENDEUVRE", query: "VENDEUVRE" },
];

const HERO_FLAGSHIP_IDS = ["FR-POSTE-V.BAR", "DE-AGS-12071", "DE-AGS-05915"];
const HERO_ROTATION_MS = 5500;
const OVERVIEW_SPECIMEN_IDS = ["FR-POSTE-V.BAR", "DE-AGS-12071", "DE-AGS-05915"];
const OVERVIEW_ROTATION_MS = 4500;
const OVERVIEW_FADE_MS = 180;

const ALLOWED_URL_FILTERS = new Set(["ALL", "FR", "DE", "BESS_10MW", "HIGH_QUEUE"]);
const ALLOWED_URL_TABS = new Set(["map", "node", "portfolio", "dev"]);
const ALLOWED_LEGEND_TIERS = new Set(["congested", "queue", "spread", "open"]);

// Single-parameter ?from= presets prevent multi-param &amp; query links in static SEO pages.
const FROM_SLUG_PRESETS = {
  "solutions-bess": {
    role: "BESS Developer",
    need: "FR+DE REST API / Parquet Feed",
  },
  "solutions-dc": {
    role: "Data Center Siting",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "solutions-enr": {
    role: "Renewable Origination",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "solutions-origination": {
    role: "Renewable Origination",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "solutions-quants": {
    role: "Energy Quant / VPP",
    need: "FR+DE REST API / Parquet Feed",
  },
  api: {
    role: "Grid Data / Engineering",
    need: "FR+DE REST API / Parquet Feed",
  },
  mcp: {
    role: "Grid Data / Engineering",
    need: "MCP Server / AI Workflow Integration",
  },
  "study-2026": {
    role: "BESS Developer",
    need: "FR+DE REST API / Parquet Feed",
  },
  "obs-substations": {
    role: "BESS Developer",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  substations: {
    role: "BESS Developer",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "obs-queues-bess": {
    role: "BESS Developer",
    need: "Utility BESS Queue Screening (CSV)",
  },
  "queues-bess": {
    role: "BESS Developer",
    need: "Utility BESS Queue Screening (CSV)",
  },
  "guide-hosting-capacity": {
    role: "Data Center Siting",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "guide-hosting": {
    role: "Data Center Siting",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "guide-bess-spreads": {
    role: "Energy Quant / VPP",
    need: "FR+DE REST API / Parquet Feed",
  },
  "guide-spreads": {
    role: "Energy Quant / VPP",
    need: "FR+DE REST API / Parquet Feed",
  },
  "guide-de-redispatch": {
    role: "Energy Quant / VPP",
    need: "FR+DE REST API / Parquet Feed",
  },
  "de-redispatch": {
    role: "Energy Quant / VPP",
    need: "FR+DE REST API / Parquet Feed",
  },
  "guide-de-umspannwerke": {
    role: "BESS Developer",
    need: "Utility BESS Queue Screening (CSV)",
  },
  "de-umspannwerke": {
    role: "BESS Developer",
    need: "Utility BESS Queue Screening (CSV)",
  },
  "guide-fr-postes-sources": {
    role: "Renewable Origination",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
  "fr-postes-sources": {
    role: "Renewable Origination",
    need: "Daily Hosting-Capacity Delta Alerts",
  },
};

const PRECISION_LABELS = {
  EXACT_SUBSTATION: "Exact substation",
  MUNICIPALITY_CENTROID: "Municipality centroid",
  DISTRICT_CENTROID: "District centroid",
  REGION_CENTROID: "Region centroid",
  UNKNOWN: "Unverified precision",
};

const TILE_SIZE = 256;
const DEFAULT_MAP_VIEW = {
  centerLat: 48.65,
  centerLon: 5.2,
  zoom: 4.95,
  minZoom: 4.1,
  maxZoom: 13,
};

const tileCache = new Map();

const state = {
  bundle: null,
  summary: null,
  marketSignals: {},
  dailySpreads: {},
  nodes: [],
  filtered: [],
  selectedNodeId: null,
  heroNodes: [],
  heroIndex: 0,
  heroPaused: false,
  query: "",
  requestedTerm: "",
  activeFilter: "ALL",
  activeLegendTier: null,
  activeView: "map",
  activeDevFormat: "webhook",
  mapCenterLat: DEFAULT_MAP_VIEW.centerLat,
  mapCenterLon: DEFAULT_MAP_VIEW.centerLon,
  mapZoom: DEFAULT_MAP_VIEW.zoom,
  mapUserZoomed: false,
  mapSuppressClick: false,
  urlContext: null,
};

let heroRotationTimer = null;
let overviewIndex = 0;
let overviewPaused = false;
let overviewRotationTimer = null;
let overviewFadeTimer = null;

/**
 * Strictly allow-list upstream grid and regulatory portal HTTPS URLs.
 * @param {string | null | undefined} rawUrl
 * @returns {string | null}
 */
function sanitizeUpstreamUrl(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    return null;
  }
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== "https:" || !ALLOWED_UPSTREAM_HOSTS.has(parsed.hostname)) {
      return null;
    }
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Neutralize spreadsheet formula injection (=, +, -, @, tab, CR) and quote RFC 4180 cells.
 * @param {unknown} value
 * @returns {string}
 */
function sanitizeCsvCell(value) {
  let str = value === null || value === undefined ? "" : String(value);
  if (/^[=+\-@\t\r]/.test(str)) {
    str = `'${str}`;
  }
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`;
  }
  return str;
}

/**
 * Safe DOM element builder (strictly createElement + setAttribute + textContent).
 * @param {string} tag
 * @param {Record<string, string>} [attrs]
 * @param {string | null} [text]
 * @returns {HTMLElement}
 */
function el(tag, attrs = {}, text = null) {
  const node = document.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    node.setAttribute(key, val);
  }
  if (text !== null) {
    node.textContent = text;
  }
  return node;
}

/**
 * Safe SVG element builder via createElementNS (zero raw markup injection).
 * @param {string} tag
 * @param {Record<string, string | number>} [attrs]
 * @param {string | null} [text]
 * @returns {SVGElement}
 */
function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, val] of Object.entries(attrs)) {
    node.setAttribute(key, String(val));
  }
  if (text !== null) {
    node.textContent = text;
  }
  return node;
}

function prefersReducedMotion() {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function normalizeText(value) {
  return String(value || "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/ß/g, "ss")
    .toLowerCase()
    .trim();
}

function formatNum(value, decimals = 1) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "—";
  }
  return new Intl.NumberFormat("en-US", {
    minimumFractionDigits: Number.isInteger(value) && decimals === 0 ? 0 : Math.min(decimals, 2),
    maximumFractionDigits: decimals,
  }).format(value);
}

function formatMw(value, decimals = 1) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "—";
  }
  return `${formatNum(value, decimals)} MW`;
}

function formatEurMwh(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "—";
  }
  return `${formatNum(value, 2)} EUR/MWh`;
}

function buildOkStatusBadge(label) {
  const badge = el("span", { class: "badge badge-ok" });
  badge.append(
    el("span", { class: "status-dot", "aria-hidden": "true" }),
    document.createTextNode(label)
  );
  return badge;
}

function buildTierBadge(tier) {
  const code = String(tier || "UNKNOWN").toUpperCase();
  if (code === "CRITICAL") {
    return el("span", { class: "badge badge-danger" }, "CRITICAL");
  }
  if (code === "HIGH") {
    return el("span", { class: "badge badge-warn" }, "HIGH");
  }
  if (code === "LOW") {
    return buildOkStatusBadge("OPEN / LOW");
  }
  if (code === "MODERATE") {
    return el("span", { class: "badge badge-brand" }, "MODERATE");
  }
  return el("span", { class: "badge" }, code);
}

function getNodeTotalBessMw(node) {
  const sp = node.storage_pipeline || {};
  const op = typeof sp.operating_bess_mw === "number" ? sp.operating_bess_mw : 0;
  const pl = typeof sp.planned_bess_mw === "number" ? sp.planned_bess_mw : 0;
  return op + pl;
}

function getNodeQueueMw(node) {
  if (node.hosting_capacity && typeof node.hosting_capacity.queue_s3renr_mw === "number") {
    return node.hosting_capacity.queue_s3renr_mw;
  }
  const sp = node.storage_pipeline || {};
  return typeof sp.planned_bess_mw === "number" ? sp.planned_bess_mw : 0;
}

function getPrimarySourceUrl(node) {
  const sources = (node.provenance && node.provenance.sources) || [];
  for (const src of sources) {
    const safe = sanitizeUpstreamUrl(src && src.source_url);
    if (safe) {
      return safe;
    }
  }
  return node.country === "FR"
    ? "https://www.capareseau.fr/"
    : "https://www.marktstammdatenregister.de/";
}

/**
 * Map a grid node into one of 4 vivid CARTO pin classes matching styles.css tokens.
 * @param {Record<string, any>} node
 * @returns {"congested" | "queue" | "spread" | "open"}
 */
function classifyMapCategory(node) {
  const sp = node.storage_pipeline || {};
  const hc = node.hosting_capacity;
  const tier = String(sp.congestion_tier || "UNKNOWN").toUpperCase();
  if (tier === "CRITICAL") {
    return "congested";
  }
  if (tier === "HIGH") {
    return "queue";
  }
  if (hc && typeof hc.remaining_available_mw === "number" && hc.remaining_available_mw >= 10 && tier === "LOW") {
    return "open";
  }
  if (tier === "LOW" && node.country === "FR") {
    return "open";
  }
  return "spread";
}

function matchesQuickFilter(node, filterCode) {
  if (filterCode === "FR") {
    return node.country === "FR";
  }
  if (filterCode === "DE") {
    return node.country === "DE";
  }
  if (filterCode === "BESS_10MW") {
    return getNodeTotalBessMw(node) >= 10;
  }
  if (filterCode === "HIGH_QUEUE") {
    const hc = node.hosting_capacity;
    const sp = node.storage_pipeline || {};
    const frQueue = hc && typeof hc.queue_s3renr_mw === "number" ? hc.queue_s3renr_mw : 0;
    const dePlanned = typeof sp.planned_bess_mw === "number" ? sp.planned_bess_mw : 0;
    return frQueue >= 25 || dePlanned >= 50 || sp.congestion_tier === "CRITICAL";
  }
  return true;
}

function matchesSearchQuery(node, rawQuery) {
  const q = normalizeText(rawQuery);
  if (!q) {
    return true;
  }
  const assetsText = (node.top_bess_assets || [])
    .map((a) => `${a.asset_name || ""} ${a.operator_entity_name || ""} ${a.asset_id || ""}`)
    .join(" ");
  const hc = node.hosting_capacity || {};
  const sp = node.storage_pipeline || {};
  const haystack = normalizeText(
    [
      node.node_id,
      node.node_name,
      node.country,
      node.bidding_zone,
      node.operator_name,
      node.region_name,
      hc.s3renr_zone,
      hc.planned_works_note,
      sp.congestion_tier,
      assetsText,
    ].join(" ")
  );
  return haystack.includes(q);
}

/* === Cookieless In-Memory URL Deep-Link & Attribution Context === */

function readUrlContext() {
  const params = new URLSearchParams(window.location.search || "");
  let referrerHost = "direct";
  if (document.referrer) {
    try {
      const refUrl = new URL(document.referrer);
      referrerHost =
        refUrl.hostname === window.location.hostname
          ? `internal:${refUrl.pathname}`
          : refUrl.hostname;
    } catch {
      referrerHost = "direct";
    }
  }
  const fromSlug = (params.get("from") || "").trim().toLowerCase();
  const rawCountry = (params.get("country") || "").trim().toUpperCase();
  const rawFilter = (params.get("filter") || "").trim().toUpperCase();
  const resolvedFilter = ALLOWED_URL_FILTERS.has(rawFilter)
    ? rawFilter
    : ALLOWED_URL_FILTERS.has(rawCountry)
      ? rawCountry
      : null;

  return {
    sourcePage: fromSlug || window.location.pathname || "/",
    fromSlug,
    query: (params.get("q") || "").trim(),
    filter: resolvedFilter,
    tab: (params.get("tab") || "").trim().toLowerCase(),
    role: (params.get("role") || "").trim(),
    need: (params.get("need") || "").trim(),
    utmSource: (params.get("utm_source") || "").trim(),
    utmMedium: (params.get("utm_medium") || "").trim(),
    utmCampaign: (params.get("utm_campaign") || "").trim(),
    referrerHost,
  };
}

function selectOptionIfMatched(selectEl, targetValue) {
  if (!selectEl || !targetValue) {
    return;
  }
  const normTarget = normalizeText(targetValue);
  for (const opt of selectEl.options) {
    if (normalizeText(opt.value) === normTarget || normalizeText(opt.textContent) === normTarget) {
      selectEl.value = opt.value;
      return;
    }
  }
}

function resolveFromPreset(slug) {
  if (!slug) {
    return null;
  }
  if (FROM_SLUG_PRESETS[slug]) {
    return FROM_SLUG_PRESETS[slug];
  }
  if (slug.startsWith("obs-fr-")) {
    return {
      role: "Renewable Origination",
      need: "Daily Hosting-Capacity Delta Alerts",
    };
  }
  if (slug.startsWith("obs-de-")) {
    return {
      role: "BESS Developer",
      need: "Utility BESS Queue Screening (CSV)",
    };
  }
  return null;
}

function applyUrlContextToForm(ctx) {
  if (!ctx) {
    return;
  }
  const preset = resolveFromPreset(ctx.fromSlug);
  const roleEl = document.getElementById("contact-role");
  const needEl = document.getElementById("contact-need");
  selectOptionIfMatched(roleEl, ctx.role || (preset && preset.role) || "");
  selectOptionIfMatched(needEl, ctx.need || (preset && preset.need) || "");
}

function applyUrlContextToSandbox(ctx) {
  if (!ctx) {
    return;
  }
  if (ctx.filter && ALLOWED_URL_FILTERS.has(ctx.filter)) {
    state.activeFilter = ctx.filter;
    document.querySelectorAll(".filter-chip").forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.filter === ctx.filter);
    });
  }
  if (ctx.query) {
    state.query = ctx.query;
    const searchInput = document.getElementById("search-input");
    if (searchInput) {
      searchInput.value = ctx.query;
    }
  }
  if (ctx.tab && ALLOWED_URL_TABS.has(ctx.tab)) {
    switchView(ctx.tab);
  }
}

/* === Band 1: Hero 2-Node Transform Diagram Rotation === */

function selectHeroNodes() {
  const byId = new Map(state.nodes.map((n) => [n.node_id, n]));
  const picked = HERO_FLAGSHIP_IDS.map((id) => byId.get(id)).filter(Boolean);
  return picked.length ? picked : state.nodes.slice(0, 3);
}

function renderHeroProof(node) {
  if (!node) {
    return;
  }
  const kvList = document.getElementById("hero-kv-list");
  const sourceLink = document.getElementById("hero-source-link");
  const stepContainer = document.getElementById("hero-step-buttons");
  if (!kvList) {
    return;
  }

  const hc = node.hosting_capacity;
  const sp = node.storage_pipeline || {};
  const mkt = node.market_signals_90d || {};
  const safeUrl = getPrimarySourceUrl(node);

  if (sourceLink) {
    sourceLink.setAttribute("href", safeUrl);
    sourceLink.textContent = node.country === "FR" ? "Caparéseau →" : "MaStR →";
  }

  const rows = [
    [
      "node_id",
      `${node.node_id}${node.voltage_kv ? ` · ${formatNum(node.voltage_kv, 0)} kV` : ""}`,
      true,
      null,
    ],
    ["Location", `${node.node_name || node.node_id} · ${node.region_name} (${node.country})`, false, null],
    [
      hc ? "S3REnR Queue" : "DSO Headroom",
      hc
        ? `${formatMw(hc.queue_s3renr_mw)} queue · ${formatMw(hc.remaining_available_mw)} open (${formatNum(hc.fill_rate_pct, 0)}%)`
        : `null · DSO fragmented (${node.coordinates?.precision === "MUNICIPALITY_CENTROID" ? "municipality" : "district"})`,
      true,
      null,
    ],
    [
      "BESS Pipeline",
      null,
      false,
      node.country === "FR"
        ? el(
            "span",
            { class: sp.congestion_tier === "CRITICAL" ? "badge badge-danger" : "badge badge-brand" },
            `${formatMw(sp.operating_bess_mw)} operating${typeof sp.yoy_storage_delta_mw === "number" && sp.yoy_storage_delta_mw > 0 ? ` (+${formatMw(sp.yoy_storage_delta_mw)} YoY)` : ""}`
          )
        : el(
            "span",
            { class: "badge badge-danger" },
            `${formatMw(sp.planned_bess_mw)} planned · ${formatMw(sp.operating_bess_mw)} op.`
          ),
    ],
    [
      "90d 2h Spread",
      `${formatEurMwh(mkt.mean_daily_2h_bess_spread_eur_mwh)} · ${formatNum(mkt.negative_price_hours, 2)} h < 0 EUR`,
      true,
      null,
    ],
  ];

  const rowEls = rows.map(([label, text, isMono, badgeNode]) => {
    const row = el("div", { class: "diagram-kv-row" });
    row.append(el("dt", {}, label));
    const dd = el("dd", isMono ? { class: "is-mono" } : {});
    if (badgeNode) {
      dd.append(badgeNode);
    } else {
      dd.textContent = text;
    }
    row.append(dd);
    return row;
  });
  kvList.replaceChildren(...rowEls);

  if (stepContainer && state.heroNodes.length > 1) {
    const btns = state.heroNodes.map((item, idx) => {
      const btn = el("button", {
        type: "button",
        class: idx === state.heroIndex ? "diagram-step-btn is-active" : "diagram-step-btn",
        "aria-label": `Show ${item.node_name || item.node_id}`,
      });
      btn.addEventListener("click", () => {
        state.heroIndex = idx;
        renderHeroProof(state.heroNodes[idx]);
      });
      return btn;
    });
    stepContainer.replaceChildren(...btns);
  }
}

function startHeroRotation() {
  const frame = document.getElementById("hero-proof-frame");
  if (!frame || state.heroNodes.length < 2) {
    return;
  }
  frame.addEventListener("mouseenter", () => {
    state.heroPaused = true;
  });
  frame.addEventListener("mouseleave", () => {
    state.heroPaused = false;
  });
  frame.addEventListener("focusin", () => {
    state.heroPaused = true;
  });
  frame.addEventListener("focusout", () => {
    state.heroPaused = false;
  });
  if (prefersReducedMotion()) {
    return;
  }
  if (heroRotationTimer) {
    window.clearInterval(heroRotationTimer);
  }
  heroRotationTimer = window.setInterval(() => {
    if (state.heroPaused || document.hidden) {
      return;
    }
    const kvList = document.getElementById("hero-kv-list");
    if (kvList) {
      kvList.classList.add("is-fading");
    }
    window.setTimeout(() => {
      state.heroIndex = (state.heroIndex + 1) % state.heroNodes.length;
      renderHeroProof(state.heroNodes[state.heroIndex]);
      if (kvList) {
        kvList.classList.remove("is-fading");
      }
    }, 180);
  }, HERO_ROTATION_MS);
}

/* === Band 2.5: Synchronized 3-Card Node Triptych Carousel === */

function renderOverviewTriptych(node) {
  if (!node) {
    return;
  }
  const capEl = document.getElementById("overview-specimen-capacity");
  const mktEl = document.getElementById("overview-specimen-market");
  const assetsEl = document.getElementById("overview-specimen-assets");
  const hc = node.hosting_capacity;
  const sp = node.storage_pipeline || {};
  const mkt = node.market_signals_90d || {};
  const assets = node.top_bess_assets || [];

  if (capEl) {
    const head = el("div", { class: "overview-specimen-head" });
    head.append(
      buildTierBadge(sp.congestion_tier),
      el("span", { class: "badge" }, node.coordinates?.precision || "UNKNOWN")
    );
    if (node.voltage_kv) {
      head.append(el("span", { class: "badge" }, `${formatNum(node.voltage_kv, 0)} kV`));
    }
    const pair = el("div", { class: "overview-stat-pair" });
    const leftCell = el("div", { class: "overview-stat-cell" });
    const rightCell = el("div", { class: "overview-stat-cell" });
    if (hc) {
      leftCell.append(
        el("span", { class: "overview-stat-value" }, formatMw(hc.queue_s3renr_mw)),
        el("span", { class: "overview-stat-label" }, "S3REnR queue")
      );
      rightCell.append(
        el("span", { class: "overview-stat-value" }, formatMw(hc.remaining_available_mw)),
        el("span", { class: "overview-stat-label" }, `Open headroom (${formatNum(hc.fill_rate_pct, 0)}% fill)`)
      );
    } else {
      leftCell.append(
        el("span", { class: "overview-stat-value" }, formatMw(sp.planned_bess_mw)),
        el("span", { class: "overview-stat-label" }, `Planned BESS (${sp.planned_bess_count || 0})`)
      );
      rightCell.append(
        el("span", { class: "overview-stat-value" }, formatMw(sp.operating_bess_mw)),
        el("span", { class: "overview-stat-label" }, `Operating BESS (${sp.operating_bess_count || 0})`)
      );
    }
    pair.append(leftCell, rightCell);
    const footText = hc
      ? `${node.node_id} · ${node.region_name} · ${hc.quote_part_keur_mw !== null ? `${formatNum(hc.quote_part_keur_mw, 2)} kEUR/MW quote-part` : "Caparéseau"}`
      : `${node.node_id} · ${node.operator_name} · hosting_capacity: null`;
    capEl.replaceChildren(head, pair, el("p", { class: "overview-specimen-foot" }, footText));
  }

  if (mktEl) {
    const ol = el("ol", { class: "overview-mini-timeline" });
    const steps = [
      [
        "is-spread",
        "2h Spread",
        `${formatEurMwh(mkt.mean_daily_2h_bess_spread_eur_mwh)} (${node.bidding_zone} 90d)`,
        true,
      ],
      ["is-open", "4h Spread", `${formatEurMwh(mkt.mean_daily_4h_bess_spread_eur_mwh)} mean daily`, false],
      [
        "is-congested",
        "Neg. Prices",
        `${formatNum(mkt.negative_price_hours, 2)} h (${mkt.negative_price_intervals_count || 0} × 15-min)`,
        false,
      ],
    ];
    for (const [dotCls, label, val, hi] of steps) {
      const li = el("li", { class: "overview-mini-step" });
      li.append(
        el("span", { class: `overview-step-dot ${dotCls}`, "aria-hidden": "true" }),
        el("span", { class: "overview-step-date" }, label),
        el("span", { class: hi ? "overview-step-label is-highlight" : "overview-step-label" }, val)
      );
      ol.append(li);
    }
    const deltaVal = mkt.de_minus_fr_mean_spread_eur_mwh;
    const sign = typeof deltaVal === "number" && deltaVal >= 0 ? "+" : "";
    mktEl.replaceChildren(
      ol,
      el(
        "p",
        { class: "overview-specimen-foot" },
        `SMARD 15-min UTC · DE–FR delta ${sign}${formatEurMwh(deltaVal)}`
      )
    );
  }

  if (assetsEl) {
    const dl = el("dl", { class: "overview-cap-list" });
    const topTwo = assets.slice(0, 2);
    for (const asset of topTwo) {
      const row = el("div", { class: "overview-cap-row" });
      row.append(
        el("dt", {}, `${asset.asset_name} · ${asset.status}`),
        el("dd", {}, formatMw(asset.power_mw))
      );
      dl.append(row);
    }
    if (topTwo.length === 1 && typeof sp.yoy_storage_delta_mw === "number") {
      const row = el("div", { class: "overview-cap-row" });
      row.append(
        el("dt", {}, "YoY Storage Delta (ODRÉ)"),
        el("dd", {}, `${sp.yoy_storage_delta_mw >= 0 ? "+" : ""}${formatMw(sp.yoy_storage_delta_mw)}`)
      );
      dl.append(row);
    }
    const totalCount = (sp.operating_bess_count || 0) + (sp.planned_bess_count || 0);
    assetsEl.replaceChildren(
      dl,
      el(
        "p",
        { class: "overview-specimen-foot" },
        `${totalCount} corporate unit${totalCount === 1 ? "" : "s"} >= 1 MW · Zero natural-person PII`
      )
    );
  }
}

function setOverviewIndex(nextIdx, animate = false) {
  const byId = new Map(state.nodes.map((n) => [n.node_id, n]));
  const specimens = OVERVIEW_SPECIMEN_IDS.map((id) => byId.get(id)).filter(Boolean);
  if (!specimens.length) {
    return;
  }
  overviewIndex = ((nextIdx % specimens.length) + specimens.length) % specimens.length;
  const target = specimens[overviewIndex];

  document.querySelectorAll(".overview-switch-btn[data-specimen-node]").forEach((btn) => {
    const isActive = btn.dataset.specimenNode === target.node_id;
    btn.classList.toggle("is-active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
  });

  const frames = [
    document.getElementById("overview-specimen-capacity"),
    document.getElementById("overview-specimen-market"),
    document.getElementById("overview-specimen-assets"),
  ].filter(Boolean);

  if (!animate || prefersReducedMotion()) {
    renderOverviewTriptych(target);
    return;
  }
  if (overviewFadeTimer) {
    window.clearTimeout(overviewFadeTimer);
  }
  frames.forEach((f) => f.classList.add("is-fading"));
  overviewFadeTimer = window.setTimeout(() => {
    renderOverviewTriptych(target);
    frames.forEach((f) => f.classList.remove("is-fading"));
  }, OVERVIEW_FADE_MS);
}

function initNodeOverview() {
  const band = document.getElementById("node-overview");
  if (!band) {
    return;
  }
  const btns = document.querySelectorAll(".overview-switch-btn[data-specimen-node]");
  btns.forEach((btn, idx) => {
    btn.addEventListener("click", () => {
      setOverviewIndex(idx, true);
    });
  });
  band.addEventListener("mouseenter", () => {
    overviewPaused = true;
  });
  band.addEventListener("mouseleave", () => {
    overviewPaused = false;
  });
  band.addEventListener("focusin", () => {
    overviewPaused = true;
  });
  band.addEventListener("focusout", () => {
    overviewPaused = false;
  });
  setOverviewIndex(0, false);
  if (prefersReducedMotion()) {
    return;
  }
  if (overviewRotationTimer) {
    window.clearInterval(overviewRotationTimer);
  }
  overviewRotationTimer = window.setInterval(() => {
    if (!overviewPaused && !document.hidden) {
      setOverviewIndex(overviewIndex + 1, true);
    }
  }, OVERVIEW_ROTATION_MS);
}

/* === Web Mercator Projection & Interactive FR + DE CARTO Slippy Map === */

function latLonToWorldPx(lat, lon, z) {
  const n = Math.pow(2, z);
  const clampedLat = Math.max(-85.0511, Math.min(85.0511, lat));
  const latRad = (clampedLat * Math.PI) / 180;
  return {
    x: ((lon + 180) / 360) * n * TILE_SIZE,
    y:
      ((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) *
      n *
      TILE_SIZE,
  };
}

function worldPxToLatLon(wx, wy, z) {
  const worldSize = Math.pow(2, z) * TILE_SIZE;
  const lon = (wx / worldSize) * 360 - 180;
  const latRad = Math.atan(Math.sinh(Math.PI * (1 - (2 * wy) / worldSize)));
  return {
    lat: (latRad * 180) / Math.PI,
    lon,
  };
}

function clampMapCenter() {
  state.mapCenterLat = Math.max(41.2, Math.min(55.5, state.mapCenterLat));
  state.mapCenterLon = Math.max(-5.8, Math.min(15.8, state.mapCenterLon));
}

function getResponsiveDefaultZoom(width, height) {
  const fitW = Math.log2(Math.max(200, width) / 16.5);
  const fitH = Math.log2(Math.max(220, height) / 15.2);
  const computed = Math.min(DEFAULT_MAP_VIEW.zoom, fitW, fitH);
  return Math.max(DEFAULT_MAP_VIEW.minZoom, Math.round(computed * 20) / 20);
}

function resetMapView() {
  const wrapEl = document.getElementById("map-canvas-wrap");
  const width = Math.max(280, Math.round((wrapEl && wrapEl.clientWidth) || 640));
  const height = Math.max(280, Math.round((wrapEl && wrapEl.clientHeight) || 520));
  state.mapCenterLat = DEFAULT_MAP_VIEW.centerLat;
  state.mapCenterLon = DEFAULT_MAP_VIEW.centerLon;
  state.mapZoom = getResponsiveDefaultZoom(width, height);
  state.mapUserZoomed = false;
}

function focusMapOnNode(node, zoom = 8.5) {
  const coords = node && node.coordinates;
  if (!coords || typeof coords.lat !== "number" || typeof coords.lon !== "number") {
    return;
  }
  state.mapCenterLat = coords.lat;
  state.mapCenterLon = coords.lon;
  state.mapZoom = Math.max(DEFAULT_MAP_VIEW.minZoom, Math.min(DEFAULT_MAP_VIEW.maxZoom, zoom));
  state.mapUserZoomed = true;
  clampMapCenter();
}

function getCartoTileImage(z, tx, ty) {
  const n = Math.pow(2, z);
  const wrappedTx = ((tx % n) + n) % n;
  const key = `${z}/${wrappedTx}/${ty}`;
  let img = tileCache.get(key);
  if (!img) {
    const host = CARTO_HOSTS[(Math.abs(wrappedTx) + Math.abs(ty)) % CARTO_HOSTS.length];
    const tileUrl = `https://${host}/light_all/${z}/${wrappedTx}/${ty}@2x.png`;
    img = svgEl("image", {
      class: "map-tile",
      href: tileUrl,
      width: TILE_SIZE,
      height: TILE_SIZE,
      preserveAspectRatio: "none",
    });
    tileCache.set(key, img);
  }
  return img;
}

function spreadCloseMarkers(points, zoom) {
  const minDist = zoom <= 6 ? 7.5 : 9.5;
  const maxShift = 11;
  for (let iter = 0; iter < 5; iter += 1) {
    for (let i = 0; i < points.length; i += 1) {
      for (let j = i + 1; j < points.length; j += 1) {
        const dx = points[j].x - points[i].x;
        const dy = points[j].y - points[i].y;
        const dist = Math.hypot(dx, dy);
        if (dist < minDist) {
          const angle = dist > 0.01 ? Math.atan2(dy, dx) : ((i + j) % 6) * (Math.PI / 3);
          const push = (minDist - dist) / 2;
          points[i].x -= Math.cos(angle) * push;
          points[i].y -= Math.sin(angle) * push;
          points[j].x += Math.cos(angle) * push;
          points[j].y += Math.sin(angle) * push;
        }
      }
    }
    for (const pt of points) {
      const sdx = pt.x - pt.ox;
      const sdy = pt.y - pt.oy;
      const shift = Math.hypot(sdx, sdy);
      if (shift > maxShift) {
        pt.x = pt.ox + (sdx / shift) * maxShift;
        pt.y = pt.oy + (sdy / shift) * maxShift;
      }
    }
  }
}

function renderMapDetailPanel(selected) {
  const panel = document.getElementById("map-node-detail");
  if (!panel) {
    return;
  }
  if (!selected) {
    panel.replaceChildren(
      el("p", { class: "detail-empty" }, "No geolocated nodes match the current filters.")
    );
    return;
  }

  const coords = selected.coordinates || {};
  const hc = selected.hosting_capacity;
  const sp = selected.storage_pipeline || {};
  const mkt = selected.market_signals_90d || {};
  const assets = selected.top_bess_assets || [];

  const title = el("h3", { class: "detail-title" }, selected.node_name || selected.node_id);
  const metaParts = [
    selected.node_id,
    `${selected.region_name} (${selected.country})`,
    selected.operator_name,
  ];
  if (selected.voltage_kv) {
    metaParts.push(`${formatNum(selected.voltage_kv, 0)} kV`);
  }
  const meta = el("p", { class: "detail-meta-line" }, metaParts.join(" · "));

  const coordsText =
    typeof coords.lat === "number" && typeof coords.lon === "number"
      ? `${coords.lat.toFixed(4)}° N, ${coords.lon.toFixed(4)}° E · ${PRECISION_LABELS[coords.precision] || coords.precision}`
      : "Coordinates unavailable";
  const coordsLine = el("p", { class: "map-coords-line" }, coordsText);

  const miniStatsText = hc
    ? `Open ${formatMw(hc.remaining_available_mw)} · Queue ${formatMw(hc.queue_s3renr_mw)} · Fill ${formatNum(hc.fill_rate_pct, 0)}% · BESS ${formatMw(sp.operating_bess_mw)}`
    : `Op. BESS ${formatMw(sp.operating_bess_mw)} · Planned ${formatMw(sp.planned_bess_mw)} · ${sp.operating_bess_count + sp.planned_bess_count} units >= 1 MW`;
  const miniStats = el("p", { class: "map-mini-stats" }, miniStatsText);

  const badges = el("div", { class: "badge-row" });
  badges.append(
    buildTierBadge(sp.congestion_tier),
    el("span", { class: "badge badge-brand" }, `${selected.bidding_zone} zone`),
    el("span", { class: "badge" }, selected.grid_level)
  );

  const preview = el("div", { class: "map-signal-preview" });
  const prevHead = el("div", { class: "map-signal-preview-head" });
  prevHead.append(
    el("span", { class: "detail-section-heading" }, `90d 15-min Market (${selected.bidding_zone})`),
    el("span", { class: "badge" }, `${formatNum(mkt.negative_price_hours, 2)} h < 0 EUR`)
  );
  preview.append(
    prevHead,
    el(
      "p",
      { class: "signal-summary" },
      `Mean 2h spread: ${formatEurMwh(mkt.mean_daily_2h_bess_spread_eur_mwh)} · 4h: ${formatEurMwh(mkt.mean_daily_4h_bess_spread_eur_mwh)}`
    )
  );
  if (assets.length > 0) {
    const top = assets[0];
    preview.append(
      el(
        "p",
        { class: "signal-foot" },
        `Top BESS: ${top.asset_name} (${formatMw(top.power_mw)}, ${top.status})`
      )
    );
  } else if (hc && hc.planned_works_note) {
    preview.append(el("p", { class: "signal-foot" }, `Works: ${hc.planned_works_note}`));
  }

  const actions = el("div", { class: "map-detail-actions" });
  const openFullBtn = el("button", { type: "button", class: "btn-primary" }, "Full node view →");
  openFullBtn.addEventListener("click", () => {
    state.selectedNodeId = selected.node_id;
    switchView("node");
  });
  actions.append(openFullBtn);

  const safeUrl = getPrimarySourceUrl(selected);
  if (safeUrl) {
    actions.append(
      el(
        "a",
        {
          href: safeUrl,
          target: "_blank",
          rel: "noopener noreferrer",
          class: "btn-secondary",
        },
        selected.country === "FR" ? "Caparéseau" : "MaStR"
      )
    );
  }

  panel.replaceChildren(title, meta, coordsLine, miniStats, badges, preview, actions);
}

function renderGridMap() {
  const svg = document.getElementById("grid-map-svg");
  const wrapEl = document.getElementById("map-canvas-wrap");
  const readoutEl = document.getElementById("map-hover-readout");
  const countEl = document.getElementById("map-visible-count");
  if (!svg) {
    return;
  }

  const width = Math.max(280, Math.round((wrapEl && wrapEl.clientWidth) || 640));
  const height = Math.max(280, Math.round((wrapEl && wrapEl.clientHeight) || 520));
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  if (!state.mapUserZoomed) {
    state.mapZoom = getResponsiveDefaultZoom(width, height);
  }

  const geoNodes = state.filtered.filter((node) => {
    const c = node.coordinates || {};
    return typeof c.lat === "number" && typeof c.lon === "number";
  });
  const selected =
    geoNodes.find((n) => n.node_id === state.selectedNodeId) || geoNodes[0] || null;

  // Legend counts grounded against search + top filter (independent of legend click)
  const pool = state.nodes.filter(
    (n) => matchesQuickFilter(n, state.activeFilter) && matchesSearchQuery(n, state.query)
  );
  const counts = { congested: 0, queue: 0, spread: 0, open: 0 };
  for (const n of pool) {
    counts[classifyMapCategory(n)] += 1;
  }

  const setText = (id, txt) => {
    const elNode = document.getElementById(id);
    if (elNode) {
      elNode.textContent = txt;
    }
  };
  setText("legend-congested-count", `Critical (${counts.congested})`);
  setText("legend-queue-count", `High Queue (${counts.queue})`);
  setText("legend-spread-count", `Spread Hub (${counts.spread})`);
  setText("legend-open-count", `Open (${counts.open})`);
  if (countEl) {
    countEl.textContent = `${geoNodes.length} geolocated node${geoNodes.length === 1 ? "" : "s"}`;
  }
  document.querySelectorAll(".legend-item[data-legend-tier]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.legendTier === state.activeLegendTier);
  });
  if (readoutEl) {
    readoutEl.textContent = selected
      ? `${selected.node_name || selected.node_id} · ${selected.region_name} (${selected.country})`
      : "Click any marker to inspect substation capacity, BESS pipeline, and spreads";
  }

  const z = state.mapZoom;
  const zTile = Math.max(4, Math.min(DEFAULT_MAP_VIEW.maxZoom, Math.ceil(z)));
  const n = Math.pow(2, zTile);
  const tileRenderSize = TILE_SIZE * Math.pow(2, z - zTile);
  const centerPx = latLonToWorldPx(state.mapCenterLat, state.mapCenterLon, z);
  const originX = centerPx.x - width / 2;
  const originY = centerPx.y - height / 2;

  const layers = [];

  // 1. Offline-resilient FR + DE vector polygon underlay
  const landGroup = svgEl("g", { class: "map-land-layer", "aria-hidden": "true" });
  for (const poly of [FRANCE_MAINLAND_POLY, CORSICA_POLY, GERMANY_MAINLAND_POLY]) {
    const pts = poly
      .map(([lon, lat]) => {
        const wp = latLonToWorldPx(lat, lon, z);
        return `${(wp.x - originX).toFixed(1)},${(wp.y - originY).toFixed(1)}`;
      })
      .join(" ");
    landGroup.append(svgEl("polygon", { class: "map-land", points: pts }));
  }
  layers.push(landGroup);

  // 2. Live CARTO Positron Retina (@2x) tiles
  const tilesGroup = svgEl("g", { class: "map-tiles-layer", "aria-hidden": "true" });
  const minTx = Math.floor(originX / tileRenderSize);
  const maxTx = Math.floor((originX + width) / tileRenderSize);
  const minTy = Math.floor(originY / tileRenderSize);
  const maxTy = Math.floor((originY + height) / tileRenderSize);
  const drawSize = (tileRenderSize + 0.5).toFixed(2);

  for (let ty = minTy; ty <= maxTy; ty += 1) {
    if (ty < 0 || ty >= n) {
      continue;
    }
    for (let tx = minTx; tx <= maxTx; tx += 1) {
      const tileImg = getCartoTileImage(zTile, tx, ty);
      tileImg.setAttribute("x", (tx * tileRenderSize - originX).toFixed(2));
      tileImg.setAttribute("y", (ty * tileRenderSize - originY).toFixed(2));
      tileImg.setAttribute("width", drawSize);
      tileImg.setAttribute("height", drawSize);
      tilesGroup.append(tileImg);
    }
  }
  layers.push(tilesGroup);

  // 3. Node markers
  const projected = geoNodes.map((node) => {
    const wp = latLonToWorldPx(node.coordinates.lat, node.coordinates.lon, z);
    const px = wp.x - originX;
    const py = wp.y - originY;
    return { node, x: px, y: py, ox: px, oy: py };
  });
  if (z <= 8) {
    spreadCloseMarkers(projected, z);
  }
  projected.sort((a, b) => {
    const aSel = selected && a.node.node_id === selected.node_id ? 1 : 0;
    const bSel = selected && b.node.node_id === selected.node_id ? 1 : 0;
    return aSel - bSel;
  });

  const markersGroup = svgEl("g", { class: "map-markers-layer" });
  for (const item of projected) {
    if (item.x < -20 || item.x > width + 20 || item.y < -20 || item.y > height + 20) {
      continue;
    }
    const node = item.node;
    const catKey = classifyMapCategory(node);
    const isSelected = Boolean(selected && node.node_id === selected.node_id);
    const cx = item.x.toFixed(1);
    const cy = item.y.toFixed(1);
    const classes = ["map-marker", `is-cat-${catKey}`];
    if (isSelected) {
      classes.push("is-selected");
    }
    const label = `${node.node_name || node.node_id} (${node.country}) · ${node.region_name} · ${node.storage_pipeline?.congestion_tier || "UNKNOWN"}`;
    const g = svgEl("g", {
      class: classes.join(" "),
      tabindex: "0",
      role: "button",
      "aria-label": label,
    });
    g.append(svgEl("title", {}, label));

    if (isSelected) {
      g.append(svgEl("circle", { class: "map-marker-halo", cx, cy, r: 12.5 }));
    }
    g.append(
      svgEl("circle", { class: "map-marker-hit", cx, cy, r: 9.5 }),
      svgEl("circle", {
        class: "map-marker-dot",
        cx,
        cy,
        r: isSelected ? 7 : 5,
      })
    );

    const activate = () => {
      if (state.mapSuppressClick) {
        return;
      }
      state.selectedNodeId = node.node_id;
      renderAllViews();
    };
    g.addEventListener("click", activate);
    g.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        state.mapSuppressClick = false;
        activate();
      }
    });
    g.addEventListener("mouseenter", () => {
      if (readoutEl) {
        readoutEl.textContent = label;
      }
    });
    g.addEventListener("mouseleave", () => {
      if (readoutEl && selected) {
        readoutEl.textContent = `${selected.node_name || selected.node_id} · ${selected.region_name} (${selected.country})`;
      }
    });

    markersGroup.append(g);
  }
  layers.push(markersGroup);

  svg.replaceChildren(...layers);
  renderMapDetailPanel(selected);
}

/* === View 2: Node & Spread Explorer (with CSP-Safe Inline SVG Spread Chart) === */

/**
 * Build a CSP-safe inline SVG chart comparing 90-day FR vs DE-LU 2h BESS spreads & negative hours.
 * Uses strictly SVG attributes and styles.css classes (zero inline style=).
 * @param {string} activeZone
 * @returns {HTMLElement | null}
 */
function buildSpreadSvgChart(activeZone) {
  const frSeries = Array.isArray(state.dailySpreads.FR) ? state.dailySpreads.FR : [];
  const deSeries = Array.isArray(state.dailySpreads["DE-LU"]) ? state.dailySpreads["DE-LU"] : [];
  if (!frSeries.length && !deSeries.length) {
    return null;
  }

  const dateSet = new Set();
  const frByDate = new Map();
  const deByDate = new Map();
  for (const row of frSeries) {
    if (row && row.date_utc) {
      dateSet.add(row.date_utc);
      frByDate.set(row.date_utc, row);
    }
  }
  for (const row of deSeries) {
    if (row && row.date_utc) {
      dateSet.add(row.date_utc);
      deByDate.set(row.date_utc, row);
    }
  }
  const dates = [...dateSet].sort();
  if (dates.length < 2) {
    return null;
  }

  const allValues = [];
  for (const d of dates) {
    const f = frByDate.get(d);
    const g = deByDate.get(d);
    if (f && typeof f.spread_2h_eur_mwh === "number") {
      allValues.push(f.spread_2h_eur_mwh);
    }
    if (g && typeof g.spread_2h_eur_mwh === "number") {
      allValues.push(g.spread_2h_eur_mwh);
    }
  }
  const maxVal = Math.max(100, Math.ceil(Math.max(...allValues, 100) / 50) * 50);

  const W = 620;
  const H = 190;
  const padL = 48;
  const padR = 16;
  const padT = 14;
  const padB = 28;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const xFor = (idx) => padL + (idx / (dates.length - 1)) * plotW;
  const yFor = (val) => padT + plotH - (Math.max(0, val) / maxVal) * plotH;

  const svg = svgEl("svg", {
    class: "spread-chart-svg",
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": "90-day daily 2-hour BESS spread comparison between DE-LU and FR in EUR per MWh",
  });

  // Horizontal gridlines & Y-axis labels
  for (let i = 0; i <= 4; i += 1) {
    const v = (maxVal / 4) * i;
    const y = yFor(v).toFixed(1);
    svg.append(
      svgEl("line", {
        class: i === 0 ? "svg-axis-line" : "svg-gridline",
        x1: padL,
        y1: y,
        x2: W - padR,
        y2: y,
      }),
      svgEl("text", { class: "svg-axis-label", x: 4, y: (Number(y) + 3).toFixed(1) }, `${Math.round(v)}`)
    );
  }

  // Negative-price hours subtle bars along baseline for active bidding zone
  const negSeries = activeZone === "FR" ? frByDate : deByDate;
  const barW = Math.max(2, plotW / dates.length - 1);
  for (let i = 0; i < dates.length; i += 1) {
    const row = negSeries.get(dates[i]);
    const negH = row && typeof row.negative_hours === "number" ? row.negative_hours : 0;
    if (negH > 0) {
      const bh = Math.min(plotH * 0.45, Math.max(4, (negH / 12) * plotH * 0.45));
      svg.append(
        svgEl("rect", {
          class: "svg-bar-neg",
          x: (xFor(i) - barW / 2).toFixed(1),
          y: (padT + plotH - bh).toFixed(1),
          width: barW.toFixed(1),
          height: bh.toFixed(1),
        })
      );
    }
  }

  const buildPolyline = (mapObj, cls) => {
    const pts = [];
    for (let i = 0; i < dates.length; i += 1) {
      const row = mapObj.get(dates[i]);
      if (row && typeof row.spread_2h_eur_mwh === "number") {
        pts.push(`${xFor(i).toFixed(1)},${yFor(row.spread_2h_eur_mwh).toFixed(1)}`);
      }
    }
    if (pts.length >= 2) {
      svg.append(svgEl("polyline", { class: cls, points: pts.join(" ") }));
    }
  };

  buildPolyline(frByDate, "svg-line-fr");
  buildPolyline(deByDate, "svg-line-de");

  // X-axis date ticks (start, mid, end)
  const tickIndices = [0, Math.floor(dates.length / 2), dates.length - 1];
  for (const idx of tickIndices) {
    const anchor = idx === 0 ? "start" : idx === dates.length - 1 ? "end" : "middle";
    svg.append(
      svgEl(
        "text",
        {
          class: "svg-axis-label",
          x: xFor(idx).toFixed(1),
          y: H - 6,
          "text-anchor": anchor,
        },
        dates[idx]
      )
    );
  }

  const card = el("div", { class: "spread-chart-card" });
  const head = el("div", { class: "spread-chart-header" });
  head.append(
    el("p", { class: "spread-chart-title" }, "90-Day Daily 2h BESS Spread (EUR/MWh, 15-min UTC)")
  );

  const legend = el("div", { class: "spread-chart-legend" });
  const addLeg = (cls, text) => {
    const item = el("span", { class: "spread-legend-item" });
    item.append(
      el("span", { class: `spread-legend-swatch ${cls}`, "aria-hidden": "true" }),
      document.createTextNode(text)
    );
    legend.append(item);
  };
  addLeg("is-de", "DE-LU 2h spread");
  addLeg("is-fr", "FR 2h spread");
  addLeg("is-neg", `${activeZone} neg. price hrs`);
  head.append(legend);

  card.append(head, svg);
  return card;
}

function renderResultCount() {
  const countEl = document.getElementById("result-count");
  if (countEl) {
    countEl.textContent = `${state.filtered.length} / ${state.nodes.length} node${state.nodes.length === 1 ? "" : "s"}`;
  }
}

function renderNodeList() {
  const listEl = document.getElementById("node-list");
  renderResultCount();
  if (!listEl) {
    return;
  }

  const items = state.filtered.map((node) => {
    const li = el("li", { class: "node-list-item" });
    const isSelected = node.node_id === state.selectedNodeId;
    const btn = el("button", {
      type: "button",
      class: isSelected ? "node-row-btn is-selected" : "node-row-btn",
    });

    const sp = node.storage_pipeline || {};
    const hc = node.hosting_capacity;
    const top = el("div", { class: "node-row-top" });
    top.append(
      el("span", { class: "node-row-name" }, node.node_name || node.node_id),
      el("span", { class: "node-row-date" }, node.bidding_zone)
    );

    const subText = hc
      ? `${node.node_id} · ${node.region_name} · ${formatMw(hc.queue_s3renr_mw)} queue`
      : `${node.node_id} · ${node.region_name} · ${formatMw(sp.planned_bess_mw)} planned`;
    const sub = el("div", { class: "node-row-sub" }, subText);

    // Max-2-tag budget per list row
    const badges = el("div", { class: "badge-row" });
    badges.append(buildTierBadge(sp.congestion_tier));
    const totalBess = getNodeTotalBessMw(node);
    if (totalBess > 0) {
      badges.append(el("span", { class: "badge" }, `${formatMw(totalBess)} BESS`));
    } else if (hc) {
      badges.append(el("span", { class: "badge" }, `${formatMw(hc.remaining_available_mw)} open`));
    }

    btn.append(top, sub, badges);
    btn.addEventListener("click", () => {
      state.selectedNodeId = node.node_id;
      renderAllViews();
    });
    li.append(btn);
    return li;
  });

  listEl.replaceChildren(...items);
}

function renderNodeDetail() {
  const container = document.getElementById("node-detail");
  if (!container) {
    return;
  }
  const selected =
    state.filtered.find((n) => n.node_id === state.selectedNodeId) || state.filtered[0] || null;

  if (!selected) {
    container.replaceChildren(
      el("p", { class: "detail-empty" }, "No grid node matches your current filters.")
    );
    return;
  }

  state.selectedNodeId = selected.node_id;
  const hc = selected.hosting_capacity;
  const sp = selected.storage_pipeline || {};
  const mkt = selected.market_signals_90d || {};
  const deltas = selected.observed_deltas || {};
  const assets = selected.top_bess_assets || [];
  const coords = selected.coordinates || {};

  // Header
  const header = el("div", { class: "detail-header" });
  const headerLeft = el("div");
  const metaParts = [
    selected.node_id,
    `${selected.region_name} (${selected.country})`,
    selected.operator_name,
    selected.voltage_kv ? `${formatNum(selected.voltage_kv, 0)} kV` : selected.grid_level,
  ];
  headerLeft.append(
    el("h3", { class: "detail-title" }, selected.node_name || selected.node_id),
    el("p", { class: "detail-meta-line" }, metaParts.join(" · "))
  );
  const badgeRow = el("div", { class: "badge-row" });
  badgeRow.append(
    buildTierBadge(sp.congestion_tier),
    el("span", { class: "badge badge-brand" }, selected.bidding_zone),
    el("span", { class: "badge" }, PRECISION_LABELS[coords.precision] || coords.precision || "UNKNOWN")
  );
  headerLeft.append(badgeRow);
  header.append(headerLeft);

  const safeUrl = getPrimarySourceUrl(selected);
  if (safeUrl) {
    header.append(
      el(
        "a",
        {
          href: safeUrl,
          target: "_blank",
          rel: "noopener noreferrer",
          class: "btn-primary",
        },
        selected.country === "FR" ? "Caparéseau source →" : "MaStR source →"
      )
    );
  }

  // 4-tile KPI grid
  const statsGrid = el("div", {
    class: "node-stats-grid",
    role: "region",
    "aria-label": "Key node telemetry metrics",
  });
  const makeTile = (label, value, sub, extraCls = "") => {
    const tile = el("div", { class: "stat-tile" });
    tile.append(
      el("span", { class: "stat-tile-label" }, label),
      el("span", { class: extraCls ? `stat-tile-value ${extraCls}` : "stat-tile-value" }, value),
      el("span", { class: "stat-tile-sub" }, sub)
    );
    return tile;
  };

  const headroomTile = hc
    ? makeTile(
        "Open Headroom",
        formatMw(hc.remaining_available_mw),
        `Queue ${formatMw(hc.queue_s3renr_mw)} · Fill ${formatNum(hc.fill_rate_pct, 0)}%`,
        hc.remaining_available_mw <= 0 ? "is-danger" : "is-ok"
      )
    : makeTile("DSO Headroom", "null", "German DSOs lack unified headroom API", "is-status");

  const bessTile = makeTile(
    "Utility BESS (>= 1 MW)",
    formatMw(getNodeTotalBessMw(selected)),
    `${formatMw(sp.operating_bess_mw)} op. (${sp.operating_bess_count || 0}) · ${formatMw(sp.planned_bess_mw)} plan. (${sp.planned_bess_count || 0})`,
    "is-brand"
  );
  const spreadTile = makeTile(
    `90d 2h Spread (${selected.bidding_zone})`,
    formatEurMwh(mkt.mean_daily_2h_bess_spread_eur_mwh),
    `4h: ${formatEurMwh(mkt.mean_daily_4h_bess_spread_eur_mwh)}`
  );
  const negTile = makeTile(
    "Negative Prices (90d)",
    `${formatNum(mkt.negative_price_hours, 2)} h`,
    `${mkt.negative_price_intervals_count || 0} × 15-min · Min ${formatNum(mkt.min_price_eur_mwh, 2)} EUR`,
    (mkt.negative_price_hours || 0) >= 10 ? "is-warn" : ""
  );
  statsGrid.append(headroomTile, bessTile, spreadTile, negTile);

  const sections = [header, statsGrid];

  // CSP-safe inline SVG 90d spread chart
  const spreadChart = buildSpreadSvgChart(selected.bidding_zone);
  if (spreadChart) {
    const chartSection = el("section", { class: "detail-section" });
    chartSection.append(
      el("h4", { class: "detail-section-heading" }, "Cross-Border 15-Min Wholesale Spread (SMARD)"),
      spreadChart
    );
    sections.push(chartSection);
  }

  // Capareseau S3REnR hosting capacity block (FR) or honest DE disclosure
  const capSection = el("section", { class: "detail-section" });
  capSection.append(
    el(
      "h4",
      { class: "detail-section-heading" },
      hc ? "Caparéseau S3REnR Substation Capacity" : "German DSO Granularity Disclosure"
    )
  );
  if (hc) {
    const card = el("div", { class: "signal-card" });
    const facts = el("dl", { class: "detail-facts" });
    const pairs = [
      ["S3REnR Zone", hc.s3renr_zone || "—"],
      ["Reserved / Allocatable", `${formatMw(hc.reserved_capacity_mw)} / ${formatMw(hc.remaining_allocatable_mw)}`],
      [
        "Quote-Part / Updated",
        `${hc.quote_part_keur_mw !== null ? `${formatNum(hc.quote_part_keur_mw, 2)} kEUR/MW` : "—"} · ${hc.capareseau_updated_date || "—"}`,
      ],
    ];
    for (const [k, v] of pairs) {
      const cell = el("div", { class: "fact-cell" });
      cell.append(el("dt", {}, k), el("dd", {}, v));
      facts.append(cell);
    }
    card.append(facts);
    if (hc.planned_works_note) {
      card.append(el("p", { class: "signal-summary" }, `Planned grid works: ${hc.planned_works_note}`));
    }
    capSection.append(card);
  } else {
    const note = el("div", { class: "callout-rail" });
    note.append(
      el(
        "p",
        {},
        "Germany spans ~800–850 regional DSOs without a unified substation headroom API. GridCarta sets hosting_capacity to null rather than fabricating headroom, pairing verified MaStR corporate BESS clusters (>= 1 MW) with 15-minute DE-LU market spreads."
      )
    );
    capSection.append(note);
  }
  sections.push(capSection);

  // Utility-Scale Corporate BESS Assets Table (>= 1 MW)
  if (assets.length > 0) {
    const assetsSection = el("section", { class: "detail-section" });
    assetsSection.append(
      el(
        "h4",
        { class: "detail-section-heading" },
        `Corporate Utility BESS Assets >= 1 MW (${assets.length} shown)`
      )
    );
    const wrap = el("div", { class: "table-wrap" });
    const table = el("table", { class: "assets-table" });
    const thead = el("thead");
    const htr = el("tr");
    for (const col of ["Asset", "Operator Entity", "Power", "Energy", "Status", "COD", "Source"]) {
      htr.append(el("th", {}, col));
    }
    thead.append(htr);
    const tbody = el("tbody");
    for (const a of assets) {
      const tr = el("tr");
      const statusTd = el("td");
      statusTd.append(
        a.status === "OPERATING"
          ? buildOkStatusBadge("OPERATING")
          : el("span", { class: "badge badge-warn" }, a.status || "PLANNED")
      );
      tr.append(
        el("td", {}, a.asset_name || a.asset_id),
        el("td", {}, a.operator_entity_name || "—"),
        el("td", { class: "mono-cell" }, formatMw(a.power_mw)),
        el("td", { class: "mono-cell" }, typeof a.energy_mwh === "number" ? `${formatNum(a.energy_mwh, 1)} MWh` : "—"),
        statusTd,
        el("td", { class: "mono-cell" }, a.commissioning_date || "—"),
        el("td", { class: "mono-cell" }, a.source_system || "—")
      );
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    assetsSection.append(wrap);
    sections.push(assetsSection);
  }

  // Observed Deltas
  const deltaSection = el("section", { class: "detail-section" });
  deltaSection.append(
    el(
      "h4",
      { class: "detail-section-heading" },
      `Observed Daily Deltas (${deltas.days_tracked || 1} day${(deltas.days_tracked || 1) === 1 ? "" : "s"} tracked)`
    )
  );
  const events = Array.isArray(deltas.recent_events) ? deltas.recent_events : [];
  if (events.length > 0) {
    const ol = el("ol", { class: "node-timeline" });
    for (const ev of events.slice(0, 6)) {
      const li = el("li", { class: "timeline-item is-type-queue" });
      li.append(el("span", { class: "timeline-marker", "aria-hidden": "true" }));
      const head = el("div", { class: "timeline-item-head" });
      head.append(
        el("span", { class: "timeline-date" }, ev.detected_date_utc || "—"),
        el("span", { class: "badge badge-brand" }, ev.event_type || "DELTA")
      );
      li.append(head);
      if (ev.summary) {
        li.append(el("p", { class: "timeline-title" }, ev.summary));
      }
      ol.append(li);
    }
    deltaSection.append(ol);
  } else {
    const card = el("div", { class: "signal-card" });
    card.append(
      el(
        "p",
        { class: "signal-summary" },
        `Baseline archival snapshot captured on ${(deltas.first_snapshot_utc || "").slice(0, 10) || "2026-12-18"}. Subsequent daily Caparéseau and weekly MaStR diffs append chronologically here.`
      )
    );
    deltaSection.append(card);
  }
  sections.push(deltaSection);

  // Provenance Drawer
  const drawer = el("details", { class: "detail-drawer" });
  drawer.append(el("summary", { class: "detail-drawer-toggle" }, "View upstream provenance & licenses"));
  const drawerBody = el("div", { class: "detail-drawer-body" });
  const provSources = (selected.provenance && selected.provenance.sources) || [];
  const provList = el("div", { class: "signal-list" });
  for (const src of provSources) {
    const sc = el("div", { class: "signal-card" });
    const top = el("div", { class: "signal-card-top" });
    top.append(
      el("span", { class: "badge badge-brand" }, src.license || "Public"),
      el("span", { class: "mono-inline" }, src.publisher || src.source_id || "")
    );
    sc.append(top, el("p", { class: "signal-summary" }, src.dataset_name || src.source_id || ""));
    const link = sanitizeUpstreamUrl(src.source_url);
    if (link) {
      sc.append(
        el(
          "a",
          { href: link, target: "_blank", rel: "noopener noreferrer", class: "table-link" },
          "Official upstream endpoint →"
        )
      );
    }
    provList.append(sc);
  }
  drawerBody.append(provList);
  drawer.append(drawerBody);
  sections.push(drawer);

  container.replaceChildren(...sections);
}

/* === View 3: Multi-Node Screening Table & Formula-Safe CSV Export === */

function renderPortfolioTable() {
  const tbody = document.getElementById("portfolio-tbody");
  const summary = document.getElementById("portfolio-summary");
  const count = state.filtered.length;
  if (summary) {
    summary.textContent =
      count === state.nodes.length
        ? `${count} screened nodes (FR + DE)`
        : `${count} filtered nodes out of ${state.nodes.length}`;
  }
  if (!tbody) {
    return;
  }

  const rows = state.filtered.map((node) => {
    const tr = el("tr");
    const hc = node.hosting_capacity;
    const sp = node.storage_pipeline || {};
    const mkt = node.market_signals_90d || {};

    const nameTd = el("td");
    const nameBtn = el(
      "button",
      { type: "button", class: "table-name-btn" },
      `${node.node_name || node.node_id}`
    );
    nameBtn.addEventListener("click", () => {
      state.selectedNodeId = node.node_id;
      switchView("node");
    });
    nameTd.append(nameBtn);

    const zoneTd = el("td", { class: "mono-cell" }, `${node.country} · ${node.bidding_zone}`);
    const opTd = el("td", {}, node.operator_name || "—");

    const headroomTd = el("td");
    if (hc) {
      headroomTd.append(
        buildTierBadge(sp.congestion_tier),
        document.createTextNode(` ${formatMw(hc.remaining_available_mw)}`)
      );
    } else {
      headroomTd.append(buildTierBadge(sp.congestion_tier));
    }

    const queueTd = el("td", { class: "mono-cell" }, formatMw(getNodeQueueMw(node)));
    const bessTd = el(
      "td",
      { class: "mono-cell" },
      `${formatNum(sp.operating_bess_mw || 0, 1)} / ${formatNum(sp.planned_bess_mw || 0, 1)} MW`
    );
    const spreadTd = el(
      "td",
      { class: "mono-cell" },
      `${formatNum(mkt.mean_daily_2h_bess_spread_eur_mwh, 1)} EUR`
    );

    const srcTd = el("td");
    const safeUrl = getPrimarySourceUrl(node);
    if (safeUrl) {
      srcTd.append(
        el(
          "a",
          { href: safeUrl, target: "_blank", rel: "noopener noreferrer", class: "table-link" },
          node.country === "FR" ? "Caparéseau →" : "MaStR →"
        )
      );
    } else {
      srcTd.textContent = "—";
    }

    tr.append(nameTd, zoneTd, opTd, headroomTd, queueTd, bessTd, spreadTd, srcTd);
    return tr;
  });

  tbody.replaceChildren(...rows);
}

function downloadFilteredCsv() {
  const headers = [
    "node_id",
    "node_name",
    "country",
    "bidding_zone",
    "grid_level",
    "voltage_kv",
    "operator_name",
    "region_name",
    "lat",
    "lon",
    "coord_precision",
    "congestion_tier",
    "remaining_available_mw",
    "queue_s3renr_mw",
    "fill_rate_pct",
    "quote_part_keur_mw",
    "operating_bess_mw",
    "planned_bess_mw",
    "mean_daily_2h_bess_spread_eur_mwh",
    "mean_daily_4h_bess_spread_eur_mwh",
    "negative_price_hours_90d",
    "primary_source_url",
  ];
  const lines = [headers.join(",")];
  for (const node of state.filtered) {
    const hc = node.hosting_capacity || {};
    const sp = node.storage_pipeline || {};
    const mkt = node.market_signals_90d || {};
    const c = node.coordinates || {};
    const row = [
      node.node_id,
      node.node_name || "",
      node.country,
      node.bidding_zone,
      node.grid_level,
      node.voltage_kv ?? "",
      node.operator_name,
      node.region_name,
      c.lat ?? "",
      c.lon ?? "",
      c.precision || "",
      sp.congestion_tier || "",
      hc.remaining_available_mw ?? "",
      hc.queue_s3renr_mw ?? "",
      hc.fill_rate_pct ?? "",
      hc.quote_part_keur_mw ?? "",
      sp.operating_bess_mw ?? "",
      sp.planned_bess_mw ?? "",
      mkt.mean_daily_2h_bess_spread_eur_mwh ?? "",
      mkt.mean_daily_4h_bess_spread_eur_mwh ?? "",
      mkt.negative_price_hours ?? "",
      getPrimarySourceUrl(node) || "",
    ];
    lines.push(row.map(sanitizeCsvCell).join(","));
  }
  const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const objectUrl = URL.createObjectURL(blob);
  const link = el("a", { href: objectUrl, download: "gridcarta_fr_de_nodes.csv" });
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(objectUrl);
}

/* === View 4: API, Python & MCP Payload Preview === */

function buildDevPayload(node, format) {
  if (!node) {
    return "// No grid node selected.";
  }
  const hc = node.hosting_capacity;
  const sp = node.storage_pipeline || {};
  const mkt = node.market_signals_90d || {};

  if (format === "webhook") {
    return JSON.stringify(
      {
        event_id: `evt_grid_${node.node_id}_2026-12-18`,
        event_type: "grid.capacity.delta",
        delivered_at_utc: state.summary?.snapshot_utc || "2026-12-18T14:44:51Z",
        node: {
          node_id: node.node_id,
          node_name: node.node_name,
          country: node.country,
          bidding_zone: node.bidding_zone,
          operator_name: node.operator_name,
          region_name: node.region_name,
          coordinates: node.coordinates,
        },
        hosting_capacity: hc,
        storage_pipeline: sp,
        market_signals_90d: mkt,
        source_url: getPrimarySourceUrl(node),
        disclaimer: "Indicative telemetry only; binding quotes are issued by the competent TSO/DSO.",
      },
      null,
      2
    );
  }
  if (format === "python") {
    return [
      "import json, urllib.request",
      "",
      `url = "https://api.gridcarta.com/v1/nodes/${node.node_id}"`,
      'req = urllib.request.Request(url, headers={"X-API-Key": "gc_live_...", "Accept": "application/json"})',
      "with urllib.request.urlopen(req, timeout=15) as resp:",
      "    node = json.loads(resp.read().decode('utf-8'))",
      "",
      'print(node["node_id"], node["storage_pipeline"]["congestion_tier"])',
      'print("90d 2h spread (EUR/MWh):", node["market_signals_90d"]["mean_daily_2h_bess_spread_eur_mwh"])',
    ].join("\n");
  }
  if (format === "mcp") {
    return JSON.stringify(
      {
        mcp_tool_call: {
          name: "get_node_telemetry",
          arguments: {
            node_id: node.node_id,
            include_bess_assets: true,
            include_market_signals_90d: true,
          },
        },
        mcp_tool_response: {
          node_id: node.node_id,
          node_name: node.node_name,
          country: node.country,
          bidding_zone: node.bidding_zone,
          hosting_capacity: hc,
          storage_pipeline: sp,
          market_signals_90d: mkt,
          top_bess_assets: (node.top_bess_assets || []).slice(0, 3),
        },
      },
      null,
      2
    );
  }
  return JSON.stringify(node, null, 2);
}

function renderDevPanel() {
  const selected =
    state.filtered.find((n) => n.node_id === state.selectedNodeId) || state.filtered[0] || null;
  const titleEl = document.getElementById("dev-node-title");
  const outputEl = document.getElementById("dev-code-output");
  if (titleEl) {
    titleEl.textContent = selected
      ? `${selected.node_name || selected.node_id} · ${selected.node_id}`
      : "No node selected";
  }
  if (outputEl) {
    outputEl.textContent = buildDevPayload(selected, state.activeDevFormat);
  }
}

/* === Lazy Active-Tab Orchestration === */

function renderMissingBanner() {
  const banner = document.getElementById("missing-node-banner");
  if (!banner) {
    return;
  }
  const trimmed = state.query.trim();
  if (state.filtered.length > 0 || !trimmed) {
    banner.hidden = true;
    banner.replaceChildren();
    return;
  }
  banner.hidden = false;
  const body = el(
    "p",
    { class: "missing-banner-body" },
    `"${trimmed}" is not in these ${state.nodes.length} public sample nodes (full FR+DE archive covers 3,116 FR substations & 305 DE hubs).`
  );
  const actionBtn = el("button", { type: "button", class: "btn-primary" }, "Request full extract");
  actionBtn.addEventListener("click", () => {
    state.requestedTerm = trimmed;
    const target = document.getElementById("pilot-request-box");
    if (target) {
      target.scrollIntoView({ behavior: "smooth" });
    }
    const firstInput = document.getElementById("contact-first-name");
    if (firstInput) {
      firstInput.focus();
    }
  });
  banner.replaceChildren(body, actionBtn);
}

/**
 * Render strictly the currently active sandbox view so hidden tabs stay empty on initial crawl.
 */
function renderActiveView() {
  if (state.activeView === "map") {
    renderGridMap();
  } else if (state.activeView === "node") {
    renderNodeList();
    renderNodeDetail();
  } else if (state.activeView === "portfolio") {
    renderPortfolioTable();
  } else if (state.activeView === "dev") {
    renderDevPanel();
  }
}

function renderAllViews() {
  state.filtered = state.nodes.filter((node) => {
    if (!matchesQuickFilter(node, state.activeFilter)) {
      return false;
    }
    if (!matchesSearchQuery(node, state.query)) {
      return false;
    }
    if (state.activeLegendTier && classifyMapCategory(node) !== state.activeLegendTier) {
      return false;
    }
    return true;
  });

  if (
    state.filtered.length > 0 &&
    !state.filtered.some((node) => node.node_id === state.selectedNodeId)
  ) {
    state.selectedNodeId = state.filtered[0].node_id;
  }

  renderResultCount();
  renderMissingBanner();
  renderActiveView();
}

function switchView(viewName) {
  state.activeView = viewName;
  const views = ["map", "node", "portfolio", "dev"];
  for (const name of views) {
    const panel = document.getElementById(`panel-${name}`);
    const btn = document.getElementById(`tab-btn-${name}`);
    const isActive = name === viewName;
    if (panel) {
      panel.hidden = !isActive;
    }
    if (btn) {
      btn.classList.toggle("is-active", isActive);
      btn.setAttribute("aria-selected", String(isActive));
    }
  }
  if (state.nodes.length > 0) {
    renderActiveView();
  }
}

/* === Web3Forms / Mailto Pilot Inquiry Submission === */

function setFormFeedback(message, isError = false) {
  const feedbackEl = document.getElementById("copy-feedback");
  if (!feedbackEl) {
    return;
  }
  feedbackEl.textContent = message;
  feedbackEl.classList.toggle("is-error", isError);
}

function collectContactLead() {
  const val = (id) => {
    const node = document.getElementById(id);
    return node ? node.value.trim() : "";
  };
  return {
    firstName: val("contact-first-name"),
    lastName: val("contact-last-name"),
    company: val("contact-company"),
    email: val("contact-email"),
    role: val("contact-role"),
    need: val("contact-need"),
  };
}

function buildRequestText(lead) {
  const ctx = state.urlContext || readUrlContext();
  const lines = [
    "Hello GridCarta team,",
    "",
    "Pilot / API inquiry from gridcarta.com:",
    "",
    `Contact: ${[lead.firstName, lead.lastName].filter(Boolean).join(" ")}`,
    `Company: ${lead.company}`,
    `Email: ${lead.email}`,
    `Role: ${lead.role}`,
    `Primary need: ${lead.need}`,
  ];
  if (state.requestedTerm) {
    lines.push(`Searched node / region: ${state.requestedTerm}`);
  }
  lines.push(`Source page: ${ctx.sourcePage || "/"}`);
  lines.push(`Referrer: ${ctx.referrerHost || "direct"}`);
  if (ctx.utmSource) {
    lines.push(`utm_source: ${ctx.utmSource}`);
  }
  if (ctx.utmMedium) {
    lines.push(`utm_medium: ${ctx.utmMedium}`);
  }
  if (ctx.utmCampaign) {
    lines.push(`utm_campaign: ${ctx.utmCampaign}`);
  }
  return lines.join("\n");
}

async function handleContactSubmit(event) {
  event.preventDefault();
  const botcheck = document.getElementById("contact-botcheck");
  if (botcheck && botcheck.checked) {
    return;
  }

  const lead = collectContactLead();
  if (!lead.firstName || !lead.lastName || !lead.company || !lead.email) {
    setFormFeedback("Please fill in your first name, last name, company, and work email.", true);
    return;
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(lead.email)) {
    setFormFeedback("Please enter a valid work email address.", true);
    return;
  }

  const submitBtn = document.getElementById("send-request-btn");
  const subject = `GridCarta — Pilot Inquiry (${lead.role} · ${lead.company})`;

  if (WEB3FORMS_ACCESS_KEY) {
    const prevLabel = submitBtn ? submitBtn.textContent : "";
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Sending…";
    }
    setFormFeedback("");
    try {
      const ctx = state.urlContext || readUrlContext();
      const response = await fetch(WEB3FORMS_ENDPOINT, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({
          access_key: WEB3FORMS_ACCESS_KEY,
          subject,
          from_name: "GridCarta — FR+DE Grid Telemetry",
          replyto: lead.email,
          first_name: lead.firstName,
          last_name: lead.lastName,
          company: lead.company,
          email: lead.email,
          role: lead.role,
          primary_need: lead.need,
          searched_term: state.requestedTerm || "Not specified",
          source_page: ctx.sourcePage || "/",
          utm_source: ctx.utmSource || "",
          utm_medium: ctx.utmMedium || "",
          utm_campaign: ctx.utmCampaign || "",
          referrer_host: ctx.referrerHost || "direct",
        }),
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.message || `HTTP ${response.status}`);
      }
      const formEl = document.getElementById("contact-form");
      if (formEl) {
        formEl.reset();
      }
      state.requestedTerm = "";
      setFormFeedback("Thank you — your pilot inquiry has been received.");
    } catch {
      setFormFeedback("Direct submission unavailable — opening your email client instead.", true);
      const body = encodeURIComponent(buildRequestText(lead));
      window.location.href = `mailto:${CONTACT_EMAIL}?subject=${encodeURIComponent(subject)}&body=${body}`;
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = prevLabel;
      }
    }
    return;
  }

  // Fallback until GridCarta's Web3Forms key is configured
  const body = encodeURIComponent(buildRequestText(lead));
  setFormFeedback(`Opening email draft to ${CONTACT_EMAIL}…`);
  window.location.href = `mailto:${CONTACT_EMAIL}?subject=${encodeURIComponent(subject)}&body=${body}`;
}

async function copyTextToClipboard(text, buttonEl) {
  try {
    await navigator.clipboard.writeText(text);
    const prev = buttonEl.textContent;
    buttonEl.textContent = "Copied";
    window.setTimeout(() => {
      buttonEl.textContent = prev;
    }, 1800);
  } catch {
    setFormFeedback(`Copy unavailable — email ${CONTACT_EMAIL}.`, true);
  }
}

/* === Event Wiring === */

function wireMapInteractions() {
  const svg = document.getElementById("grid-map-svg");
  const zoomInBtn = document.getElementById("map-zoom-in");
  const zoomOutBtn = document.getElementById("map-zoom-out");
  const resetBtn = document.getElementById("map-reset-btn");

  if (zoomInBtn) {
    zoomInBtn.addEventListener("click", () => {
      state.mapZoom = Math.min(DEFAULT_MAP_VIEW.maxZoom, Math.floor(state.mapZoom + 0.45) + 1);
      state.mapUserZoomed = true;
      renderGridMap();
    });
  }
  if (zoomOutBtn) {
    zoomOutBtn.addEventListener("click", () => {
      state.mapZoom = Math.max(DEFAULT_MAP_VIEW.minZoom, Math.ceil(state.mapZoom - 0.45) - 1);
      state.mapUserZoomed = true;
      renderGridMap();
    });
  }
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      resetMapView();
      renderGridMap();
    });
  }
  if (!svg) {
    return;
  }

  svg.addEventListener(
    "wheel",
    (event) => {
      event.preventDefault();
      const nextZoom =
        event.deltaY < 0
          ? Math.min(DEFAULT_MAP_VIEW.maxZoom, Math.floor(state.mapZoom + 0.45) + 1)
          : Math.max(DEFAULT_MAP_VIEW.minZoom, Math.ceil(state.mapZoom - 0.45) - 1);
      if (nextZoom !== state.mapZoom) {
        state.mapZoom = nextZoom;
        state.mapUserZoomed = true;
        renderGridMap();
      }
    },
    { passive: false }
  );

  let isDragging = false;
  let hasDragged = false;
  let startX = 0;
  let startY = 0;
  let startCenterPx = null;

  svg.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) {
      return;
    }
    isDragging = true;
    hasDragged = false;
    state.mapSuppressClick = false;
    startX = event.clientX;
    startY = event.clientY;
    startCenterPx = latLonToWorldPx(state.mapCenterLat, state.mapCenterLon, state.mapZoom);
  });

  window.addEventListener("pointermove", (event) => {
    if (!isDragging || !startCenterPx) {
      return;
    }
    const dx = event.clientX - startX;
    const dy = event.clientY - startY;
    if (!hasDragged && Math.hypot(dx, dy) <= 4) {
      return;
    }
    if (!hasDragged) {
      hasDragged = true;
      state.mapSuppressClick = true;
      state.mapUserZoomed = true;
      svg.classList.add("is-dragging");
    }
    const next = worldPxToLatLon(startCenterPx.x - dx, startCenterPx.y - dy, state.mapZoom);
    state.mapCenterLat = next.lat;
    state.mapCenterLon = next.lon;
    clampMapCenter();
    renderGridMap();
  });

  const endDrag = () => {
    if (!isDragging) {
      return;
    }
    isDragging = false;
    hasDragged = false;
    startCenterPx = null;
    svg.classList.remove("is-dragging");
    window.setTimeout(() => {
      state.mapSuppressClick = false;
    }, 0);
  };
  window.addEventListener("pointerup", endDrag);
  window.addEventListener("pointercancel", endDrag);
  window.addEventListener("resize", () => {
    if (state.activeView === "map") {
      renderGridMap();
    }
  });
}

function wireEventListeners() {
  const searchInput = document.getElementById("search-input");
  if (searchInput) {
    searchInput.addEventListener("input", (event) => {
      state.query = event.target.value;
      renderAllViews();
      if (state.filtered.length === 1) {
        focusMapOnNode(state.filtered[0], 8.5);
        if (state.activeView === "map") {
          renderGridMap();
        }
      } else if (!state.query.trim()) {
        resetMapView();
        if (state.activeView === "map") {
          renderGridMap();
        }
      }
    });
  }

  const clearBtn = document.getElementById("clear-search-btn");
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      state.query = "";
      state.activeFilter = "ALL";
      state.activeLegendTier = null;
      if (searchInput) {
        searchInput.value = "";
      }
      document.querySelectorAll(".filter-chip").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.filter === "ALL");
      });
      resetMapView();
      renderAllViews();
    });
  }

  document.querySelectorAll(".filter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.activeFilter = chip.dataset.filter || "ALL";
      state.activeLegendTier = null;
      document.querySelectorAll(".filter-chip").forEach((btn) => {
        btn.classList.toggle("is-active", btn === chip);
      });
      renderAllViews();
    });
  });

  document.querySelectorAll(".legend-item[data-legend-tier]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tier = btn.dataset.legendTier || "";
      if (!ALLOWED_LEGEND_TIERS.has(tier)) {
        return;
      }
      state.activeLegendTier = state.activeLegendTier === tier ? null : tier;
      renderAllViews();
    });
  });

  const presetsContainer = document.getElementById("preset-buttons");
  if (presetsContainer) {
    PRESET_QUERIES.forEach((preset, idx) => {
      if (idx > 0) {
        presetsContainer.append(el("span", { class: "preset-sep", "aria-hidden": "true" }, "·"));
      }
      const btn = el("button", { type: "button", class: "preset-link" }, preset.label);
      btn.addEventListener("click", () => {
        state.query = preset.query;
        state.activeFilter = "ALL";
        state.activeLegendTier = null;
        if (searchInput) {
          searchInput.value = preset.query;
        }
        document.querySelectorAll(".filter-chip").forEach((chip) => {
          chip.classList.toggle("is-active", chip.dataset.filter === "ALL");
        });
        renderAllViews();
        if (state.filtered.length === 1) {
          focusMapOnNode(state.filtered[0], 8.5);
          if (state.activeView === "map") {
            renderGridMap();
          }
        }
      });
      presetsContainer.append(btn);
    });
  }

  wireMapInteractions();

  document.querySelectorAll(".tab-btn").forEach((tab) => {
    tab.addEventListener("click", () => {
      switchView(tab.dataset.view || "map");
    });
  });

  document.querySelectorAll(".subtab-btn").forEach((subtab) => {
    subtab.addEventListener("click", () => {
      state.activeDevFormat = subtab.dataset.devFormat || "webhook";
      document.querySelectorAll(".subtab-btn").forEach((btn) => {
        btn.classList.toggle("is-active", btn === subtab);
      });
      renderDevPanel();
    });
  });

  const exportBtn = document.getElementById("export-csv-btn");
  if (exportBtn) {
    exportBtn.addEventListener("click", downloadFilteredCsv);
  }

  const copyBtn = document.getElementById("copy-dev-btn");
  if (copyBtn) {
    copyBtn.addEventListener("click", (event) => {
      const out = document.getElementById("dev-code-output");
      copyTextToClipboard(out ? out.textContent || "" : "", event.currentTarget);
    });
  }

  const contactForm = document.getElementById("contact-form");
  if (contactForm) {
    contactForm.addEventListener("submit", handleContactSubmit);
  }
}

async function init() {
  const footerYearEl = document.getElementById("footer-year");
  if (footerYearEl) {
    footerYearEl.textContent = String(new Date().getFullYear());
  }
  state.urlContext = readUrlContext();
  applyUrlContextToForm(state.urlContext);
  wireEventListeners();
  applyUrlContextToSandbox(state.urlContext);

  try {
    const response = await fetch(DATA_URL, { cache: "no-store" });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const bundle = await response.json();
    state.bundle = bundle;
    state.summary = bundle.summary || null;
    state.marketSignals = bundle.market_signals_90d || {};
    state.dailySpreads = bundle.daily_spreads_90d || {};
    state.nodes = Array.isArray(bundle.nodes) ? bundle.nodes : [];
    state.selectedNodeId = state.nodes[0] ? state.nodes[0].node_id : null;
    state.heroNodes = selectHeroNodes();
    state.heroIndex = 0;
    renderHeroProof(state.heroNodes[0] || null);
    startHeroRotation();
    initNodeOverview();
    renderAllViews();
    if (state.activeView === "map") {
      if (state.query && state.filtered.length === 1) {
        focusMapOnNode(state.filtered[0], 8.5);
      }
      window.requestAnimationFrame(renderGridMap);
    }
  } catch {
    const errorBanner = document.getElementById("load-error-banner");
    if (errorBanner) {
      errorBanner.hidden = false;
      errorBanner.textContent =
        "Unable to load ./data/sample_grid_v0.json. Serve the sandbox via a local HTTP server.";
    }
  }
}

document.addEventListener("DOMContentLoaded", init);
