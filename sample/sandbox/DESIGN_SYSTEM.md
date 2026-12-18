# GridCarta V0 — Design System & Static Storefront Specification

**Status:** Locked Specification (`ARCHIVING_V0` Static Warm-Up Storefront & Interactive Explorer)  
**Scope:** Visual architecture, CSS token system, typography, edge security, and SEO crawl hygiene for `niches/02-gridcarta-grid/sample/sandbox/` (`gridcarta.com`).  
**Locked Choices:**
- **Brand Accent:** Deep Grid Cobalt (`#102A43`) — institutional European power-grid and infrastructure register (`14.6:1` WCAG AAA contrast on `#FFFFFF`; hover `#0A1D2F` at `17.1:1`).
- **Typography:** Self-hosted SIL OFL variable fonts in `assets/fonts/`: **Plus Jakarta Sans Variable** (geometric sans-serif for homepage display `H1`/`H2` and wordmark), **Inter Variable** (body, UI controls, and Option C compact static SEO pages), and **JetBrains Mono Variable** (substation IDs, ISO UTC timestamps, MW/EUR/MWh KPIs, and JSON/Webhook/MCP blocks only).
- **Hard Constraints:** Static HTML/CSS/Vanilla JS only · Zero backend · Zero external font or JS CDNs (`default-src 'self'`, `font-src 'self'`) · Zero unsafe DOM sinks (`innerHTML`, `outerHTML`, `document.write`, `insertAdjacentHTML`, `eval`, `new Function`) · Zero inline `style=` or `on*=` attributes · Zero natural-person PII.

---

## 1. Visual Architecture & Brand Principles

GridCarta adopts the **Light-Mode Architectural Hairline** language pioneered by Linear's exposed `1px` grid precision, Resend's live-payload proof density, and Harvey's high-whitespace institutional authority—recalibrated for European utility-scale BESS developers, AI data-center siting leads, VPP aggregators, and energy infrastructure funds.

### Core Restraint Rules
1. **Exposed `1px` Architectural Rails:** Continuous `1px solid #E5E7EB` hairline dividers replace floating cards and drop shadows.
2. **Self-Hosted Variable Typography:** Local `@font-face` WOFF2 files loaded strictly under `font-src 'self'` with `font-display: swap;` and `font-variant-numeric: tabular-nums;` on all MW, EUR/MWh, fill-rate, and timestamp values.
3. **Above-the-Fold Concrete Proof:** Real harmonized FR + DE node records (`Caparéseau` S3REnR hosting capacity + `ODRÉ`/`MaStR` utility-scale BESS pipelines + 15-minute `SMARD` `DE-LU` vs. `FR` 2h/4h spreads) visible immediately—never abstract marketing fluff.
4. **Strict Badge Budget:** Maximum 2 compact rectangular tags (`3px` radius) per node list row; zero `999px` rounded pills anywhere.
5. **Honest Granularity Tagging:** Every French substation and German BESS cluster explicitly surfaces its coordinate precision (`EXACT_SUBSTATION`, `MUNICIPALITY_CENTROID`, `DISTRICT_CENTROID`, `REGION_CENTROID`) and never fabricates German DSO substation headroom where `hosting_capacity` is `null`.

---

## 2. Design Tokens (`:root` CSS Specification)

### 2.1 Color System (90% Neutrals / 8% Hairlines & Subtle Surfaces / 2% Accent)

> **Deep Grid Cobalt vs. Semantic Signal Disambiguation:** Interactive brand controls, primary CTAs, active tabs, and selection rails own `--accent` (`#102A43`) / `--accent-tint` (`#EEF3F8`) / `--accent-border` (`#C5D5E4`). Positive/open operational signals (`--signal-ok`) use a neutral `#FFFFFF` background with `#E5E7EB` hairline border and a `6px` status dot (`#059669`)—never filled colored banners that compete with primary controls.

```css
:root {
  /* === Surfaces (Strict Light Mode) === */
  --bg-canvas: #ffffff;          /* Primary page canvas & main surfaces */
  --bg-subtle: #f9f9fb;          /* Secondary architectural bands, table headers */
  --bg-hover: #f3f4f6;           /* Interactive row / neutral button hover */
  --bg-code: #0d1117;            /* Strictly scoped to <pre> JSON/API/MCP blocks */

  /* === Ink Hierarchy === */
  --ink-primary: #111111;        /* Headlines, primary values, strong labels (18.9:1 on #FFF) */
  --ink-secondary: #4b5563;      /* Body prose, summaries, secondary table values */
  --ink-muted: #6b7280;          /* Metadata labels, table headers, disclaimers */
  --ink-subtle: #9ca3af;         /* Input placeholders, disabled states */
  --ink-on-accent: #ffffff;      /* Text on solid Deep Grid Cobalt CTAs */
  --ink-on-code: #e6edf3;        /* Primary monospace text inside <pre> */

  /* === Hairline Borders (1px Architecture) === */
  --border-hairline: #e5e7eb;    /* Default structural grid rails & dividers */
  --border-strong: #d1d5db;      /* Inputs, secondary buttons, framed proof shell */
  --border-dark: #111111;        /* High-contrast active tab underline / anchor */

  /* === Locked Single Brand Accent — Deep Grid Cobalt (WCAG AAA 14.6:1 on #FFF) === */
  --accent: #102a43;             /* Primary CTAs, active links, selected indicator */
  --accent-hover: #0a1d2f;       /* Primary CTA hover (17.1:1 on #FFF) */
  --accent-tint: #eef3f8;        /* Selected list row & active segmented filter fill */
  --accent-border: #c5d5e4;      /* Subtle hairline for active accent-tinted states */
  --accent-ring: rgba(16, 42, 67, 0.16); /* Accessible keyboard focus ring */

  /* === Desaturated Semantic Signals (Strictly Data-Only) === */
  --signal-critical-ink: #9f1239;
  --signal-critical-bg: #fff1f2;
  --signal-critical-border: #fecdd3;

  --signal-warn-ink: #92400e;
  --signal-warn-bg: #fffbeb;
  --signal-warn-border: #fde68a;

  --signal-ok-dot: #059669;
  --signal-ok-ink: #111111;
  --signal-ok-bg: #ffffff;
  --signal-ok-border: #e5e7eb;

  /* === 4-Color Vivid Categorical Map Pin Palette (High-Visibility on CARTO Positron) === */
  --pin-congested: #e11d48;      /* Critical saturation / Redispatch curtailment hotspot */
  --pin-queue: #d97706;          /* Heavy S3REnR / MaStR planned BESS queue buildup */
  --pin-spread: #2563eb;         /* High 2h/4h BESS arbitrage spread / negative-price zone */
  --pin-open: #059669;           /* Open substation hosting headroom available */

  /* === Geometry & Elevation (Zero Shadows, Zero Pills) === */
  --radius-none: 0px;            /* Grid cells, hairline metric strips, full-bleed bands */
  --radius-xs: 3px;              /* Inline data tags & status badges */
  --radius-sm: 4px;              /* Buttons, inputs, segmented controls */
  --radius-md: 6px;              /* Maximum radius: Hero proof frame & explorer shell */
  --shadow-none: none;

  /* === Typography === */
  --font-display: "Plus Jakarta Sans", "Inter", -apple-system, BlinkMacSystemFont, sans-serif;
  --font-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;

  /* === Spacing & Layout === */
  --container-max: 1200px;
  --gutter-x: 24px;
  --space-1: 4px;
  --space-2: 8px;
  --space-3: 12px;
  --space-4: 16px;
  --space-6: 24px;
  --space-8: 32px;
  --space-12: 48px;
  --space-16: 64px;
  --space-20: 80px;
}
```

### 2.2 Self-Hosted Typography Scale (`assets/fonts/`)

| Token / Role | Font Family | Size | Weight | Line Height | Letter Spacing | Usage |
|---|---|---|---|---|---|---|
| `display-h1` | Plus Jakarta Sans | `clamp(28px, 3.2vw, 40px)` | `600` | `1.12` | `-0.03em` | Homepage single `<h1>` (max 2–3 lines) |
| `section-h2` | Plus Jakarta Sans / Inter | `22px` | `600` | `1.25` | `-0.02em` | Section titles & node dossier heading |
| `block-h3` | Inter | `15px` | `600` | `1.35` | `-0.01em` | Subsection headers, use-case columns |
| `lead` | Inter | `16px` | `400` | `1.55` | `-0.005em` | Hero subtitle (max `58ch`) |
| `body` | Inter | `14px` | `400` | `1.55` | `0` | Summaries, prose, legal copy |
| `ui-control` | Inter | `13px` | `500` | `1.2` | `0` | Buttons, tabs, filters, table cells |
| `eyebrow` | JetBrains Mono | `11px` | `500` | `1.2` | `+0.08em` | Uppercase metadata tags above headings |
| `data-kpi` | JetBrains Mono | `24px` | `600` | `1.1` | `-0.02em` | Metric bar values (`tabular-nums`) |
| `data-meta` | JetBrains Mono | `12px` | `400` | `1.4` | `0` | `node_id`, UTC dates, MW, EUR/MWh, JSON |

- Local `@font-face` declarations MUST reference `./assets/fonts/InterVariable.woff2`, `./assets/fonts/JetBrainsMono-Variable.woff2`, and `./assets/fonts/PlusJakartaSans-Variable.woff2` (or root-relative `/assets/fonts/...` in shared `styles.css` so subpages under `/en/`, `/de/`, `/fr/` resolve cleanly) with `font-display: swap;`.

---

## 3. SEO Crawl Hygiene, `data-nosnippet` & Lazy Sandbox Rendering

To preserve crisp Google search snippets and fast Core Web Vitals (`LCP` / `INP` / `CLS = 0`) while shipping a rich client-side FR + DE grid explorer:

1. **`data-nosnippet` on Interactive Sandbox Chrome:** Wrap the interactive filter controls, map canvas chrome, dynamic table pagination, and live JSON/CSV sandbox panes inside `data-nosnippet` attributes on `index.html` so search engines index the authoritative hero, use-case copy, and methodology rather than raw UI button strings or filter fragments.
2. **Lazy Sandbox Tabs:** Only hydrate the default active sandbox tab (`Map`) on initial page load. Defer DOM rendering of non-active tabs (`Node Dossier`, `Portfolio CSV`, `API / MCP Payload`) until the user clicks or activates that tab (caching rendered state per filter snapshot so tab switches stay instantaneous).
3. **Option C Compact Inter for Static SEO Pages (`<body class="seo-page">`):** All trilingual static pages (`/en/substations/`, `/en/queues/bess/`, `/en/studies/*`, `/en/solutions/*`, `/de/redispatch/`, `/de/umspannwerke/`, `/fr/postes-sources/`, `/api/`, `/mcp/`, `/privacy`, `/sources`, `404.html`) render `100%` statically with **zero JavaScript required**, `1040px` max width, compact `Inter` typography (`JetBrains Mono` strictly inside `<code>`/`<pre>`), pure SVG/CSS bar charts (zero inline `style=`), and extensionless canonical URLs.

---

## 4. Security & Edge Header Architecture

1. **Cloudflare Workers Static Assets (`_headers`):**
   - `/*` emits `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`, and **`Content-Security-Policy: frame-ancestors 'none'`** ONLY.
   - **Never emit per-route `Content-Security-Policy` headers in `_headers`** (Cloudflare evaluates exact paths alongside wildcards and intersecting CSP headers would block CARTO Positron tiles or Web3Forms on `/`).
   - Cache tiers: `3600s` (`must-revalidate`) for HTML & `/data/*`; `86400s` for `/assets/*` & `/schemas/*`; `! Cache-Control` + `31536000s, immutable` for `/assets/fonts/*`.
2. **HTML `<meta http-equiv="Content-Security-Policy">`:**
   - **Subpages (`privacy.html`, `sources.html`, `404.html`, and all static SEO routes):** Strict policy with zero CARTO and zero Web3Forms:
     `default-src 'self'; script-src 'self' https://static.cloudflareinsights.com; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self' https://cloudflareinsights.com; object-src 'none'; base-uri 'none'; form-action 'none';`
   - **Homepage (`index.html`):** Adds strictly `https://a.basemaps.cartocdn.com https://b.basemaps.cartocdn.com https://c.basemaps.cartocdn.com https://d.basemaps.cartocdn.com` to `img-src` and `https://api.web3forms.com` to `connect-src`.
   - **Never include `frame-ancestors` in `<meta>` CSP** (browsers ignore it in meta tags; it belongs strictly in HTTP `_headers`).
3. **Contact & Pre-Incorporation Legal Discipline:**
   - Zero personal founder names or raw email addresses in HTML source.
   - All contact links route to `./#pilot-request-box` (or `/#pilot-request-box` on `404.html` and nested routes).
   - Footer uses minimalist Option A pre-incorporation notice: `© 2026 GRIDCARTA. All rights reserved.`

---

## 5. Strictly Prohibited Patterns & Responsive Breakpoints

### Prohibited Anti-Slop Patterns
- **NO drop shadows** (`box-shadow` permitted only for `inset 2px` active selection rails and `:focus-visible` rings).
- **NO `999px` rounded pills** anywhere (strictly `0px`–`6px` radii).
- **NO decorative gradients, glowing borders, glassmorphism, stock photos, or fake customer logos/testimonials.**
- **NO unsafe DOM sinks** (`innerHTML`, `outerHTML`, `document.write`, `insertAdjacentHTML`, `eval`, `new Function`).
- **NO `&amp;` entity clutter** in UI headlines or navigation when plain `"and"` reads more cleanly.

### Responsive Breakpoints & Motion
- **Motion:** Crisp `120ms ease` border/color/background transitions (`180ms ease` fade for carousels), completely disabled via `@media (prefers-reduced-motion: reduce)` placed **after** base transition rules in CSS cascade order.
- **Keyboard Focus:** `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }`.
- **Breakpoints:**
  - `>= 1024px`: 2-column Hero, 4-column Use-Case Strip, 3-column Specimen Triptych, flush Split-Pane Explorer (`320px` / `1fr`).
  - `768px–1023px`: Stacked Hero, 2×2 Use-Case Strip, 1-column Triptych, 2×2 Node Stats Strip, Stacked Explorer.
  - `<= 767px` (verified down to `360px`): Single column, `16px` outer gutters, `44px` minimum tap targets, horizontally scrollable `.table-wrap` and `<pre>` code blocks.
