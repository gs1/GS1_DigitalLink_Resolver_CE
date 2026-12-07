#!/usr/bin/env bash
# =================================================================================================
# GS1 Digital Link Resolver CE — installer for Ubuntu Server 22.04 / 24.04
#
# Run from a clone of the repository:
#     git clone <repository URL> && cd GS1_DigitalLink_Resolver_CE
#     sudo scripts/install.sh
#
# What it does, asking before each part that changes the system:
#   1. checks the machine (Ubuntu, root, repository);
#   2. asks for the domain (FQDN), how TLS is handled, the operator's details and the first portal
#      user, keeping the values of an earlier installation as defaults;
#   3. installs Docker Engine with the Compose plugin (official Docker repository) if needed, plus
#      nginx and Certbot when the host terminates TLS, and age (which encrypts the backups);
#   4. writes .env (mode 600) with generated secrets: MongoDB password, API token;
#   5. configures the host nginx as reverse proxy (checking that ports 80/443 are free) and obtains
#      a Let's Encrypt certificate, or uses an existing certificate, or leaves TLS to an external proxy;
#   6. builds and starts the services and waits until they answer;
#   7. makes the backup key (/etc/resolver-backup.key, unless one is there or .env names BACKUP_RECIPIENTS: keep a copy
#      off the server) and schedules the daily backup, the monthly update of the GeoIP database (the approximate location of scans in the
#      request log) and, with Let's Encrypt, the organisations' own domains every 5 minutes, and prints a summary.
#
# Running it again is safe: existing secrets, users and data are kept. Options:
#   --non-interactive   take every answer from environment variables (see "Settings" below)
#   --yes               answer "yes" to confirmations (implied by --non-interactive)
#   --help              show this text
#
# Settings (environment variables, also used as defaults in interactive mode):
#   FQDN, TLS_MODE (letsencrypt | certificate | external), CERTBOT_EMAIL, TLS_CERT_FILE,
#   TLS_KEY_FILE, PROXY_BIND_ADDRESS, RESOLVER_ORG_NAME, RESOLVER_ORG_URL, RESOLVER_CONTACT_STREET,
#   RESOLVER_CONTACT_LOCALITY, RESOLVER_CONTACT_REGION, RESOLVER_CONTACT_POSTCODE,
#   RESOLVER_CONTACT_COUNTRY, RESOLVER_CONTACT_TELEPHONE, PORTAL_ADMIN_USERNAME,
#   PORTAL_ADMIN_PASSWORD (empty: generated), INSTALL_BACKUP_CRON (yes | no), INSTALL_GEOIP (yes | no: the
#   approximate location of scans, DB-IP's free database updated monthly),
#   INSTALL_DOCKER_GROUP_USER (user to add to the docker group; empty: none),
#   WEB_SERVICE_REPLICAS, DATA_ENTRY_SERVICE_REPLICAS, PORTAL_SERVICE_REPLICAS, PORTAL_WORKER_REPLICAS
#   (containers of each service, 1–20; not asked: default 1, or the value in the existing .env),
#   PORTAL_MAIL_HOST (the portal's e-mail relay; empty or "off": no e-mail), PORTAL_MAIL_SECURITY
#   (starttls | tls), PORTAL_MAIL_PORT, PORTAL_MAIL_USERNAME, PORTAL_MAIL_PASSWORD, PORTAL_MAIL_FROM,
#   PORTAL_ORIGIN (https://<name>: the portal on a host name of its own, added to the site and the certificate;
#   not asked: empty, or the value in the existing .env; Documentation/adr/0057-portal-own-host-name.md)
# =================================================================================================
set -Eeuo pipefail
umask 077

# ------------------------------------------------------------------------------------ constants
REPO_DIR="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
TEMPLATE_DIR="$REPO_DIR/scripts/templates"
ENV_FILE="$REPO_DIR/.env"
PROXY_PORT=8080
MIN_COMPOSE_VERSION="2.24.0"
MIN_PASSWORD_LENGTH=12
MAX_REPLICAS=20
# Services that may run as several containers (docker-compose.yml, deploy.replicas), with their .env keys.
REPLICA_KEYS="WEB_SERVICE_REPLICAS DATA_ENTRY_SERVICE_REPLICAS PORTAL_SERVICE_REPLICAS PORTAL_WORKER_REPLICAS"
# Paths below can be redirected for testing.
LOG_FILE="${INSTALL_LOG_FILE:-/var/log/gs1-resolver-install.log}"
NGINX_AVAILABLE="${INSTALL_NGINX_AVAILABLE:-/etc/nginx/sites-available}"
NGINX_ENABLED="${INSTALL_NGINX_ENABLED:-/etc/nginx/sites-enabled}"
# the host nginx's limits for every site, included in its http block by Debian's and Ubuntu's nginx.conf (ADR 0063)
NGINX_LIMITS="${INSTALL_NGINX_LIMITS:-/etc/nginx/conf.d/gs1resolver-limits.conf}"
CRON_FILE="${INSTALL_CRON_FILE:-/etc/cron.d/resolver-backup}"
BACKUP_KEY_FILE="${INSTALL_BACKUP_KEY_FILE:-/etc/resolver-backup.key}"   # unless .env names another (ADR 0044)
BACKUP_KEY_SHOWN=""
GEOIP_CRON_FILE="${INSTALL_GEOIP_CRON_FILE:-/etc/cron.d/resolver-geoip}"
DOMAINS_CRON_FILE="${INSTALL_DOMAINS_CRON_FILE:-/etc/cron.d/resolver-domains}"
LOGS_CRON_FILE="${INSTALL_LOGS_CRON_FILE:-/etc/cron.d/resolver-logs}"   # the containers' output by age (ADR 0043 §2.6)
SITE_NAME="gs1resolver"
HEALTH_TIMEOUT="${INSTALL_HEALTH_TIMEOUT:-240}"
CHECK_CODE="${INSTALL_CHECK_CODE:-/01/09506000134352}"   # a GS1 Digital Link path for the final check of a scan
WORKER_TIMEOUT="${INSTALL_WORKER_TIMEOUT:-60}"
PROXY_RESTART_AFTER="${INSTALL_PROXY_RESTART_AFTER:-30}"

NON_INTERACTIVE=0
ASSUME_YES=0
GENERATED_ADMIN_PASSWORD=""

# ------------------------------------------------------------------------------------ output
if [[ -t 1 ]]; then
  C_BOLD=$'\e[1m'; C_DIM=$'\e[2m'; C_RED=$'\e[31m'; C_GREEN=$'\e[32m'; C_YELLOW=$'\e[33m'; C_OFF=$'\e[0m'
else
  C_BOLD=""; C_DIM=""; C_RED=""; C_GREEN=""; C_YELLOW=""; C_OFF=""
fi

log()   { printf '%s %s\n' "$(date -Is)" "$*" >> "$LOG_FILE"; }
step()  { printf '\n%s==> %s%s\n' "$C_BOLD" "$*" "$C_OFF"; log "STEP $*"; }
info()  { printf '    %s\n' "$*"; log "INFO $*"; }
ok()    { printf '    %s✔%s %s\n' "$C_GREEN" "$C_OFF" "$*"; log "OK   $*"; }
warn()  { printf '    %s!%s %s\n' "$C_YELLOW" "$C_OFF" "$*" >&2; log "WARN $*"; }
die()   { printf '\n%sError:%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; log "FAIL $*"; exit 1; }

on_error() {
  local status=$? line=$1
  log "FAIL line $line status $status"
  printf '\n%sThe installation stopped (line %s, status %s).%s\n' "$C_RED" "$line" "$status" "$C_OFF" >&2
  printf 'Last lines of %s:\n' "$LOG_FILE" >&2
  tail -n 20 "$LOG_FILE" >&2 || true
  printf '\nFix the cause and run the installer again: completed steps are kept.\n' >&2
}
trap 'on_error $LINENO' ERR

# Runs a command with its output going to the log only.
run() {
  log "RUN  $*"
  "$@" >> "$LOG_FILE" 2>&1
}

usage() { sed -n '3,/^# =====/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'; }

# ------------------------------------------------------------------------------------ prompts
# ask VAR "Question" [default] [validator]
# Interactive: shows the default in brackets and repeats until the validator accepts the answer.
# Non-interactive: uses the current value of VAR, else the default.
ask() {
  local var=$1 question=$2 default=${3-} validator=${4-} answer
  local current=${!var-}
  [[ -n $current ]] && default=$current
  if (( NON_INTERACTIVE )); then
    answer=$default
    if [[ -n $validator ]] && ! "$validator" "$answer"; then
      die "$var: invalid or missing value '${answer}' ($question)."
    fi
    printf -v "$var" '%s' "$answer"
    return
  fi
  while true; do
    if [[ -n $default ]]; then
      read -r -p "    $question [$default]: " answer || die "No answer (end of input)."
      answer=${answer:-$default}
    else
      read -r -p "    $question: " answer || die "No answer (end of input)."
    fi
    answer=$(trim "$answer")
    if [[ -z $validator ]] || "$validator" "$answer"; then
      printf -v "$var" '%s' "$answer"
      return
    fi
  done
}

# ask_password VAR "Question" — hidden input, typed twice; empty means "generate".
ask_password() {
  local var=$1 question=$2 first second
  if (( NON_INTERACTIVE )); then
    if [[ -n ${!var-} ]]; then
      valid_password "${!var}" || die "$var: invalid password (see the message above)."
    fi
    return
  fi
  while true; do
    # IFS= keeps spaces at the start and the end of a password
    IFS= read -r -s -p "    $question (Enter to generate one): " first || die "No answer (end of input)."
    printf '\n'
    if [[ -z $first ]]; then printf -v "$var" '%s' ""; return; fi
    valid_password "$first" || continue
    IFS= read -r -s -p "    Type it again: " second || die "No answer (end of input)."
    printf '\n'
    if [[ $first == "$second" ]]; then printf -v "$var" '%s' "$first"; return; fi
    warn "The two entries differ."
  done
}

# confirm "Question" [default y|n]
confirm() {
  local question=$1 default=${2:-y} answer hint="[Y/n]"
  [[ $default == n ]] && hint="[y/N]"
  if (( NON_INTERACTIVE || ASSUME_YES )); then [[ $default == y ]]; return; fi
  read -r -p "    $question $hint " answer || die "No answer (end of input)."
  answer=${answer:-$default}
  [[ ${answer,,} == y || ${answer,,} == yes || ${answer,,} == s || ${answer,,} == sim ]]
}

trim() { local s=$1; s=${s#"${s%%[![:space:]]*}"}; printf '%s' "${s%"${s##*[![:space:]]}"}"; }

# ------------------------------------------------------------------------------------ validators
# Values end up single-quoted in .env, so they must not contain single quotes or line breaks.
safe_text() {
  if [[ $1 == *"'"* || $1 == *$'\n'* ]]; then warn "Single quotes and line breaks are not allowed."; return 1; fi
}
valid_required_text() { [[ -n $1 ]] || { warn "A value is required."; return 1; }; safe_text "$1"; }
valid_optional_text() { safe_text "$1"; }
valid_fqdn() {
  local re='^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$'
  [[ $1 =~ $re && ${#1} -le 253 ]] || { warn "Enter a domain name such as id.example.org (no https://, no path)."; return 1; }
}
valid_email() {
  [[ $1 =~ ^[^@[:space:]\']+@[^@[:space:]\']+\.[^@[:space:]\']+$ ]] || { warn "Enter an e-mail address."; return 1; }
}
valid_optional_url() {
  [[ -z $1 || $1 =~ ^https?://[^[:space:]\']+$ ]] || { warn "Enter a URL starting with https:// (or leave empty)."; return 1; }
}
valid_username() {
  [[ $1 =~ ^[A-Za-z0-9._-]{3,64}$ ]] || { warn "3–64 characters: letters, digits, dot, underscore or hyphen."; return 1; }
}
# Any other character is fine: values are single-quoted in .env, where Compose takes $, \, " and spaces
# literally; a single quote would end the value and a line break would end the line.
valid_password() {
  (( ${#1} >= MIN_PASSWORD_LENGTH )) || { warn "At least $MIN_PASSWORD_LENGTH characters."; return 1; }
  safe_text "$1"
}
valid_tls_mode() {
  [[ $1 == letsencrypt || $1 == certificate || $1 == external ]] || { warn "Choose letsencrypt, certificate or external."; return 1; }
}
valid_readable_file() { [[ -r $1 ]] || { warn "File not found or not readable: $1"; return 1; }; }
valid_bind_address() {
  [[ $1 == 0.0.0.0 || $1 == 127.0.0.1 || $1 =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { warn "Enter an IPv4 address such as 127.0.0.1 or 0.0.0.0."; return 1; }
}
valid_replicas() {
  { [[ $1 =~ ^[1-9][0-9]?$ ]] && (( $1 <= MAX_REPLICAS )); } || { warn "Enter a number of replicas from 1 to $MAX_REPLICAS."; return 1; }
}
valid_yes_no() { [[ $1 == yes || $1 == no ]] || { warn "Answer yes or no."; return 1; }; }
valid_time_zone() { [[ $1 =~ ^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$ ]]; }

# The server's time zone as an IANA name (timedatectl, /etc/timezone or the /etc/localtime link), else UTC.
server_time_zone() {
  local tz=""
  if command -v timedatectl >/dev/null 2>&1; then tz=$(timedatectl show -p Timezone --value 2>/dev/null || true); fi
  [[ -n $tz ]] || tz=$(head -n 1 /etc/timezone 2>/dev/null || true)
  if [[ -z $tz && -L /etc/localtime ]]; then tz=$(readlink -f /etc/localtime); tz=${tz#*/zoneinfo/}; fi
  if valid_time_zone "$tz"; then printf '%s' "$tz"; else printf 'UTC'; fi
}
valid_user_or_empty() { [[ -z $1 ]] || id -u "$1" >/dev/null 2>&1 || { warn "No such user: $1"; return 1; }; }
valid_mail_host() {
  local re='^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)(\.[a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$'
  [[ -z $1 || $1 == off || ( $1 =~ $re && ${#1} -le 253 ) ]] || { warn "Enter a host name such as smtp.example.org (or leave empty)."; return 1; }
}
# "none" (no encryption, no credentials) is only for a test relay such as the mailpit service of docker-compose.yml.
valid_mail_security() {
  [[ $1 == starttls || $1 == tls || $1 == none ]] || { warn "Choose starttls (port 587) or tls (port 465)."; return 1; }
}
valid_port() { { [[ $1 =~ ^[1-9][0-9]{0,4}$ ]] && (( $1 <= 65535 )); } || { warn "Enter a port number such as 587."; return 1; }; }
valid_mail_from() {
  local re='^([^<>]*<)?[^@[:space:]<>]+@[^@[:space:]<>]+\.[^@[:space:]<>]+>?$'
  [[ $1 =~ $re ]] || { warn "Enter an address, or a name and an address: Resolver <noreply@example.org>."; return 1; }
  safe_text "$1"
}

# ------------------------------------------------------------------------------------ .env
declare -A EXISTING=() EXISTING_RAW=()
EXISTING_ORDER=()

# Keys written by write_env; any other key found in an existing .env is carried over unchanged.
MANAGED_KEYS=" MONGO_INITDB_ROOT_USERNAME MONGO_INITDB_ROOT_PASSWORD MONGO_URI SESSION_TOKEN FQDN
  RESOLVER_ORG_NAME RESOLVER_ORG_URL RESOLVER_CONTACT_STREET RESOLVER_CONTACT_LOCALITY RESOLVER_CONTACT_REGION
  RESOLVER_CONTACT_POSTCODE RESOLVER_CONTACT_COUNTRY RESOLVER_CONTACT_TELEPHONE PORTAL_ADMIN_USERNAME
  PORTAL_ADMIN_PASSWORD PORTAL_DB_PASSWORD RESOLVER_DB_PASSWORD DATA_ENTRY_DB_PASSWORD PORTAL_SECRET_KEY PORTAL_JOURNAL_KEY PORTAL_DATA_KEY PROXY_BIND_ADDRESS DATABASE_BIND_ADDRESS TLS_MODE
  CERTBOT_EMAIL TLS_CERT_FILE TLS_KEY_FILE WEB_SERVICE_REPLICAS DATA_ENTRY_SERVICE_REPLICAS
  PORTAL_SERVICE_REPLICAS PORTAL_WORKER_REPLICAS PORTAL_MAIL_HOST PORTAL_MAIL_PORT PORTAL_MAIL_SECURITY
  PORTAL_MAIL_USERNAME PORTAL_MAIL_PASSWORD PORTAL_MAIL_FROM PORTAL_TIME_ZONE PORTAL_ORIGIN "

# Reads KEY=VALUE lines of an existing .env (quotes removed) into EXISTING.
load_existing_env() {
  [[ -f $ENV_FILE ]] || return 0
  local line key value
  while IFS= read -r line || [[ -n $line ]]; do
    [[ $line =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
    key=${BASH_REMATCH[1]}; value=${BASH_REMATCH[2]}
    if [[ $value =~ ^\"(.*)\"$ || $value =~ ^\'(.*)\'$ ]]; then value=${BASH_REMATCH[1]}; fi
    [[ -n ${EXISTING[$key]+x} ]] || EXISTING_ORDER+=("$key")
    EXISTING[$key]=$value
    EXISTING_RAW[$key]=$line
  done < "$ENV_FILE"
}

existing() { printf '%s' "${EXISTING[$1]-}"; }

# Takes a setting from the environment, else from the existing .env.
preset() { local var=$1; [[ -n ${!var-} ]] || printf -v "$var" '%s' "$(existing "$var")"; }

random_secret() { openssl rand -hex "${1:-24}"; }

env_line() { printf "%s='%s'\n" "$1" "$2"; }

write_env() {
  local tmp owner
  tmp=$(mktemp "$REPO_DIR/.env.tmp.XXXXXX")
  {
    printf '# GS1 Resolver CE installation settings — written by scripts/install.sh on %s\n' "$(date -Is)"
    printf '# Values here replace those in .env.example. Keep this file private (mode 600).\n\n'
    printf '# MongoDB (the password only applies when the database volume is first created)\n'
    env_line MONGO_INITDB_ROOT_USERNAME "$MONGO_USER"
    env_line MONGO_INITDB_ROOT_PASSWORD "$MONGO_PASSWORD"
    env_line MONGO_URI "$MONGO_URI"
    printf '# The MongoDB users of the resolver and of the data entry API (portal-db-init applies them at every start;\n'
    printf '# Documentation/adr/0030-least-privilege-services.md)\n'
    env_line RESOLVER_DB_PASSWORD "$RESOLVER_DB_PASSWORD"
    env_line DATA_ENTRY_DB_PASSWORD "$DATA_ENTRY_DB_PASSWORD"
    printf '\n# Data entry API token (also used by the portal)\n'
    env_line SESSION_TOKEN "$SESSION_TOKEN"
    printf '\n# Public identity\n'
    env_line FQDN "$FQDN"
    env_line RESOLVER_ORG_NAME "$RESOLVER_ORG_NAME"
    env_line RESOLVER_ORG_URL "$RESOLVER_ORG_URL"
    env_line RESOLVER_CONTACT_STREET "$RESOLVER_CONTACT_STREET"
    env_line RESOLVER_CONTACT_LOCALITY "$RESOLVER_CONTACT_LOCALITY"
    env_line RESOLVER_CONTACT_REGION "$RESOLVER_CONTACT_REGION"
    env_line RESOLVER_CONTACT_POSTCODE "$RESOLVER_CONTACT_POSTCODE"
    env_line RESOLVER_CONTACT_COUNTRY "$RESOLVER_CONTACT_COUNTRY"
    env_line RESOLVER_CONTACT_TELEPHONE "$RESOLVER_CONTACT_TELEPHONE"
    if [[ -n ${PORTAL_ORIGIN-} ]]; then
      printf '# The portal on a host name of its own (Documentation/adr/0057-portal-own-host-name.md)\n'
      env_line PORTAL_ORIGIN "$PORTAL_ORIGIN"
    fi
    printf '\n# Portal: first user, created only while the portal has no users.\n'
    printf '# The installer clears the password once the user exists.\n'
    env_line PORTAL_ADMIN_USERNAME "$PORTAL_ADMIN_USERNAME"
    env_line PORTAL_ADMIN_PASSWORD "$PORTAL_ADMIN_PASSWORD"
    printf '\n# Portal: password of its own database user (portal-db-init applies it at every start)\n'
    printf '# the key that signs its sessions, the key that seals its journal and the key that seals the secrets it\n'
    printf '# stores (shared by every portal replica; keep the journal and data keys with the backups:\n'
    printf '# Documentation/adr/0026-journal-integrity.md, Documentation/adr/0044-encrypted-backups-and-sealed-secrets.md).\n'
    env_line PORTAL_DB_PASSWORD "$PORTAL_DB_PASSWORD"
    env_line PORTAL_SECRET_KEY "$PORTAL_SECRET_KEY"
    env_line PORTAL_JOURNAL_KEY "$PORTAL_JOURNAL_KEY"
    env_line PORTAL_DATA_KEY "$PORTAL_DATA_KEY"
    printf '\n# Portal: e-mail relay (empty host: no e-mail; see .env.example and Documentation/adr/0004-e-mail.md)\n'
    env_line PORTAL_MAIL_HOST "$PORTAL_MAIL_HOST"
    env_line PORTAL_MAIL_PORT "$PORTAL_MAIL_PORT"
    env_line PORTAL_MAIL_SECURITY "$PORTAL_MAIL_SECURITY"
    env_line PORTAL_MAIL_USERNAME "$PORTAL_MAIL_USERNAME"
    env_line PORTAL_MAIL_PASSWORD "$PORTAL_MAIL_PASSWORD"
    env_line PORTAL_MAIL_FROM "$PORTAL_MAIL_FROM"
    printf '\n# Portal: time zone of the daily counts of resolver requests (Documentation/adr/0006-resolver-request-log.md)\n'
    env_line PORTAL_TIME_ZONE "$PORTAL_TIME_ZONE"
    printf '\n# Read by Docker Compose itself\n'
    env_line PROXY_BIND_ADDRESS "$PROXY_BIND_ADDRESS"
    env_line DATABASE_BIND_ADDRESS "127.0.0.1"
    printf '# Containers of each service; change a number and run "docker compose up -d" (see the README).\n'
    local replicas
    for replicas in $REPLICA_KEYS; do env_line "$replicas" "${!replicas}"; done
    printf '\n# Installer choices (not used by the services)\n'
    env_line TLS_MODE "$TLS_MODE"
    env_line CERTBOT_EMAIL "${CERTBOT_EMAIL-}"
    env_line TLS_CERT_FILE "${TLS_CERT_FILE-}"
    env_line TLS_KEY_FILE "${TLS_KEY_FILE-}"
    local key header=0 managed
    # One space between the names: a name at the end of a line of MANAGED_KEYS is followed by a line break, and
    # was copied again below with its old value (the last line of .env wins).
    # shellcheck disable=SC2086  # split on purpose: MANAGED_KEYS is a list of names, one per word
    managed=" $(printf '%s ' $MANAGED_KEYS)"
    for key in "${EXISTING_ORDER[@]}"; do
      [[ $managed == *" $key "* ]] && continue
      (( header )) || { printf '\n# Other settings kept from the previous .env\n'; header=1; }
      printf '%s\n' "${EXISTING_RAW[$key]}"
    done
  } > "$tmp"
  if [[ -f $ENV_FILE ]]; then
    local backup
    backup="$ENV_FILE.bak-$(date +%Y%m%d%H%M%S)"
    cp "$ENV_FILE" "$backup" && chmod 600 "$backup" && chown --reference="$ENV_FILE" "$backup"
  fi
  owner=${SUDO_USER:-root}
  chown "$owner": "$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$ENV_FILE"
}

# Replaces the value of one variable in .env (used to clear the first-user password). awk -v reads
# backslash escapes in the value: use it for values without backslashes and single quotes only.
set_env_value() {
  local key=$1 value=$2 tmp
  tmp=$(mktemp "$REPO_DIR/.env.tmp.XXXXXX")
  awk -v k="$key" -v v="$value" 'BEGIN{FS=OFS="="} $1==k {print k "=\047" v "\047"; next} {print}' "$ENV_FILE" > "$tmp"
  chown --reference="$ENV_FILE" "$tmp"; chmod 600 "$tmp"; mv "$tmp" "$ENV_FILE"
}

# ------------------------------------------------------------------------------------ docker
# Docker Compose in the repository (the installer changes to $REPO_DIR in preflight).
compose() { docker compose "$@"; }

compose_project_name() {
  if [[ -n ${COMPOSE_PROJECT_NAME-} ]]; then printf '%s' "$COMPOSE_PROJECT_NAME"; return; fi
  basename "$REPO_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-'
}

volume_exists() {
  local name
  name=$(docker volume ls -q --filter "label=com.docker.compose.project=$(compose_project_name)" \
                                --filter "label=com.docker.compose.volume=$1" 2>/dev/null | head -n 1)
  [[ -n $name ]]
}

version_at_least() { [[ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n 1)" == "$2" ]]; }

docker_ready() {
  command -v docker >/dev/null 2>&1 || return 1
  local v
  v=$(docker compose version --short 2>/dev/null) || return 1
  version_at_least "${v#v}" "$MIN_COMPOSE_VERSION"
}

install_docker() {
  info "Installing Docker Engine and the Compose plugin from download.docker.com…"
  # Packages from Ubuntu's own repositories conflict with Docker's (docs.docker.com/engine/install/ubuntu).
  local pkg conflicting=()
  for pkg in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do
    dpkg -s "$pkg" >/dev/null 2>&1 && conflicting+=("$pkg")
  done
  if (( ${#conflicting[@]} )); then
    confirm "Remove the conflicting packages ${conflicting[*]} (containers and volumes are kept)?" y \
      || die "Docker's packages cannot be installed alongside ${conflicting[*]}."
    run apt-get remove -y "${conflicting[@]}"
  fi
  run apt-get update
  run apt-get install -y ca-certificates curl
  run install -m 0755 -d /etc/apt/keyrings
  run curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  local codename arch
  # shellcheck source=/dev/null
  codename=$(. /etc/os-release && printf '%s' "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
  arch=$(dpkg --print-architecture)
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\n' \
    "$arch" "$codename" > /etc/apt/sources.list.d/docker.list
  chmod 644 /etc/apt/sources.list.d/docker.list
  run apt-get update
  run apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  run systemctl enable --now docker
}

# ------------------------------------------------------------------------------------ nginx
render_template() {
  local template=$1 target=$2 drop_ipv6=()
  # "listen [::]:…" fails where the kernel has IPv6 disabled; keep those lines only when it is available.
  [[ -e /proc/net/if_inet6 ]] || drop_ipv6=(-e '/listen \[::\]/d')
  # the portal's own name, when it has one (ADR 0057), served by the same site
  sed -e "s|server_name @FQDN@;|server_name @FQDN@${PORTAL_HOST:+ $PORTAL_HOST};|" \
      -e "s|@FQDN@|$FQDN|g" -e "s|@DATE@|$(date -Is)|g" -e "s|@PROXY_PORT@|$PROXY_PORT|g" \
      -e "s|@CERT_FILE@|${TLS_CERT_FILE-}|g" -e "s|@KEY_FILE@|${TLS_KEY_FILE-}|g" "${drop_ipv6[@]}" \
      "$TEMPLATE_DIR/$template" > "$target"
  chmod 644 "$target"
}

# The first package of the host's nginx with the security fixes of November 2026 (CVE-2026-123007 and nine more, nginx
# 1.30.7 / 1.31.9): Ubuntu's own builds per release, nginx.org's by version (Documentation/adr/0042-host-nginx.md).
declare -A HOST_NGINX_FIXED=([jammy]=1.18.0-6ubuntu14.24 [noble]=1.24.0-2ubuntu7.20)
HOST_NGINX_STABLE_FIXED=1.30.7
HOST_NGINX_MAINLINE_FIXED=1.31.9

# Whether a version of the nginx package carries those fixes: "yes", "no" or "unknown" (a release not in the table).
host_nginx_fixed() {
  local version=$1 codename=$2 upstream minor
  if [[ $version == *ubuntu* || $version == *debian* || $version == *deb* ]]; then
    [[ -n ${HOST_NGINX_FIXED[$codename]-} ]] || { echo unknown; return; }
    dpkg --compare-versions "$version" ge "${HOST_NGINX_FIXED[$codename]}" && echo yes || echo no
    return
  fi
  upstream=${version%%-*}                         # nginx.org: 1.30.7-1~noble
  minor=$(printf '%s' "$upstream" | cut -d. -f2)
  if [[ ! $minor =~ ^[0-9]+$ ]]; then echo unknown
  elif (( minor % 2 == 1 )); then
    dpkg --compare-versions "$upstream" ge "$HOST_NGINX_MAINLINE_FIXED" && echo yes || echo no
  else
    dpkg --compare-versions "$upstream" ge "$HOST_NGINX_STABLE_FIXED" && echo yes || echo no
  fi
}

check_host_nginx() {
  local version codename
  version=$(dpkg-query -W -f='${Version}' nginx 2>/dev/null || true)
  # shellcheck source=/dev/null
  codename=${INSTALL_OS_CODENAME:-$( [[ -r /etc/os-release ]] && . /etc/os-release && printf '%s' "${UBUNTU_CODENAME:-${VERSION_CODENAME-}}")}
  [[ -n $version ]] || return 0
  case $(host_nginx_fixed "$version" "$codename") in
    yes) ok "The host's nginx $version carries the security fixes of November 2026" ;;
    no) warn "The host's nginx $version predates the security fixes of November 2026 (CVE-2026-123007 and others)."
        warn "Update it as soon as the package is published: sudo apt-get update && sudo apt-get install --only-upgrade nginx" ;;
    *) info "The host's nginx $version: compare it with the vendor's security notices (release ${codename:-unknown} not checked)." ;;
  esac
}

# The names the host's site serves: the resolver's, and the portal's when it has one of its own (ADR 0057)
site_names() { printf '%s' "$FQDN${PORTAL_HOST:+ $PORTAL_HOST}"; }

# The portal's own host name from PORTAL_ORIGIN (Documentation/adr/0057-portal-own-host-name.md): empty when the setting
# is empty or names the resolver's own address; the name when it is https://<another name>; anything else stops the
# installer, since the proxy would keep the portal on every name while the portal refuses writes outside that address.
portal_host() {
  local origin=${PORTAL_ORIGIN-} host
  origin=${origin%/}
  [[ -n $origin ]] || return 0
  { [[ $origin =~ ^[Hh][Tt][Tt][Pp][Ss]://([^/:]+)$ ]] && host=${BASH_REMATCH[1],,} && valid_fqdn "$host" >/dev/null 2>&1; } \
    || die "PORTAL_ORIGIN: invalid value '$PORTAL_ORIGIN' (https:// and a host name, e.g. https://portal.example.org; empty: the portal on $FQDN)."
  [[ $host == "${FQDN,,}" ]] || printf '%s' "$host"
}

# The portal's health through the installation's proxy on this machine, on the portal's own name when it has one
# (ADR 0057: on any other name the proxy redirects the portal's addresses there)
portal_health() {
  local host=()
  [[ -n ${PORTAL_HOST-} ]] && host=(-H "Host: $PORTAL_HOST")
  curl -fsS --max-time 5 "${host[@]}" "http://127.0.0.1:$PROXY_PORT/portal/healthz" 2>/dev/null
}

site_has_certificate() {
  [[ -f $NGINX_AVAILABLE/$SITE_NAME ]] && grep -q "ssl_certificate" "$NGINX_AVAILABLE/$SITE_NAME"
}

# The site with "access_log off;" in each server block that lacks it (scripts/access-log-off.awk; ADR 0043): printed
# to stdout; the same text as the site when every server already has it.
site_without_access_log() { awk -f "$REPO_DIR/scripts/access-log-off.awk" "$1"; }

# The site with HTTP/2 turned off (ADR 0042 §2.5): "http2" taken out of each listen line, an "http2 on;" line removed;
# comments and every other line as they are. Printed to stdout.
site_without_http2() {
  sed -E -e 's/^([[:space:]]*listen[^;#]*)[[:space:]]+http2([[:space:];])/\1\2/' \
         -e '/^[[:space:]]*http2[[:space:]]+on[[:space:]]*;/d' "$1"
}

# change_site FILTER: the site replaced by what FILTER (a function given the site's path) prints, when that differs.
# nginx tests the result; a refused site is put back byte for byte. Never writes an empty or unreadable result.
# 0 changed and reloaded, 1 unchanged, 2 the filter could not read the site, 3 refused by nginx and put back.
change_site() {
  local site=$NGINX_AVAILABLE/$SITE_NAME saved
  [[ -f $site ]] || return 1
  saved="$(mktemp)"
  if ! "$1" "$site" > "$saved" || [[ ! -s $saved ]]; then rm -f "$saved"; return 2; fi
  if cmp -s "$saved" "$site"; then rm -f "$saved"; return 1; fi
  cp -p "$site" "$saved.old"
  cat "$saved" > "$site"
  rm -f "$saved"
  if run nginx -t; then
    rm -f "$saved.old"
    run systemctl reload nginx
    return 0
  fi
  cp -p "$saved.old" "$site"
  rm -f "$saved.old"
  return 3
}

# Each server of the site without nginx's access log (the server Certbot adds for the redirect to HTTPS, and sites
# written before ADR 0043, keep one with each client's address and query string). nginx tests the result; a refused
# site is put back byte for byte, and the operator told. 0 unless it was refused.
turn_off_access_log() {
  local rc=0
  change_site site_without_access_log || rc=$?
  case $rc in
    0) ok "nginx site $SITE_NAME: none of its servers keeps an access log now (ADR 0043)." ;;
    1) ;;
    2) warn "Could not read the site $NGINX_AVAILABLE/$SITE_NAME for its access log (scripts/access-log-off.awk); left as it was."
       return 1 ;;
    *) warn "The site keeps an access log with each client's address and query string, and nginx refused it with"
       warn "'access_log off;' in each server, so it was put back as it was. Correct what 'sudo nginx -t' reports, then run"
       warn "the installer again: it turns the log off (ADR 0043)."
       return 1 ;;
  esac
}

# A kept site over HTTP/1.1 only (ADR 0042 §2.5): a site written before ADR 0042, or changed by hand, may serve HTTP/2,
# where nginx's most serious flaws of November 2026 lie. nginx tests the result; a refused site is put back byte for
# byte, and the operator told. 0 unless it was refused.
turn_off_http2() {
  local rc=0
  change_site site_without_http2 || rc=$?
  case $rc in
    0) ok "nginx site $SITE_NAME: HTTP/2 turned off, the site serves HTTP/1.1 only (ADR 0042)." ;;
    1) ;;
    2) warn "Could not read the site $NGINX_AVAILABLE/$SITE_NAME for HTTP/2; left as it was."
       return 1 ;;
    *) warn "The site serves HTTP/2, where nginx's most serious flaws of November 2026 lie, and nginx refused it without"
       warn "http2, so it was put back as it was. Correct what 'sudo nginx -t' reports, then run the installer again: it"
       warn "turns HTTP/2 off (ADR 0042)."
       return 1 ;;
  esac
}

# whole_number NAME DEFAULT: the setting's value when it is a whole number from 0 to 100000, else the default (warned)
whole_number() {
  local value=${!1-}
  [[ -z $value ]] && { echo "$2"; return; }
  if [[ $value =~ ^[0-9]+$ ]] && (( value <= 100000 )); then echo $((10#$value)); return; fi
  warn "$1=$value is not a whole number from 0 to 100000: $2 applies." >&2
  echo "$2"
}

# The host nginx's limits per client address for every site it serves (ADR 0063): connections, requests a second (a
# burst of twice as many) and the time a slow client may take; 0 leaves a limit out. Returns 0 when the file changed.
write_nginx_limits() {
  local connections rate drop=() draft
  preset HOST_NGINX_LIMIT_CONNECTIONS; preset HOST_NGINX_LIMIT_RATE    # the environment, else the existing .env
  connections=$(whole_number HOST_NGINX_LIMIT_CONNECTIONS 200)
  rate=$(whole_number HOST_NGINX_LIMIT_RATE 200)
  (( connections == 0 )) && drop+=(-e '/^limit_conn/d')
  (( rate == 0 )) && drop+=(-e '/^limit_req/d')
  draft=$(mktemp)
  sed -e "s|@DATE@|$(date -Is)|g" -e "s|@CONNECTIONS@|$connections|g" -e "s|@RATE@|$rate|g" \
      -e "s|@BURST@|$((rate * 2))|g" "${drop[@]}" "$TEMPLATE_DIR/nginx-limits.conf" > "$draft"
  if [[ -f $NGINX_LIMITS ]] && diff -q <(grep -v '^# Written by' "$NGINX_LIMITS") <(grep -v '^# Written by' "$draft") >/dev/null; then
    rm -f "$draft"; return 1
  fi
  mkdir -p "$(dirname "$NGINX_LIMITS")"
  install -m 644 "$draft" "$NGINX_LIMITS"; rm -f "$draft"
  ok "nginx limits per address: $( (( connections )) && echo "$connections connections" || echo "no connection limit"), $( (( rate )) && echo "$rate requests a second" || echo "no request limit") ($NGINX_LIMITS)"
  return 0
}

configure_nginx() {
  local site=$NGINX_AVAILABLE/$SITE_NAME template
  if [[ $TLS_MODE == letsencrypt ]] && site_has_certificate && grep -q "server_name $(site_names);" "$site"; then
    ok "nginx site $SITE_NAME already serves $(site_names) with a certificate: kept as it is."
    if write_nginx_limits; then
      run nginx -t || die "nginx rejected the configuration; see $LOG_FILE."
      run systemctl reload nginx
    fi
    turn_off_http2 || true
    turn_off_access_log || true
    return
  fi
  if [[ -f $site ]]; then
    cp -p "$site" "$site.bak-$(date +%Y%m%d%H%M%S)"
    info "Previous site kept as $site.bak-…"
  fi
  write_nginx_limits || true
  template=nginx-site-http.conf
  [[ $TLS_MODE == certificate ]] && template=nginx-site-https.conf
  mkdir -p "$NGINX_AVAILABLE" "$NGINX_ENABLED"
  umask 022; render_template "$template" "$site"; umask 077
  ln -sfn "$site" "$NGINX_ENABLED/$SITE_NAME"
  if [[ -L $NGINX_ENABLED/default ]] && confirm "Disable nginx's default site (it also answers on port 80)?" y; then
    rm -f "$NGINX_ENABLED/default"
  fi
  run nginx -t || die "nginx rejected the configuration; see $LOG_FILE."
  run systemctl reload nginx
  ok "nginx site $SITE_NAME → 127.0.0.1:$PROXY_PORT"
}

obtain_certificate() {
  if site_has_certificate; then ok "Certificate already configured for $(site_names)."; return; fi
  info "Requesting a Let's Encrypt certificate for $(site_names) (each name must point to this server and"
  info "port 80 must be reachable from the Internet)…"
  # one certificate for both names when the portal has its own (ADR 0057); --expand: a certificate of the resolver's
  # name alone, from an earlier run, gains the portal's
  local portal=()
  [[ -n ${PORTAL_HOST-} ]] && portal=(-d "$PORTAL_HOST" --expand)
  run certbot --nginx -d "$FQDN" "${portal[@]}" --non-interactive --agree-tos -m "$CERTBOT_EMAIL" \
      --redirect --keep-until-expiring \
    || die "Certbot could not obtain the certificate. Check DNS and port 80, then run the installer again."
  ok "Certificate installed; renewal is automatic (certbot timer)."
  # the server Certbot adds for the redirect to HTTPS has no "access_log off;"
  turn_off_access_log || true
}

open_firewall() {
  command -v ufw >/dev/null 2>&1 || return 0
  ufw status 2>/dev/null | grep -q "Status: active" || return 0
  if confirm "ufw is active. Allow HTTP and HTTPS (ports 80 and 443)?" y; then
    run ufw allow 80/tcp
    run ufw allow 443/tcp
    ok "ufw: ports 80 and 443 allowed."
  fi
}

# ------------------------------------------------------------------------------------ steps
preflight() {
  step "Checking this machine"
  (( EUID == 0 )) || die "Run as root: sudo $0"
  mkdir -p "$(dirname "$LOG_FILE")"; touch "$LOG_FILE"; chmod 600 "$LOG_FILE"
  cd "$REPO_DIR"
  log "---- installer started in $REPO_DIR"
  [[ -f $REPO_DIR/docker-compose.yml && -f $REPO_DIR/.env.example ]] \
    || die "Run the installer from the repository (docker-compose.yml not found in $REPO_DIR)."
  if [[ -r /etc/os-release ]]; then
    local id version
    # shellcheck source=/dev/null
    id=$(. /etc/os-release && printf '%s' "$ID")
    # shellcheck source=/dev/null
    version=$(. /etc/os-release && printf '%s' "$VERSION_ID")
    if [[ $id != ubuntu ]]; then
      warn "This installer targets Ubuntu; detected $id $version."
      confirm "Continue anyway?" n || die "Stopped."
    elif [[ $version != 22.04 && $version != 24.04 ]]; then
      warn "Tested on Ubuntu 22.04 and 24.04; detected $version."
    else
      ok "Ubuntu $version"
    fi
  fi
  command -v openssl >/dev/null 2>&1 || run apt-get install -y openssl
  ok "Repository: $REPO_DIR"
  info "Log file: $LOG_FILE"
}

collect_settings() {
  step "Settings"
  load_existing_env
  if [[ -f $ENV_FILE ]]; then info "An existing .env was found: its values are offered as defaults and its secrets are kept."; fi

  local var
  for var in FQDN TLS_MODE CERTBOT_EMAIL TLS_CERT_FILE TLS_KEY_FILE PROXY_BIND_ADDRESS RESOLVER_ORG_NAME \
             RESOLVER_ORG_URL RESOLVER_CONTACT_STREET RESOLVER_CONTACT_LOCALITY RESOLVER_CONTACT_REGION \
             RESOLVER_CONTACT_POSTCODE RESOLVER_CONTACT_COUNTRY RESOLVER_CONTACT_TELEPHONE PORTAL_ADMIN_USERNAME \
             PORTAL_MAIL_HOST PORTAL_MAIL_PORT PORTAL_MAIL_SECURITY PORTAL_MAIL_USERNAME PORTAL_MAIL_FROM PORTAL_ORIGIN; do
    preset "$var"
  done
  # The development default of .env.example is not a real domain.
  [[ ${FQDN-} == localhost ]] && FQDN=""
  # Replicas are not asked: one of each, unless the environment or the existing .env says otherwise.
  for var in $REPLICA_KEYS; do
    preset "$var"
    [[ -n ${!var-} ]] || printf -v "$var" '%s' 1
    valid_replicas "${!var}" || die "$var: invalid value '${!var}' (a number from 1 to $MAX_REPLICAS)."
  done
  # The time zone of the portal's daily request counts (Documentation/adr/0006-resolver-request-log.md): not asked;
  # kept from the environment or the existing .env, else the server's own.
  preset PORTAL_TIME_ZONE
  [[ -n ${PORTAL_TIME_ZONE-} ]] || PORTAL_TIME_ZONE=$(server_time_zone)
  valid_time_zone "$PORTAL_TIME_ZONE" \
    || die "PORTAL_TIME_ZONE: invalid value '$PORTAL_TIME_ZONE' (an IANA time zone name, e.g. America/Sao_Paulo)."

  printf '\n    %sResolver address%s\n' "$C_BOLD" "$C_OFF"
  ask FQDN "Domain name of the resolver (e.g. id.example.org)" "" valid_fqdn
  # the portal's own host name: not asked (ADR 0057)
  PORTAL_HOST=$(portal_host) || exit 1

  printf '\n    %sHTTPS%s\n' "$C_DIM" "$C_OFF"
  info "letsencrypt  nginx on this server with a free Let's Encrypt certificate (recommended)"
  info "certificate  nginx on this server with a certificate you already have"
  info "external     TLS handled elsewhere (load balancer, another proxy); no nginx here"
  ask TLS_MODE "HTTPS mode" "letsencrypt" valid_tls_mode
  case $TLS_MODE in
    letsencrypt)
      ask CERTBOT_EMAIL "E-mail for Let's Encrypt expiry notices" "" valid_email
      PROXY_BIND_ADDRESS=127.0.0.1 ;;
    certificate)
      ask TLS_CERT_FILE "Certificate file (full chain, PEM)" "" valid_readable_file
      ask TLS_KEY_FILE "Private key file (PEM)" "" valid_readable_file
      PROXY_BIND_ADDRESS=127.0.0.1 ;;
    external)
      info "Port $PROXY_PORT (plain HTTP) will be published on the address below. Use 127.0.0.1 if"
      info "the proxy runs on this machine, 0.0.0.0 if it reaches this server over the network."
      ask PROXY_BIND_ADDRESS "Address for port $PROXY_PORT" "127.0.0.1" valid_bind_address ;;
  esac

  printf '\n    %sOperator%s %s(published in /.well-known/gs1resolver and on the resolver pages)%s\n' "$C_BOLD" "$C_OFF" "$C_DIM" "$C_OFF"
  [[ ${RESOLVER_ORG_NAME-} == "My Organisation" ]] && RESOLVER_ORG_NAME=""
  ask RESOLVER_ORG_NAME "Organisation name" "" valid_required_text
  ask RESOLVER_ORG_URL "Organisation website (optional)" "" valid_optional_url
  ask RESOLVER_CONTACT_STREET "Street address (optional)" "" valid_optional_text
  ask RESOLVER_CONTACT_LOCALITY "City (optional)" "" valid_optional_text
  ask RESOLVER_CONTACT_REGION "State or region (optional)" "" valid_optional_text
  ask RESOLVER_CONTACT_POSTCODE "Postal code (optional)" "" valid_optional_text
  ask RESOLVER_CONTACT_COUNTRY "Country (optional)" "" valid_optional_text
  ask RESOLVER_CONTACT_TELEPHONE "Telephone, international format (optional)" "" valid_optional_text

  printf '\n    %sLink management portal%s\n' "$C_BOLD" "$C_OFF"
  PORTAL_HAS_USERS=0
  if command -v docker >/dev/null 2>&1 && volume_exists resolver-portal-config; then
    PORTAL_HAS_USERS=1
    info "The portal already has its user store: existing users are kept, no first user is created."
    PORTAL_ADMIN_USERNAME=${PORTAL_ADMIN_USERNAME:-admin}
    PORTAL_ADMIN_PASSWORD=""
  else
    ask PORTAL_ADMIN_USERNAME "First portal user" "admin" valid_username
    ask_password PORTAL_ADMIN_PASSWORD "Password for $PORTAL_ADMIN_USERNAME"
    if [[ -z ${PORTAL_ADMIN_PASSWORD-} ]]; then
      GENERATED_ADMIN_PASSWORD=$(random_secret 10)
      PORTAL_ADMIN_PASSWORD=$GENERATED_ADMIN_PASSWORD
    fi
  fi

  collect_mail

  printf '\n    %sOperation%s\n' "$C_BOLD" "$C_OFF"
  INSTALL_BACKUP_CRON=${INSTALL_BACKUP_CRON:-yes}
  ask INSTALL_BACKUP_CRON "Schedule the daily backup at 02:30 (yes/no)" "yes" valid_yes_no
  INSTALL_GEOIP=${INSTALL_GEOIP:-yes}
  ask INSTALL_GEOIP "Record the approximate location of scans (city; DB-IP's free database, updated monthly) (yes/no)" \
    "yes" valid_yes_no
  if [[ -z ${INSTALL_DOCKER_GROUP_USER+x} ]]; then INSTALL_DOCKER_GROUP_USER=${SUDO_USER:-}; fi
  [[ $INSTALL_DOCKER_GROUP_USER == root ]] && INSTALL_DOCKER_GROUP_USER=""
  ask INSTALL_DOCKER_GROUP_USER "User allowed to run docker without sudo (empty: none)" "" valid_user_or_empty

  secrets
  summary_before
}

# The portal's e-mail relay (optional; Documentation/adr/0004-e-mail.md). The password is kept from .env unless
# the environment (non-interactive) or a new hidden answer gives another.
collect_mail() {
  printf '\n    %sE-mail of the portal%s %s(optional: invitations, password recovery, security notices)%s\n' \
    "$C_BOLD" "$C_OFF" "$C_DIM" "$C_OFF"
  info "An authenticated SMTP relay of your organisation or a sending service (port 587 or 465; port 25 is"
  info "usually blocked by cloud providers). Leave it empty to keep e-mail off; type \"off\" to switch it off."
  ask PORTAL_MAIL_HOST "SMTP relay host (empty: no e-mail)" "" valid_mail_host
  [[ ${PORTAL_MAIL_HOST-} == off ]] && PORTAL_MAIL_HOST=""
  if [[ -z ${PORTAL_MAIL_HOST-} ]]; then
    PORTAL_MAIL_PORT=""; PORTAL_MAIL_SECURITY=""; PORTAL_MAIL_USERNAME=""; PORTAL_MAIL_PASSWORD=""; PORTAL_MAIL_FROM=""
    return
  fi
  ask PORTAL_MAIL_SECURITY "Encryption: starttls (port 587) or tls (port 465)" "starttls" valid_mail_security
  local port=587
  [[ $PORTAL_MAIL_SECURITY == tls ]] && port=465
  [[ $PORTAL_MAIL_SECURITY == none ]] && port=1025
  ask PORTAL_MAIL_PORT "Relay port" "$port" valid_port
  ask PORTAL_MAIL_USERNAME "Relay user name (empty: the relay accepts this server without one)" "" valid_optional_text
  local kept=${PORTAL_MAIL_PASSWORD-}
  [[ -n $kept ]] || kept=$(existing PORTAL_MAIL_PASSWORD)
  PORTAL_MAIL_PASSWORD=$kept
  if [[ -n $PORTAL_MAIL_USERNAME ]] && (( ! NON_INTERACTIVE )); then
    local first
    while true; do
      IFS= read -r -s -p "    Relay password$([[ -n $kept ]] && echo ' (Enter keeps the current one)'): " first \
        || die "No answer (end of input)."
      printf '\n'
      if [[ -z $first && -n $kept ]]; then break; fi
      if [[ -n $first ]] && safe_text "$first"; then PORTAL_MAIL_PASSWORD=$first; break; fi
      [[ -z $first ]] && warn "A password is required with a user name."
    done
  fi
  [[ -z $PORTAL_MAIL_USERNAME ]] && PORTAL_MAIL_PASSWORD=""
  if [[ -n $PORTAL_MAIL_USERNAME && -z $PORTAL_MAIL_PASSWORD ]]; then
    die "PORTAL_MAIL_PASSWORD: a password is required with PORTAL_MAIL_USERNAME."
  fi
  safe_text "$PORTAL_MAIL_PASSWORD" || die "PORTAL_MAIL_PASSWORD: invalid value (see the message above)."
  ask PORTAL_MAIL_FROM "Sender of the messages, e.g. Resolver <noreply@example.org>" "" valid_mail_from
}

secrets() {
  MONGO_USER=$(existing MONGO_INITDB_ROOT_USERNAME); MONGO_USER=${MONGO_USER:-gs1resolver}
  MONGO_PASSWORD=$(existing MONGO_INITDB_ROOT_PASSWORD)
  SESSION_TOKEN=$(existing SESSION_TOKEN)
  PORTAL_DB_PASSWORD=$(existing PORTAL_DB_PASSWORD)
  RESOLVER_DB_PASSWORD=$(existing RESOLVER_DB_PASSWORD)
  DATA_ENTRY_DB_PASSWORD=$(existing DATA_ENTRY_DB_PASSWORD)
  PORTAL_SECRET_KEY=$(existing PORTAL_SECRET_KEY)
  PORTAL_JOURNAL_KEY=$(existing PORTAL_JOURNAL_KEY)
  PORTAL_DATA_KEY=$(existing PORTAL_DATA_KEY)
  local db_exists=0
  command -v docker >/dev/null 2>&1 && volume_exists resolver-database-volume && db_exists=1

  if [[ -z $MONGO_PASSWORD || $MONGO_PASSWORD == gs1resolver ]]; then
    if (( db_exists )); then
      # The database was created with some password we do not know about (probably .env.example's).
      warn "A database already exists but .env has no specific MongoDB password."
      warn "It was most likely created with the development default of .env.example."
      MONGO_PASSWORD=${MONGO_PASSWORD:-gs1resolver}
      warn "Keeping it; change it later with the password rotation procedure in the documentation."
      MONGO_USER=${MONGO_USER:-gs1resolver}
    else
      MONGO_PASSWORD=$(random_secret 24)
      info "A new MongoDB password was generated."
    fi
  else
    info "MongoDB credentials kept from .env."
  fi
  # Keep an existing connection string (it may hold a percent-encoded password); build it otherwise.
  MONGO_URI=$(existing MONGO_URI)
  if [[ -z $MONGO_URI || $MONGO_PASSWORD != "$(existing MONGO_INITDB_ROOT_PASSWORD)" ]]; then
    MONGO_URI="mongodb://$MONGO_USER:$MONGO_PASSWORD@database-service:27017"
  fi
  if [[ -z $SESSION_TOKEN || $SESSION_TOKEN == secret ]]; then
    SESSION_TOKEN=$(random_secret 32)
    info "A new API token was generated."
  else
    info "API token kept from .env."
  fi
  # The portal's database user takes whatever password .env holds at the next start (portal-db-init), so a
  # missing or development value can simply be replaced.
  if [[ -z $PORTAL_DB_PASSWORD || $PORTAL_DB_PASSWORD == resolver_portal ]]; then
    PORTAL_DB_PASSWORD=$(random_secret 24)
    info "A password for the portal's database user was generated."
  fi
  # The same for the users of the resolver and of the data entry API (ADR 0030): MongoDB's root user is given to
  # portal-db-init only, which makes them.
  if [[ -z $RESOLVER_DB_PASSWORD || $RESOLVER_DB_PASSWORD == resolver_web ]]; then
    RESOLVER_DB_PASSWORD=$(random_secret 24)
    info "A password for the resolver's database user was generated."
  fi
  if [[ -z $DATA_ENTRY_DB_PASSWORD || $DATA_ENTRY_DB_PASSWORD == resolver_data_entry ]]; then
    DATA_ENTRY_DB_PASSWORD=$(random_secret 24)
    info "A password for the data entry API's database user was generated."
  fi
  if [[ -z $PORTAL_SECRET_KEY ]]; then
    PORTAL_SECRET_KEY=$(random_secret 32)
    info "A session key for the portal was generated (signed-in users sign in again once)."
  fi
  # The journal key seals the audit trail (ADR 0026); one already in .env is never replaced, since the events
  # sealed with it could no longer be checked against it.
  if [[ -z $PORTAL_JOURNAL_KEY ]]; then
    PORTAL_JOURNAL_KEY=$(random_secret 32)
    info "A key that seals the portal's journal was generated."
  fi
  # The data key seals the single sign-on client secrets in the database (ADR 0044); one already in .env is never
  # replaced (scripts/rotate-secrets.sh data does that, keeping the former one to open what it sealed).
  if [[ -z $PORTAL_DATA_KEY ]]; then
    PORTAL_DATA_KEY=$(random_secret 32)
    info "A key that seals the secrets the portal stores was generated."
  fi
  local value
  for value in "$MONGO_PASSWORD" "$MONGO_URI" "$SESSION_TOKEN" "$PORTAL_DB_PASSWORD" "$RESOLVER_DB_PASSWORD" "$DATA_ENTRY_DB_PASSWORD" \
      "$PORTAL_SECRET_KEY" "$PORTAL_JOURNAL_KEY" "$PORTAL_DATA_KEY"; do
    [[ $value != *"'"* ]] || die "A secret in .env contains a single quote; replace it before running the installer."
  done
}

summary_before() {
  printf '\n    %sSummary%s\n' "$C_BOLD" "$C_OFF"
  printf '      Resolver         https://%s\n' "$FQDN"
  [[ -z ${PORTAL_HOST-} ]] || printf '      Portal           https://%s/portal/ (a host name of its own)\n' "$PORTAL_HOST"
  printf '      HTTPS            %s\n' "$TLS_MODE"
  printf '      Port %s        published on %s\n' "$PROXY_PORT" "$PROXY_BIND_ADDRESS"
  printf '      Operator         %s\n' "$RESOLVER_ORG_NAME"
  printf '      Replicas         resolver %s, data entry API %s, portal %s, job worker %s\n' \
    "$WEB_SERVICE_REPLICAS" "$DATA_ENTRY_SERVICE_REPLICAS" "$PORTAL_SERVICE_REPLICAS" "$PORTAL_WORKER_REPLICAS"
  if (( PORTAL_HAS_USERS )); then
    printf '      Portal users     existing users kept\n'
  else
    printf '      First user       %s (password %s)\n' "$PORTAL_ADMIN_USERNAME" \
      "$([[ -n $GENERATED_ADMIN_PASSWORD ]] && echo 'generated, shown at the end' || echo 'as typed')"
  fi
  if [[ -n ${PORTAL_MAIL_HOST-} ]]; then
    printf '      E-mail relay     %s:%s (%s), from %s\n' "$PORTAL_MAIL_HOST" "$PORTAL_MAIL_PORT" "$PORTAL_MAIL_SECURITY" \
      "$PORTAL_MAIL_FROM"
  else
    printf '      E-mail relay     none (e-mail off)\n'
  fi
  printf '      Time zone        %s (daily counts of resolver requests)\n' "$PORTAL_TIME_ZONE"
  printf '      Daily backup     %s\n' "$INSTALL_BACKUP_CRON"
  printf '      Scan locations   %s (GeoIP database, monthly)\n' "$INSTALL_GEOIP"
  printf '\n'
  confirm "Proceed with the installation?" y || die "Nothing was changed."
}

install_prerequisites() {
  step "Software"
  if docker_ready; then
    ok "Docker $(docker --version | awk '{print $3}' | tr -d ,) with Compose $(docker compose version --short)"
  else
    if command -v docker >/dev/null 2>&1; then
      warn "Docker Compose $MIN_COMPOSE_VERSION or later is required."
    fi
    confirm "Install Docker Engine and the Compose plugin from the official Docker repository?" y \
      || die "Docker with Compose $MIN_COMPOSE_VERSION or later is required."
    install_docker
    docker_ready || die "Docker was installed but Compose $MIN_COMPOSE_VERSION or later is not available."
    ok "Docker installed"
  fi
  local packages=()
  if [[ $TLS_MODE != external ]]; then
    packages+=(nginx)
    [[ $TLS_MODE == letsencrypt ]] && packages+=(certbot python3-certbot-nginx)
  fi
  packages+=(age)       # encrypts the backups (Documentation/adr/0044-encrypted-backups-and-sealed-secrets.md)
  # installed or brought up to date: the host's nginx faces the Internet, and an nginx installed before (by hand or
  # by an earlier run) would otherwise keep its version for ever (Documentation/adr/0042-host-nginx.md)
  info "Installing or updating ${packages[*]}…"
  run apt-get update
  run apt-get install -y "${packages[@]}"
  if [[ $TLS_MODE != external ]]; then
    ok "nginx$([[ $TLS_MODE == letsencrypt ]] && echo ' and Certbot')"
    check_host_nginx
  fi
  ok "age (encrypts the backups)"
  if [[ -n $INSTALL_DOCKER_GROUP_USER ]] && ! id -nG "$INSTALL_DOCKER_GROUP_USER" | grep -qw docker; then
    run usermod -aG docker "$INSTALL_DOCKER_GROUP_USER"
    ok "$INSTALL_DOCKER_GROUP_USER added to the docker group (takes effect at the next login)"
  fi
}

start_services() {
  step "Configuration and services"
  write_env
  ok ".env written (mode 600, owner ${SUDO_USER:-root})"
  run compose config --quiet || die "docker compose rejected the configuration; see $LOG_FILE."
  info "Building and starting the services (the first build takes a few minutes)…"
  run compose up -d --build --remove-orphans
  info "Waiting for the resolver and the portal to answer…"
  local waited=0 answer="" proxy_restarted=0
  until answer=$(portal_health) \
        && [[ $answer == *'"portal":"ok"'* && $answer == *'"resolver":"ok"'* ]]; do
    (( waited >= HEALTH_TIMEOUT )) && die "The services did not become healthy in ${HEALTH_TIMEOUT}s. See: docker compose logs"
    if (( waited >= PROXY_RESTART_AFTER && ! proxy_restarted )); then
      # A proxy that kept running while the services behind it were recreated still points to their
      # old addresses (502). Restarting it makes nginx look the names up again.
      info "Restarting the front-end proxy so that it finds the recreated services…"
      run compose restart frontend-proxy-service || true
      proxy_restarted=1
    fi
    sleep 5; waited=$(( waited + 5 ))
  done
  ok "Services running"
  # The portal answers without its job worker, but imports and link checks would wait in the queue.
  local worker_waited=0
  until [[ $answer == *'"worker":"ok"'* ]]; do
    if (( worker_waited >= WORKER_TIMEOUT )); then
      warn "The portal's job worker is not running: spreadsheet imports and link checks wait in the queue."
      warn "See: docker compose logs portal-worker"
      break
    fi
    sleep 5; worker_waited=$(( worker_waited + 5 ))
    answer=$(portal_health || true)
  done
  [[ $answer == *'"worker":"ok"'* ]] && ok "Job worker running"
  if (( ! PORTAL_HAS_USERS )) && [[ -n $PORTAL_ADMIN_PASSWORD ]]; then
    local count
    count=$(compose exec -T portal-service python -c 'import users; print(len(users.load()))' 2>>"$LOG_FILE" || true)
    if [[ $count =~ ^[1-9][0-9]*$ ]]; then
      # The portal has created the first user; the password no longer needs to be stored.
      set_env_value PORTAL_ADMIN_PASSWORD ""
      ok "First portal user created; its password was removed from .env"
    else
      warn "Could not confirm that the first portal user exists (see: docker compose logs portal-service)."
      warn "PORTAL_ADMIN_PASSWORD stays in .env until you clear it."
    fi
  fi
}

configure_https() {
  [[ $TLS_MODE == external ]] && { step "HTTPS"; info "Left to the external proxy: forward https://$FQDN${PORTAL_HOST:+ and https://$PORTAL_HOST} to this server's port $PROXY_PORT, with the name each request was made on."; return; }
  step "HTTPS"
  local others
  others=$(ss -H -ltnp '( sport = :80 or sport = :443 )' 2>/dev/null | grep -v '"nginx"' || true)
  if [[ -n $others ]]; then
    warn "Another program is listening on port 80 or 443:"
    warn "$(printf '%s' "$others" | awk '{print $4, $6}' | head -n 3)"
    confirm "Continue anyway (nginx may fail to start)?" n || die "Free ports 80 and 443, then run the installer again."
  fi
  open_firewall
  configure_nginx
  [[ $TLS_MODE == letsencrypt ]] && obtain_certificate
  return 0
}

schedule_backup() {
  step "Backup"
  backup_key
  if [[ $INSTALL_BACKUP_CRON != yes ]]; then info "Not scheduled (run scripts/resolver-backup.sh manually)."; return; fi
  chmod 755 "$REPO_DIR/scripts/resolver-backup.sh"
  umask 022
  sed "s|REPOSITORY|$REPO_DIR|" "$REPO_DIR/scripts/resolver-backup.cron" > "$CRON_FILE"
  chmod 644 "$CRON_FILE"
  umask 077
  ok "Daily at 02:30 → /var/backups/resolver (14 days); log /var/log/resolver-backup.log"
}

# The key the backups are encrypted to (Documentation/adr/0044-encrypted-backups-and-sealed-secrets.md): made with
# age-keygen when there is neither a key file nor BACKUP_RECIPIENTS in .env; never replaced.
backup_key() {
  local file
  file=$(existing BACKUP_KEY_FILE); file=${file:-$BACKUP_KEY_FILE}
  BACKUP_KEY_SHOWN=$file
  if [[ -e $file ]]; then ok "Backups encrypted with the key in $file (kept)"; return; fi
  if [[ -n $(existing BACKUP_RECIPIENTS) ]]; then
    BACKUP_KEY_SHOWN=""; ok "Backups encrypted to BACKUP_RECIPIENTS of .env (no key on this server)"; return
  fi
  if ! command -v age-keygen >/dev/null 2>&1; then
    BACKUP_KEY_SHOWN=""; warn "age is not installed: the backups fail until it is (sudo apt-get install age)"; return
  fi
  mkdir -p "$(dirname "$file")"
  if ! (umask 077; age-keygen -o "$file" >/dev/null 2>&1); then
    BACKUP_KEY_SHOWN=""; warn "The backup key $file could not be created: the first backup creates it"; return
  fi
  chmod 600 "$file"
  ok "Backup key created: $file"
  warn "Keep a copy of $file off this server (a password manager): without it no backup can be restored."
}

# The GeoIP database of the request log (Documentation/adr/0006-resolver-request-log.md, section 8): the monthly update
# scheduled and run once now. A failed download is only a warning: the resolver then logs requests without a location.
schedule_geoip() {
  step "Scan locations"
  if [[ $INSTALL_GEOIP != yes ]]; then
    rm -f "$GEOIP_CRON_FILE"
    info "Not recorded (no GeoIP database; scripts/geoip-update.sh adds it later)."
    return
  fi
  chmod 755 "$REPO_DIR/scripts/geoip-update.sh"
  umask 022
  sed "s|REPOSITORY|$REPO_DIR|" "$REPO_DIR/scripts/geoip-update.cron" > "$GEOIP_CRON_FILE"
  chmod 644 "$GEOIP_CRON_FILE"
  umask 077
  if "$REPO_DIR/scripts/geoip-update.sh" >> "$LOG_FILE" 2>&1; then
    ok "GeoIP database in $REPO_DIR/geoip, updated monthly; log /var/log/resolver-geoip.log"
  else
    warn "The GeoIP database was not downloaded (see $LOG_FILE): requests are logged without a location until the monthly update, or run scripts/geoip-update.sh"
  fi
}

# The containers' output kept no longer than LOG_MAX_DAYS days (Documentation/adr/0043-access-logs.md §2.6): Docker
# bounds it by size only. Scheduled on every installation; LOG_MAX_DAYS=0 in .env turns it off.
schedule_logs() {
  chmod 755 "$REPO_DIR/scripts/resolver-log-trim.sh"
  umask 022
  sed "s|REPOSITORY|$REPO_DIR|" "$REPO_DIR/scripts/resolver-log-trim.cron" > "$LOGS_CRON_FILE"
  chmod 644 "$LOGS_CRON_FILE"
  umask 077
  local days
  days=$(existing LOG_MAX_DAYS)
  if [[ ${days:-14} == 0 ]]; then
    ok "The containers' output bounded by size only (LOG_MAX_DAYS=0); the daily check scheduled at 03:40"
  else
    ok "The containers' output kept at most ${days:-14} days (LOG_MAX_DAYS); checked daily at 03:40, log /var/log/resolver-log-trim.log"
  fi
}

# The organisations' own domains (Documentation/adr/0009-tenant-domains.md, section 7): every 5 minutes, a site and a
# certificate for each domain verified in the portal. Only where this installer set up Let's Encrypt: the script needs
# the host's nginx, Certbot and CERTBOT_EMAIL.
schedule_domains() {
  step "Organisations' own domains"
  if [[ $TLS_MODE != letsencrypt ]]; then
    [[ -e $DOMAINS_CRON_FILE ]] && rm -f -- "$DOMAINS_CRON_FILE"
    info "Not scheduled (the server's certificates are not Let's Encrypt's): with Certbot and CERTBOT_EMAIL in .env, install scripts/custom-domains.cron as $DOMAINS_CRON_FILE."
    return
  fi
  chmod 755 "$REPO_DIR/scripts/custom-domains.sh"
  umask 022
  sed "s|REPOSITORY|$REPO_DIR|" "$REPO_DIR/scripts/custom-domains.cron" > "$DOMAINS_CRON_FILE"
  chmod 644 "$DOMAINS_CRON_FILE"
  umask 077
  ok "Every 5 minutes: each domain verified in the portal gets its site and certificate; log /var/log/resolver-domains.log"
}

final_checks() {
  step "Checks"
  local base="https://$FQDN" code
  [[ $TLS_MODE == external ]] && base="http://127.0.0.1:$PROXY_PORT"
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$base/" || true)
  if [[ $code == 200 ]]; then ok "$base/ → 200 (home page)"; else warn "$base/ → ${code:-no answer}"; fi
  if curl -fsS --max-time 10 "$base/.well-known/gs1resolver" 2>/dev/null | grep -q '"resolverRoot"'; then
    ok "$base/.well-known/gs1resolver answers"
  else
    warn "$base/.well-known/gs1resolver did not answer as expected"
  fi
  # A scan through the whole chain (HTTPS, the host's nginx, the proxy, the resolver, its database): GS1's example GTIN
  # answers 307 when registered and 404 when not; anything else (502, 504, no answer) means a link of the chain is down.
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 -H 'Accept: application/json' "$base$CHECK_CODE" || true)
  case $code in
    307|300|200|404) ok "$base$CHECK_CODE → $code (a scan reaches the resolver and its database)" ;;
    *) warn "$base$CHECK_CODE → ${code:-no answer}: a scan does not reach the resolver (see: docker compose logs web-service)" ;;
  esac
  # on the portal's own name when it has one (ADR 0057); behind an external proxy, through the port with that name
  local portal_url=$base host_header=()
  if [[ -n ${PORTAL_HOST-} ]]; then
    if [[ $TLS_MODE == external ]]; then host_header=(-H "Host: $PORTAL_HOST"); else portal_url="https://$PORTAL_HOST"; fi
  fi
  if curl -fsS --max-time 10 "${host_header[@]}" "$portal_url/portal/healthz" 2>/dev/null | grep -q '"resolver":"ok"'; then
    ok "$portal_url/portal/ answers and reaches the data entry API"
  else
    warn "$portal_url/portal/healthz did not answer as expected"
  fi
}

summary_after() {
  step "Done"
  printf '      Home page        https://%s/\n' "$FQDN"
  printf '      Portal           https://%s/portal/\n' "${PORTAL_HOST:-$FQDN}"
  printf '      Tenant API       https://%s/portal/api/v1  (API keys: created in the portal)\n' "${PORTAL_HOST:-$FQDN}"
  if grep -q '^DATA_ENTRY_API_ALLOW=..*' "$ENV_FILE" 2>/dev/null; then
    printf '      Data entry API   https://%s/api/docs  (token: SESSION_TOKEN; open to DATA_ENTRY_API_ALLOW in %s)\n' "$FQDN" "$ENV_FILE"
  else
    printf '      Data entry API   closed to the internet (DATA_ENTRY_API_ALLOW in %s opens it to listed addresses)\n' "$ENV_FILE"
  fi
  if [[ -n $GENERATED_ADMIN_PASSWORD ]]; then
    printf '\n      %sFirst portal user:  %s  /  %s%s\n' "$C_BOLD" "$PORTAL_ADMIN_USERNAME" "$GENERATED_ADMIN_PASSWORD" "$C_OFF"
    printf '      This password is shown only now. Sign in and change it under Options.\n'
  elif (( ! PORTAL_HAS_USERS )); then
    printf '\n      First portal user: %s (password as typed). Change it under Options if others saw it.\n' "$PORTAL_ADMIN_USERNAME"
  fi
  if [[ -n $BACKUP_KEY_SHOWN ]]; then
    printf '\n      %sBackup key:  %s%s\n' "$C_BOLD" "$BACKUP_KEY_SHOWN" "$C_OFF"
    printf '      Keep a copy off this server (a password manager): without it no backup can be restored.\n'
  fi
  printf '\n      More users:  docker compose exec portal-service python create_user.py <name>\n'
  printf '      Update:      git pull && docker compose up -d --build\n'
  printf '      Log:         %s\n\n' "$LOG_FILE"
  log "---- installer finished"
}

# ------------------------------------------------------------------------------------ main
main() {
  while (( $# )); do
    case $1 in
      --non-interactive) NON_INTERACTIVE=1; ASSUME_YES=1 ;;
      --yes|-y) ASSUME_YES=1 ;;
      --help|-h) usage; exit 0 ;;
      *) printf 'Unknown option: %s\n\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
    shift
  done
  printf '%sGS1 Digital Link Resolver CE — installer%s\n' "$C_BOLD" "$C_OFF"
  preflight
  collect_settings
  install_prerequisites
  start_services
  configure_https
  schedule_backup
  schedule_logs
  schedule_geoip
  schedule_domains
  final_checks
  summary_after
}

main "$@"
