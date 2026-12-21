/**
 * GridCarta V0 Storefront — Pure Vanilla ES Module (Navy & Silver).
 *
 * Security & architecture invariants:
 * - Zero unsafe DOM sinks (strictly createElement / createElementNS / textContent / replaceChildren).
 * - Strict allow-list validation on every upstream portal URL (sanitizeUpstreamUrl).
 * - CSV formula-injection neutralization before client-side file download (sanitizeCsvCell).
 * - Cookieless in-memory state (zero cookies, zero localStorage, zero sessionStorage).
 * - Zero external network calls on initial render (only local ./data/*.json).
 */

const CONTACT_EMAIL = "contact@gridcarta.com";
const WEB3FORMS_ENDPOINT = "https://api.web3forms.com/submit";
const WEB3FORMS_ACCESS_KEY = "";
const DATA_URL = "./data/sample_grid_v0.json";
const HEATMAP_URL = "./data/market_heatmap_v0.json";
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
]);

/**
 * Validate an upstream provenance URL against the strict HTTPS allow-list.
 * Returns null if the protocol or host is not explicitly permitted.
 */
function sanitizeUpstreamUrl(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) {
    return null;
  }
  try {
    const parsed = new URL(rawUrl.trim());
    if (parsed.protocol !== "https:") {
      return null;
    }
    if (!ALLOWED_UPSTREAM_HOSTS.has(parsed.hostname.toLowerCase())) {
      return null;
    }
    return parsed.href;
  } catch {
    return null;
  }
}

/**
 * Neutralize spreadsheet formula injection (OWASP CSV injection) and quote cleanly.
 */
function sanitizeCsvCell(value) {
  if (value === null || value === undefined) {
    return '""';
  }
  let text = String(value).replace(/\r\n|\r|\n/g, " ");
  if (/^[=+\-@\t]/.test(text)) {
    text = "'" + text;
  }
  return '"' + text.replace(/"/g, '""') + '"';
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

function svgEl(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
  }
  if (text !== undefined && text !== null) {
    node.textContent = String(text);
  }
  return node;
}

function fmtNum(val, digits = 1) {
  if (typeof val !== "number" || !Number.isFinite(val)) {
    return "—";
  }
  return val.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

function fmtInt(val) {
  if (typeof val !== "number" || !Number.isFinite(val)) {
    return "—";
  }
  return Math.round(val).toLocaleString("en-US");
}

/* ============================================================================
 * 1. BORDERLESS EUROPEAN HEX-GRID WITH HONEYCOMB-EDGE PULSES (CLS = 0)
 * ============================================================================ */

const HEXES = [
  { c: 6, r: 0, code: "NO", kind: "eu" },
  { c: 7, r: 0, code: "SE", kind: "eu" },
  { c: 2, r: 1, code: "UK", kind: "eu" },
  { c: 6, r: 1, code: "DK", kind: "eu" },
  { c: 7, r: 1, code: "SE", kind: "eu" },
  { c: 1, r: 2, code: "IE", kind: "eu" },
  { c: 2, r: 2, code: "UK", kind: "eu" },
  { c: 3, r: 2, code: "UK", kind: "eu" },
  { c: 5, r: 2, code: "NL", kind: "eu" },
  { c: 8, r: 2, code: "PL", kind: "eu" },
  { c: 4, r: 3, code: "BE", kind: "eu" },
  { c: 8, r: 3, code: "PL", kind: "eu" },
  { c: 9, r: 3, code: "PL", kind: "eu" },
  { c: 7, r: 4, code: "CZ", kind: "eu" },
  { c: 8, r: 4, code: "SK", kind: "eu" },
  { c: 7, r: 5, code: "AT", kind: "eu" },
  { c: 8, r: 5, code: "HU", kind: "eu" },
  { c: 5, r: 6, code: "CH", kind: "eu" },
  { c: 6, r: 6, code: "IT", kind: "eu" },
  { c: 7, r: 6, code: "SI", kind: "eu" },
  { c: 1, r: 7, code: "ES", kind: "eu" },
  { c: 6, r: 7, code: "IT", kind: "eu" },
  { c: 0, r: 8, code: "PT", kind: "eu" },
  { c: 1, r: 8, code: "ES", kind: "eu" },
  { c: 2, r: 8, code: "ES", kind: "eu" },
  { c: 6, r: 8, code: "IT", kind: "eu" },

  { c: 6, r: 2, code: "SH", name: "Schleswig-Holstein", country: "DE", kind: "de-op", stat: "312.8 MW BESS (198 MW operating)", spread: "156.6 €/MWh 2h" },
  { c: 7, r: 2, code: "MV", name: "Mecklenburg-VP", country: "DE", kind: "de-plan", stat: "482.1 MW BESS pipeline (Rostock)", spread: "156.6 €/MWh 2h" },
  { c: 5, r: 3, code: "NI", name: "Niedersachsen", country: "DE", kind: "de-op", stat: "140.5 MW BESS · +7.5 MW added Dec 20", spread: "156.6 €/MWh 2h" },
  { c: 6, r: 3, code: "BB", name: "Brandenburg", country: "DE", kind: "de-plan", stat: "2,218.5 MW BESS in Spree-Neiße", spread: "156.6 €/MWh 2h" },
  { c: 7, r: 3, code: "SN", name: "Sachsen", country: "DE", kind: "de-plan", stat: "2,539 MW BESS (Görlitz + Leipzig)", spread: "156.6 €/MWh 2h" },
  { c: 5, r: 4, code: "NW", name: "NRW / Rheinland-Pfalz", country: "DE", kind: "de-plan", stat: "Hamm 770 MW · Spangdahlem 15.0 MW op", spread: "156.6 €/MWh 2h" },
  { c: 6, r: 4, code: "ST", name: "Sachsen-Anhalt", country: "DE", kind: "de-op", stat: "Saalekreis 268.1 MW operating BESS", spread: "156.6 €/MWh 2h" },
  { c: 5, r: 5, code: "BW", name: "Baden-Württemberg", country: "DE", kind: "de-plan", stat: "B400 Philippsburg +79.0 MW new Dec 20", spread: "156.6 €/MWh 2h" },
  { c: 6, r: 5, code: "BY", name: "Bayern", country: "DE", kind: "de-plan", stat: "Günzburg 498 MW · ACDC ZW8 → 20 MWh", spread: "156.6 €/MWh 2h" },

  { c: 1, r: 4, code: "BR", name: "Bretagne", country: "FR", kind: "fr-ok", stat: "NORD-EST-MORBIHAN · 307.0 MW free", spread: "161.1 €/MWh 2h" },
  { c: 2, r: 4, code: "NO", name: "Normandie", country: "FR", kind: "fr-cong", stat: "SANDOUVILLE congested · 210 MW queue", spread: "161.1 €/MWh 2h" },
  { c: 3, r: 4, code: "HF", name: "Hauts-de-France", country: "FR", kind: "fr-ok", stat: "184.0 MW S3REnR headroom open", spread: "161.1 €/MWh 2h" },
  { c: 4, r: 4, code: "GE", name: "Grand-Est", country: "FR", kind: "fr-ok", stat: "215.0 MW open · 400 kV DE border tie", spread: "161.1 €/MWh 2h" },
  { c: 2, r: 5, code: "PL", name: "Pays de la Loire", country: "FR", kind: "fr-ok", stat: "240.0 MW S3REnR capacity allocatable", spread: "161.1 €/MWh 2h" },
  { c: 3, r: 5, code: "CV", name: "Centre-Val de Loire", country: "FR", kind: "fr-cong", stat: "CHER 1 saturated · 198.4 MW queue", spread: "161.1 €/MWh 2h" },
  { c: 4, r: 5, code: "BF", name: "Bourgogne-FC", country: "FR", kind: "fr-ok", stat: "168.0 MW S3REnR headroom available", spread: "161.1 €/MWh 2h" },
  { c: 2, r: 6, code: "NA", name: "Nouvelle-Aquitaine", country: "FR", kind: "fr-ok", stat: "LANDES DE GASCOGNE · 349.6 MW free", spread: "161.1 €/MWh 2h" },
  { c: 3, r: 6, code: "AR", name: "Auvergne-RA", country: "FR", kind: "fr-ok", stat: "HAUT LIMOUSIN · 259.1 MW free", spread: "161.1 €/MWh 2h" },
  { c: 2, r: 7, code: "OC", name: "Occitanie", country: "FR", kind: "fr-ok", stat: "PIEGE (LA) · 280.0 MW free (61.4 k€/MW)", spread: "161.1 €/MWh 2h" },
  { c: 3, r: 7, code: "PA", name: "PACA", country: "FR", kind: "fr-ok", stat: "FEUILLANE · 407.1 MW free (46.8 k€/MW)", spread: "161.1 €/MWh 2h" },
];

// Mathematically verified 17.5px honeycomb perimeter corridors (zero pixels ever cross text labels)
const HEX_EDGE_CORRIDORS = [
  {
    d: "M 51.2 120.2 L 66.3 111.5 L 81.5 120.2 L 96.6 111.5 L 111.8 120.2 L 126.9 111.5 L 142.1 120.2 L 157.2 111.5 L 172.4 120.2 L 187.6 111.5 L 202.7 120.2 L 217.9 111.5 L 233.0 120.2 L 248.2 111.5 L 263.3 120.2 L 278.5 111.5 L 278.5 94.0",
    col: "#93C5FD",
    cls: "hex-edge-a",
  },
  {
    d: "M 142.1 225.2 L 157.2 216.5 L 157.2 199.0 L 142.1 190.2 L 142.1 172.8 L 157.2 164.0 L 172.4 172.8 L 187.6 164.0 L 187.6 146.5 L 202.7 137.8 L 217.9 146.5 L 233.0 137.8 L 248.2 146.5",
    col: "#34D399",
    cls: "hex-edge-b",
  },
];

const HEX_SPOTLIGHT_CODES = ["BW", "PA", "BB", "NA", "NW", "BR"];
const HEX_R = 17.5;
const HEX_DX = Math.sqrt(3) * HEX_R;
const HEX_DY = 1.5 * HEX_R;
const HEX_OX = 36;
const HEX_OY = 24;

function hexCenter(h) {
  return [HEX_OX + h.c * HEX_DX + (h.r % 2 === 1 ? HEX_DX / 2 : 0), HEX_OY + h.r * HEX_DY];
}

function hexPts(cx, cy, r) {
  const pts = [];
  for (let i = 0; i < 6; i += 1) {
    const a = (Math.PI / 180) * (60 * i - 30);
    pts.push((cx + r * Math.cos(a)).toFixed(1) + "," + (cy + r * Math.sin(a)).toFixed(1));
  }
  return pts.join(" ");
}

function initHexGrid() {
  const svg = document.getElementById("hex-svg");
  const cap = document.getElementById("hex-caption");
  if (!svg || !cap) {
    return;
  }

  let selectedHex = HEXES.find((h) => h.code === "BW") || HEXES[0];
  let spotlightIdx = 0;
  let userPaused = false;
  const refs = new Map();

  svg.replaceChildren();
  const defs = svgEl("defs");
  const glow = svgEl("filter", { id: "edgeGlow", x: "-20%", y: "-20%", width: "140%", height: "140%" });
  glow.appendChild(svgEl("feGaussianBlur", { stdDeviation: "1.4", result: "blur" }));
  const merge = svgEl("feMerge");
  merge.appendChild(svgEl("feMergeNode", { in: "blur" }));
  merge.appendChild(svgEl("feMergeNode", { in: "SourceGraphic" }));
  glow.appendChild(merge);
  defs.appendChild(glow);
  svg.appendChild(defs);

  const tileLayer = svgEl("g");
  const edgeFlowLayer = svgEl("g", { "pointer-events": "none" });
  const labelLayer = svgEl("g", { "pointer-events": "none" });
  const haloLayer = svgEl("g", { "pointer-events": "none" });

  const haloPoly = svgEl("polygon", {
    fill: "none",
    stroke: "#F8FAFC",
    "stroke-width": "1.4",
    class: "hex-halo",
  });
  haloLayer.appendChild(haloPoly);

  function paintSelection() {
    for (const h of HEXES) {
      const ref = refs.get(h);
      if (!ref) {
        continue;
      }
      const isLive = h.kind !== "eu";
      const isSel = isLive && selectedHex === h;

      let fill = "rgba(18, 36, 62, 0.34)";
      let stroke = "rgba(148, 179, 218, 0.11)";
      let textCol = "rgba(120, 148, 184, 0.42)";

      if (h.kind === "fr-ok" || h.kind === "de-op") {
        fill = isSel ? "rgba(52, 211, 153, 0.32)" : "rgba(52, 211, 153, 0.13)";
        stroke = isSel ? "#F8FAFC" : "rgba(52, 211, 153, 0.58)";
        textCol = "#E2F8EE";
      } else if (h.kind === "de-plan") {
        fill = isSel ? "rgba(96, 165, 250, 0.34)" : "rgba(96, 165, 250, 0.15)";
        stroke = isSel ? "#F8FAFC" : "rgba(147, 197, 253, 0.65)";
        textCol = "#F8FAFC";
      } else if (h.kind === "fr-cong") {
        fill = isSel ? "rgba(251, 113, 133, 0.32)" : "rgba(251, 113, 133, 0.13)";
        stroke = isSel ? "#F8FAFC" : "rgba(251, 113, 133, 0.60)";
        textCol = "#FFE4E6";
      }

      ref.poly.setAttribute("fill", fill);
      ref.poly.setAttribute("stroke", stroke);
      ref.poly.setAttribute("stroke-width", isSel ? "1.9" : isLive ? "1.0" : "0.75");
      ref.label.setAttribute("fill", textCol);

      if (isSel) {
        haloPoly.setAttribute("points", hexPts(ref.cx, ref.cy, HEX_R + 1.8));
      }
    }

    cap.replaceChildren();
    const wrap = el("div", "cap-fade");
    const line1 = el("div", "hex-cap-line1");
    line1.append(
      el("span", "hex-cap-region", `${selectedHex.name} (${selectedHex.country})`),
      el("span", "hex-cap-sep", "·"),
      el("span", "hex-cap-spread", selectedHex.spread)
    );
    const line2 = el("div", "hex-cap-line2", selectedHex.stat);
    wrap.append(line1, line2);
    cap.appendChild(wrap);
  }

  for (const h of HEXES) {
    const [cx, cy] = hexCenter(h);
    const isLive = h.kind !== "eu";
    const delayMs = Math.round((h.c * 0.85 + h.r * 1.1) * 28 + (isLive ? 140 : 0));

    const g = svgEl("g", { class: "hex-tile" + (isLive ? " hex-hit" : "") });
    g.style.animationDelay = `${delayMs}ms`;

    const poly = svgEl("polygon", { points: hexPts(cx, cy, HEX_R - 1.3) });
    const label = svgEl(
      "text",
      {
        x: cx,
        y: cy + 3.5,
        "text-anchor": "middle",
        "font-size": isLive ? "9.5" : "8",
        "font-weight": isLive ? "600" : "400",
        class: "hex-tile",
      },
      h.code
    );
    label.style.animationDelay = `${delayMs}ms`;

    g.appendChild(poly);
    labelLayer.appendChild(label);

    if (isLive) {
      g.addEventListener("mouseenter", () => {
        userPaused = true;
        selectedHex = h;
        paintSelection();
      });
      g.addEventListener("click", () => {
        userPaused = true;
        selectedHex = h;
        paintSelection();
      });
    }

    tileLayer.appendChild(g);
    refs.set(h, { poly, label, cx, cy });
  }

  for (const corridor of HEX_EDGE_CORRIDORS) {
    edgeFlowLayer.appendChild(
      svgEl("path", {
        d: corridor.d,
        fill: "none",
        stroke: corridor.col,
        "stroke-opacity": "0.85",
        "stroke-width": "1.9",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
        filter: "url(#edgeGlow)",
        class: corridor.cls,
      })
    );
  }

  svg.append(tileLayer, edgeFlowLayer, labelLayer, haloLayer);
  svg.addEventListener("mouseleave", () => {
    userPaused = false;
  });

  paintSelection();

  const reducedMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reducedMotion) {
    window.setInterval(() => {
      if (userPaused) {
        return;
      }
      spotlightIdx = (spotlightIdx + 1) % HEX_SPOTLIGHT_CODES.length;
      const next = HEXES.find(
        (item) => item.code === HEX_SPOTLIGHT_CODES[spotlightIdx] && item.kind !== "eu"
      );
      if (next) {
        selectedHex = next;
        paintSelection();
      }
    }, 4200);
  }
}

/* ============================================================================
 * 2. USE CASE 03 CODE SWITCHER (PYTHON SDK / REST JSON / MCP)
 * ============================================================================ */

const CODE_SNIPPETS = {
  python: {
    code: `# gridcarta Python client
from gridcarta import GridCarta

gc = GridCarta(api_key="gc_live_...")
nodes = gc.nodes(country=["FR", "DE"], min_free_mw=100)
deltas = gc.registry_deltas(country="DE", since="2026-12-18")`,
    note: "Python SDK, REST API & MCP — Unified FR & DE contract",
  },
  rest: {
    code: `# Identical JSON contract across France & Germany
GET https://api.gridcarta.com/v1/nodes/DE-AGS-12071
{
  "node_name": "Spree-Neiße (Brandenburg)",
  "operating_bess_mw": 103.5,
  "planned_bess_mw": 2115.0,
  "mean_daily_2h_spread_eur_mwh": 156.6
}`,
    note: "Draft 2020-12 JSON Schema · OpenAPI 3.1 published",
  },
  mcp: {
    code: `// Read-only MCP tool for Claude, Gemini & internal agents
{
  "tool": "gridcarta.list_registry_deltas",
  "arguments": {
    "country": "DE",
    "since": "2026-12-18",
    "min_mw": 10
  }
}`,
    note: "Native Model Context Protocol tool definitions at /mcp/",
  },
};

function initCodeTabs() {
  const buttons = document.querySelectorAll("[data-code-tab]");
  const block = document.getElementById("uc3-code-block");
  const note = document.getElementById("uc3-code-note");
  const copyBtn = document.getElementById("copy-code-btn");
  if (!block || !buttons.length) {
    return;
  }

  let currentKey = "python";

  function selectTab(key) {
    currentKey = CODE_SNIPPETS[key] ? key : "python";
    const entry = CODE_SNIPPETS[currentKey];
    const codeEl = el("code", "", entry.code);
    block.replaceChildren(codeEl);
    if (note) {
      note.textContent = entry.note;
    }
    buttons.forEach((btn) => {
      const active = btn.dataset.codeTab === currentKey;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  buttons.forEach((btn) => {
    btn.addEventListener("click", () => selectTab(btn.dataset.codeTab || "python"));
  });

  if (copyBtn) {
    copyBtn.addEventListener("click", async () => {
      const text = CODE_SNIPPETS[currentKey].code;
      try {
        await navigator.clipboard.writeText(text);
        copyBtn.textContent = "Copied";
        window.setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1600);
      } catch {
        copyBtn.textContent = "Select text";
      }
    });
  }

  selectTab("python");
}

/* ============================================================================
 * 3. INTERACTIVE 12x24h SMARD WHOLESALE PRICE HEATMAP
 * ============================================================================ */

function heatmapColor(value, minVal, maxVal) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return "#0b172b";
  }
  const span = Math.max(1, maxVal - minVal);
  const t = Math.max(0, Math.min(1, (value - minVal) / span));
  // 5-stop Navy -> Cobalt -> Ice-Blue -> Silver-White -> Coral Peak
  const stops = [
    [0.0, [13, 39, 77]],
    [0.28, [29, 78, 216]],
    [0.56, [96, 165, 250]],
    [0.8, [203, 213, 225]],
    [1.0, [251, 113, 133]],
  ];
  for (let i = 0; i < stops.length - 1; i += 1) {
    const [t0, c0] = stops[i];
    const [t1, c1] = stops[i + 1];
    if (t >= t0 && t <= t1) {
      const u = (t - t0) / Math.max(0.0001, t1 - t0);
      const r = Math.round(c0[0] + (c1[0] - c0[0]) * u);
      const g = Math.round(c0[1] + (c1[1] - c0[1]) * u);
      const b = Math.round(c0[2] + (c1[2] - c0[2]) * u);
      return `rgb(${r}, ${g}, ${b})`;
    }
  }
  return "rgb(251, 113, 133)";
}

function initHeatmap(heatmapBundle, datasetBundle) {
  const svg = document.getElementById("heatmap-svg");
  const tabs = document.querySelectorAll("[data-hm-zone]");
  if (!svg || !heatmapBundle || !heatmapBundle.heatmaps) {
    return;
  }

  let activeZone = "FR";

  function renderZone(zone) {
    activeZone = zone;
    const hm = heatmapBundle.heatmaps[zone];
    if (!hm) {
      return;
    }
    const sig = datasetBundle?.market_signals_90d?.[zone];
    const minVal = typeof hm.min_cell_eur_mwh === "number" ? hm.min_cell_eur_mwh : 30;
    const maxVal = typeof hm.max_cell_eur_mwh === "number" ? hm.max_cell_eur_mwh : 240;

    tabs.forEach((btn) => {
      const act = btn.dataset.hmZone === zone;
      btn.classList.toggle("is-active", act);
      btn.setAttribute("aria-selected", act ? "true" : "false");
    });

    const minLabel = document.getElementById("hm-min-label");
    const maxLabel = document.getElementById("hm-max-label");
    if (minLabel) {
      minLabel.textContent = `${fmtNum(minVal, 1)} €/MWh (solar trough)`;
    }
    if (maxLabel) {
      maxLabel.textContent = `${fmtNum(maxVal, 1)} €/MWh (evening peak)`;
    }

    const setTxt = (id, value) => {
      const node = document.getElementById(id);
      if (node) {
        node.textContent = value;
      }
    };

    const spread2h = sig ? `${fmtNum(sig.mean_daily_2h_bess_spread_eur_mwh, 1)} €/MWh` : "—";
    const spread4h = sig ? `${fmtNum(sig.mean_daily_4h_bess_spread_eur_mwh, 1)} €/MWh` : "—";
    const negHours = sig ? `${fmtNum(sig.negative_price_hours, 1)} h` : "—";
    setTxt("hm-cell-label", `${zone} · Hover any hour cell`);
    setTxt("hm-cell-val", spread2h);
    setTxt("hm-cell-sub", "90d mean daily 2h BESS spread");
    setTxt("hm-stat-2h", spread2h);
    setTxt("hm-stat-4h", spread4h);
    setTxt("hm-stat-neg", negHours);
    setTxt("hm-stat-count", fmtInt(hm.intervals_count));
    setTxt(
      "hm-stat-span",
      hm.earliest_date && hm.latest_date
        ? `${hm.earliest_date.slice(0, 4)}–${hm.latest_date.slice(0, 4)}`
        : "2022–2026"
    );

    svg.replaceChildren();
    const padLeft = 40;
    const padTop = 24;
    const cellW = 26.5;
    const cellH = 20;
    const gap = 1.5;

    // Hour axis headers (00 .. 23 UTC)
    for (let h = 0; h < 24; h += 2) {
      const label = String(h).padStart(2, "0");
      svg.appendChild(
        svgEl(
          "text",
          {
            x: (padLeft + h * cellW + cellW * 0.5).toFixed(1),
            y: 14,
            "text-anchor": "middle",
            class: "hm-axis-label",
          },
          `${label}h`
        )
      );
    }

    const months = hm.months || [];
    const matrix = hm.matrix_eur_mwh || [];
    for (let m = 0; m < months.length; m += 1) {
      const y = padTop + m * cellH;
      svg.appendChild(
        svgEl(
          "text",
          {
            x: padLeft - 8,
            y: (y + cellH * 0.68).toFixed(1),
            "text-anchor": "end",
            class: "hm-axis-label",
          },
          months[m]
        )
      );

      const row = matrix[m] || [];
      for (let h = 0; h < 24; h += 1) {
        const val = row[h];
        const rect = svgEl("rect", {
          x: (padLeft + h * cellW).toFixed(1),
          y: y.toFixed(1),
          width: (cellW - gap).toFixed(1),
          height: (cellH - gap).toFixed(1),
          rx: "2",
          fill: heatmapColor(val, minVal, maxVal),
          class: "hm-cell",
        });
        const hrLabel = `${String(h).padStart(2, "0")}:00–${String(h).padStart(2, "0")}:59 UTC`;
        const showCell = () => {
          setTxt("hm-cell-label", `${zone} · ${months[m]} · ${hrLabel}`);
          setTxt("hm-cell-val", `${fmtNum(val, 1)} €/MWh`);
          setTxt("hm-cell-sub", "2022–2026 mean day-ahead price");
        };
        rect.addEventListener("mouseenter", showCell);
        rect.addEventListener("click", showCell);
        svg.appendChild(rect);
      }
    }
  }

  tabs.forEach((btn) => {
    btn.addEventListener("click", () => renderZone(btn.dataset.hmZone || "FR"));
  });

  renderZone(activeZone);
}

/* ============================================================================
 * 4. LIVE DATA HYDRATION + SAMPLE EXPLORER (renderActiveView)
 * ============================================================================ */

const state = {
  nodes: [],
  deltas: [],
  activeTab: "nodes",
  countryFilter: "ALL",
  searchQuery: "",
  selectedNode: null,
};

function classifyNodeStatus(node) {
  if (node.country === "FR") {
    const hc = node.hosting_capacity || {};
    const fill = typeof hc.fill_rate_pct === "number" ? hc.fill_rate_pct : 0;
    const avail = typeof hc.remaining_allocatable_mw === "number" ? hc.remaining_allocatable_mw : 0;
    if (fill >= 90 || avail <= 5) {
      return { label: "Congested", cls: "sig-cong", mw: avail };
    }
    return { label: "Available", cls: "sig-ok", mw: avail };
  }
  const sp = node.storage_pipeline || {};
  const op = typeof sp.operating_bess_mw === "number" ? sp.operating_bess_mw : 0;
  const plan = typeof sp.planned_bess_mw === "number" ? sp.planned_bess_mw : 0;
  if (op >= plan && op > 0) {
    return { label: "Operating", cls: "sig-ok", mw: op + plan };
  }
  return { label: "Planned wave", cls: "sig-plan", mw: op + plan };
}

function getFilteredNodes() {
  const q = state.searchQuery.trim().toLowerCase();
  const matched = state.nodes.filter((n) => {
    if (state.countryFilter !== "ALL" && n.country !== state.countryFilter) {
      return false;
    }
    if (!q) {
      return true;
    }
    const hay = [n.node_id, n.node_name, n.region_name, n.operator_name]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });

  // Sort high-signal sites first; when viewing ALL without a query, interleave FR & DE rows
  // so both French substations and German BESS districts appear immediately above the fold.
  const scoreNode = (n) => classifyNodeStatus(n).mw;
  if (state.countryFilter === "ALL" && !q) {
    const fr = matched.filter((n) => n.country === "FR").sort((a, b) => scoreNode(b) - scoreNode(a));
    const de = matched.filter((n) => n.country === "DE").sort((a, b) => scoreNode(b) - scoreNode(a));
    const interleaved = [];
    const maxLen = Math.max(fr.length, de.length);
    for (let i = 0; i < maxLen; i += 1) {
      if (i < fr.length) {
        interleaved.push(fr[i]);
      }
      if (i < de.length) {
        interleaved.push(de[i]);
      }
    }
    return interleaved;
  }

  return matched.sort((a, b) => scoreNode(b) - scoreNode(a));
}

function renderNodeInspector(node) {
  const box = document.getElementById("node-inspector");
  if (!box) {
    return;
  }
  box.replaceChildren();
  if (!node) {
    box.appendChild(el("div", "inspector-sub", "No nodes match the current filter."));
    return;
  }

  const st = classifyNodeStatus(node);
  const head = el("div", "inspector-head");
  const statusRow = el("div", "inspector-status");
  statusRow.append(el("span", st.cls, st.label), el("span", "cell-mono", node.node_id));
  head.append(
    statusRow,
    el("h3", "inspector-title", node.node_name),
    el(
      "div",
      "inspector-sub",
      `${node.region_name || node.country} · ${node.operator_name || "TSO/DSO"}${
        node.voltage_kv ? ` · ${Math.round(node.voltage_kv)} kV` : ""
      }`
    )
  );
  box.appendChild(head);

  const kv = el("div", "inspector-kv");
  const addRow = (label, value, cls) => {
    const r = el("div", "inspector-kv-row");
    r.appendChild(el("span", "", label));
    r.appendChild(el("span", cls || "", value));
    kv.appendChild(r);
  };

  if (node.country === "FR" && node.hosting_capacity) {
    const hc = node.hosting_capacity;
    addRow("S3REnR free headroom", `${fmtNum(hc.remaining_allocatable_mw, 1)} MW`, st.cls);
    addRow("Connection queue", `${fmtNum(hc.queue_s3renr_mw, 1)} MW`);
    addRow("Quote-part tariff", `${fmtNum(hc.quote_part_keur_mw, 1)} k€/MW`);
    addRow("Fill rate", `${fmtNum(hc.fill_rate_pct, 0)}%`);
  } else if (node.storage_pipeline) {
    const sp = node.storage_pipeline;
    addRow("Operating BESS (≥1 MW)", `${fmtNum(sp.operating_bess_mw, 1)} MW`, "sig-ok");
    addRow("Planned BESS queue", `${fmtNum(sp.planned_bess_mw, 1)} MW`, "sig-plan");
    addRow("Total tracked units", `${fmtInt((sp.operating_bess_count || 0) + (sp.planned_bess_count || 0))}`);
  }

  const ms = node.market_signals_90d || {};
  addRow("90d 2h capture spread", `${fmtNum(ms.mean_daily_2h_bess_spread_eur_mwh, 1)} €/MWh`);
  addRow("90d 4h capture spread", `${fmtNum(ms.mean_daily_4h_bess_spread_eur_mwh, 1)} €/MWh`);
  addRow("90d negative hours", `${fmtNum(ms.negative_price_hours, 1)} h`);
  box.appendChild(kv);

  const provBox = el("div", "inspector-provenance");
  provBox.appendChild(el("div", "", "Upstream provenance"));
  const sources = node.provenance?.sources || [];
  for (const src of sources.slice(0, 3)) {
    const safeHref = sanitizeUpstreamUrl(src.source_url);
    if (safeHref) {
      const a = el("a", "", `${src.publisher} (${src.license})`);
      a.href = safeHref;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      provBox.appendChild(a);
    } else {
      provBox.appendChild(el("span", "", `${src.publisher || src.source_id}`));
    }
  }
  box.appendChild(provBox);
}

function renderActiveView() {
  const nodesPane = document.getElementById("sample-pane-nodes");
  const diffsPane = document.getElementById("sample-pane-diffs");
  if (!nodesPane || !diffsPane) {
    return;
  }

  nodesPane.hidden = state.activeTab !== "nodes";
  diffsPane.hidden = state.activeTab !== "diffs";

  document.querySelectorAll("[data-sample-tab]").forEach((btn) => {
    const active = btn.dataset.sampleTab === state.activeTab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });

  if (state.activeTab === "nodes") {
    const tbody = document.getElementById("sample-nodes-tbody");
    const countEl = document.getElementById("sample-result-count");
    if (!tbody) {
      return;
    }
    const filtered = getFilteredNodes();
    if (countEl) {
      countEl.textContent = `${filtered.length} records`;
    }
    if (!state.selectedNode || !filtered.some((n) => n.node_id === state.selectedNode.node_id)) {
      state.selectedNode = filtered[0] || null;
    }

    tbody.replaceChildren();
    for (const node of filtered.slice(0, 60)) {
      const st = classifyNodeStatus(node);
      const isSel = state.selectedNode && state.selectedNode.node_id === node.node_id;
      const tr = el("tr", "sample-row" + (isSel ? " is-selected" : ""));
      tr.addEventListener("click", () => {
        state.selectedNode = node;
        renderActiveView();
      });

      const nameTd = el("td", "cell-primary", node.node_name);
      const zoneTd = el("td", "", `${node.country} · ${node.region_name || ""}`);
      const statusTd = el("td", st.cls, st.label);
      const unitLabel = node.country === "FR" ? "MW free" : "MW BESS";
      const mwTd = el("td", "col-right", `${fmtNum(st.mw, 1)} ${unitLabel}`);
      const spreadTd = el(
        "td",
        "col-right cell-primary",
        `${fmtNum(node.market_signals_90d?.mean_daily_2h_bess_spread_eur_mwh, 1)} €`
      );
      tr.append(nameTd, zoneTd, statusTd, mwTd, spreadTd);
      tbody.appendChild(tr);
    }

    renderNodeInspector(state.selectedNode);
  } else {
    const tbody = document.getElementById("sample-diffs-tbody");
    if (!tbody) {
      return;
    }
    tbody.replaceChildren();
    for (const d of state.deltas) {
      const tr = el("tr");
      const deltaCls =
        d.event_type === "STATUS_TRANSITION" ? "col-right sig-ok" : "col-right sig-plan";
      tr.append(
        el("td", "cell-mono", d.date),
        el("td", "cell-primary", d.asset_name),
        el("td", "", d.region),
        el("td", "", d.transition),
        el("td", deltaCls, d.delta_display)
      );
      tbody.appendChild(tr);
    }
  }
}

function exportFilteredCsv() {
  const rows = getFilteredNodes();
  const headers = [
    "node_id",
    "node_name",
    "country",
    "region_name",
    "operator_name",
    "status",
    "mw_metric",
    "spread_2h_eur_mwh",
    "spread_4h_eur_mwh",
  ];
  const lines = [headers.join(",")];
  for (const n of rows) {
    const st = classifyNodeStatus(n);
    const ms = n.market_signals_90d || {};
    const cols = [
      n.node_id,
      n.node_name,
      n.country,
      n.region_name || "",
      n.operator_name || "",
      st.label,
      st.mw,
      ms.mean_daily_2h_bess_spread_eur_mwh ?? "",
      ms.mean_daily_4h_bess_spread_eur_mwh ?? "",
    ];
    lines.push(cols.map(sanitizeCsvCell).join(","));
  }
  const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "gridcarta_filtered_nodes.csv";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function hydrateCoverageAndUseCases(datasetBundle, heatmapBundle) {
  const cov = heatmapBundle?.coverage;
  const setTxt = (id, val) => {
    const node = document.getElementById(id);
    if (node) {
      node.textContent = val;
    }
  };

  if (cov) {
    setTxt("cov-fr-subs", fmtInt(cov.fr_substations_total));
    const totalBess =
      (cov.de_mastr_bess_units_total || 0) + (cov.fr_odre_storage_units_total || 0);
    setTxt("cov-bess-assets", fmtInt(totalBess));
    const deGw = (cov.de_bess_pipeline_mw || 0) / 1000;
    setTxt(
      "cov-bess-detail",
      `${fmtNum(deGw, 1)} GW DE + ${fmtInt(cov.fr_odre_storage_units_total)} FR units`
    );
    const smardM = (cov.smard_total_intervals || 0) / 1_000_000;
    setTxt("cov-smard-pts", `${fmtNum(smardM, 2)}M`);
  }

  const summary = datasetBundle?.summary;
  if (summary && typeof summary.fr_s3renr_remaining_mw_total === "number") {
    setTxt("cov-headroom", `${fmtNum(summary.fr_s3renr_remaining_mw_total / 1000, 1)} GW`);
    if (typeof summary.fr_s3renr_queue_mw_total === "number") {
      setTxt(
        "cov-headroom-detail",
        `${fmtNum(summary.fr_s3renr_queue_mw_total / 1000, 1)} GW active connection queue`
      );
    }
  }

  // Hydrate Use Case 02 from live recent_deltas
  const uc2Body = document.getElementById("uc2-tbody");
  if (uc2Body && state.deltas.length >= 3) {
    const picks = [
      state.deltas.find((d) => d.asset_name.includes("Philippsburg")) || state.deltas[0],
      state.deltas.find((d) => d.asset_name.includes("Spangdahlem")) || state.deltas[1],
      state.deltas.find((d) => d.asset_name.includes("ACDC")) || state.deltas[2],
    ];
    uc2Body.replaceChildren();
    for (const d of picks) {
      const tr = el("tr");
      const nameTd = el("td", "cell-primary");
      nameTd.append(
        document.createTextNode(`${d.asset_name} `),
        el("span", "cell-sub", `· ${d.region}`)
      );
      const valCls =
        d.event_type === "STATUS_TRANSITION" ? "col-right sig-ok" : "col-right sig-plan";
      tr.append(
        el("td", "cell-mono", d.date),
        nameTd,
        el("td", "", d.transition),
        el("td", valCls, d.delta_display)
      );
      uc2Body.appendChild(tr);
    }
  }

  // Hydrate Use Case 01 top FR open + congested substations from datasetBundle
  const uc1Body = document.getElementById("uc1-tbody");
  if (uc1Body && state.nodes.length > 0) {
    const fr = state.nodes.filter((n) => n.country === "FR" && n.hosting_capacity);
    const openSorted = [...fr].sort(
      (a, b) =>
        (b.hosting_capacity.remaining_allocatable_mw || 0) -
        (a.hosting_capacity.remaining_allocatable_mw || 0)
    );
    const cong = fr.find((n) => n.node_id === "FR-POSTE-SAUCA") || openSorted[openSorted.length - 1];
    const picks = [openSorted[0], openSorted[1], cong].filter(Boolean);
    if (picks.length === 3) {
      uc1Body.replaceChildren();
      for (const n of picks) {
        const hc = n.hosting_capacity;
        const st = classifyNodeStatus(n);
        const tr = el("tr");
        const nameTd = el("td", "cell-primary");
        const suffix =
          st.label === "Congested"
            ? `· ${fmtInt(hc.queue_s3renr_mw)} MW queue`
            : `· ${n.region_name || "FR"}`;
        nameTd.append(document.createTextNode(`${n.node_name} `), el("span", "cell-sub", suffix));
        tr.append(
          nameTd,
          el("td", `col-right ${st.cls}`, `${fmtNum(hc.remaining_allocatable_mw, 1)} MW`),
          el("td", "col-right", `${fmtNum(hc.quote_part_keur_mw, 1)} k€/MW`),
          el(
            "td",
            "col-right cell-primary",
            `${fmtNum(n.market_signals_90d?.mean_daily_2h_bess_spread_eur_mwh, 1)} €/MWh`
          )
        );
        uc1Body.appendChild(tr);
      }
    }
  }
}

/* ============================================================================
 * 5. PILOT REQUEST FORM (WEB3FORMS + HONEYPOT + CLEAN FALLBACK)
 * ============================================================================ */

function initPilotForm() {
  const form = document.getElementById("pilot-form");
  const feedback = document.getElementById("copy-feedback");
  const submitBtn = document.getElementById("send-request-btn");
  if (!form || !feedback || !submitBtn) {
    return;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    feedback.classList.remove("is-error");

    const formData = new FormData(form);
    if (formData.get("botcheck")) {
      return;
    }

    const firstName = String(formData.get("first_name") || "").trim();
    const lastName = String(formData.get("last_name") || "").trim();
    const company = String(formData.get("company") || "").trim();
    const email = String(formData.get("email") || "").trim();
    if (!firstName || !lastName || !company || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      feedback.classList.add("is-error");
      feedback.textContent = "Please complete all required fields with a valid work email.";
      return;
    }

    if (!WEB3FORMS_ACCESS_KEY) {
      feedback.textContent = `Request prepared for ${company}. Contact ${CONTACT_EMAIL} to receive your access credentials.`;
      form.reset();
      return;
    }

    submitBtn.disabled = true;
    feedback.textContent = "Submitting request...";
    try {
      const payload = {
        access_key: WEB3FORMS_ACCESS_KEY,
        subject: `GridCarta Access Request — ${company}`,
        from_name: `${firstName} ${lastName}`,
        email,
        company,
        role: String(formData.get("role") || ""),
        primary_need: String(formData.get("primary_need") || ""),
      };
      const resp = await fetch(WEB3FORMS_ENDPOINT, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      feedback.textContent = "Access request received — we will respond within one business day.";
      form.reset();
    } catch {
      feedback.classList.add("is-error");
      feedback.textContent = "Submission error — please try again shortly.";
    } finally {
      submitBtn.disabled = false;
    }
  });
}

/* ============================================================================
 * BOOTSTRAP
 * ============================================================================ */

async function bootstrap() {
  const yearEl = document.getElementById("footer-year");
  if (yearEl) {
    yearEl.textContent = String(new Date().getFullYear());
  }

  initHexGrid();
  initCodeTabs();
  initPilotForm();

  document.querySelectorAll("[data-sample-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeTab = btn.dataset.sampleTab === "diffs" ? "diffs" : "nodes";
      renderActiveView();
    });
  });

  document.querySelectorAll("[data-country]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.countryFilter = btn.dataset.country || "ALL";
      document.querySelectorAll("[data-country]").forEach((other) => {
        other.classList.toggle("is-active", other.dataset.country === state.countryFilter);
      });
      renderActiveView();
    });
  });

  const searchInput = document.getElementById("sample-search-input");
  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      state.searchQuery = e.target.value || "";
      renderActiveView();
    });
  }

  const exportBtn = document.getElementById("export-csv-btn");
  if (exportBtn) {
    exportBtn.addEventListener("click", exportFilteredCsv);
  }

  try {
    const [dataRes, hmRes] = await Promise.all([fetch(DATA_URL), fetch(HEATMAP_URL)]);
    const datasetBundle = dataRes.ok ? await dataRes.json() : null;
    const heatmapBundle = hmRes.ok ? await hmRes.json() : null;

    if (datasetBundle && Array.isArray(datasetBundle.nodes)) {
      state.nodes = datasetBundle.nodes;
      state.selectedNode = getFilteredNodes()[0] || state.nodes[0] || null;
    }
    if (heatmapBundle && Array.isArray(heatmapBundle.recent_deltas)) {
      state.deltas = heatmapBundle.recent_deltas;
    }

    hydrateCoverageAndUseCases(datasetBundle, heatmapBundle);
    initHeatmap(heatmapBundle, datasetBundle);
    renderActiveView();
  } catch {
    renderActiveView();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  void bootstrap();
});
