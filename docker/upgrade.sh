#!/bin/bash
# upgrade.sh — Zero-downtime IRDoc upgrade (published images from GHCR)
# Usage: bash upgrade.sh [version] [options]     (no version: latest)
#        bash upgrade.sh --rollback [snapshot]   (undo an upgrade)
#        bash upgrade.sh --help
# Example: bash upgrade.sh 0.3.0-alpha
#
# Only for installs started with docker-compose.prod.yml (install.sh and the
# production guide both do this). An install started with plain
# `docker compose up` (docker-compose.yml) builds from the source checkout:
# it serves on port 3000 and keeps files in the repo-root storage/ directory.
# Upgrading that with this script would silently move it to a different
# stack (ports 80/443, docker/storage/) — so the script refuses (#82).
#
# What an upgrade changes (#162):
#   docker/.env                     edited in place: VERSION is updated, and
#                                   BACKUP_ENCRYPTION_KEY is added if missing.
#                                   Nothing else.
#   docker/nginx/local/nginx.conf   may be updated by irdoc-nginx-migrate, with
#                                   a nginx.conf.bak-<timestamp> copy; restored
#                                   if nginx rejects the new one.
#   docker/nginx/nginx.conf         an edited copy is moved to nginx/local/.
#   docker/ssl/                     never touched.
#   docker/docker-compose.local.yml never touched; used on top of
#                                   docker-compose.prod.yml when it exists.
#   other tracked files             replaced by `git pull`; local edits are
#                                   reported before anything changes.
#   docker/snapshots/               a snapshot from before the upgrade is added
#                                   (#206); the newest 3 are kept.
set -eo pipefail

usage() {
  cat <<'EOF'
Usage: bash upgrade.sh [version] [options]     upgrade IRDoc (no version: latest)
       bash upgrade.sh --rollback [snapshot]   go back to a snapshot (default: the newest)

  --no-snapshot   don't save a snapshot first; there is then nothing to roll back to
  --no-pull       use images already on this server (air-gapped installs)
  --yes           don't ask before rolling back
  --help

A snapshot holds the database, uploaded files, docker/.env, certificates and
nginx config. It contains secrets, and stays on this server in docker/snapshots/.
It is for undoing an upgrade. It does not replace backups.
EOF
}

VERSION=""
ROLLBACK=false
SNAPSHOT_NAME=""
TAKE_SNAPSHOT=true
PULL=true
ASSUME_YES=false
for arg in "$@"; do
  case "${arg}" in
    --rollback)    ROLLBACK=true ;;
    --no-snapshot) TAKE_SNAPSHOT=false ;;
    --no-pull)     PULL=false ;;
    --yes|-y)      ASSUME_YES=true ;;
    --help|-h)     usage; exit 0 ;;
    -*)            echo "Unknown option: ${arg}" >&2; usage >&2; exit 1 ;;
    *)
      if [ "${ROLLBACK}" = true ]; then SNAPSHOT_NAME=$(basename "${arg}"); else VERSION=${arg}; fi ;;
  esac
done
VERSION=${VERSION:-latest}
if ! [[ "${VERSION}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]]; then
  echo "Not a version: ${VERSION}" >&2
  exit 1
fi
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.prod.yml"
# Your own compose changes (extra ports, mounts, resource limits) go in this
# git-ignored file, so `git pull` never conflicts with them (#162). It is
# added on top of docker-compose.prod.yml whenever it exists.
LOCAL_COMPOSE_FILE="${SCRIPT_DIR}/docker-compose.local.yml"
COMPOSE=(docker compose -f "${COMPOSE_FILE}")
if [ -f "${LOCAL_COMPOSE_FILE}" ]; then
  COMPOSE+=(-f "${LOCAL_COMPOSE_FILE}")
fi
NGINX_DIR="${SCRIPT_DIR}/nginx"
LOCAL_NGINX_DIR="${NGINX_DIR}/local"
ENV_FILE="${SCRIPT_DIR}/.env"
# Not in backups/: the containers mount that folder, and snapshots hold secrets.
SNAPSHOTS_DIR="${SCRIPT_DIR}/snapshots"
KEEP_SNAPSHOTS=3

# sha256 (LF line endings) of every docker/nginx/nginx.conf IRDoc shipped. A
# file matching one of them was never edited on this server.
SHIPPED_NGINX_SHA256="f35bd18cfb20b0bb701f8d822d80dbdfa3b9869dc9a0623c5b296b3b5c3b7d78 3302bf4ddf1e61feccdac26b8a0c8622e9e0d9a11b8481fcbb2d1dceb151105f 832a486050493f5c927c68bdcf2dbc9cff4168e69bf9ee34558da1a03ce1df63"

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    tr -d '\r' < "$1" | sha256sum | cut -c1-64
  else
    tr -d '\r' < "$1" | shasum -a 256 | cut -c1-64
  fi
}

# Before 0.1.8 the live nginx config was the tracked docker/nginx/nginx.conf,
# so any server-side edit (HTTPS, cert paths) made `git pull` fail (#114). It
# now lives in the git-ignored nginx/local/. Move an edited tracked file there
# and put the tracked one back, so the next pull is clean.
adopt_edited_nginx_conf() {
  local tracked="${NGINX_DIR}/nginx.conf"
  mkdir -p "${LOCAL_NGINX_DIR}"
  [ -f "${LOCAL_NGINX_DIR}/nginx.conf" ] && return 1
  [ -f "${tracked}" ] || return 1
  case " ${SHIPPED_NGINX_SHA256} " in
    *" $(sha256_of "${tracked}") "*) return 1 ;;
  esac
  cp -p "${tracked}" "${LOCAL_NGINX_DIR}/nginx.conf"
  echo "Moved your edited nginx/nginx.conf to nginx/local/nginx.conf."
  if git -C "${SCRIPT_DIR}" ls-files --error-unmatch nginx/nginx.conf >/dev/null 2>&1; then
    git -C "${SCRIPT_DIR}" checkout -- nginx/nginx.conf
    echo "Restored the tracked nginx/nginx.conf, so git pull no longer conflicts with it."
  fi
  return 0
}

# ── Snapshots (#206) ─────────────────────────────────────────────────────────
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

env_value() { # the last KEY= line in docker/.env
  sed -n "s/^$1=//p" "${ENV_FILE}" 2>/dev/null | tail -n 1 | tr -d '\r'
}

set_version() { # VERSION in docker/.env
  if grep -q '^VERSION=' "${ENV_FILE}"; then
    sed -i.bak "s/^VERSION=.*/VERSION=$1/" "${ENV_FILE}" && rm -f "${ENV_FILE}.bak"
  else
    printf '\nVERSION=%s\n' "$1" >> "${ENV_FILE}"
  fi
}

checksums() { # of every file in the current directory except the list itself
  find . -type f ! -name SHA256SUMS | LC_ALL=C sort | while IFS= read -r file; do
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "${file}"; else shasum -a 256 "${file}"; fi
  done
}

# The release baked into the running image; the image tag may just be "latest".
installed_version() {
  local version
  version=$(docker inspect irdoc-backend --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null \
    | sed -n 's/^APP_VERSION=//p' | tr -d '\r') || true
  version=${version:-$(env_value VERSION)}
  case "${version}" in ''|latest|dev) return 1 ;; esac
  printf '%s' "${version}"
}

wait_for_db() {
  local _
  for _ in $(seq 1 30); do
    if "${COMPOSE[@]}" exec -T db pg_isready -q -U irp -d postgres >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

# Runs as root in a one-off container: uploaded files belong to the app's user,
# and the person running this script may not be allowed to read them.
storage_container() {
  "${COMPOSE[@]}" run --rm --no-deps -T --entrypoint sh backend -c "$1"
}

complete_snapshots() { # names, oldest first; unfinished ones have no SHA256SUMS
  local dir
  for dir in "${SNAPSHOTS_DIR}"/[0-9]*-[0-9]*-*/; do
    if [ -f "${dir}SHA256SUMS" ]; then basename "${dir}"; fi
  done
}

take_snapshot() {
  local version partial rc need_kb storage_kb free_kb name all old
  # The bundled database, by its container name or, in a .env from before
  # 0.2.0-alpha, by its compose service name "db"
  case "$(env_value DATABASE_URL)" in
    ''|*@irdoc-db/*|*@irdoc-db:*|*@db/*|*@db:*) ;;
    *) fail "DATABASE_URL in docker/.env points to another database server, which this script
can't snapshot. Back up that database yourself, then run upgrade.sh again with --no-snapshot.
Nothing has been changed." ;;
  esac
  version=$(installed_version) || fail "Can't tell which IRDoc version is running, so there would be nothing to
roll back to. Set VERSION in docker/.env to the installed version, or use --no-snapshot.
Nothing has been changed."

  "${COMPOSE[@]}" up -d db >/dev/null
  wait_for_db || fail "The database is not running, so there is nothing to snapshot. Nothing has been changed."

  need_kb=$("${COMPOSE[@]}" exec -T db psql -U irp -d irp -Atc \
    'SELECT pg_database_size(current_database()) / 1024' | tr -d '\r') || need_kb=""
  case "$(env_value STORAGE_BACKEND)" in
    s3|azure_blob|gcs) storage_kb=0 ;;  # the files are with the cloud provider
    *) storage_kb=$(storage_container 'du -sk /app/storage' | awk '{ print $1 }') || storage_kb="" ;;
  esac
  # Checked before the sum: bash only prints an arithmetic error and carries on.
  if ! [[ "${need_kb}" =~ ^[0-9]+$ && "${storage_kb}" =~ ^[0-9]+$ ]]; then
    fail "Could not read the database or the uploaded files, so no snapshot was saved.
Check that IRDoc is running: docker compose -f docker-compose.prod.yml ps
Nothing has been changed."
  fi
  need_kb=$((need_kb + storage_kb))
  free_kb=$(df -Pk "${SCRIPT_DIR}" | awk 'NR == 2 { print $4 }')
  if [ "${free_kb}" -lt $((need_kb + 1048576)) ]; then
    fail "Not enough disk space for a snapshot: it needs up to $((need_kb / 1024)) MB plus 1 GB to spare,
and $((free_kb / 1024)) MB are free. Free some space, or use --no-snapshot. Nothing has been changed."
  fi

  name="$(date +%Y%m%d-%H%M%S)-${version}"
  partial="${SNAPSHOTS_DIR}/${name}"
  (umask 077; mkdir -p "${partial}/files")
  chmod 700 "${SNAPSHOTS_DIR}" "${partial}"
  # shellcheck disable=SC2064  # expand now: this folder, whatever happens later
  trap "rm -rf '${partial}'; echo 'The snapshot failed. Nothing has been changed.' >&2" EXIT
  (
    umask 077
    printf '%s\n' "${version}" > "${partial}/version"
    "${COMPOSE[@]}" exec -T db pg_dump -U irp -d irp -Fc > "${partial}/database.dump"
    "${COMPOSE[@]}" exec -T db pg_restore --list < "${partial}/database.dump" > /dev/null
    case "$(env_value STORAGE_BACKEND)" in
      s3|azure_blob|gcs) ;;  # the files are with the cloud provider
      *)
        rc=0
        # 1 = a file changed while reading it; IRDoc keeps running meanwhile
        storage_container 'tar -C /app -czf - storage' > "${partial}/storage.tar.gz" || rc=$?
        if [ "${rc}" -gt 1 ]; then exit 1; fi
        gzip -t "${partial}/storage.tar.gz" ;;
    esac
    cd "${SCRIPT_DIR}"
    for file in .env docker-compose.local.yml nginx/local/nginx.conf ssl/*; do
      if [ -f "${file}" ]; then
        mkdir -p "${partial}/files/$(dirname "${file}")"
        cp -p "${file}" "${partial}/files/${file}"
      fi
    done
    cd "${partial}"
    sums=$(checksums)
    printf '%s\n' "${sums}" > SHA256SUMS
  )
  trap - EXIT
  SNAPSHOT_NAME=${name}
  echo "Saved docker/snapshots/${name} ($(du -sh "${partial}" | awk '{ print $1 }'))."

  # shellcheck disable=SC2207  # the names contain no spaces
  all=($(complete_snapshots))
  for old in "${all[@]:0:$((${#all[@]} > KEEP_SNAPSHOTS ? ${#all[@]} - KEEP_SNAPSHOTS : 0))}"; do
    rm -rf "${SNAPSHOTS_DIR:?}/${old:?}"
    echo "Removed the old snapshot ${old}."
  done
}

wait_for_health() {
  local _
  for _ in $(seq 1 60); do
    if "${COMPOSE[@]}" exec -T backend curl -sf http://localhost:8000/api/health >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  return 1
}

rollback() {
  local dir version answer=""
  echo "=== IRDoc Rollback ==="
  SNAPSHOT_NAME=${SNAPSHOT_NAME:-$(complete_snapshots | tail -n 1)}
  dir="${SNAPSHOTS_DIR}/${SNAPSHOT_NAME}"
  if [ -z "${SNAPSHOT_NAME}" ] || [ ! -f "${dir}/SHA256SUMS" ]; then
    echo "Snapshots on this server:" >&2
    complete_snapshots | sed 's/^/  /' >&2
    fail "There is no complete snapshot ${SNAPSHOT_NAME:-to go back to}. Nothing has been changed."
  fi
  if [ "$(cd "${dir}" && checksums)" != "$(cat "${dir}/SHA256SUMS")" ]; then
    fail "The snapshot ${SNAPSHOT_NAME} is damaged: its files don't match their checksums. Nothing has been changed."
  fi
  version=$(cat "${dir}/version")
  cat <<EOF

This puts back IRDoc ${version} as it was when the snapshot was taken:
  ${SNAPSHOT_NAME}

Everything entered or uploaded in IRDoc since then will be LOST.

EOF
  if [ "${ASSUME_YES}" = false ]; then
    printf 'Type "rollback" to continue: '
    IFS= read -r answer || true
    if [ "${answer}" != rollback ]; then
      echo "Nothing has been changed."
      exit 0
    fi
  fi

  # From here on compose uses the old images, also while docker/.env still has
  # the new version: those images may be what could not be downloaded.
  export VERSION=${version}

  echo "[1/4] Stopping IRDoc..."
  "${COMPOSE[@]}" stop frontend backend worker beat
  "${COMPOSE[@]}" up -d db
  wait_for_db || fail "The database does not start. See: docker compose -f docker-compose.prod.yml logs db"

  # Into a new database first, so a failed restore leaves the current one alone.
  echo "[2/4] Restoring the database..."
  "${COMPOSE[@]}" exec -T db dropdb -U irp --if-exists --force irp_rollback
  "${COMPOSE[@]}" exec -T db createdb -U irp irp_rollback
  "${COMPOSE[@]}" exec -T db pg_restore -U irp -d irp_rollback --no-owner --exit-on-error < "${dir}/database.dump" \
    || fail "The database could not be restored. The current one is unchanged; start IRDoc again with:
  docker compose -f docker-compose.prod.yml up -d"

  echo "[3/4] Restoring files and settings..."
  if [ -f "${dir}/storage.tar.gz" ]; then
    # Unpack next to the current files and swap only when that worked.
    storage_container 'set -e
      new=/app/storage/.rollback; rm -rf "$new"; mkdir "$new"
      tar -C "$new" -xzf -
      find /app/storage -mindepth 1 -maxdepth 1 ! -name .rollback -exec rm -rf {} +
      find "$new/storage" -mindepth 1 -maxdepth 1 -exec mv {} /app/storage/ \;
      rm -rf "$new"' < "${dir}/storage.tar.gz" \
      || fail "The uploaded files could not be restored. They are in ${dir}/storage.tar.gz"
  fi
  "${COMPOSE[@]}" exec -T db dropdb -U irp --force irp
  "${COMPOSE[@]}" exec -T db psql -q -U irp -d postgres -c 'ALTER DATABASE irp_rollback RENAME TO irp'
  cp -Rp "${dir}/files/." "${SCRIPT_DIR}/"
  set_version "${version}"

  echo "[4/4] Starting IRDoc ${version}..."
  if [ "${PULL}" = true ]; then
    "${COMPOSE[@]}" pull --quiet backend worker beat frontend \
      || echo "Could not download the images; trying the ones on this server." >&2
  fi
  "${COMPOSE[@]}" up -d
  "${COMPOSE[@]}" restart frontend
  wait_for_health || fail "IRDoc ${version} does not become healthy. See: docker compose -f docker-compose.prod.yml logs backend"
  cat <<EOF

Rollback complete. IRDoc ${version} is running.
The files in this checkout are still the newer ones. To match them: git checkout v${version}
EOF
}

# Whatever stops an upgrade after the snapshot: say how to go back.
on_exit() {
  local rc=$?
  if [ "${rc}" -ne 0 ] && [ -n "${SNAPSHOT_NAME}" ]; then
    cat >&2 <<EOF

The upgrade did not finish. To go back to the version you had:
  bash "${SCRIPT_DIR}/upgrade.sh" --rollback ${SNAPSHOT_NAME}
EOF
  fi
  exit "${rc}"
}

if [ "${ROLLBACK}" = true ]; then
  rollback
  exit 0
fi

echo "=== IRDoc Upgrade ==="
echo "Target version: ${VERSION}"
if [ -f "${LOCAL_COMPOSE_FILE}" ]; then
  echo "Using your docker-compose.local.yml on top of docker-compose.prod.yml."
fi
echo ""

# Local edits to tracked files under docker/ make `git pull` fail or conflict,
# and upgrades may replace them (#162). Say so before anything changes.
local_edits=$(git -C "${SCRIPT_DIR}" status --porcelain --untracked-files=no -- . 2>/dev/null || true)
if [ -n "${local_edits}" ]; then
  {
    echo "WARNING: these files under docker/ have local changes:"
    printf '%s\n' "${local_edits}" | sed 's/^/  /'
    echo ""
    echo "  'git pull' can fail or conflict on them, and upgrades may replace them."
    echo "  Keep your changes where upgrades leave them alone instead:"
    echo "    - compose changes:  docker/docker-compose.local.yml (git-ignored)"
    echo "    - nginx config:     docker/nginx/local/nginx.conf"
    echo "    - settings:         docker/.env"
    echo "  Then restore the tracked file with: git checkout -- <file>"
    echo ""
  } >&2
fi

# ── Which compose file is the running install using? ─────────────────────────
running_files=$(docker inspect irdoc-backend \
  --format '{{ index .Config.Labels "com.docker.compose.project.config_files" }}' 2>/dev/null || true)
if [ -n "${running_files}" ] && [[ "${running_files}" != *docker-compose.prod.yml* ]]; then
  cat >&2 <<EOF
This IRDoc install was started from source with:
  ${running_files}

upgrade.sh only upgrades installs that run the published images
(docker-compose.prod.yml). Nothing has been changed.

To update a source install, from the directory you cloned:
  git pull
  cd docker && docker compose up -d --build

If you downloaded a ZIP instead of cloning, switch to a git clone so updates
are possible — see
https://docs.irdoc.io/installation/upgrading
EOF
  exit 1
fi

if [ "${TAKE_SNAPSHOT}" = true ]; then
  echo "Saving a snapshot of the current install..."
  take_snapshot
  [ -f "${SNAPSHOTS_DIR}/${SNAPSHOT_NAME:-none}/SHA256SUMS" ] || fail "No snapshot was saved. Nothing has been changed."
  trap on_exit EXIT
else
  echo "No snapshot (--no-snapshot): this upgrade can't be rolled back."
fi

# A pinned VERSION in docker/.env that lags behind the upgrade makes every
# later plain `docker compose up -d` (demo-restore.sh, reboots with recreate)
# go back to the old image. Keep it in step with what we upgrade to.
if [ -f "${ENV_FILE}" ] && grep -q '^VERSION=' "${ENV_FILE}"; then
  current=$(grep '^VERSION=' "${ENV_FILE}" | tail -n 1 | cut -d= -f2-)
  if [ "${current}" != "${VERSION}" ]; then
    sed -i.bak "s/^VERSION=.*/VERSION=${VERSION}/" "${ENV_FILE}" && rm -f "${ENV_FILE}.bak"
    echo "docker/.env: VERSION ${current} -> ${VERSION}"
  fi
fi
# Backups get their own key from 0.1.10 (#149). Add one if this install has
# none; until then the backend falls back to the SECRET_KEY-derived key, so
# existing backups keep working either way.
if [ -f "${ENV_FILE}" ] && ! grep -q '^BACKUP_ENCRYPTION_KEY=[0-9a-fA-F]\{64\}$' "${ENV_FILE}"; then
  if command -v python3 >/dev/null 2>&1; then
    backup_key=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
  elif command -v openssl >/dev/null 2>&1; then
    backup_key=$(openssl rand -hex 32)
  else
    backup_key=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  fi
  if grep -q '^BACKUP_ENCRYPTION_KEY=' "${ENV_FILE}"; then
    sed -i.bak "s/^BACKUP_ENCRYPTION_KEY=.*/BACKUP_ENCRYPTION_KEY=${backup_key}/" "${ENV_FILE}" && rm -f "${ENV_FILE}.bak"
  else
    printf '\n# Encrypts backups (added by upgrade.sh). Keep a copy OFF this host.\nBACKUP_ENCRYPTION_KEY=%s\n' \
      "${backup_key}" >> "${ENV_FILE}"
  fi
  fingerprint=""
  if command -v python3 >/dev/null 2>&1; then
    fingerprint=$(python3 -c 'import hashlib,sys; print(hashlib.sha256(bytes.fromhex(sys.argv[1])).hexdigest()[:16])' "${backup_key}")
  fi
  cat <<EOF

  ┌──────────────────────────────────────────────────────────────────────────┐
  │ A dedicated backup encryption key was added to docker/.env               │
  │ (BACKUP_ENCRYPTION_KEY${fingerprint:+, fingerprint ${fingerprint}}).
  │                                                                          │
  │ Store a copy somewhere OFF this server. Without it, new backups can't    │
  │ be restored. Existing backups still use SECRET_KEY; to move them to the  │
  │ new key run:                                                             │
  │   docker compose -f docker-compose.prod.yml exec backend \\               │
  │     python -m app.cli.backup rekey                                       │
  └──────────────────────────────────────────────────────────────────────────┘

EOF
  unset backup_key
fi
# The config files come from this checkout and the images from VERSION: they
# must be the same release (#131).
repo_version=$(tr -d '[:space:]' < "${SCRIPT_DIR}/../VERSION" 2>/dev/null || true)
if [ -n "${repo_version}" ] && [ "${VERSION}" != "latest" ] && [ "${VERSION}" != "${repo_version}" ]; then
  echo "WARNING: this checkout is ${repo_version} but you are upgrading to ${VERSION}." >&2
  echo "         Run 'git pull' (or check out v${VERSION}) first so config files match the images." >&2
fi

echo "[1/5] Pulling images..."
if [ "${PULL}" = true ]; then
  VERSION=${VERSION} "${COMPOSE[@]}" pull
else
  echo "Using the images on this server (--no-pull)."
fi

echo "[2/5] Running database migrations..."
VERSION=${VERSION} "${COMPOSE[@]}" run --rm backend alembic upgrade head

# The install's own nginx config is nginx/local/nginx.conf (#114); without
# one the frontend image serves its built-in default and there is nothing to
# update. Installs from before #57 have the security headers (CSP etc.)
# written into that file, where upgrades never changed them. The new frontend
# image ships them as a snippet plus a script that switches the old file over
# (keeping a nginx.conf.bak-<timestamp> copy). Best effort: if the image can't
# do it, the existing config keeps working.
echo "[3/5] Updating nginx config..."
nginx_changed=false
nginx_patched=false
if adopt_edited_nginx_conf; then
  nginx_changed=true
fi
if [ -f "${LOCAL_NGINX_DIR}/nginx.conf" ]; then
  # Git Bash on Windows: MSYS must not rewrite /irdoc-nginx/... into a Windows
  # path, so hand docker C:/... host paths ourselves. No-ops on Linux.
  host_dir=$(cd "${SCRIPT_DIR}" && pwd -W 2>/dev/null) || host_dir=${SCRIPT_DIR}
  set +e
  host_compose=(docker compose -f "${host_dir}/docker-compose.prod.yml")
  if [ -f "${LOCAL_COMPOSE_FILE}" ]; then
    host_compose+=(-f "${host_dir}/docker-compose.local.yml")
  fi
  MSYS_NO_PATHCONV=1 VERSION=${VERSION} "${host_compose[@]}" \
    run --rm --no-deps -v "${host_dir}/nginx/local:/irdoc-nginx" --user "$(id -u):$(id -g)" \
    --entrypoint irdoc-nginx-migrate frontend /irdoc-nginx/nginx.conf
  rc=$?
  set -e
  case ${rc} in
    0) nginx_patched=true; nginx_changed=true ;;
    10) ;;
    *) echo "nginx/local/nginx.conf not updated (this image can't do it); keeping the existing config." ;;
  esac
else
  echo "No nginx/local/nginx.conf: the image's default config is used."
fi

echo "[4/5] Restarting services..."
VERSION=${VERSION} "${COMPOSE[@]}" up -d --remove-orphans

echo "[5/5] Verifying deployment..."
if [ "${nginx_changed}" = true ]; then
  # The frontend copies its config at start-up, and `up -d` only recreates it
  # when the image changed, so restart it to pick up the local file.
  VERSION=${VERSION} "${COMPOSE[@]}" restart frontend
  nginx_ok=false
  for _ in $(seq 1 10); do
    if VERSION=${VERSION} "${COMPOSE[@]}" exec -T frontend nginx -t >/dev/null 2>&1; then
      nginx_ok=true
      break
    fi
    sleep 1
  done
  if [ "${nginx_ok}" != true ] && [ "${nginx_patched}" = true ]; then
    backup=$(ls -1 "${LOCAL_NGINX_DIR}"/nginx.conf.bak-* | tail -n 1)
    cp "${backup}" "${LOCAL_NGINX_DIR}/nginx.conf"
    echo "Updated nginx/local/nginx.conf was rejected by nginx; restored $(basename "${backup}")." >&2
    VERSION=${VERSION} "${COMPOSE[@]}" restart frontend
  elif [ "${nginx_ok}" != true ]; then
    echo "WARNING: nginx rejects nginx/local/nginx.conf. Check: docker compose -f docker-compose.prod.yml logs frontend" >&2
  fi
fi
healthy=false
for _ in $(seq 1 30); do
  if VERSION=${VERSION} "${COMPOSE[@]}" exec -T backend \
      curl -sf http://localhost:8000/api/health >/dev/null 2>&1; then
    healthy=true
    break
  fi
  sleep 2
done
if [ "${healthy}" != true ]; then
  echo "Backend did not become healthy within 60s. Check: docker compose -f docker-compose.prod.yml logs backend" >&2
  exit 1
fi
VERSION=${VERSION} "${COMPOSE[@]}" exec -T backend \
  python -c "from app import __version__; print(f'Running version: {__version__}')"

echo ""
echo "Upgrade complete."
