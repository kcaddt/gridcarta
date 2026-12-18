# GridCarta V0 Static Sandbox (`02-gridcarta-grid` / `gridcarta.com`)

Zero-backend static discovery portal and interactive France + Germany grid capacity, BESS queue, and 15-minute wholesale spread explorer operating under `daas-labs` **Time-Asymmetric Moat Exception (`ARCHIVING_V0`)**.

## Architecture & Security Locks

- **Self-Hosted Typography (`assets/fonts/`):** Bundles SIL OFL variable fonts (`InterVariable.woff2`, `JetBrainsMono-Variable.woff2`, `PlusJakartaSans-Variable.woff2`) locally under `font-src 'self'` with `31536000s, immutable` Cloudflare edge caching.
- **Brand Palette:** Light-mode architectural hairline spec (`#FFFFFF`/`#F9F9FB`, `#111111`, Deep Grid Cobalt `#102A43` accent, zero drop shadows, zero `999px` pills; see [`DESIGN_SYSTEM.md`](DESIGN_SYSTEM.md)).
- **Strict CSP & Edge Headers (`_headers`):** Global HTTP `frame-ancestors 'none'`, HSTS (`includeSubDomains`), `X-Frame-Options: DENY`, `nosniff`, strict `Referrer-Policy` and `Permissions-Policy`, paired with route-scoped `<meta http-equiv="Content-Security-Policy">` policies on every HTML page.
- **Static Legal & Error Pages:**
  - [`privacy.html`](privacy.html) (`/privacy`) — GDPR notice, zero-PII corporate telemetry guarantee, cookieless Cloudflare Web Analytics disclosure.
  - [`sources.html`](sources.html) (`/sources`) — Official upstream attribution (`Caparéseau`, `ODRÉ` Etalab v2.0, `Bundesnetzagentur | SMARD.de` CC BY 4.0, `MaStR` DL-DE-BY-2.0, optional `Netztransparenz`/`ENTSO-E`, `OpenStreetMap`/`CARTO`) and explicit FR substation vs. DE DSO granularity disclosure.
  - [`404.html`](404.html) — Zero-JS `noindex, follow` recovery page with root-relative assets and navigation links.
- **Zero PII:** Excludes natural-person MaStR records (`AnlagenbetreiberPersonenArt == 518`) at ingestion and omits personal names or raw email addresses from static HTML.

## Local Preview (Loopback Only)

```bash
uv run python -m http.server 8000 --bind 127.0.0.1 --directory niches/02-gridcarta-grid/sample/sandbox
```

Open `http://127.0.0.1:8000/` in a browser. Never bind to `0.0.0.0`.

## Deployment (Isolated Cloudflare Workers Static Assets)

GridCarta uses its own isolated Wrangler config at [`niches/02-gridcarta-grid/wrangler.jsonc`](../../wrangler.jsonc) (`"name": "gridcarta"`), completely isolated from the repository root `wrangler.jsonc` (which deploys VigilSite).

```bash
npx wrangler deploy --config niches/02-gridcarta-grid/wrangler.jsonc
```

- **`.assetsignore`:** Excludes `DESIGN_SYSTEM.md` and `README.md` from public Cloudflare edge upload.
- **HTML handling:** `auto-trailing-slash` with custom `404-page` (`404.html`).
- **Pre-publish discipline:** Never deploy before running the GridCarta security/schema pytest suite (`uv run pytest niches/02-gridcarta-grid/tests/ -v`).
