# XploVoice | Copyright (c) 2026 Xplosys. All rights reserved. | Confidential - Proprietary to Xplosys
# API image: FastAPI on uvicorn, non-root, dependencies pinned by uv.lock.
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev

FROM python:3.13-slim AS runtime
# Apply Debian security fixes released after the base image was built (image scan blocks HIGH/CRITICAL).
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
# pip is not needed at runtime and carries its own vendored libraries; remove it to shrink the attack surface.
RUN python -m pip uninstall -y pip setuptools wheel 2>/dev/null; rm -rf /usr/local/lib/python3.13/site-packages/pip* \
    && useradd --system --uid 10001 --home /app xplovoice
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app /app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "xplovoice_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

# Backup service image (Phase 9, ADR-0012): the same app plus the PostgreSQL 16 client tools, so pg_dump and
# pg_restore match the server's major version. Build with `--target backup`.
FROM runtime AS backup
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
    && apt-get purge -y curl gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
# The backups volume is mounted here; Docker gives a new named volume this directory's owner, so the non-root
# backup user can write to it.
RUN install -d -m 700 -o 10001 -g 10001 /backups
USER 10001
HEALTHCHECK NONE
CMD ["sh", "/app/scripts/backup-loop.sh"]

# The default image is the API (and voice worker).
FROM runtime
