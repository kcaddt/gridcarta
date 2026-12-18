# GridCarta V0 — GCP Deployment & Security Runbook (`marble-fund`)

> [!CAUTION]
> **NO MUTATING COMMANDS HAVE BEEN EXECUTED.** Every `gcloud` command in Section 3 is provided strictly for explicit operator review and confirmation before execution. Do not run mutating provisioning commands without reviewing the Phase 1 security findings and confirming the Phase 2 Draft Bucket Creation Plan below.

> [!NOTE]
> **Scope & Governance (`GEMINI.md` Time-Asymmetric Moat Exception):**
> - Niche `D2` (`02-gridcarta-grid` / `gridcarta.com`) operates under `ARCHIVING_V0` to accumulate irreversible daily hosting-capacity and grid-queue deltas (`bronze/` -> `silver/` -> `gold/`) at `< 5 EUR/mo`.
> - All GCP resources live strictly in project **`marble-fund`** (`projectNumber: 880548813542`) and carry the mandatory **`gridcarta-`** prefix (`gridcarta-lakehouse-marble-fund`, `gridcarta-collector@marble-fund.iam.gserviceaccount.com`, `gridcarta-containers`, `gridcarta-collector-job`, `gridcarta-daily-sync`, `gridcarta-weekly-sync`, `gridcarta-entsoe-api-token`, `gridcarta-netztransparenz-client-id`, `gridcarta-netztransparenz-client-secret`).
> - **Zero PII:** Only corporate/industrial utility-scale (`>= 1 MW`) grid and market telemetry is ingested.

---

## 0. Preflight Account, API & Baseline Inventory (`2026-12-18`)

Read-only `gcloud` preflight checks executed on `2026-12-18` (Google Cloud SDK `596.0.1`, without modifying `gcloud config`):

- **Active default `gcloud` account:** The workstation default account (`core/project = marble-fund`, `billing/quota_project = marble-fund`, `context_aware/use_client_certificate = true`) failed headless token refresh with a WebAuthn security-key challenge (`cannot connect to SSH_AUTH_SOCK`).
- **Verified credentialed account with live `marble-fund` access:** The project owner's personal GCP account listed in `gcloud auth list` was verified read-only via per-command `--account="<your-gcp-account-email>"` (project `marble-fund` is `ACTIVE`, `projectNumber: 880548813542`, standalone personal project with no Cloud Organization `parent`).
- **Required GCP APIs already enabled in `marble-fund`:** `storage.googleapis.com`, `run.googleapis.com`, `cloudscheduler.googleapis.com`, `artifactregistry.googleapis.com`, `cloudbuild.googleapis.com`, `secretmanager.googleapis.com`, `iam.googleapis.com`, `iamcredentials.googleapis.com`, `logging.googleapis.com`, `monitoring.googleapis.com`.
- **Pre-existing `gridcarta-*` resources in `marble-fund`:** None found (clean slate across GCS bucket check, IAM service accounts, Artifact Registry `europe-west1`, Cloud Run Jobs `europe-west1`, Cloud Scheduler `europe-west1`, and Secret Manager).

All commands in Section 3 explicitly pass `--account="${GCLOUD_ACCOUNT}"` (`export GCLOUD_ACCOUNT="<your-gcp-account-email>"`) and include the mandatory inline `CLOUDSDK_METRICS_ENVIRONMENT` attribution prefix without mutating persistent `gcloud config`.

---

## 1. Phase 1: Project-Level Security Posture Assessment (`marble-fund`)

A secure Cloud Storage bucket configuration relies on secure project-level baseline controls. All four Phase 1 read-only checks were executed against `--project=marble-fund` on `2026-12-18`:

| Check | Target / Constraint | Observed Result (`2026-12-18`) | Status | Notes |
| :--- | :--- | :--- | :---: | :--- |
| **TLS 1.2** | `constraints/gcp.restrictTLSVersion` | `PERMISSION_DENIED (SERVICE_DISABLED)`: `orgpolicy.googleapis.com` has not been used in `marble-fund` or is disabled | ❌ | Marked Insecure per baseline policy (older TLS versions allowed by default) |
| **HTTPS Only** | `constraints/storage.secureHttpTransport` | `PERMISSION_DENIED (SERVICE_DISABLED)`: `orgpolicy.googleapis.com` has not been used in `marble-fund` or is disabled | ❌ | Marked Insecure per baseline policy (non-HTTPS transport not blocked via Org Policy) |
| **Restrict HMAC** | `constraints/storage.restrictAuthTypes` | `PERMISSION_DENIED (SERVICE_DISABLED)`: `orgpolicy.googleapis.com` has not been used in `marble-fund` or is disabled | ❌ | Marked Insecure per baseline policy (HMAC key creation not restricted via Org Policy) |
| **Project Liens** | `gcloud alpha resource-manager liens list` | `[]` (empty list) | ❌ | No active deletion-protection liens exist on `marble-fund` |

> [!WARNING]
> **Security Posture Warning (`marble-fund`):** All four project-level security baseline checks currently evaluate to **❌ Insecure**. Review and apply the remediation recommendations below before promoting GridCarta beyond `ARCHIVING_V0` lab mode.

### Remediation Recommendations

1. **TLS 1.2 Enforcement (`constraints/gcp.restrictTLSVersion`):**
   - Enable the Organization Policy API (`orgpolicy.googleapis.com`) and enforce `constraints/gcp.restrictTLSVersion` to deny `TLS_VERSION_1` and `TLS_VERSION_1_1`.
   - *Standalone project caveat:* `marble-fund` currently has no `parent` Cloud Organization. Google Cloud Organization Policy constraints require migrating the project under a Cloud Organization (Cloud Identity / Google Workspace). Until migrated, GridCarta's Python 3.12 `urllib` client enforces TLS 1.2+ by default over `https://storage.googleapis.com`.
2. **HTTPS Only (`constraints/storage.secureHttpTransport`):**
   - Once under a Cloud Organization with `orgpolicy.googleapis.com` enabled, enforce `constraints/storage.secureHttpTransport` (`spec.rules[0].enforce = true`) to block plaintext HTTP Cloud Storage requests.
   - *Interim mitigation:* `gridcarta_v0/storage_sink.py` hardcodes `https://storage.googleapis.com` endpoints only.
3. **Restrict HMAC Keys (`constraints/storage.restrictAuthTypes`):**
   - Once under a Cloud Organization with `orgpolicy.googleapis.com` enabled, enforce `constraints/storage.restrictAuthTypes` to deny `in:ALL_HMAC_KEY_AUTH_TYPES` (`AWS_SIGNATURE_V2`, `AWS_SIGNATURE_V4`).
   - *Interim mitigation:* `gridcarta-collector` uses short-lived OAuth2 bearer tokens from the Cloud Run Metadata Server (`roles/storage.objectUser` only — no `storage.hmacKeys.*` permissions) and never creates HMAC keys.
4. **Project Liens (Accidental Deletion Protection):**
   - Create an active project lien on `marble-fund` to prevent accidental project deletion (requires `resourcemanager.projects.updateLiens`):

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud alpha resource-manager liens create \
    --project=marble-fund \
    --account="${GCLOUD_ACCOUNT}" \
    --restrictions=resourcemanager.projects.delete \
    --reason="Protect marble-fund and GridCarta historical delta archive from accidental deletion" \
    --origin="gridcarta-runbook"
```

---

## 2. Phase 2: Draft Bucket Creation Plan

Based on GridCarta's requirements (low-cost EU cold archival of immutable `bronze/` raw snapshots alongside hot `silver/` & `gold/` daily datasets accessed by Cloud Run Jobs in the same region), the bucket is designed as a **Regional Medallion Archive & Operational Data Lakehouse** (combining *Long-Term Archive* tiering with *Regional Co-location* to eliminate cross-region egress):

### Proposed Configurations

* **Bucket Name**: `gs://gridcarta-lakehouse-marble-fund` (**✅ Available** — verified `not found: 404` via global `gcloud storage buckets describe` on `2026-12-18`)
* **Project**: `marble-fund` (`880548813542`)
* **Location**: `europe-west1` (Belgium, Regional — co-located with Cloud Run Job `gridcarta-collector-job` and Artifact Registry `gridcarta-containers` to achieve zero inter-region egress and maintain EU data residency)
* **Storage Class**: `STANDARD` (Default; explicit OLM transitions govern `bronze/` while `silver/` and `gold/` remain `STANDARD`; Autoclass is intentionally **disabled** because GCS forbids combining Autoclass with `SetStorageClass` / `matchesStorageClass` lifecycle rules)
* **Uniform Bucket-Level Access (UBLA)**: Enabled (`--uniform-bucket-level-access`) (✅ Secure Default)
* **Public Access Prevention (PAP)**: Enforced (`--public-access-prevention`) (✅ Secure Default — lakehouse is strictly private; static public sandbox deploys separately via Cloudflare Workers)
* **Encryption Enforcement**: CSEK Restricted (`gmekEnforcement: NotRestricted`, `cmekEnforcement: NotRestricted`, `csekEnforcement: FullyRestricted`, Google-managed encryption key default for `< 5 EUR/mo` V0 budget; CMEK can be added upon graduation) (✅ Secure Default)
* **Soft Delete**: Enabled (`7d`, `--soft-delete-duration=7d`) (✅ Secure Default)
* **Retention Lock (Bucket Lock / Object Lock)**: Not enabled in `ARCHIVING_V0` lab mode. *(Caution: if ever added post-graduation, locking a Bucket Lock or Object Lock policy is **permanent and irreversible** — no administrator or Google Cloud Support can shorten or remove a locked retention policy until expiration.)*
* **Use-case specific settings**:
  * **Object Lifecycle Management (`niches/02-gridcarta-grid/infra/gcs_lifecycle.json`)**:
    * `AbortIncompleteMultipartUpload` after `7` days (all prefixes).
    * `bronze/` prefix: transition `STANDARD` -> `NEARLINE` at `90` days; transition `STANDARD`/`NEARLINE` -> `COLDLINE` at `365` days.
    * `silver/` and `gold/` prefixes: excluded from transition rules, remaining `STANDARD` indefinitely.
    * **Prefix invariant:** Keep `GRIDCARTA_ARCHIVE_PREFIX` empty (`""`) on the Cloud Run Job so keys start literally with `bronze/`, `silver/`, `gold/` and match `matchesPrefix: ["bronze/"]`.
  * **Governance Labels**: `product=gridcarta,niche=02-gridcarta-grid,env=v0-archive,cost-center=daas-labs`.
    * *Important `gcloud` constraint:* **Bucket labels cannot be set during bucket creation via `gcloud storage buckets create`** and MUST be applied immediately afterward in a single `gcloud storage buckets update --update-labels=...` command.
* **Other Recommendations (Monitoring, Logging & Storage Intelligence)**:
  * **Cloud Monitoring & Billing Budget**: Configure a `5 EUR/mo` Cloud Billing budget alert for `marble-fund` (scoped to label `product:gridcarta`), plus Cloud Monitoring alert policies on Cloud Run Job execution failures (`run.googleapis.com/job/completed_execution_count` where `result = "failed"`) and unexpected GCS bucket object-count/byte drops (`storage.googleapis.com/storage/object_count`, `storage.googleapis.com/storage/total_bytes`).
  * **Cloud Logging & Audit Logs**: Cloud Run Job container `stdout`/`stderr` JSON logs flow automatically to Cloud Logging. Upon graduation beyond V0, enable Cloud Storage Data Access Audit Logs (`DATA_READ` / `DATA_WRITE`) for full auditability.
  * **Storage Insights Inventory Reports**: Recommended once the archive passes several thousand objects to audit `bronze/` storage-class transitions and verify unbroken daily snapshot continuity.

> **Operator Confirmation Gate:** Does this Draft Bucket Creation Plan look correct? Confirm the settings above (and whether you wish to create a project lien on `marble-fund` first) before executing any command in Section 3.

---

## 3. Phase 3: Ready-to-Confirm Provisioning Commands

> [!IMPORTANT]
> Run all commands from the repository root (`daas-labs/` or `.worktrees/gridcarta-v0/`) unless a step explicitly notes changing into `niches/02-gridcarta-grid/`. Every `gcloud` invocation carries the mandatory inline `CLOUDSDK_METRICS_ENVIRONMENT` attribution prefix.

### Step 3.0 — Export Session Variables

```bash
export PROJECT_ID="marble-fund"
export REGION="europe-west1"
export GCLOUD_ACCOUNT="<your-gcp-account-email>"
export BUCKET="gridcarta-lakehouse-marble-fund"
export SA_NAME="gridcarta-collector"
export SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
export AR_REPO="gridcarta-containers"
export IMAGE_TAG="v0.1.0"
export IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}/gridcarta-collector:${IMAGE_TAG}"
export JOB_NAME="gridcarta-collector-job"
```

### Step 3.1 — Create the Cloud Storage Lakehouse Bucket & Apply Labels

1. Write a temporary CSEK-restriction JSON file outside Git (`/tmp/gridcarta_encryption_enforcement.json`):

```bash
cat <<'EOF' > /tmp/gridcarta_encryption_enforcement.json
{
  "gmekEnforcement": {"restrictionMode": "NotRestricted"},
  "cmekEnforcement": {"restrictionMode": "NotRestricted"},
  "csekEnforcement": {"restrictionMode": "FullyRestricted"}
}
EOF
```

2. Create `gs://gridcarta-lakehouse-marble-fund` with all secure defaults and the `bronze/` lifecycle policy in one command:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud storage buckets create "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --location="${REGION}" \
    --default-storage-class=STANDARD \
    --uniform-bucket-level-access \
    --public-access-prevention \
    --soft-delete-duration=7d \
    --encryption-enforcement-file=/tmp/gridcarta_encryption_enforcement.json \
    --lifecycle-file=niches/02-gridcarta-grid/infra/gcs_lifecycle.json
```

3. Apply governance labels (cannot be set during `create` via `gcloud`) and clean up the temporary JSON file:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud storage buckets update "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --update-labels=product=gridcarta,niche=02-gridcarta-grid,env=v0-archive,cost-center=daas-labs

rm -f /tmp/gridcarta_encryption_enforcement.json
```

### Step 3.2 — Create Least-Privilege Service Account (`gridcarta-collector`)

Create the dedicated service account with **zero project-wide IAM roles** and grant `roles/storage.objectUser` scoped strictly to `gs://gridcarta-lakehouse-marble-fund`:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud iam service-accounts create "${SA_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --display-name="GridCarta V0 Archiver Collector" \
    --description="Least-privilege runtime and scheduler SA for GridCarta bronze/silver/gold archival in marble-fund"

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="roles/storage.objectUser"
```

### Step 3.3 — Create Artifact Registry Repository (`gridcarta-containers`)

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud artifacts repositories create "${AR_REPO}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --repository-format=docker \
    --location="${REGION}" \
    --description="GridCarta V0 collector container images (pure Python 3.12 stdlib)" \
    --labels=product=gridcarta,niche=02-gridcarta-grid
```

### Step 3.4 — Build & Push Container Image

Because `Dockerfile` lives at `niches/02-gridcarta-grid/infra/Dockerfile` while its build context is `niches/02-gridcarta-grid/`, use either **Option A (Cloud Build — no local Docker required)** or **Option B (local Docker push)**:

#### Option A: Cloud Build (`gcloud builds submit` with temporary build config)

```bash
cat <<EOF > /tmp/gridcarta-cloudbuild.yaml
steps:
  - name: "gcr.io/cloud-builders/docker"
    args:
      - "build"
      - "--platform"
      - "linux/amd64"
      - "-f"
      - "infra/Dockerfile"
      - "-t"
      - "${IMAGE_URI}"
      - "."
images:
  - "${IMAGE_URI}"
EOF

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud builds submit niches/02-gridcarta-grid \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --config=/tmp/gridcarta-cloudbuild.yaml

rm -f /tmp/gridcarta-cloudbuild.yaml
```

#### Option B: Local Docker Build & Push

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud auth configure-docker "${REGION}-docker.pkg.dev" \
    --account="${GCLOUD_ACCOUNT}" \
    --quiet

docker build \
    --platform linux/amd64 \
    -f niches/02-gridcarta-grid/infra/Dockerfile \
    -t "${IMAGE_URI}" \
    niches/02-gridcarta-grid

docker push "${IMAGE_URI}"
```

### Step 3.5 — Create Cloud Run Job (`gridcarta-collector-job`)

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs create "${JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --image="${IMAGE_URI}" \
    --service-account="${SA_EMAIL}" \
    --tasks=1 \
    --max-retries=1 \
    --task-timeout=15m \
    --cpu=1 \
    --memory=512Mi \
    --args="--mode=daily" \
    --set-env-vars="GRIDCARTA_GCS_BUCKET=${BUCKET}" \
    --labels=product=gridcarta,niche=02-gridcarta-grid
```

*(Note: `GRIDCARTA_ARCHIVE_PREFIX` is intentionally omitted so objects write directly under `bronze/`, `silver/`, and `gold/`, matching `matchesPrefix: ["bronze/"]` in `infra/gcs_lifecycle.json`.)*

### Step 3.6 — Create Cloud Scheduler Jobs (`gridcarta-daily-sync` & `gridcarta-weekly-sync`)

> [!IMPORTANT]
> Passing `overrides.containerOverrides[0].args` to the Cloud Run `:run` endpoint requires **`run.jobs.runWithOverrides`** (which `roles/run.invoker` does **not** grant, causing HTTP `403` errors). Grant the minimal GA role **`roles/run.jobsExecutorWithOverrides`** scoped strictly to `gridcarta-collector-job`.

1. Grant job-scoped override execution permission to `gridcarta-collector`:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs add-iam-policy-binding "${JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="roles/run.jobsExecutorWithOverrides"
```

2. Create **`gridcarta-daily-sync`** (`15 6 * * *` UTC — `06:15 UTC` daily for Caparéseau daily backup + SMARD 15-min rolling window + delta diffing):

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud scheduler jobs create http gridcarta-daily-sync \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --location="${REGION}" \
    --schedule="15 6 * * *" \
    --time-zone="Etc/UTC" \
    --uri="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/${JOB_NAME}:run" \
    --http-method=POST \
    --headers="Content-Type=application/json" \
    --message-body='{"overrides":{"containerOverrides":[{"args":["--mode=daily"]}]}}' \
    --oauth-service-account-email="${SA_EMAIL}" \
    --oauth-token-scope="https://www.googleapis.com/auth/cloud-platform" \
    --description="Daily GridCarta archival sync (Capareseau + SMARD + optional feeds) at 06:15 UTC"
```

3. Create **`gridcarta-weekly-sync`** (`0 4 * * 0` UTC — `04:00 UTC` every Sunday for ODRÉ + MaStR utility-scale BESS registry snapshots & queue diffs):

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud scheduler jobs create http gridcarta-weekly-sync \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --location="${REGION}" \
    --schedule="0 4 * * 0" \
    --time-zone="Etc/UTC" \
    --uri="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/${JOB_NAME}:run" \
    --http-method=POST \
    --headers="Content-Type=application/json" \
    --message-body='{"overrides":{"containerOverrides":[{"args":["--mode=weekly"]}]}}' \
    --oauth-service-account-email="${SA_EMAIL}" \
    --oauth-token-scope="https://www.googleapis.com/auth/cloud-platform" \
    --description="Weekly GridCarta BESS registry sync (ODRE + MaStR >=1MW corporate units) Sundays 04:00 UTC"
```

### Step 3.7 — Run One-Time Baseline Bootstrap (`--mode=v0_init`) & Historical Backfill (`--mode=backfill`)

After the container and Cloud Run Job are deployed, execute the two one-time seeding runs in order (matching `gridcarta_v0/collector.py` mode contracts 1:1):

1. **Seed `t0` baselines (`--mode=v0_init`):** Captures the initial Caparéseau national FR substation snapshot (`3,116` nodes), MaStR corporate utility-scale BESS baseline (`>= 1 MW`, natural persons excluded), 90-day SMARD 15-min series (`v0_90d`), ODRÉ current storage registries (`311225` + `311224` + `suivi-projet-raccordement-enr`), and optional feeds:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs execute "${JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --args="--mode=v0_init" \
    --wait
```

2. **Seed multi-year history (`--mode=backfill`):** Captures historical SMARD 15-minute series (`start_year=2022`) and historical ODRÉ registries (`2017–2025` plus `suivi-projet-raccordement-enr`):

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs execute "${JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --args="--mode=backfill" \
    --wait
```

### Step 3.8 — Optional Secret Manager Setup (ENTSO-E & Netztransparenz Redispatch 2.0)

`gridcarta_v0.sources.optional_feeds` gracefully skips ENTSO-E (`aFRR`/`mFRR`) and Netztransparenz (`Redispatch 2.0`) when credentials are absent (`SKIPPED_NO_CREDENTIALS`). When you have obtained your free API keys, provision these three EU-replicated secrets and mount them as environment variables on `gridcarta-collector-job`.

1. Create the three secrets with regional EU replication (`europe-west1`):

```bash
for SECRET_NAME in \
    gridcarta-entsoe-api-token \
    gridcarta-netztransparenz-client-id \
    gridcarta-netztransparenz-client-secret; do
  CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
  gcloud secrets create "${SECRET_NAME}" \
      --project="${PROJECT_ID}" \
      --account="${GCLOUD_ACCOUNT}" \
      --replication-policy=user-managed \
      --locations="${REGION}" \
      --labels=product=gridcarta,niche=02-gridcarta-grid
done
```

2. Add secret values interactively via `read -rs` (never pass raw secrets as command-line arguments or commit them to Git):

```bash
read -rsp "Enter ENTSO-E API token: " ENTSOE_VAL && echo
printf '%s' "${ENTSOE_VAL}" | \
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud secrets versions add gridcarta-entsoe-api-token \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --data-file=-
unset ENTSOE_VAL

read -rsp "Enter Netztransparenz OAuth2 Client ID: " NT_ID_VAL && echo
printf '%s' "${NT_ID_VAL}" | \
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud secrets versions add gridcarta-netztransparenz-client-id \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --data-file=-
unset NT_ID_VAL

read -rsp "Enter Netztransparenz OAuth2 Client Secret: " NT_SEC_VAL && echo
printf '%s' "${NT_SEC_VAL}" | \
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud secrets versions add gridcarta-netztransparenz-client-secret \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --data-file=-
unset NT_SEC_VAL
```

3. Grant per-secret `roles/secretmanager.secretAccessor` strictly to `gridcarta-collector` (never project-wide):

```bash
for SECRET_NAME in \
    gridcarta-entsoe-api-token \
    gridcarta-netztransparenz-client-id \
    gridcarta-netztransparenz-client-secret; do
  CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
  gcloud secrets add-iam-policy-binding "${SECRET_NAME}" \
      --project="${PROJECT_ID}" \
      --account="${GCLOUD_ACCOUNT}" \
      --member="serviceAccount:${SA_EMAIL}" \
      --role="roles/secretmanager.secretAccessor"
done
```

4. Mount the secrets as environment variables matching `gridcarta_v0.sources.optional_feeds`:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs update "${JOB_NAME}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --update-secrets="GRIDCARTA_ENTSOE_API_TOKEN=gridcarta-entsoe-api-token:latest,GRIDCARTA_NETZTRANSPARENZ_CLIENT_ID=gridcarta-netztransparenz-client-id:latest,GRIDCARTA_NETZTRANSPARENZ_CLIENT_SECRET=gridcarta-netztransparenz-client-secret:latest"
```

---

## 4. Verification, Monitoring & Cost Guardrails (`< 5 EUR/mo`)

### Post-Deployment Read-Only Verification

```bash
# Verify bucket security settings, lifecycle, and labels
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud storage buckets describe "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --format="yaml(location,storageClass,iamConfiguration,softDeletePolicy,encryption,lifecycle,labels)"

# Verify bronze/silver/gold objects written after backfill
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud storage ls -r "gs://${BUCKET}/**" \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" | head -n 40

# Inspect recent Cloud Run Job executions
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs executions list \
    --project="${PROJECT_ID}" \
    --account="${GCLOUD_ACCOUNT}" \
    --region="${REGION}" \
    --job="${JOB_NAME}" \
    --limit=5
```

### Recommended Observability & Storage Intelligence

1. **Cloud Monitoring:** Create alert policies in `marble-fund` (`europe-west1`) watching:
   - `run.googleapis.com/job/completed_execution_count` (`job_name="gridcarta-collector-job"`, `result="failed"`) -> alert on `>= 1` failed execution in 24h.
   - `storage.googleapis.com/storage/object_count` (`bucket_name="gridcarta-lakehouse-marble-fund"`) -> alert if daily count decreases unexpectedly.
2. **Storage Insights Inventory Reports:** Once object counts exceed several thousand files, enable a weekly Storage Insights inventory report on `gs://gridcarta-lakehouse-marble-fund` (output to a separate `gridcarta-insights-marble-fund` prefix/bucket) to verify `bronze/` Nearline/Coldline transitions and daily snapshot completeness.
3. **Estimated Monthly Cost (`ARCHIVING_V0` Compliance — Target `< 5 EUR/mo`):**
   - **Cloud Storage (`europe-west1`):** `< 5 GB` compressed gzipped JSON/CSV in Year 1 -> `~0.10 EUR/mo` (`STANDARD` `$0.020/GB-mo`, `bronze/` stepping down to `NEARLINE` at 90d / `COLDLINE` at 365d).
   - **Cloud Run Jobs (`1 vCPU`, `512 MiB`):** ~35 executions/mo × ~2–3 min -> well within the GCP Free Tier (`240,000 vCPU-sec` / `450,000 GiB-sec` per month) -> `0.00 EUR/mo`.
   - **Cloud Scheduler:** `2` jobs -> within the GCP Free Tier (`3` jobs/billing account) -> `0.00 EUR/mo` (or `~0.20 USD/mo` if free tier is already used by another workload in `marble-fund`).
   - **Artifact Registry:** Single `< 150 MB` `python:3.12-slim` image -> within `0.5 GB` free tier -> `0.00 EUR/mo`.
   - **Secret Manager (Optional):** `3` active secret versions + ~35 accesses/mo -> within Free Tier (`6` active versions, `10,000` accesses/mo) -> `0.00 EUR/mo`.
   - **Cloudflare Workers Static Assets (`gridcarta.com`):** Free tier -> `0.00 EUR/mo`.
   - **Total Expected Spend:** **`< 0.50 EUR/mo`** (well below the `5 EUR/mo` cap).

---

## 5. Clean Teardown (GridCarta Resources Only)

If `D2` is ever retired (`NO_GO_KILL`), remove **only** `gridcarta-*` resources without touching any other `marble-fund` workload:

```bash
CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud scheduler jobs delete gridcarta-daily-sync --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}" --location="${REGION}"

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud scheduler jobs delete gridcarta-weekly-sync --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}" --location="${REGION}"

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud run jobs delete "${JOB_NAME}" --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}" --region="${REGION}"

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud artifacts repositories delete "${AR_REPO}" --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}" --location="${REGION}"

# Only after archiving or explicitly deciding to discard historical bronze/silver/gold snapshots:
# CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
# gcloud storage rm -r "gs://${BUCKET}" --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}"

# Optional secrets (if created):
# for SECRET_NAME in gridcarta-entsoe-api-token gridcarta-netztransparenz-client-id gridcarta-netztransparenz-client-secret; do
#   CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
#   gcloud secrets delete "${SECRET_NAME}" --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}"
# done

CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }gcs-skills gcs-skills/1.0 (skill:google-cloud-storage-bucket-architect)" \
gcloud iam service-accounts delete "${SA_EMAIL}" --project="${PROJECT_ID}" --account="${GCLOUD_ACCOUNT}"
```
