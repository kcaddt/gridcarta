# GridCarta — Empirical Context, Live Archiver & Lightweight Portal Architecture

Self-contained engineering and commercial reference distilled from `daas-labs` discovery research (`2026-12`) so fresh sessions inside `kcaddt/gridcarta` have full context without cross-repo dependencies.

---

## 1. Verified Live Upstream Feeds & Legal Licenses

All active sources carry explicit open-data commercial reuse rights and zero personal PII (`>= 1 MW` corporate utility assets only):

| Country / Source | Access & License | Key Empirical Findings & Quirks |
|---|---|---|
| **FR `Caparéseau`** (`capareseau.fr`) | Zero auth · explicit reuse in `mentions-legales` w/ attribution | Daily national CSV (`3,116` substations, `388 KB`) + 12 regional WGS84 JSONs (`INFO_CR`/`INFO_NA` headroom, `INFO_FAS3R` queue, `INFO_TX`, `INFO_QP`, planned works). Overwrites daily -> core point-in-time diff moat. *(Legacy `opendata.agenceore.fr` `410` & `data.enedis.fr` `404` deprecated.)* |
| **FR `ODRÉ` API v2.1** | Zero auth · Etalab v2.0 | `registre-national-installation-production-stockage-electricite-agrege-311225` (`748` storage units, `1,573.1 MW`, `470` substations matched 1:1 on `postesource == Caparéseau Code`) + `2017–2024` history + `suivi-projet-raccordement-enr`. |
| **DE & FR `SMARD.de`** | Zero auth · `Bundesnetzagentur \| SMARD.de`, CC BY 4.0 | Native 15-min (`quarterhour`) Day-Ahead wholesale prices for `DE-LU` (`4169`) and `FR` (`254`), plus DE Load (`410`), Wind Onshore (`4067`), Wind Offshore (`1225`), Solar PV (`4068`). Multi-partition chronological merge (`_load_merged_smard_series`) required so daily partitions never truncate `2022–2026` backfill. |
| **DE `MaStR`** | Zero auth · `DL-DE-BY-2.0` | Kendo JSON filter syntax requires German display labels. Strictly exclude `AnlagenbetreiberPersonenArt == 518` (natural persons -> zero PII) and pumped hydro (`Pumpspeicher`), yielding `~1,350` corporate utility BESS `>= 1 MW` (`~18.9 GW` operating + planned). |
| **GB `NESO` (Silent Archive)** | Zero auth · NESO Open Data | `api.neso.energy` TEC (`2,195` rows) + Embedded (`555` rows) registers (`1,644` BESS, `0` PII). Key rows strictly by `{register}:{project_number}` (`PRO-...-1/-2`) because Salesforce `Project ID` repeats across phased stages. Diffs capture Tue/Fri overwrites (`CONNECTION_DATE_SHIFT`, `GATE_TRANSITION`, `STATUS_TRANSITION`, `CAPACITY_CHANGE`). |
| **Optional Feeds** | Secret Manager (`marble-fund`) | `Netztransparenz` Redispatch 2.0 & `ENTSO-E` `aFRR`/`mFRR` cleanly return `SKIPPED_NO_CREDENTIALS` until secrets are populated. |
| **Wave 2 Probe (`2026-12-21`)** | Research baseline | **GB DSO (`UKPN` + `NGED`)** GREEN (`CC BY 4.0`, zero auth); **NL (`Netbeheer Nederland`)** BLOCKED (no public bulk API -> skip); **ES (`ree.es`)** monthly `.xlsx` secondary; **BE (`Elia` / `Fluvius`)** secondary. |

---

## 2. Live GCP Archiver Stack (`marble-fund`, `europe-west1`)

- **Bucket:** `gs://gridcarta-lakehouse` (pure `STANDARD`, UBLA, PAP, CSEK-restricted, Soft Delete 7d; `< 0.50 EUR/mo`).
- **Container & Job:** `europe-west1-docker.pkg.dev/marble-fund/gridcarta-containers/gridcarta-collector:v0.2.0` running on Cloud Run Job `gridcarta-collector-job` under least-privilege SA `gridcarta-collector@marble-fund.iam.gserviceaccount.com`.
- **Schedules:** `gridcarta-daily-sync` (`15 6 * * *` UTC) and `gridcarta-weekly-sync` (`0 4 * * 0` UTC). Future builds run directly from repo root (`gcloud builds submit .`, see [`infra/DEPLOY_GCP_RUNBOOK.md`](../infra/DEPLOY_GCP_RUNBOOK.md)).

---

## 3. Competitive & Pricing Anchors (`2026-12`)

- **`GridStatus.io` (US blueprint):** Open-source Python library + Free API (`250 req` / `500k rows/mo`) -> Pro `~500 USD/mo` -> Enterprise Snowflake.
- **`GridChecker` (EU proof of WTP):** `149 EUR` HT/station, `1,490 EUR` HT/country delivered as manual emailed CSVs in 1 business day (zero self-serve API/MCP).
- **`Capacitypedia` (`tsodsoplatform.eu`):** Visual directory linking out to national maps (no unified API, no historical delta series).
- **`GridScouter` (`€49–159/mo`):** UI siting map; **`entsoemcp.com`:** free raw ENTSO-E MCP; **`Fraunhofer Energy-Charts`:** free tier throttled (`~2 req/min`) with commercial price-feed restrictions.
- **Locked Public Copy Rules:** Never display visible `"pilot"` / `"pilote"` / `"60-day"` / `"V0"` labels on public HTML pages; display **`25.9 GW`** FR headroom (`37.7 GW` queue) rather than small archive-day counters; keep `12×24h` SMARD heatmaps inside `/en/studies/fr-de-bess-spread-congestion-2026/`.

---

## 4. Lightweight Canary Portal Architecture Options (Decision Pending)

GridCarta's Canary lightweight portal (`app.gridcarta.com` + `api.gridcarta.com`) is **data/API-first** (self-serve API key on the 200-site sample + 90-day spreads + lightweight substation explorer/CSV/Parquet download + founder Canary alerts on `SIGNUP_PRO` / `QUOTA_80PCT` / `UPGRADE_REQUEST`; zero billing pre-`GO_GRADUATE`).

> **Rejected Pattern — GCS as Transactional Database:** Do **NOT** use GCS JSON objects for accounts, magic-link tokens, API keys, or rate-limit counters (no atomic transactions, ~1 write/s/object ceiling, concurrent-write hazards). Keep GCS strictly for the `bronze/`/`silver/`/`gold/` telemetry lakehouse.

| Option | Stack | Trade-Offs |
|---|---|---|
| **Option A — 100% Python & GCP (`marble-fund`)** | Static front on **Cloudflare** + **Cloud Run** FastAPI (`europe-west1`, `min-instances=0`) reading pre-built Parquet/JSON slices from `gs://gridcarta-lakehouse` + **Firestore Native** (`eur3` free tier) for magic-link auth, hashed API keys, rate-limit counters, and Canary alert flags. | 100% Python + single GCP project `marble-fund` alongside `gridcarta-collector-job`. Cold start `~1s`; 2 clouds (CF + GCP). |
| **Option B — Edge-Native Cloudflare + Python Batch** | **Cloudflare Worker** (`app.gridcarta.com` / `api.gridcarta.com`) + **Cloudflare D1** (SQLite free tier) for auth/API keys/quotas/metadata + **R2 or GCS** pre-built gold JSON/Parquet slices, fed daily by existing `gridcarta-collector-job` (`marble-fund`). | `$0` idle HTTP runtime, `0` cold start, `0` CORS, true SQL. Introduces TypeScript alongside Python. |

### Non-Negotiable V1 Security Invariants (Both Options)
1. **Passwordless Magic-Link Auth & Hashed API Keys:** `256-bit` tokens stored strictly as SHA-256 hashes; `__Host-session` (`HttpOnly; Secure; SameSite=Lax`) cookie + CSRF on mutations; API keys displayed once on creation.
2. **Strict Tenant Isolation & Rate Limiting:** Server-side `user_id` ownership checks on saved substation watchlists/keys + atomic per-key rate limiting so free keys cannot abuse egress.
3. **Zero User-Triggered Upstream Scraping:** All API/explorer responses read strictly from pre-built `gold/` snapshots in `gs://gridcarta-lakehouse` (or D1/R2 sync).
