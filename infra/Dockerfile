# GridCarta V0 Serverless Archiver — Minimal Pure-Stdlib Non-Root Image
#
# Build context MUST be `niches/02-gridcarta-grid/`:
#   docker build --platform linux/amd64 -f infra/Dockerfile -t gridcarta-collector:v0.1.0 .
#
# Zero pip installs: `gridcarta_v0` relies strictly on Python 3.12 standard library.

FROM python:3.12-slim

LABEL org.opencontainers.image.title="gridcarta-collector" \
      org.opencontainers.image.description="GridCarta V0 EU grid telemetry & hosting-capacity archiver (FR + DE + GB)" \
      org.opencontainers.image.source="https://github.com/daas-labs/niches/02-gridcarta-grid"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

# Create an unprivileged system user and group (UID/GID 10001) for Cloud Run Job execution.
RUN groupadd --gid 10001 --system gridcarta \
    && useradd --uid 10001 --gid 10001 --system --no-create-home --shell /usr/sbin/nologin gridcarta

WORKDIR /app

# Copy pure-stdlib package and Draft 2020-12 schema preserving the local `sample/` layout
# (`schema.json` sits directly alongside the `gridcarta_v0/` package directory).
COPY sample/gridcarta_v0/ /app/gridcarta_v0/
COPY sample/schema.json /app/schema.json

# Ensure read-only world-readable permissions so the non-root user can import code
# without holding write permissions over `/app`.
RUN chmod -R a+rX /app

USER 10001:10001

ENTRYPOINT ["python", "-m", "gridcarta_v0.collector"]
CMD ["--mode=daily"]
