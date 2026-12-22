# GridCarta (`gridcarta.com`)

Harmonized European grid hosting capacity, cumulative daily overwrite diffs (`Caparéseau` FR, `ODRÉ` FR, `MaStR` DE, `NESO` GB), and 15-minute wholesale spread telemetry (`SMARD.de`) for BESS developers, AI data center siting teams, and VPP optimizers.

Originated from `kcaddt/daas-labs` (`D2 · 02-gridcarta-grid`).

## Quickstart

```bash
# 1. Sync dev environment (Python 3.12+ via uv)
uv sync

# 2. Run static analysis and full security/SEO/collector/dataset test suite
uv run ruff check .
uv run mypy .
uv run pytest -v

# 3. Preview static storefront locally (127.0.0.1 only)
uv run python -m http.server 8000 --bind 127.0.0.1 --directory sample/sandbox
```

## Repository Structure

```text
gridcarta/
├── GEMINI.md                  # 90-120d Canary PLG rules, scope locks & memory isolation
├── NICHE_BRIEF.md             # Market thesis, unit economics & Go/No-Go gates
├── wrangler.jsonc             # Cloudflare Workers Static Assets config (./sample/sandbox)
├── pyproject.toml             # Isolated uv / ruff / mypy / pytest configuration
├── infra/
│   ├── Dockerfile             # Pure-stdlib Python 3.12 non-root Cloud Run Job image
│   └── DEPLOY_GCP_RUNBOOK.md  # marble-fund GCS / Cloud Run / Scheduler deployment runbook
├── sample/
│   ├── gridcarta_v0/          # Pure-stdlib collector, diff engine, dataset & SEO builders
│   ├── sandbox/               # Deployed gridcarta.com static storefront & 31 SEO pages
│   ├── seo_content/           # Structured vertical & guide inputs for build_seo_pages.py
│   └── schema.json            # Draft 2020-12 Grid Node Telemetry JSON Schema
├── discovery/                 # Anonymized interview log, SEO keyword map & probe CLI
├── growth/                    # SEO/GEO & Cloudflare deployment runbook
├── tests/                     # 249 automated tests (collector, NESO diffs, security, SEO)
└── data/                      # Gitignored local lakehouse snapshots & probe outputs
```

## Deployment

- **Storefront (`gridcarta.com`):** Deployed automatically via **Cloudflare Workers Git Integration** connected to `kcaddt/gridcarta` (Root directory `/`, Deploy command `npx wrangler deploy`).
- **Archiver (`marble-fund`):** Built from repo root with `gcloud builds submit . --region=europe-west1 ...` using [`infra/Dockerfile`](infra/Dockerfile) (see [`infra/DEPLOY_GCP_RUNBOOK.md`](infra/DEPLOY_GCP_RUNBOOK.md)).
