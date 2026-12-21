# GridCarta V0 — Design System (Navy & Silver)

## 1. Visual Philosophy

GridCarta uses a restrained, editorial dark-mode system (**Navy & Silver**) inspired by institutional infrastructure and market-data tools. Every decorative element must earn its pixels:

- **Zero yellow overload:** Headings, primary buttons, and chrome remain monochrome (`#F8FAFC` / `#93B4DC` / `#8B9DB6`) on deep Navy (`#07111F`). Color is reserved strictly for data semantics.
- **Zero card-grid soup:** Sections use generous whitespace and `1px` horizontal/vertical hairlines (`rgba(255, 255, 255, 0.085)`) rather than nested bordered card grids.
- **Zero pills (`999px`) and zero drop shadows:** Structural radii stay architectural (`3px`–`6px`), with crisp hairline contrast instead of box shadows (`--shadow-card` prohibited).
- **Zero trailing periods on headings:** All `<h1>`, `<h2>`, and `<h3>` headings omit trailing periods.

## 2. Color Tokens (`styles.css`)

| Role | Token | Value | Usage |
|---|---|---|---|
| Primary canvas | `--bg-canvas` | `#07111f` | Page background across `/` and all SEO/legal subpages |
| Subtle surface | `--bg-subtle` | `#0b172b` | Code headers, table headers, elevated bands, KPI tiles |
| Hover surface | `--bg-hover` | `#10203a` | Table row hover, secondary button hover |
| Code surface | `--bg-code` | `#050d19` | REST, Python SDK, and MCP code panels |
| Primary ink | `--ink-primary` | `#f8fafc` | Display titles, primary metrics, primary CTA surface |
| Ice-silver ink | `--ink-silver` | `#93b4dc` | Secondary H1 clause, technical accents |
| Secondary ink | `--ink-secondary` | `#8b9db6` | Body prose, table metadata |
| Muted ink | `--ink-muted` | `#5d728f` | Captions, table column headers, footer legal text |
| Hairline border | `--border-hairline` | `rgba(255, 255, 255, 0.085)` | Primary section dividers and row separators |
| Strong border | `--border-strong` | `rgba(255, 255, 255, 0.14)` | Inputs, secondary buttons, code containers |
| Primary CTA | `--accent` | `#f8fafc` | Primary button fill (`--ink-on-accent: #07111f`) |
| Signal Blue | `--signal-blue` | `#60a5fa` / `#93c5fd` | Planned BESS wave, API/Python highlights, logo core dot |
| Signal Emerald | `--signal-ok` | `#34d399` | Available S3REnR headroom, operating/commissioned BESS |
| Signal Rose | `--signal-critical` | `#fb7185` | Congested/saturated French substations |

## 3. Logo & Typography

- **Logo (`Meridian Diamond`):** `24×24` SVG diamond (`#F8FAFC` stroke), subtle `#93B4DC` crosshairs, and `#60A5FA` center node.
- **Self-Hosted Local WOFF2 Fonts (`font-src 'self'`, zero external CDNs):**
  - Display (`--font-display`): `Plus Jakarta Sans` (`PlusJakartaSans-Variable.woff2`), weights `600`–`700`, tight tracking (`-0.025em`).
  - Body (`--font-sans`): `Inter` (`InterVariable.woff2`), weights `400`–`600`, tabular numerals (`font-variant-numeric: tabular-nums`) on all numeric cells.
  - Mono (`--font-mono`): `JetBrains Mono` (`JetBrainsMono-Variable.woff2`), used strictly for node IDs, timestamps, and code snippets.

## 4. Signature Visual Components

1. **Borderless Animated European Hex-Grid (Hero):** Pointy-top hexagonal cartogram floating directly on `#07111F` (zero outer frame). Features a diagonal NW→SE entrance stagger, honeycomb-edge-only glowing FR↔DE electrical pulses (guaranteed never to cross interior text labels), a calm `4.2s` zone spotlight that pauses immediately on hover/click, `prefers-reduced-motion` degradation, and a strict `44px` fixed-height 2-line readout (`CLS = 0`).
2. **12 Months × 24 Hours Wholesale Price Heatmap (`#spreads`):** Inline CSP-safe SVG heatmap rendered from `data/market_heatmap_v0.json` (`1.04M+` SMARD 15-min UTC intervals across `2022–2026` for `FR` and `DE-LU`) with deep-cobalt negative/solar troughs and ice-to-coral evening peaks.
3. **Editorial Use Cases & Coverage Ledger:** Hairline-separated numbered rows (`01`, `02`, `03`) with interactive `Python` / `REST` / `MCP` snippet switcher (`gridcarta` Python SDK marked Early Access) followed by a transparent Database Coverage & Historical Depth ledger.
