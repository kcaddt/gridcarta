# 48-Hour Throwaway Sample — `02-gridcarta-grid`

> **Status:** `QUEUED` — do NOT build until `01-vigilsite-icpe` finishes its 14-day verdict with `NO_GO_KILL`.

## Planned 48h Sample Scope (Upon Activation)

1. Fetch current hosting capacity snapshots for 10 congested French substations (`Caparéseau` / `data.gouv.fr`) + 10 German high-curtailment grid zones (`SMARD` / `MaStR` / `ENTSO-E`).
2. Align `15-minute` ISP timestamps (`UTC`) across `FR` and `DE` for: Day-Ahead negative-price hours, Redispatch/curtailment volumes, and balancing (`aFRR`) reference series over the latest 90 days.
3. Output one clean, unified JSON/CSV/Parquet sample into gitignored `data/02-gridcarta-grid/` and a 1-page visual congestion summary for LinkedIn/email outreach to `FR + DE` BESS & data center teams.
