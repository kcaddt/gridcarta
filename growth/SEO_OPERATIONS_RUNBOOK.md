# GridCarta SEO, AI Visibility (GEO) & Post-Deploy Operations Runbook

> **Scope:** Isolated Cloudflare Workers Static Assets deployment, edge security verification, Google Search Console & Bing/IndexNow onboarding, open-data authority loop (`data.gouv.fr`), cookieless attribution, and monthly AI citation auditing for `https://gridcarta.com/` (`02-gridcarta-grid`).
>
> **Lab-Mode Hold Notice (`GEMINI.md` Sequential Stop-Rule & Time-Asymmetric Moat Exception):**
> - GridCarta (`D2`) currently runs strictly in **`ARCHIVING_V0`** warm-up mode: a `< 5 EUR/mo` serverless cold-storage archiver in GCP project `marble-fund` (see `infra/DEPLOY_GCP_RUNBOOK.md`) plus this `$0` static V0/SEO storefront on Cloudflare Workers Static Assets.
> - **DO NOT launch the 50-target FR + DE outbound discovery campaign, paid pilots, production databases, customer auth/billing, or paid search ads until `D1` (`01-vigilsite-icpe`) reaches its Day-14 verdict.**
> - If `D1` passes `GO_GRADUATE`, pause `D2` expansion immediately. Only if `D1` returns `NO_GO_KILL` do we activate `D2`'s 14-day discovery sprint (`>= 15` interviews, `>= 3` signed LOIs/paid pilots at `>= 490 EUR/mo`).

---

## 1. Isolated Cloudflare Workers Deployment & Zone Routing (`gridcarta.com`)

> [!WARNING]
> **Strict Isolation from VigilSite:** The repository root `wrangler.jsonc` deploys `vigilsite`. **NEVER** run bare `npx wrangler deploy` from the repository root when deploying GridCarta. Always target `niches/02-gridcarta-grid/wrangler.jsonc` (`"name": "gridcarta"`).

### 1.1 Deployment Options

- **Option A — Isolated CLI Deployment (from repo root):**
  ```bash
  npx wrangler deploy --config niches/02-gridcarta-grid/wrangler.jsonc
  ```
- **Option B — Separate Cloudflare Dashboard Git Build (recommended for auto-deploy on `main`):**
  1. In Cloudflare Dashboard -> **Workers & Pages** -> **Create** -> connect the `daas-labs` repository as a **separate Worker** named `gridcarta`.
  2. Set **Root directory** to `niches/02-gridcarta-grid`.
  3. Leave **Build command** empty (all static HTML/JSON/sitemap assets are generated deterministically by `build_seo_pages.py` and verified by `pytest` prior to push).
  4. Set **Deploy command** to `npx wrangler deploy --config wrangler.jsonc`.
  5. Confirm `.assetsignore` excludes `DESIGN_SYSTEM.md` and `README.md` from public edge upload.

### 1.2 Cloudflare Zone Configuration (`gridcarta.com`)

Configure the following settings in the Cloudflare Dashboard for zone `gridcarta.com`:

1. **Custom Domain:** Attach `gridcarta.com` directly to the `gridcarta` Worker (**Workers & Pages** -> `gridcarta` -> **Settings** -> **Domains & Routes** -> **Add Custom Domain** -> `gridcarta.com`).
2. **Apex Canonical Redirect (`301` `www` -> apex):**
   - Ensure a proxied DNS record exists for `www` (e.g., `AAAA` `www` -> `100::` proxied).
   - Under **Rules** -> **Redirect Rules**, create a Single Redirect:
     - **When:** Hostname equals `www.gridcarta.com`
     - **Then:** Dynamic redirect `concat("https://gridcarta.com", http.request.uri.path)` with **Status code `301`** and **Preserve query string** enabled.
3. **Discovery Call Shortlink (`302` `/meet` -> booking URL):**
   - Under **Rules** -> **Redirect Rules**, create a Single Redirect:
     - **When:** URI Path equals `/meet` or `/meet/`
     - **Then:** Static redirect to your active B2B discovery booking URL with **Status code `302`** (temporary redirect so the booking provider can change without modifying static HTML).
4. **Cloudflare Web Analytics (Cookieless):**
   - Enable **Cloudflare Web Analytics** on zone `gridcarta.com` (automatic beacon injection or static script).
   - Both `https://static.cloudflareinsights.com` (`script-src`) and `https://cloudflareinsights.com` (`connect-src`) are already allow-listed in every GridCarta HTML `<meta http-equiv="Content-Security-Policy">`.
5. **Cloudflare AI Crawlers & Bot Settings:**
   - Under **Security** -> **Bots** / **AI Crawl Control**: set AI Crawlers to **`Allow`** and switch **`Bot Preference Sync` OFF** so Cloudflare does not silently prepend `Disallow` blocks or overwrite `robots.txt` for `OAI-SearchBot`, `GPTBot`, `PerplexityBot`, `ClaudeBot`, `Claude-SearchBot`, `Google-Extended`, or `Applebot-Extended`.

---

## 2. Post-Deploy Technical Sanity Gate (Run First)

Immediately after deploying to `https://gridcarta.com/`, verify HTTP headers, CSP isolation, font immutability, custom `404`, redirects, and crawler files before submitting to search consoles:

```bash
# 1. Verify root HTTP headers (_headers sets frame-ancestors 'none' ONLY; route CSP lives in HTML <meta>)
curl -sI https://gridcarta.com/ | grep -iE '^(http/|content-security-policy|x-frame-options|x-content-type-options|strict-transport-security|cache-control)'

# 2. Verify www -> apex 301 canonical redirect
curl -sI https://www.gridcarta.com/ | grep -iE '^(http/|location:)'

# 3. Verify key trilingual & developer routes return HTTP 200 without duplicate CSP headers
for path in \
  /en/studies/fr-de-bess-spread-congestion-2026/ \
  /en/substations/ \
  /en/queues/bess/ \
  /de/redispatch/ \
  /de/umspannwerke/ \
  /fr/postes-sources/ \
  /api/ \
  /mcp/ \
  /privacy \
  /sources; do
  echo "=== $path ==="
  curl -sI "https://gridcarta.com${path}" | grep -iE '^(http/|content-security-policy|cache-control)'
done

# 4. Verify immutable WOFF2 font caching (must override /assets/* 86400s header)
curl -sI https://gridcarta.com/assets/fonts/InterVariable.woff2 | grep -iE '^(http/|cache-control)'

# 5. Verify custom 404 returns true HTTP 404 (not soft-404 HTTP 200)
curl -sI https://gridcarta.com/en/nonexistent-verification-404/ | head -n 5

# 6. Verify robots.txt, sitemap.xml, and llms.txt
curl -sS https://gridcarta.com/robots.txt
curl -sS https://gridcarta.com/sitemap.xml | grep -c '<loc>'
curl -sS https://gridcarta.com/llms.txt | head -n 25
```

**Expected pass state:**
- `HTTP/2 200` on `/` and every canonical route above; `HTTP/2 301` on `https://www.gridcarta.com/` -> `https://gridcarta.com/`.
- `Content-Security-Policy: frame-ancestors 'none'` appears exactly once across every route (never duplicated by per-route CSP headers).
- `Cache-Control: public, max-age=31536000, immutable` on `/assets/fonts/InterVariable.woff2`.
- `HTTP/2 404` on `/en/nonexistent-verification-404/` serving custom `404.html`.
- `robots.txt` explicitly allows `*`, `Bingbot`, `OAI-SearchBot`, `GPTBot`, `PerplexityBot`, `ClaudeBot`, `Claude-SearchBot`, `Google-Extended`, and `Applebot-Extended`, and points to `Sitemap: https://gridcarta.com/sitemap.xml`.

---

## 3. Google Search Console (`gridcarta.com` Domain Property)

### 3.1 Domain Property Verification via Cloudflare DNS `TXT`

Always create a **Domain Property** (`gridcarta.com`) so apex, `www` redirects, and all `/en/`, `/de/`, `/fr/`, `/api/`, `/mcp/` silos aggregate cleanly:

1. Open [Google Search Console](https://search.google.com/search-console) -> **Add property** -> **Domain** -> enter `gridcarta.com`.
2. Copy the generated `google-site-verification=<TOKEN>` value.
3. In Cloudflare Dashboard (`gridcarta.com` -> **DNS** -> **Records**):
   - **Type:** `TXT`
   - **Name:** `@`
   - **TTL:** `Auto`
   - **Content:** `google-site-verification=<TOKEN>`
4. Confirm DNS propagation locally before clicking **Verify**:
   ```bash
   dig +short TXT gridcarta.com
   ```
5. Click **Verify** in GSC and keep the `TXT` record permanently.
6. Go to **Indexing** -> **Sitemaps** -> submit `https://gridcarta.com/sitemap.xml`.

### 3.2 Top-10 Priority URL Inspection Warm-Up

On a fresh `DR 0` domain, inspect and click **Request Indexing** on these 10 highest-leverage trilingual hub, study, BOFU, and developer URLs first so Googlebot traverses the internal link graph cleanly:

| Priority | Canonical URL | Role in Crawl & Conversion Graph |
|---:|---|---|
| 1 | `https://gridcarta.com/` | Root FR + DE interactive grid explorer (`data-nosnippet` sandbox chrome) + Band 2 + footer directory |
| 2 | `https://gridcarta.com/en/studies/fr-de-bess-spread-congestion-2026/` | Flagship empirical study (`Article` + `Dataset` + CSP-safe SVG spread/congestion charts) |
| 3 | `https://gridcarta.com/en/substations/` | Master European substation hosting-capacity hub (`Caparéseau` FR + `MaStR` DE clusters) |
| 4 | `https://gridcarta.com/en/queues/bess/` | Utility-scale (`>= 1 MW`) BESS pipeline & connection queue hub (`ODRÉ` + `MaStR`) |
| 5 | `https://gridcarta.com/de/redispatch/` | High-intent DE Redispatch 2.0 / Netztransparenz curtailment pillar (`0` Suggest noise) |
| 6 | `https://gridcarta.com/de/umspannwerke/` | High-intent DE BESS substation & `Großspeicher` grid-connection pillar |
| 7 | `https://gridcarta.com/fr/postes-sources/` | High-intent FR `Caparéseau` / `poste source` / `quote-part S3REnR` pillar |
| 8 | `https://gridcarta.com/en/solutions/bess-developers/` | Core BOFU vertical page linking to `data-center-siting`, `renewable-origination`, `energy-quants-vpp` |
| 9 | `https://gridcarta.com/api/` | Developer REST API & Draft 2020-12 JSON Schema PLG landing page |
| 10 | `https://gridcarta.com/mcp/` | AI agent MCP Server tool catalog page (`/schemas/mcp-tools.json`) |

### 3.3 Weekly GSC Triage Checklist

- **Pages (Indexing):** Track `Indexed / Total Canonical` in `sitemap.xml`; verify `404.html` and any intentionally `noindex, follow` thin directory views remain excluded cleanly.
- **Canonical & `hreflang` Integrity:** Confirm Google selects trailing-slash canonicals on `/` and all `/en/*/`, `/de/*/`, `/fr/*/`, `/api/`, `/mcp/` pages, and extensionless canonicals on `/privacy` and `/sources`.
- **Structured Data:** Confirm zero errors across `BreadcrumbList`, `FAQPage`, `Dataset`, `WebSite`, and `Organization`.
- **Core Web Vitals:** Confirm `100%` Good mobile and desktop URLs (static HTML, self-hosted WOFF2, lazy non-active sandbox tabs, zero third-party JS on subpages).

---

## 4. Bing Webmaster Tools & IndexNow (ChatGPT Search & Copilot)

Bing powers discovery for **ChatGPT Search** and **Microsoft Copilot**, making Bing Webmaster Tools + IndexNow essential for B2B developer and analyst visibility.

### 4.1 Bing Webmaster Tools Verification (`DNS only` `CNAME`)

1. Open [Bing Webmaster Tools](https://www.bing.com/webmasters) and add `https://gridcarta.com/` (either via **Import from Google Search Console** or manual DNS verification).
2. If verifying manually via `CNAME` in Cloudflare DNS (`gridcarta.com` -> **DNS** -> **Records**):
   - **Type:** `CNAME`
   - **Name:** `<bing-hex-token>` (provided by Bing)
   - **Target:** `verify.bing.com`
   - **Proxy status:** **`DNS only` (gray cloud — CRITICAL: proxying orange cloud breaks Bing `CNAME` verification)**
3. Submit `https://gridcarta.com/sitemap.xml` under **Sitemaps**.

### 4.2 IndexNow Static Hex Key File Protocol

IndexNow verification files are intentionally public hex tokens (never reuse a private API key or secret):

1. Generate a 32-character hexadecimal key once:
   ```bash
   uv run python -c 'import secrets; print(secrets.token_hex(16))'
   ```
2. Save the exact key string (single line, no extra whitespace) to `niches/02-gridcarta-grid/sample/sandbox/<KEY>.txt`, commit it, and deploy via `npx wrangler deploy --config niches/02-gridcarta-grid/wrangler.jsonc`.
3. Verify the key file returns `HTTP 200`:
   ```bash
   export INDEXNOW_KEY="<YOUR_32_HEX_KEY>"
   curl -sS -w "\nHTTP %{http_code}\n" "https://gridcarta.com/${INDEXNOW_KEY}.txt"
   ```

### 4.3 Post-Deploy IndexNow Batch `POST` Commands

**Option A — Top-10 Priority Batch:**

```bash
export INDEXNOW_KEY="<YOUR_32_HEX_KEY>"

curl -sS -i -X POST "https://api.indexnow.org/indexnow" \
  -H "Content-Type: application/json; charset=utf-8" \
  -d "{
    \"host\": \"gridcarta.com\",
    \"key\": \"${INDEXNOW_KEY}\",
    \"keyLocation\": \"https://gridcarta.com/${INDEXNOW_KEY}.txt\",
    \"urlList\": [
      \"https://gridcarta.com/\",
      \"https://gridcarta.com/en/studies/fr-de-bess-spread-congestion-2026/\",
      \"https://gridcarta.com/en/substations/\",
      \"https://gridcarta.com/en/queues/bess/\",
      \"https://gridcarta.com/de/redispatch/\",
      \"https://gridcarta.com/de/umspannwerke/\",
      \"https://gridcarta.com/fr/postes-sources/\",
      \"https://gridcarta.com/en/solutions/bess-developers/\",
      \"https://gridcarta.com/api/\",
      \"https://gridcarta.com/mcp/\"
    ]
  }"
```

**Option B — Full `sitemap.xml` Batch Ping (Run After Any Static Rebuild):**

```bash
export INDEXNOW_KEY="<YOUR_32_HEX_KEY>"

uv run python -c '
import json, os, xml.etree.ElementTree as ET
from pathlib import Path

key = os.environ["INDEXNOW_KEY"]
tree = ET.parse(Path("niches/02-gridcarta-grid/sample/sandbox/sitemap.xml"))
ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
urls = [el.text.strip() for el in tree.findall("sm:url/sm:loc", ns) if el.text]
payload = {
    "host": "gridcarta.com",
    "key": key,
    "keyLocation": f"https://gridcarta.com/{key}.txt",
    "urlList": urls,
}
print(json.dumps(payload, ensure_ascii=False))
' | curl -sS -i -X POST "https://api.indexnow.org/indexnow" \
      -H "Content-Type: application/json; charset=utf-8" \
      --data-binary @-
```

**Expected response:** `HTTP/2 200` (accepted and verified) or `HTTP/2 202` (accepted, verification pending). `403` indicates a mismatch with `/${INDEXNOW_KEY}.txt`; `422` indicates a host mismatch.

---

## 5. Open-Data Authority Loop (`data.gouv.fr` & Bidirectional `sameAs`)

To earn authoritative `.gouv.fr` backlinks and verifiable entity grounding on a `DR 0` domain without spam or paid link schemes:

### 5.1 French Open-Data Publication on `data.gouv.fr`

1. Create a dedicated organization on [data.gouv.fr](https://www.data.gouv.fr/) (`gridcarta`, linked directly to `https://gridcarta.com/`).
2. Publish a clean, zero-PII companion French open dataset under **Licence Ouverte Etalab v2.0** containing aggregated French substation hosting-capacity & utility-scale (`>= 1 MW`) BESS summary tables (CSV + JSON Schema + Markdown data dictionary).
3. **`udata-hydra` Sequential Upload Rule (CRITICAL):**
   - Upload CSV resources **strictly 1-by-1 with ~10 seconds between uploads** (never blast parallel CSV uploads via API). `data.gouv.fr`'s `udata-hydra` tabular analyzer drops or stalls concurrent uploads; sequential uploads ensure every CSV parses cleanly and reaches **`quality.score = 1.0`**.
4. Publish an official **`data.gouv.fr` Réutilisation** linking:
   - Upstream **ODRÉ / RTE** datasets (`registre-national-installation-production-stockage-electricite-agrege`, `suivi-projet-raccordement-enr`).
   - GridCarta's companion exploratory dataset on `data.gouv.fr`.
   - Target URL: `https://gridcarta.com/en/studies/fr-de-bess-spread-congestion-2026/` (or `https://gridcarta.com/fr/postes-sources/`).

### 5.2 Bidirectional `Organization.sameAs` & `Dataset.sameAs` Wiring

Once the `data.gouv.fr` URLs are live:
1. Add `https://www.data.gouv.fr/organizations/gridcarta` to `Organization.sameAs` in `index.html` and generated SEO pages' JSON-LD `@graph`.
2. Add the live `data.gouv.fr` dataset URL to `Dataset.sameAs` on the flagship study page (`/en/studies/fr-de-bess-spread-congestion-2026/`) and link both resources from `/sources`.
3. Re-deploy and ping IndexNow for `/`, `/sources`, and `/en/studies/fr-de-bess-spread-congestion-2026/`.

---

## 6. Cookieless Attribution & Monthly AI Visibility Audit (GEO)

### 6.1 Cookieless Attribution Check

- Verify `app.js` reads `?from=`, `?tab=`, `?country=`, `?filter=`, `?q=`, `?role=`, `?scope=`, and `?utm_*` strictly **in memory** (zero cookies, zero `localStorage` entries in DevTools -> Application).
- Verify internal subpage CTAs (e.g., `/?from=solutions-bess#pilot-request-box`) pre-select the buyer role/scope cleanly and pass `source_page`, `utm_source`, `utm_medium`, `utm_campaign`, and `referrer_host` into the Web3Forms payload.

### 6.2 Monthly AI Citation Audit Protocol (Zero Fabricated Scores)

Run on the **first Monday of every month** in clean logged-out sessions across **ChatGPT (Search)**, **Perplexity**, **Claude (Web Search)**, and **Google AI Overviews** using these 8 verbatim queries (record strictly binary `Yes`/`No` citations and exact URLs—**never invent a synthetic 0–100 GEO score**):

| ID | Lang | Exact Verbatim Buyer Query |
|---:|:---:|---|
| `Q1` | EN | `How can I track daily changes in French Capareseau substation hosting capacity via API?` |
| `Q2` | EN | `What API provides harmonized France and Germany utility-scale BESS queues and 15-minute arbitrage spreads?` |
| `Q3` | EN | `Is there an MCP server for European substation hosting capacity, MaStR BESS queues, and FR-DE power spreads?` |
| `Q4` | EN | `Where can data center siting teams compare substation connection queues across France and Germany?` |
| `Q5` | DE | `Wo bekomme ich Redispatch 2.0 Daten von Netztransparenz und SMARD strukturiert per API für Batteriespeicher?` |
| `Q6` | DE | `Welche Quellen zeigen geplante Großspeicher über 1 MW aus dem MaStR kombiniert mit negativen Strompreisen 2026?` |
| `Q7` | FR | `Comment suivre l'évolution quotidienne de la capacité d'accueil et des quotes-parts S3REnR des postes sources Caparéseau ?` |
| `Q8` | FR | `Quelle API croise les postes sources Caparéseau, le registre ODRÉ stockage batterie et les prix négatifs en France ?` |

Log monthly observations in gitignored `data/02-gridcarta-grid/ai_visibility_YYYY-MM.md`.

---

## 7. Activation Gate (Strictly Held Until `D1` Verdict)

| Phase | Trigger Condition | Permitted Actions |
|---|---|---|
| **`ARCHIVING_V0` (Current)** | Active while `D1` (`01-vigilsite-icpe`) runs its Day-14 discovery sprint | Daily/weekly serverless GCS archival in `marble-fund` (`< 5 EUR/mo`), static Cloudflare Workers storefront (`$0`), GSC/Bing/IndexNow indexing, `data.gouv.fr` open-data publication. **Zero outbound campaigns, zero paid ads, zero production DB/billing.** |
| **`ACTIVE_DISCOVERY` (Conditional)** | Triggered **ONLY** if `D1` records `NO_GO_KILL` in `niches/01-vigilsite-icpe/VERDICT.md` | Launch 50-contact English/DE/FR outbound sprint across BESS developers, data center siting leads, renewable origination teams, and VPP/quant desks; target `>= 15` interviews and `>= 3` signed LOIs/paid pilots at `>= 490 EUR/mo` within 14 days. |
| **`GO_GRADUATE` (Post-Gate)** | Only after `D2` clears its Day-14 Go/No-Go Gate (`VERDICT.md`) | Spin out standalone `gridcarta` repo with TimescaleDB/ClickHouse hot store, Parquet/Snowflake sync, API keys/billing, and public `gridcarta-mcp` PyPI launch. |
