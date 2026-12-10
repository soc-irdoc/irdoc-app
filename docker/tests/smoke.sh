#!/bin/bash
# smoke.sh - install, change HTTPS, upgrade and roll back IRDoc for real.
#
# DESTROYS any IRDoc install on the Docker host it runs against. CI runs it on
# a throwaway runner; locally, use a Docker-in-Docker container.
#
# Needs these images: ghcr.io/soc-irdoc/irdoc-{backend,frontend}:<VERSION file>
# built from this checkout, with APP_VERSION baked into the backend.
set -euo pipefail

if [ "${IRDOC_SMOKE_TEST:-}" != destroy-existing-install ]; then
  echo "This deletes the IRDoc install on this Docker host." >&2
  echo "Set IRDOC_SMOKE_TEST=destroy-existing-install to run it." >&2
  exit 1
fi

SOURCE="$(cd "$(dirname "$0")/../.." && pwd)"
WORK=$(mktemp -d)
VERSION=$(tr -d '[:space:]' < "${SOURCE}/VERSION")
BROKEN=9.9.9-broken
REGISTRY=ghcr.io/soc-irdoc
export IRDOC_ADMIN_PASSWORD='It'\''s a "smoke" test $HOME \ 1'

# A clean copy, so nothing from this checkout (.env, ssl, storage) is used.
mkdir "${WORK}/irdoc"
cp -R "${SOURCE}/docker" "${SOURCE}/VERSION" "${WORK}/irdoc/"
cd "${WORK}/irdoc/docker"
rm -rf .env .install-in-progress storage backups snapshots docker-compose.local.yml nginx/local/nginx.conf* ssl/*.pem

compose() { docker compose -f docker-compose.prod.yml "$@"; }
say() { printf '\n##### %s\n' "$*"; }
expect() { if ! eval "$2"; then echo "FAILED: $1" >&2; exit 1; fi; echo "passed: $1"; }
sql() { compose exec -T db psql -U irp -d irp -Atc "$1"; }
fetch() { compose exec -T frontend wget -q --no-check-certificate -O - "$1"; }
reset_host() { compose down -v --remove-orphans >/dev/null 2>&1 || true; }
trap 'rc=$?; [ $rc -eq 0 ] || compose logs --tail 40 backend frontend || true; reset_host; rm -rf "${WORK}" 2>/dev/null || true; exit $rc' EXIT
reset_host

login() { # through nginx's network, with the awkward password
  printf '%s' "${IRDOC_ADMIN_PASSWORD}" | compose exec -T backend python -c '
import json, sys, urllib.request
body = json.dumps({"email": "admin@example.com", "password": sys.stdin.read()}).encode()
request = urllib.request.Request("http://localhost:8000/api/v1/auth/login", body, {"Content-Type": "application/json"})
assert json.load(urllib.request.urlopen(request))["data"]["access_token"]'
}

say "Plain HTTP install"
bash install.sh --yes --no-pull --https none --url irdoc.example.com \
  --admin-email admin@example.com --admin-name "Ada O'Admin" --org-name 'R&D "SOC"'
expect ".env is private" '[ "$(stat -c %a .env)" = 600 ]'
expect "BASE_URL is http" 'grep -qx "BASE_URL=http://irdoc.example.com" .env'
expect "the app answers over HTTP" 'fetch http://127.0.0.1/ | grep -qi "<html"'
expect "the admin can sign in" login
expect "names are stored as typed" '[ "$(sql "SELECT u.full_name || o.name FROM users u, organizations o")" = "Ada O'\''AdminR&D \"SOC\"" ]'
expect "no marker is left" '[ ! -e .install-in-progress ]'
expect "a second install is refused" '! bash install.sh --yes --no-pull'

say "Change to HTTPS"
bash install.sh --tls --yes --https selfsigned --url irdoc.example.com
expect "the key is private" '[ "$(stat -c %a ssl/key.pem)" = 600 ]'
expect "BASE_URL is https" 'grep -qx "BASE_URL=https://irdoc.example.com" .env'
expect "the app answers over HTTPS" 'fetch https://127.0.0.1/ | grep -qi "<html"'
expect "the database password still works" login

say "Every other HTTPS mode"
openssl req -x509 -newkey rsa:2048 -days 30 -subj /CN=irdoc.example.com -passout pass:secret \
  -addext subjectAltName=DNS:irdoc.example.com -keyout "${WORK}/k.pem" -out "${WORK}/c.pem" 2>/dev/null
openssl pkcs12 -export -in "${WORK}/c.pem" -inkey "${WORK}/k.pem" -passin pass:secret -passout pass:secret -out "${WORK}/both.pfx"
export IRDOC_CERT_PASSWORD=secret
bash install.sh --tls --yes --cert "${WORK}/c.pem" --key "${WORK}/k.pem"
expect "encrypted PEM key is used" 'diff -q <(openssl x509 -in ssl/cert.pem) <(openssl x509 -in "${WORK}/c.pem")'
bash install.sh --tls --yes --https lb-reencrypt --pfx "${WORK}/both.pfx" --lb-subnets 10.1.0.0/24,10.2.0.7
expect "both load balancer addresses are trusted" '[ "$(grep -c set_real_ip_from nginx/local/nginx.conf)" = 2 ]'
bash install.sh --tls --yes --https lb-terminate --lb-subnets 10.1.0.0/24
bash install.sh --tls --yes --https selfsigned

say "Failed upgrade, then rollback"
sql "UPDATE organizations SET name = 'before upgrade'" >/dev/null
compose exec -T -u irp backend sh -c 'mkdir -p /app/storage/evidence && echo original > "/app/storage/evidence/a file.txt"'
cp .env "${WORK}/env.before"
# A release whose migration damages the data and then fails.
docker build -q -t "${REGISTRY}/irdoc-backend:${BROKEN}" - >/dev/null <<EOF
FROM ${REGISTRY}/irdoc-backend:${VERSION}
ENV APP_VERSION=${BROKEN}
RUN printf '#!/bin/sh\nexit 3\n' > /entrypoint.sh
EOF
docker tag "${REGISTRY}/irdoc-frontend:${VERSION}" "${REGISTRY}/irdoc-frontend:${BROKEN}"
expect "the broken upgrade fails" '! bash upgrade.sh "${BROKEN}" --no-pull 2> "${WORK}/upgrade.err"'
cat "${WORK}/upgrade.err"
expect "it prints the rollback command" 'grep -q -- "--rollback [0-9-]*-${VERSION}" "${WORK}/upgrade.err"'
expect "snapshots are private" '[ "$(stat -c %a snapshots)" = 700 ]'
sql "UPDATE organizations SET name = 'damaged'" >/dev/null
VERSION=${VERSION} compose run --rm --no-deps -T --entrypoint sh backend \
  -c 'rm -rf /app/storage/evidence; echo new > /app/storage/new.txt'
bash upgrade.sh --rollback --yes --no-pull
expect "the database is back" '[ "$(sql "SELECT name FROM organizations")" = "before upgrade" ]'
expect "uploaded files are back" '[ "$(compose exec -T -u irp backend cat "/app/storage/evidence/a file.txt")" = original ]'
expect "newer files are gone" 'compose exec -T backend test ! -e /app/storage/new.txt'
expect "IRDoc can still write" 'compose exec -T -u irp backend touch /app/storage/evidence/b'
expect "docker/.env is back" 'diff .env "${WORK}/env.before"'
expect "the old version runs" '[ "$(compose exec -T backend python -c "from app import __version__; print(__version__)")" = "${VERSION}" ]'
expect "the admin can sign in" login

say "Working upgrades keep 3 snapshots"
for _ in 1 2 3; do bash upgrade.sh "${VERSION}" --no-pull; done
expect "3 snapshots are left" '[ "$(ls snapshots | wc -l)" = 3 ]'
newest=$(ls snapshots | tail -n 1)
echo x >> "snapshots/${newest}/database.dump"
expect "a damaged snapshot is refused" '! bash upgrade.sh --rollback --yes --no-pull'
expect "and IRDoc keeps running" login

say "All smoke tests passed"
