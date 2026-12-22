# GridCarta (`gridcarta.com`) — Engineering & Validation Rules

## 1. Mission & Validation Stage ("Canary PLG — 90–120 Days")

`gridcarta` is a standalone European grid-telemetry Data-as-a-Service (DaaS) product delivering harmonized FR + DE (+ silent GB NESO) hosting capacity, cumulative daily overwrite diffs, utility-scale BESS queues, and 15-minute wholesale spreads via REST API, Parquet, and MCP. Originated from `kcaddt/daas-labs` (`D2`).

- **Validation Window:** **90 days** default (extensible to **120 days max** only if organic search impressions, developer signups, or pro API usage show clear upward momentum at Day 90).
- **Canary Lightweight Portal Scope (Permitted Pre-`GO_GRADUATE`):**
  - Static SEO/GEO storefront (`gridcarta.com` on Cloudflare Workers Static Assets) + continuous GCP `marble-fund` cold-storage archiver (`gridcarta-collector-job` -> `gs://gridcarta-lakehouse`) + lightweight self-serve API key & explorer portal (`app.gridcarta.com` — magic-link auth, serverless free-tier DB, capped free-tier API key on 200-site sample + 90d spreads, founder Canary alerts on `SIGNUP_PRO` / `QUOTA_80PCT` / `UPGRADE_REQUEST`).
  - Operating infra budget strictly capped at **`< 10 EUR/mo`** (excluding founder time).
  - **Reference Context:** See [`docs/CONTEXT_AND_ARCHITECTURE.md`](docs/CONTEXT_AND_ARCHITECTURE.md) for verified FR/DE/GB upstream feeds, live `marble-fund` archiver baseline, pricing benchmarks, and lightweight portal architecture options.
- **Strictly Prohibited Pre-`GO_GRADUATE`:**
  - Billing / Stripe checkout, multi-team RBAC, bankable dispatch/revenue-stacking modeling suites, paid intraday orderbook feeds, and user-triggered live upstream scraping.
- **Mandatory Checkpoints:**
  - **Day-45 Distribution Check:** Verify GSC indexation, impressions growth, and `>= 1–2` off-site distribution pushes (GitHub/MCP registries, open-data/energy communities, or targeted outreach) to prevent false-negative verdicts.
  - **Day-90 / Day-120 Go/Kill Gate:** `GO_GRADUATE` (enable billing & full MVP) iff **`>= 3` paid pilots or priced LOIs at `>= 490 EUR/mo`**; otherwise `NO_GO_KILL` (halt Cloud Scheduler jobs, archive repo, log post-mortem in `daas-labs/docs/memory/graveyard_and_traps.md`).

---

## 2. Tooling, Security, GCP & Memory Isolation

- **Language:** Strictly **English** for all code, docstrings, comments, docs, and commit messages. Localized FR/DE SEO copy is strictly confined to `sample/sandbox/` and `sample/seo_content/`.
- **Python Environment:** Strictly `uv` (`uv run`, `uv add`) and Python `3.12+` with `[[tool.uv.index]] url = "https://pypi.org/simple" default = true`. Keep `sample/gridcarta_v0/` pure-stdlib where possible so the Cloud Run container stays minimal. Never add external dependencies without explicit user confirmation.
- **Zero-PII Hygiene:** Strictly corporate utility-scale assets (`>= 1 MW`, natural persons excluded on MaStR `AnlagenbetreiberPersonenArt == 518`). Never commit `data/`, `.env`, API keys, or prospect PII.
- **GCP Resource Convention:** Provision all GCP resources strictly in project **`marble-fund`** (`europe-west1`) prefixed with **`gridcarta-*`** (`gs://gridcarta-lakehouse`, `gridcarta-collector-job`, `gridcarta-daily-sync`, `gridcarta-weekly-sync`).
- **Strict Memory Isolation:** Restrict Jetski long-term memory reads/writes strictly to `<JETSKI_MEMORY_ROOT>/projects/daas-gridcarta*.md` and `<JETSKI_MEMORY_ROOT>/projects/daas-domains-and-niches.md`. Never read or modify global `preferences.md` or unrelated project memories (`wann-*`, `somas-*`, `opti-bag*`, etc.).
