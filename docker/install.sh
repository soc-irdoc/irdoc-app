#!/bin/bash
# install.sh - install IRDoc on this server (published images from GHCR)
#
#   git clone https://github.com/soc-irdoc/irdoc-app && cd irdoc-app/docker
#   bash install.sh
#
# Asks a few questions, then writes docker/.env, the certificate and the nginx
# config, starts IRDoc and creates the admin account. Needs only bash, openssl
# and Docker with Compose v2. To update later: bash upgrade.sh
#
# If it stops halfway (no network, full disk), run it again: it continues with
# the settings it already wrote.
#
# What it writes, all git-ignored:
#   docker/.env                     settings and generated secrets (mode 600)
#   docker/ssl/cert.pem, key.pem    the certificate, when nginx serves HTTPS
#   docker/nginx/local/nginx.conf   from docker/nginx/examples/ (not for plain HTTP)
#   docker/storage, docker/backups  uploaded files and backups
set -eo pipefail

usage() {
  cat <<'EOF'
Usage: bash install.sh [options]        install IRDoc
       bash install.sh --tls [options]  change or renew HTTPS on an existing install

Without options it asks for everything it needs.

  --url URL            address users type, e.g. https://irdoc.example.com
  --https MODE         selfsigned    create a self-signed certificate (default)
                       cert          use your own certificate
                       lb-terminate  a load balancer handles HTTPS, sends HTTP here
                       lb-reencrypt  a load balancer handles HTTPS, sends HTTPS here
                       none          plain HTTP, for testing only
  --cert FILE          certificate in PEM format, with any intermediates after it
  --key FILE           its private key in PEM format
  --pfx FILE           certificate and key in one PFX/P12 file
  --lb-subnets LIST    addresses the load balancer connects from, comma-separated
  --admin-email EMAIL  first admin account
  --admin-name NAME    their full name
  --org-name NAME      organisation name
  --http-port PORT     host port for HTTP (default 80)
  --https-port PORT    host port for HTTPS (default 443)
  --version VERSION    version to install (default: the one you checked out)
  --no-pull            use images already on this server (air-gapped installs)
  --yes                don't ask anything; fail if something is missing
  --help

Passwords are never taken from the command line. With --yes, set
IRDOC_ADMIN_PASSWORD, and IRDOC_CERT_PASSWORD for an encrypted key or PFX.
EOF
}

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"
SSL_DIR="${SCRIPT_DIR}/ssl"
EXAMPLES_DIR="${SCRIPT_DIR}/nginx/examples"
NGINX_CONF="${SCRIPT_DIR}/nginx/local/nginx.conf"
# Exists from the moment .env is written until the install is complete.
MARKER="${SCRIPT_DIR}/.install-in-progress"
COMPOSE=(docker compose -f "${SCRIPT_DIR}/docker-compose.prod.yml")
if [ -f "${SCRIPT_DIR}/docker-compose.local.yml" ]; then
  COMPOSE+=(-f "${SCRIPT_DIR}/docker-compose.local.yml")
fi
COMPOSE_HINT="docker compose -f docker-compose.prod.yml"
MIN_PASSWORD=12

TLS_ONLY=false
ASSUME_YES=false
PULL=true
URL="" MODE="" CERT_FILE="" KEY_FILE="" PFX_FILE="" LB_SUBNETS=""
ADMIN_EMAIL="" ADMIN_NAME="" ORG_NAME="" HTTP_PORT="" HTTPS_PORT="" APP_VERSION=""
ADMIN_PASSWORD="${IRDOC_ADMIN_PASSWORD:-}"
CERT_PASSWORD="${IRDOC_CERT_PASSWORD:-}"
unset IRDOC_ADMIN_PASSWORD IRDOC_CERT_PASSWORD

# ── Output and questions ─────────────────────────────────────────────────────
step() { printf '\n[%s] %s\n' "$1" "$2"; }
ok()   { printf '  ok    %s\n' "$*"; }
warn() { printf '  note  %s\n' "$*" >&2; }
bad()  { printf '  error %s\n' "$*" >&2; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# ask VARIABLE "Question" "default"
ask() {
  local _reply=""  # not a name a caller may pass in as VARIABLE
  if [ "${ASSUME_YES}" = true ]; then
    printf -v "$1" '%s' "$3"
    return
  fi
  if [ -n "$3" ]; then
    printf '%s [%s]: ' "$2" "$3"
  else
    printf '%s: ' "$2"
  fi
  IFS= read -r _reply || die "No answer (end of input). Use --yes with options to run without questions."
  printf -v "$1" '%s' "${_reply:-$3}"
}

# ask_secret VARIABLE "Question"
ask_secret() {
  local _reply=""
  printf '%s: ' "$2"
  IFS= read -rs _reply || die "No answer (end of input)."
  printf '\n'
  printf -v "$1" '%s' "${_reply}"
}

# In a question loop: report a wrong answer and ask again. With --yes: stop.
retry() {
  if [ "${ASSUME_YES}" = true ]; then
    die "$*"
  fi
  bad "$*"
}

# ── Options ──────────────────────────────────────────────────────────────────
while [ $# -gt 0 ]; do
  case "$1" in
    --tls)     TLS_ONLY=true; shift; continue ;;
    --yes|-y)  ASSUME_YES=true; shift; continue ;;
    --no-pull) PULL=false; shift; continue ;;
    --help|-h) usage; exit 0 ;;
    --url|--https|--cert|--key|--pfx|--lb-subnets|--admin-email|--admin-name|--org-name|--http-port|--https-port|--version)
      [ $# -ge 2 ] || die "$1 needs a value. See: bash install.sh --help" ;;
    *) die "Unknown option: $1. See: bash install.sh --help" ;;
  esac
  case "$1" in
    --url)         URL=$2 ;;
    --https)       MODE=$2 ;;
    --cert)        CERT_FILE=$2 ;;
    --key)         KEY_FILE=$2 ;;
    --pfx)         PFX_FILE=$2 ;;
    --lb-subnets)  LB_SUBNETS=$2 ;;
    --admin-email) ADMIN_EMAIL=$2 ;;
    --admin-name)  ADMIN_NAME=$2 ;;
    --org-name)    ORG_NAME=$2 ;;
    --http-port)   HTTP_PORT=$2 ;;
    --https-port)  HTTPS_PORT=$2 ;;
    --version)     APP_VERSION=$2 ;;
  esac
  shift 2
done

if [ -n "${PFX_FILE}" ] && [ -n "${CERT_FILE}${KEY_FILE}" ]; then
  die "Use either --pfx, or --cert with --key."
fi
for port in "${HTTP_PORT}" "${HTTPS_PORT}"; do
  [[ "${port}" =~ ^[0-9]{0,5}$ ]] || die "Not a port number: ${port}"
done

WORK_DIR=$(mktemp -d)
chmod 700 "${WORK_DIR}"
trap 'rm -rf "${WORK_DIR}"' EXIT

env_value() { # the last KEY= line in docker/.env
  sed -n "s/^$1=//p" "${ENV_FILE}" 2>/dev/null | tail -n 1 | tr -d '\r'
}

set_env_value() { # KEY VALUE, in place; the values used here need no quoting
  local tmp="${WORK_DIR}/env"
  (umask 077; awk -v key="$1" -v value="$2" '
    index($0, key "=") == 1 { if (!done) print key "=" value; done = 1; next }
    { print }
    END { if (!done) print key "=" value }
  ' "${ENV_FILE}" > "${tmp}")
  cat "${tmp}" > "${ENV_FILE}"
  rm -f "${tmp}"
}

# ── Checks ───────────────────────────────────────────────────────────────────
check_tools() {
  local failed=false
  if ! command -v docker >/dev/null 2>&1; then
    bad "Docker is not installed: https://docs.docker.com/engine/install/"
    failed=true
  elif ! docker info >/dev/null 2>&1; then
    bad "Can't talk to Docker. Start it (sudo systemctl start docker), or run this script with sudo."
    failed=true
  else
    ok "Docker is running"
    if docker compose version >/dev/null 2>&1; then
      ok "Docker Compose v2"
    else
      bad "Docker Compose v2 is missing: https://docs.docker.com/compose/install/linux/"
      failed=true
    fi
  fi
  if command -v openssl >/dev/null 2>&1; then
    ok "openssl"
  else
    bad "openssl is not installed (Debian/Ubuntu: sudo apt install openssl)"
    failed=true
  fi
  [ "${failed}" = false ] || die "Fix the problems above and run install.sh again. Nothing has been changed."
}

check_no_existing_install() {
  local found=""
  if [ -f "${ENV_FILE}" ]; then
    found="docker/.env"
  elif [ -n "$(docker ps -aq --filter 'name=^/?irdoc-(db|redis|backend|worker|beat|frontend)$')" ]; then
    found="IRDoc containers"
  elif [ -n "$(docker volume ls -q --filter 'name=^irdoc-app_postgres_data$')" ]; then
    found="an IRDoc database (Docker volume irdoc-app_postgres_data)"
  fi
  [ -n "${found}" ] || return 0
  cat >&2 <<EOF

ERROR: IRDoc is already set up on this server: found ${found}.
Nothing has been changed. A new install would create new passwords, which the
existing database does not accept.

  To update IRDoc:                  bash upgrade.sh
  To change or renew HTTPS:         bash install.sh --tls
  To see what is there:             docker ps -a --filter name=irdoc-
  To update an install you build
  from source (docker compose up):  git pull && docker compose up -d --build
EOF
  exit 1
}

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

check_host() {
  local port free_kb failed=false
  for port in "${HTTP_PORT:-80}" "${HTTPS_PORT:-443}"; do
    if port_in_use "${port}"; then
      bad "Port ${port} is in use. Find the program with: sudo ss -ltnp 'sport = :${port}'"
      failed=true
    else
      ok "Port ${port} is free"
    fi
  done
  [ "${failed}" = false ] || die "Free the port, or choose others with --http-port and --https-port."
  free_kb=$(df -Pk "${SCRIPT_DIR}" | awk 'NR == 2 { print $4 }')
  if [ "${free_kb:-0}" -lt 5242880 ]; then
    warn "Less than 5 GB of free disk space. The images alone need about 2 GB."
  else
    ok "Disk space"
  fi
}

# ── Address and HTTPS mode ───────────────────────────────────────────────────
default_host() { hostname -f 2>/dev/null || hostname 2>/dev/null || echo localhost; }

# Splits the address into HOST (no port) and AUTHORITY (with port).
parse_address() {
  local rest=${1#http://}
  rest=${rest#https://}
  rest=${rest%/}
  [[ "${rest}" =~ ^([A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?)(:[0-9]{1,5})?$ ]] || return 1
  HOST=${BASH_REMATCH[1]}
  AUTHORITY=${rest}
}

choose_address() {
  local default=$1
  while true; do
    if [ -z "${URL}" ]; then
      ask URL "Address users will type in their browser" "${default}"
    fi
    if parse_address "${URL}"; then
      return
    fi
    retry "Not a valid address: ${URL}. Use a name or IP, like irdoc.example.com (no path)."
    URL=""
  done
}

choose_mode() {
  local choice=""
  if [ -z "${MODE}" ] && [ -n "${CERT_FILE}${PFX_FILE}" ]; then
    MODE=cert
  fi
  if [ -z "${MODE}" ] && [ "${ASSUME_YES}" = false ]; then
    cat <<'EOF'

How should HTTPS work?
  1) Self-signed certificate   works right away, browsers show a warning
  2) My own certificate        PEM files or a PFX
  3) Load balancer, HTTP       it handles HTTPS and sends plain HTTP to this server
  4) Load balancer, HTTPS      it handles HTTPS and sends HTTPS to this server
  5) No HTTPS                  for testing only: passwords travel unencrypted
EOF
  fi
  while true; do
    if [ -z "${MODE}" ]; then
      ask choice "Choose 1-5" "1"
      case "${choice}" in
        1) MODE=selfsigned ;;
        2) MODE=cert ;;
        3) MODE=lb-terminate ;;
        4) MODE=lb-reencrypt ;;
        5) MODE=none ;;
        *) retry "Enter a number from 1 to 5."; continue ;;
      esac
    fi
    case "${MODE}" in
      selfsigned|cert|lb-terminate|lb-reencrypt|none) break ;;
      *) die "Unknown --https mode: ${MODE}. See: bash install.sh --help" ;;
    esac
  done
  case "${MODE}" in
    none) BASE_URL="http://${AUTHORITY}" ;;
    *)    BASE_URL="https://${AUTHORITY}" ;;
  esac
}

# The load balancer is trusted to say who the client is, so the range must be
# its own addresses. A very wide one would let any client pick its own IP.
valid_subnet() {
  local address=${1%%/*} prefix="" part
  case "$1" in */*) prefix=${1#*/}; [[ "${prefix}" =~ ^[0-9]{1,3}$ ]] || return 1 ;; esac
  if [[ "${address}" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]]; then
    for part in "${BASH_REMATCH[@]:1}"; do
      [ "$((10#${part}))" -le 255 ] || return 1
    done
    prefix=$((10#${prefix:-32}))
    [ "${prefix}" -ge 8 ] && [ "${prefix}" -le 32 ]
  elif [[ "${address}" =~ ^[0-9A-Fa-f:]+$ ]] && [[ "${address}" == *:*:* ]]; then
    prefix=$((10#${prefix:-128}))
    [ "${prefix}" -ge 32 ] && [ "${prefix}" -le 128 ]
  else
    return 1
  fi
}

choose_lb_subnets() {
  local subnet wrong
  case "${MODE}" in lb-*) ;; *) return 0 ;; esac
  while true; do
    if [ -z "${LB_SUBNETS}" ]; then
      echo
      echo "Which addresses does the load balancer connect from? IRDoc trusts only those"
      echo "to say who the client is. Example: 10.0.5.0/24, or 10.0.5.10,10.0.5.11"
      ask LB_SUBNETS "Load balancer addresses" ""
    fi
    LB_SUBNETS=$(printf '%s' "${LB_SUBNETS}" | tr ';' ',' | tr -d '[:space:]')
    wrong=""
    for subnet in ${LB_SUBNETS//,/ }; do
      valid_subnet "${subnet}" || wrong=${subnet}
    done
    if [ -z "${LB_SUBNETS//,/}" ]; then
      retry "Enter at least one address (--lb-subnets)."
    elif [ -n "${wrong}" ]; then
      retry "${wrong} is not an IP address or subnet, or it is too wide (at most /8, or /32 for IPv6)."
    else
      return 0
    fi
    LB_SUBNETS=""
  done
}

# ── Certificate ──────────────────────────────────────────────────────────────
# Everything is prepared and checked in WORK_DIR; docker/ssl/ changes only
# when the result is good.
pem_blocks() { tr -d '\r' | awk '/^-----BEGIN /{ on = 1 } on { print } /^-----END /{ on = 0 }'; }

make_self_signed() {
  local san cn=${HOST} other
  other=$(default_host)
  if [[ "${HOST}" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    san="IP:${HOST}"
  else
    san="DNS:${HOST}"
  fi
  if [ "${other}" != "${HOST}" ] && [[ "${other}" =~ ^[A-Za-z0-9.-]+$ ]]; then
    san="${san},DNS:${other}"
  fi
  [ "${#cn}" -le 64 ] || cn=IRDoc  # X.509 limit for the common name
  # MSYS2_ARG_CONV_EXCL: Git Bash on Windows would rewrite /CN= as a path.
  (umask 077; MSYS2_ARG_CONV_EXCL='/CN=' openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 825 \
    -subj "/CN=${cn}" -addext "subjectAltName=${san}" \
    -keyout "${WORK_DIR}/key.pem" -out "${WORK_DIR}/cert.pem" 2>"${WORK_DIR}/openssl.log") \
    || die "Could not create a certificate: $(tail -n 1 "${WORK_DIR}/openssl.log")"
}

pkcs12_part() { # OUTPUT OPTION...  (-legacy: PFX files from older Windows versions)
  local out=$1
  shift
  CERT_PASSWORD="${CERT_PASSWORD}" openssl pkcs12 -in "${PFX_FILE}" -passin env:CERT_PASSWORD "$@" 2>/dev/null \
      | pem_blocks > "${out}" && return 0
  CERT_PASSWORD="${CERT_PASSWORD}" openssl pkcs12 -legacy -in "${PFX_FILE}" -passin env:CERT_PASSWORD "$@" 2>/dev/null \
      | pem_blocks > "${out}"
}

read_pfx() {
  local chain="${WORK_DIR}/chain.pem"
  PROBLEM="Could not read ${PFX_FILE}: wrong password, or not a PFX/P12 file."
  (umask 077; pkcs12_part "${WORK_DIR}/key.raw" -nocerts -nodes) || return 1
  pkcs12_part "${WORK_DIR}/cert.pem" -clcerts -nokeys || return 1
  pkcs12_part "${chain}" -cacerts -nokeys || return 1
  cat "${chain}" >> "${WORK_DIR}/cert.pem"
  (umask 077; openssl pkey -in "${WORK_DIR}/key.raw" -out "${WORK_DIR}/key.pem" 2>/dev/null) || return 1
}

read_pem() {
  PROBLEM="${CERT_FILE} is not a certificate in PEM format."
  pem_blocks < "${CERT_FILE}" > "${WORK_DIR}/cert.pem"
  openssl x509 -in "${WORK_DIR}/cert.pem" -noout 2>/dev/null || return 1
  PROBLEM="Could not read ${KEY_FILE}: wrong password, or not a private key in PEM format."
  (umask 077; CERT_PASSWORD="${CERT_PASSWORD}" openssl pkey -in "${KEY_FILE}" -passin env:CERT_PASSWORD \
    -out "${WORK_DIR}/key.pem" 2>/dev/null) || return 1
}

check_certificate() {
  local cert="${WORK_DIR}/cert.pem" names
  PROBLEM="The private key does not belong to the certificate. With a chain, your own certificate must come first."
  [ "$(openssl x509 -in "${cert}" -noout -pubkey 2>/dev/null)" = \
    "$(openssl pkey -in "${WORK_DIR}/key.pem" -pubout 2>/dev/null)" ] || return 1
  PROBLEM="The certificate has expired ($(openssl x509 -in "${cert}" -noout -enddate | cut -d= -f2))."
  openssl x509 -in "${cert}" -noout -checkend 0 >/dev/null || return 1
  if [ "${MODE}" = cert ]; then
    names=$(openssl x509 -in "${cert}" -noout -checkhost "${HOST}" 2>/dev/null || true
            openssl x509 -in "${cert}" -noout -checkip "${HOST}" 2>/dev/null || true)
    case "${names}" in
      *"does match"*) ;;
      *) warn "The certificate is not issued for ${HOST}; browsers will show a warning." ;;
    esac
  fi
}

import_certificate() {
  local file=""
  while true; do
    if [ -z "${PFX_FILE}${CERT_FILE}" ]; then
      ask file "Certificate file (PEM, PFX or P12)" ""
      file=${file/#\~/${HOME}}
      case "${file}" in
        *.[pP][fF][xX]|*.[pP]12) PFX_FILE=${file} ;;
        *) CERT_FILE=${file} ;;
      esac
    fi
    if [ -n "${CERT_FILE}" ] && [ -z "${KEY_FILE}" ]; then
      ask KEY_FILE "Private key file (PEM)" ""
      KEY_FILE=${KEY_FILE/#\~/${HOME}}
    fi
    PROBLEM=""
    for file in "${PFX_FILE:-${CERT_FILE}}" "${PFX_FILE:-${KEY_FILE}}"; do
      if [ ! -f "${file}" ] || [ ! -r "${file}" ]; then
        PROBLEM="Can't read the file: ${file:-(none given)}"
      fi
    done
    if [ -z "${PROBLEM}" ]; then
      if [ -z "${CERT_PASSWORD}" ] && [ "${ASSUME_YES}" = false ] \
          && { [ -n "${PFX_FILE}" ] || grep -q 'ENCRYPTED' "${KEY_FILE}"; }; then
        ask_secret CERT_PASSWORD "Password of ${PFX_FILE:-${KEY_FILE}} (Enter if none)"
      fi
      if [ -n "${PFX_FILE}" ]; then
        read_pfx && check_certificate && return 0
      else
        read_pem && check_certificate && return 0
      fi
    fi
    retry "${PROBLEM}"
    PFX_FILE="" CERT_FILE="" KEY_FILE="" CERT_PASSWORD=""
  done
}

prepare_certificate() {
  local own=""
  case "${MODE}" in
    selfsigned) make_self_signed ;;
    cert) import_certificate ;;
    lb-reencrypt)
      if [ -z "${CERT_FILE}${PFX_FILE}" ]; then
        ask own "Use your own certificate between the load balancer and this server? (y/N)" "n"
      fi
      case "${own}" in
        [yY]*) import_certificate ;;
        *) if [ -n "${CERT_FILE}${PFX_FILE}" ]; then import_certificate; else make_self_signed; fi ;;
      esac ;;
    *) return 0 ;;
  esac
}

fingerprint() { openssl x509 -in "${SSL_DIR}/cert.pem" -noout -fingerprint -sha256 | cut -d= -f2; }

write_certificate() {
  [ -f "${WORK_DIR}/cert.pem" ] || return 0
  mkdir -p "${SSL_DIR}"
  cp "${WORK_DIR}/cert.pem" "${SSL_DIR}/cert.pem"
  chmod 644 "${SSL_DIR}/cert.pem"
  rm -f "${SSL_DIR}/key.pem"
  (umask 077; cp "${WORK_DIR}/key.pem" "${SSL_DIR}/key.pem")
  chmod 600 "${SSL_DIR}/key.pem"
}

# ── nginx config ─────────────────────────────────────────────────────────────
# docker/nginx/examples/ is the only source of these configs. Without a local
# file the frontend image serves its built-in plain HTTP config.
write_nginx_conf() {
  local example
  case "${MODE}" in
    selfsigned|cert) example=https.conf ;;
    lb-terminate|lb-reencrypt) example=${MODE}.conf ;;
    none) rm -f "${NGINX_CONF}"; return 0 ;;
  esac
  mkdir -p "$(dirname "${NGINX_CONF}")"
  awk -v example="${example}" -v subnets="${LB_SUBNETS}" '
    BEGIN { print "# Written by install.sh from docker/nginx/examples/" example "."
            print "# Upgrades keep your changes to this file. To start over: bash install.sh --tls"; print "" }
    !code && (/^#/ || /^[ \t\r]*$/) { next }   # the header explains the example
    { code = 1; sub(/\r$/, "") }
    /^[ \t]*set_real_ip_from / {
      n = split(subnets, list, ",")
      for (i = 1; i <= n; i++) if (list[i] != "") print "    set_real_ip_from " list[i] ";"
      next
    }
    { print }
  ' "${EXAMPLES_DIR}/${example}" > "${WORK_DIR}/nginx.conf"
  cat "${WORK_DIR}/nginx.conf" > "${NGINX_CONF}"
}

# ── Admin account ────────────────────────────────────────────────────────────
ask_admin() {
  local again=""
  while true; do
    [ -n "${ADMIN_EMAIL}" ] || ask ADMIN_EMAIL "Admin email" ""
    [[ "${ADMIN_EMAIL}" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] && break
    retry "Enter a full email address, like admin@example.com (--admin-email)."
    ADMIN_EMAIL=""
  done
  [ -n "${ADMIN_NAME}" ] || ask ADMIN_NAME "Admin full name" "IRDoc Admin"
  [ -n "${ORG_NAME}" ] || ask ORG_NAME "Organisation name" "Default Organization"
  while true; do
    if [ -z "${ADMIN_PASSWORD}" ]; then
      [ "${ASSUME_YES}" = false ] || die "Set IRDOC_ADMIN_PASSWORD to the admin's password."
      ask_secret ADMIN_PASSWORD "Admin password (at least ${MIN_PASSWORD} characters)"
      ask_secret again "Repeat the password"
      if [ "${again}" != "${ADMIN_PASSWORD}" ]; then
        retry "The passwords are different."
        ADMIN_PASSWORD=""
        continue
      fi
    fi
    [ "${#ADMIN_PASSWORD}" -ge "${MIN_PASSWORD}" ] && break
    retry "The admin password needs at least ${MIN_PASSWORD} characters."
    ADMIN_PASSWORD=""
  done
}

# Runs inside the backend container, before nginx is started. The values go in
# through stdin, so the password is in no process list, log or file.
CREATE_ADMIN_PY='
import json, sys, urllib.error, urllib.request
email, name, org, password = sys.stdin.buffer.read().decode().split("\0")[:4]
body = json.dumps({"email": email, "full_name": name, "org_name": org, "password": password}).encode()
request = urllib.request.Request("http://localhost:8000/api/v1/auth/setup", body, {"Content-Type": "application/json"})
try:
    urllib.request.urlopen(request, timeout=30)
except urllib.error.HTTPError as exc:
    if exc.code == 409:
        sys.exit(9)
    try:
        detail = json.load(exc).get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, list):
        detail = "; ".join(str(d.get("msg")) for d in detail)
    print(detail or f"HTTP {exc.code}")
    sys.exit(1)
'

setup_complete() {
  local answer
  answer=$("${COMPOSE[@]}" exec -T backend curl -sf http://localhost:8000/api/v1/auth/setup-status 2>/dev/null) || return 1
  [[ "${answer}" =~ \"setup_complete\":\ *true ]]
}

create_admin() {
  local message rc
  if setup_complete; then
    ok "The admin account already exists"
    return
  fi
  while true; do
    ask_admin
    rc=0
    message=$(printf '%s\0%s\0%s\0%s\0' "${ADMIN_EMAIL}" "${ADMIN_NAME}" "${ORG_NAME}" "${ADMIN_PASSWORD}" \
      | "${COMPOSE[@]}" exec -T backend python -c "${CREATE_ADMIN_PY}") || rc=$?
    case ${rc} in
      0) ok "Admin account ${ADMIN_EMAIL}"; return ;;
      9) ok "The admin account already exists"; return ;;
    esac
    retry "Could not create the admin account: ${message:-no answer from the backend}"
    ADMIN_EMAIL="" ADMIN_PASSWORD=""
  done
}

# ── Start and verify ─────────────────────────────────────────────────────────
pull_images() {
  if [ "${PULL}" = false ]; then
    ok "Using the images on this server (--no-pull)"
    return
  fi
  "${COMPOSE[@]}" pull || die "Could not download the images for version $(env_value VERSION).
Check the internet connection and that this version exists:
  https://github.com/soc-irdoc/irdoc-app/releases
Then run install.sh again; it continues where it stopped."
}

wait_for_backend() {
  local _
  for _ in $(seq 1 90); do
    # Any answer will do here: /api/health also reports problems we check next.
    if "${COMPOSE[@]}" exec -T backend curl -s -o /dev/null http://localhost:8000/api/health >/dev/null 2>&1; then
      ok "The backend is running"
      return
    fi
    sleep 2
  done
  die "The backend did not start within 3 minutes. See why with:
  ${COMPOSE_HINT} logs backend
Then run install.sh again; it continues where it stopped."
}

# The backend image takes ownership of both folders when it starts. That can
# fail where root in the container is not root on the host (NFS, rootless).
check_writable() {
  local ids
  if "${COMPOSE[@]}" exec -T -u irp backend sh -c \
      'for d in storage backups; do t=$(mktemp "/app/$d/.write-test.XXXXXX") && rm -f "$t" || exit 1; done' \
      >/dev/null 2>&1; then
    ok "Storage and backups are writable"
    return
  fi
  ids=$("${COMPOSE[@]}" exec -T backend sh -c 'echo "$(id -u irp):$(id -g irp)"' 2>/dev/null | tr -d '\r') || true
  die "IRDoc can't write to docker/storage or docker/backups. Give it access with:
  sudo chown -R ${ids:-999:999} \"${SCRIPT_DIR}/storage\" \"${SCRIPT_DIR}/backups\"
Then run install.sh again; it continues where it stopped."
}

nginx_accepts_config() {
  local _
  for _ in $(seq 1 10); do
    if "${COMPOSE[@]}" exec -T frontend nginx -t >"${WORK_DIR}/nginx.log" 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

site_answers() { # through nginx, the way users reach it
  local scheme=https _
  case "${MODE}" in none|lb-terminate) scheme=http ;; esac
  for _ in $(seq 1 30); do
    if "${COMPOSE[@]}" exec -T frontend \
        wget -q --no-check-certificate -O /dev/null "${scheme}://127.0.0.1/api/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  return 1
}

write_env() {
  (
    umask 077
    cat > "${ENV_FILE}" <<EOF
# IRDoc settings, written by install.sh. Don't commit or share this file.
# All options: .env.example in the repository.

# Image version to run. upgrade.sh updates it.
VERSION=${APP_VERSION}

# The address users type. Session cookies are HTTPS-only when it is https.
BASE_URL=${BASE_URL}
ALLOW_REGISTRATION=false

# Generated. The database keeps the password it was created with, so changing
# DB_PASSWORD here alone locks IRDoc out of its database.
DB_PASSWORD=$(openssl rand -hex 24)
REDIS_PASSWORD=$(openssl rand -hex 24)
SECRET_KEY=$(openssl rand -hex 32)
# Encrypts backups. Keep a copy OFF this server: without it they can't be restored.
BACKUP_ENCRYPTION_KEY=$(openssl rand -hex 32)

STORAGE_BACKEND=local
EOF
    if [ -n "${HTTP_PORT}" ]; then echo "HTTP_PORT=${HTTP_PORT}" >> "${ENV_FILE}"; fi
    if [ -n "${HTTPS_PORT}" ]; then echo "HTTPS_PORT=${HTTPS_PORT}" >> "${ENV_FILE}"; fi
  )
  chmod 600 "${ENV_FILE}"
}

describe_mode() {
  case "${MODE}" in
    selfsigned)   echo "self-signed certificate" ;;
    cert)         echo "your certificate" ;;
    lb-terminate) echo "load balancer sends HTTP, from ${LB_SUBNETS}" ;;
    lb-reencrypt) echo "load balancer sends HTTPS, from ${LB_SUBNETS}" ;;
    none)         echo "none (testing only)" ;;
  esac
}

confirm() {
  local answer=""
  ask answer "$1 (Y/n)" "y"
  case "${answer}" in [yY]*) ;; *) echo "Nothing has been changed."; exit 0 ;; esac
}

# ── bash install.sh --tls ────────────────────────────────────────────────────
change_tls() {
  local old_url stamp keep_conf=false file
  echo "=== IRDoc: change HTTPS ==="
  [ -f "${ENV_FILE}" ] || die "IRDoc is not installed here (no docker/.env). Run: bash install.sh"
  step 1/3 "Checking this server"
  check_tools
  step 2/3 "Settings"
  old_url=$(env_value BASE_URL)
  choose_address "${old_url:-$(default_host)}"
  choose_mode
  choose_lb_subnets
  prepare_certificate
  # A new certificate for a config that already serves HTTPS: keep the config,
  # it may have the operator's own changes.
  case "${MODE}" in
    selfsigned|cert)
      if grep -q '/etc/nginx/ssl/cert\.pem' "${NGINX_CONF}" 2>/dev/null \
          && ! grep -q '^[[:space:]]*set_real_ip_from' "${NGINX_CONF}"; then
        keep_conf=true
      fi ;;
  esac
  printf '\n  Address  %s\n  HTTPS    %s\n\n' "${BASE_URL}" "$(describe_mode)"
  confirm "Apply this?"

  step 3/3 "Applying"
  mkdir -p "${WORK_DIR}/old"
  for file in "${SSL_DIR}/cert.pem" "${SSL_DIR}/key.pem" "${NGINX_CONF}" "${ENV_FILE}"; do
    if [ -f "${file}" ]; then (umask 077; cp -p "${file}" "${WORK_DIR}/old/"); fi
  done
  write_certificate
  if [ "${keep_conf}" = true ]; then
    ok "Kept your nginx config, replaced the certificate"
  else
    if [ -f "${NGINX_CONF}" ]; then
      stamp=$(date +%Y%m%d-%H%M%S)
      cp -p "${NGINX_CONF}" "${NGINX_CONF}.bak-${stamp}"
      ok "Saved the old nginx config as nginx.conf.bak-${stamp}"
    fi
    write_nginx_conf
  fi
  if [ "${BASE_URL}" != "${old_url}" ]; then
    set_env_value BASE_URL "${BASE_URL}"
    # Empty = follow BASE_URL. A fixed value would break sign-in over plain HTTP.
    if [ -n "$(env_value COOKIE_SECURE)" ]; then set_env_value COOKIE_SECURE ""; fi
    ok "docker/.env: BASE_URL is now ${BASE_URL}"
    if [ -n "$(env_value CORS_ORIGINS)" ]; then
      warn "docker/.env also sets CORS_ORIGINS. Check that it includes ${BASE_URL}."
    fi
  fi
  "${COMPOSE[@]}" up -d
  "${COMPOSE[@]}" restart frontend
  if ! nginx_accepts_config; then
    cat "${WORK_DIR}/nginx.log" >&2
    rm -f "${SSL_DIR}/cert.pem" "${SSL_DIR}/key.pem" "${NGINX_CONF}"
    for file in "${SSL_DIR}/cert.pem" "${SSL_DIR}/key.pem" "${NGINX_CONF}" "${ENV_FILE}"; do
      if [ -f "${WORK_DIR}/old/$(basename "${file}")" ]; then
        cp -p "${WORK_DIR}/old/$(basename "${file}")" "${file}"
      fi
    done
    "${COMPOSE[@]}" up -d
    "${COMPOSE[@]}" restart frontend
    die "nginx rejected the new settings (see above). The previous ones are back in place."
  fi
  site_answers || die "IRDoc does not answer. See: ${COMPOSE_HINT} logs frontend backend"
  printf '\nDone. IRDoc is at %s\n' "${BASE_URL}"
  if [ -f "${WORK_DIR}/cert.pem" ]; then
    echo "Certificate SHA-256: $(fingerprint)"
  fi
  case "${old_url}" in
    "${BASE_URL}") ;;
    *) echo "If you use Entra ID sign-in, update its redirect URI to ${BASE_URL}/api/v1/auth/oidc/callback" ;;
  esac
}

# ── bash install.sh ──────────────────────────────────────────────────────────
install() {
  local repo_version resume=false
  echo "=== IRDoc install ==="
  if [ -f "${MARKER}" ] && [ -f "${ENV_FILE}" ]; then
    resume=true
    echo "Continuing the installation that did not finish, with the settings in docker/.env."
  fi

  step 1/5 "Checking this server"
  check_tools
  if [ "${resume}" = false ]; then
    check_no_existing_install
    check_host
  fi

  step 2/5 "Settings"
  if [ "${resume}" = true ]; then
    MODE=$(cat "${MARKER}")
    BASE_URL=$(env_value BASE_URL)
    ok "Address ${BASE_URL}"
  else
    repo_version=$(tr -d '[:space:]' < "${SCRIPT_DIR}/../VERSION" 2>/dev/null || true)
    APP_VERSION=${APP_VERSION:-${repo_version}}
    [[ "${APP_VERSION}" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]] \
      || die "Can't tell which version to install. Run this from a git clone of IRDoc, or use --version."
    choose_address "$(default_host)"
    choose_mode
    choose_lb_subnets
    prepare_certificate
    echo
    ask_admin
    printf '\n  Version  %s\n  Address  %s\n  HTTPS    %s\n  Admin    %s\n\n' \
      "${APP_VERSION}" "${BASE_URL}" "$(describe_mode)" "${ADMIN_EMAIL}"
    confirm "Install IRDoc with these settings?"
    printf '%s\n' "${MODE}" > "${MARKER}"
    write_certificate
    write_nginx_conf
    mkdir -p "${SCRIPT_DIR}/storage" "${SCRIPT_DIR}/backups"
    write_env  # last: an existing .env means the files above are complete
    ok "Wrote docker/.env with new random passwords"
  fi

  step 3/5 "Getting the images"
  pull_images

  # The setup endpoint creates the first admin for whoever calls it first. nginx
  # starts only after that is done, so it is never reachable from the network.
  step 4/5 "Starting the backend and creating the admin account"
  "${COMPOSE[@]}" up -d db redis backend
  wait_for_backend
  check_writable
  create_admin
  unset ADMIN_PASSWORD

  step 5/5 "Starting IRDoc"
  "${COMPOSE[@]}" up -d --remove-orphans
  if ! nginx_accepts_config; then
    cat "${WORK_DIR}/nginx.log" >&2
    die "nginx rejects its config. Fix docker/nginx/local/nginx.conf and run install.sh again."
  fi
  site_answers || die "IRDoc does not answer. See: ${COMPOSE_HINT} logs frontend backend
Then run install.sh again; it continues where it stopped."
  ok "IRDoc answers"
  rm -f "${MARKER}"

  cat <<EOF

IRDoc is ready: ${BASE_URL}
EOF
  if [ "${MODE}" = selfsigned ]; then
    cat <<EOF

Your browser will warn about the self-signed certificate. Its SHA-256 is:
  $(fingerprint)
Use your own certificate later with: bash install.sh --tls
EOF
  fi
  case "${MODE}" in
    lb-*) printf '\nAllow ports %s and %s on this server from the load balancer only.\n' \
            "${HTTP_PORT:-80}" "${HTTPS_PORT:-443}" ;;
  esac
  cat <<EOF

Before you start:
  - Copy BACKUP_ENCRYPTION_KEY from docker/.env to a safe place off this server.
    Without it, backups can't be restored.
  - To update IRDoc later: git pull && bash upgrade.sh
EOF
}

if [ "${TLS_ONLY}" = true ]; then
  change_tls
else
  install
fi
