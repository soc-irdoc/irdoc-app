FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ── Non-root user (security hardening) ─────────────────────────────────────────
RUN groupadd -r irp && useradd -r -g irp irp

# ── System deps for WeasyPrint + asyncpg + pg_dump ─────────────────────────────
# `apt-get upgrade` picks up Debian point-release security patches (e.g.
# libpcre2-8-0) that land in the archive between base-image rebuilds - the
# pinned base digest above doesn't get those until Debian re-publishes it.
# procps (pgrep/ps) isn't part of this slim base image; the celery-beat
# container's healthcheck (docker-compose.prod.yml) shells out to `pgrep` and
# has been failing with "pgrep: not found" (exit 127) since it was added -
# beat itself runs fine, only the healthcheck was broken, so the container
# always reported unhealthy.
# CI passes the current week, so a cached layer is never more than a week old.
# Without it the build cache keeps serving the packages of an earlier build.
ARG OS_PATCH_WEEK=""
RUN echo "OS patches: ${OS_PATCH_WEEK:-local build}" \
    && apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    libcairo2 \
    libgdk-pixbuf2.0-0 \
    libffi-dev \
    libglib2.0-0 \
    gcc \
    curl \
    gnupg \
    procps \
    && curl -fsSL --retry 5 --retry-all-errors https://www.postgresql.org/media/keys/ACCC4CF8.asc \
       | gpg --dearmor -o /usr/share/keyrings/postgresql-archive-keyring.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/postgresql-archive-keyring.gpg] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Python dependencies ─────────────────────────────────────────────────────────
# Base image ships an outdated pip with several known CVEs; upgrade it
# (hash-pinned, requirements-pip.txt) before the hash-pinned install - pip
# itself isn't in the lock file. Also strip the fallback pip/setuptools wheels
# ensurepip bundles into the interpreter distribution - dead weight we never
# invoke (no `ensurepip` calls at runtime) that Trivy still flags at their
# old, unrelated CVE'd versions.
#
# pip is removed again once the install is done (same layer, so it never ships
# in a lower one): nothing installs packages at runtime, and pip vendors its own
# msgpack/urllib3/setuptools copies that Trivy flags whenever they lag behind
# (the app's own urllib3 is in the lock file and stays).
COPY requirements-pip.txt requirements.lock.txt ./
RUN pip install --no-cache-dir --require-hashes -r requirements-pip.txt \
    && rm -rf /usr/local/lib/python3.12/ensurepip/_bundled \
    && pip install --no-cache-dir --require-hashes -r requirements.lock.txt \
    && python -m pip uninstall -y pip

# ── Release version ─────────────────────────────────────────────────────────────
# CI passes the repo's VERSION file here; a local `docker compose build` leaves
# it empty and the app falls back to the VERSION env var (then "dev").
ARG APP_VERSION=""
ENV APP_VERSION=${APP_VERSION}

# ── Application code ────────────────────────────────────────────────────────────
COPY . .

# ── Storage directory ────────────────────────────────────────────────────────────
RUN mkdir -p /app/storage && chown -R irp:irp /app/storage
RUN mkdir -p /app/backups && chown -R irp:irp /app/backups

# ── Entrypoint ──────────────────────────────────────────────────────────────────
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh && chown irp:irp /entrypoint.sh

# No `USER irp` here on purpose: entrypoint.sh starts as root only to fix the
# ownership of the host bind mounts (storage/, backups/), then drops to irp
# with setpriv before running migrations or the app (#80).

EXPOSE 8000

ENTRYPOINT ["/entrypoint.sh"]
