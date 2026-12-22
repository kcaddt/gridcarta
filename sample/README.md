# GridCarta Data Pipeline & Static Storefront (`sample/`)

> **Status:** `CANARY_PLG_90D` (active in standalone repository `kcaddt/gridcarta`, running under 90–120 day Canary PLG validation per [`GEMINI.md`](../GEMINI.md)).

## Components

- [`gridcarta_v0/`](gridcarta_v0/) — Pure-stdlib Python 3.12 collector (`Caparéseau` FR, `ODRÉ` FR, `SMARD.de` 15-min FR/DE prices, `MaStR` DE utility BESS `>= 1 MW`, `NESO` GB TEC + Embedded Registers, optional `Netztransparenz`/`ENTSO-E`), point-in-time overwrite diff engine, dataset builder (`build_dataset.py`), and static SEO generator (`build_seo_pages.py`).
- [`sandbox/`](sandbox/) — Deployed `gridcarta.com` static storefront (`35` HTML pages including `31` generated SEO pages and `26` canonical `sitemap.xml` URLs; see [`sandbox/README.md`](sandbox/README.md)).
- [`schema.json`](schema.json) — Draft 2020-12 Grid Node Telemetry JSON Schema.
