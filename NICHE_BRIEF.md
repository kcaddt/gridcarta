# Niche Brief — `D2` (`02-gridcarta-grid` / `GridCarta`)

- **Priority:** `#2` (Weighted Score: **4.18 / 5**)
- **Status:** `CANARY_PLG_90D` *(standalone repo `kcaddt/gridcarta`, spun out from `daas-labs` `2026-12-22`; 90–120 day Canary PLG validation window running in parallel with `D1`)*
- **Target Brand:** `gridcarta.com` *(purchased `2026-12-15` after swarm SEO/RDAP/Wayback/collision audit; clean backups: `gridtabula.com`, `gridsonde.com`; replaced `nodalindex.com` due to EU zonal vs US-LMP mismatch & EEX `Nodal Exchange` proximity; rejected `gridcapa.com` due to RTE/FARAO `github.com/gridcapa` collision)*
- **Programmatic SEO Silos (Single Root):** `/en/substations/...` (`x-default`), `/de/umspannwerke/...`, `/de/redispatch/...`, `/fr/postes-sources/...`, `/en/queues/bess/...`, `/api`, `/docs`, `/mcp` (`api.gridcarta.com` strictly `noindex`).
- **Launch Scope:** **France + Germany (English from Day 1)** -> Spain (`REE eSIOS`) & Italy (`Terna`). **Do NOT launch France-only:** cross-border harmonization + German `Redispatch 2.0`/curtailment pain is the core product.

---

## 1. Exact Data Product & Structural Moat

- **Problem:** Europe faces a `> 700 GW` grid connection bottleneck (`> 17 GW` on French HTB *Maxi BESS* alone per Solmeria 2026) with direct competition between grid-scale BESS (`> 1.5 GW` in France) and AI data centers (`100–200+ MW` sites). Data is balkanized across `40` ENTSO-E TSOs, `~2,200–2,300` French Enedis/RTE substations (`Caparéseau`), and `~800–850` German DSOs (`MaStR`, `SMARD`, `Netztransparenz` / `Redispatch 2.0`).
- **Differentiation vs Incumbents:**
  - `Capacitypedia` (`tsodsoplatform.eu`, launched May 22, 2026): visual directory linking to national maps — **no unified high-frequency API, no historical delta time-series**.
  - `GridChecker` (`gridchecker.com`): proves European WTP (`149 EUR` HT/station, `1,490 EUR` HT/country) with historical archive back to 2009 — **but delivers CSVs by email in 1 working day** with no self-serve API, curtailment/aFRR streams, or MCP server.
  - `Fraunhofer Energy-Charts`: free tier throttled at `~2 req/min` with commercial reuse restrictions on select price feeds.
  - `Modo Energy` / `EnAppSys` / `Pexapark`: closed enterprise quote-gated platforms rather than a developer-first `GridStatus.io` PLG API.
- **Core Moat:** Harmonized cross-border schema (`FR + DE` MVP) + **point-in-time daily hosting-capacity deltas** (tracking which substations opened or saturated over time) + unified **curtailment/Redispatch 2.0 + negative prices + aFRR/mFRR balancing** via REST API, open-source Python library, Parquet/Snowflake sync, and MCP server.

---

## 2. Target Economics & Storage Baseline (Working Estimates — Validate in Interviews)

- **Pricing Structure Hypothesis (`GridStatus.io` Blueprint):** Open-source Python library + Free API (`250 req` / `250k rows/mo` + MCP) -> Pro (`490 EUR/mo`, 1 country, `25M rows/mo`) -> Team Multi-Country (`1,200 EUR/mo`, `FR+DE+ES`, `100M rows/mo`) -> Enterprise (`2,500–4,500 EUR/mo`, Snowflake/S3 sync, SLA). Conservative blended ARPA target: **`~750 EUR/mo`** (anchored on `GridStatus.io` Pro `~500 USD/mo` and `GridChecker` `1,490 EUR/country` one-off).
- **Direct Operating Cost Estimate:** `~300–600 EUR/mo` (TimescaleDB/ClickHouse + ingestion workers + R2/S3 Parquet + RC Pro; zero LLM cost, but watch founder maintenance time on German DSO long tail).
- **Storage Sizing:** MVP (`FR + DE`, 5y TSO history + daily snapshots + Redispatch) `~15–40 GB` compressed hot DB (`~100–250 GB` raw) + `~10–30 GB` cold Parquet; Annual growth (5 countries) `~5–15 GB/yr` compressed. Stay strictly on `15-min` ISP / daily snapshots (never ingest paid tick-by-tick intraday orderbooks).

---

## 3. Pre-Committed Validation Gates (90–120 Day Canary PLG)

- **Live Canary Foundation:** Static FR + DE storefront (`gridcarta.com`) + uninterrupted daily/weekly FR/DE/GB (`Caparéseau`, `ODRÉ`, `SMARD`, `MaStR`, `NESO`) GCS archiver in GCP `marble-fund` (`gs://gridcarta-lakehouse`, `gridcarta-collector-job` `v0.2.0`) + upcoming lightweight self-serve API key / explorer portal (`app.gridcarta.com`, zero billing, `< 10 EUR/mo`, founder alerts on pro signups and quota thresholds).
- **Day-45 Distribution Check:** Verify GSC indexation, impressions growth, and `>= 1–2` off-site distribution pushes (GitHub/MCP registries, energy/BESS communities, or targeted outreach).
- **Day-90 / Day-120 Go/Kill Gate:** `GO_GRADUATE` (enable billing & full MVP) iff **`>= 3` paid pilots or priced LOIs at `>= 490 EUR/mo`**, confirming clear differentiation over `Capacitypedia` + `GridChecker` + raw `ENTSO-E`; otherwise `NO_GO_KILL` (halt Cloud Schedulers, archive repo, log post-mortem in `daas-labs/docs/memory/graveyard_and_traps.md`).
