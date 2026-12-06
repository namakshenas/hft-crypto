#!/usr/bin/env bash
# Production deploy on Ubuntu 22.04. Safe to re-run for updates:
#   git pull && sudo bash deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash deploy.sh"
COMPOSE_FILE=docker-compose.prod.yml

# ---- Docker Engine + Compose plugin (official Docker apt repository)
install_docker() {
  say "Installing Docker Engine and the Compose plugin"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y ca-certificates curl openssl
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck disable=SC1091
  codename="$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${codename} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
}
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  install_docker
fi
command -v openssl >/dev/null || apt-get install -y openssl

# ---- disk: small servers (10 GB) fit, but keep the build headroom and cap system logs
free_mb() { df -Pm / | awk 'NR==2 {print $4}'; }
# Leftovers from earlier builds go first, so this run has room to build.
docker builder prune -af >/dev/null 2>&1 || true
apt-get clean >/dev/null 2>&1 || true
if [ ! -f /etc/systemd/journald.conf.d/size.conf ]; then
  mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nSystemMaxUse=200M\n' > /etc/systemd/journald.conf.d/size.conf
  systemctl restart systemd-journald 2>/dev/null || true
  journalctl --vacuum-size=200M >/dev/null 2>&1 || true
fi
FREE="$(free_mb)"
say "Free disk: ${FREE} MB"
if [ "$FREE" -lt 2500 ]; then
  die "Only ${FREE} MB free on /. A build needs ~2.5 GB of headroom (images ~2.3 GB + build cache). Free some space (docker system df, apt-get autoremove) and re-run."
fi

# ---- .env
set_kv() {  # set_kv KEY VALUE  (values are hex/alphanumeric, safe for sed)
  if grep -q "^$1=" .env; then
    sed -i "s|^$1=.*|$1=$2|" .env
  else
    echo "$1=$2" >> .env
  fi
}
get_kv() { grep -E "^$1=" .env | tail -n1 | cut -d= -f2- || true; }

NEW_LOGIN=""
if [ ! -f .env ]; then
  say "Creating .env with random secrets"
  cp .env.example .env
  set_kv POSTGRES_PASSWORD "$(openssl rand -hex 24)"
  set_kv POSTGRES_HOST db
  set_kv BACKEND_URL http://backend:8000
fi
# Replace development defaults (never the DB password of an existing install: Postgres only
# reads it when the data volume is first created, so changing it later would lock the app out).
PROJECT="$(docker compose -f "$COMPOSE_FILE" config 2>/dev/null | awk '/^name:/ {print $2; exit}')"
db_volume_exists() {
  [ -n "$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT}" \
          --filter "label=com.docker.compose.volume=db-data" 2>/dev/null)" ]
}
DB_PW="$(get_kv POSTGRES_PASSWORD)"
if [ -z "$DB_PW" ] || [ "$DB_PW" = "arb-dev-password" ]; then
  if db_volume_exists; then
    say "Note: the database keeps the default password from .env.example (an existing install; it is not reachable outside Docker)."
  else
    set_kv POSTGRES_PASSWORD "$(openssl rand -hex 24)"
  fi
fi
if [ -z "$(get_kv ADMIN_PASSWORD)" ] || [ "$(get_kv ADMIN_PASSWORD)" = "change-me" ]; then
  NEW_LOGIN="$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | cut -c1-20)"
  set_kv ADMIN_PASSWORD "$NEW_LOGIN"
fi
secret="$(get_kv SESSION_SECRET)"
if [ "${#secret}" -lt 32 ] || [[ "$secret" == dev-only-* ]]; then
  set_kv SESSION_SECRET "$(openssl rand -hex 32)"
fi
chmod 600 .env

# ---- build and start
say "Building and starting containers"
docker compose -f "$COMPOSE_FILE" up -d --build --remove-orphans

say "Waiting for the app to become healthy"
for _ in $(seq 1 60); do
  id="$(docker compose -f "$COMPOSE_FILE" ps -q frontend)"
  status="$(docker inspect --format '{{.State.Health.Status}}' "$id" 2>/dev/null || echo starting)"
  [ "$status" = "healthy" ] && break
  sleep 3
done
docker compose -f "$COMPOSE_FILE" ps
# Drop old image layers and the build cache (the cache alone can hold 1-2 GB).
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -af >/dev/null 2>&1 || true
say "Free disk after deploy: $(free_mb) MB"

HTTP_PORT="$(get_kv HTTP_PORT)"; HTTP_PORT="${HTTP_PORT:-80}"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"; IP="${IP:-localhost}"
SUFFIX=""; [ "$HTTP_PORT" = "80" ] || SUFFIX=":$HTTP_PORT"

echo
say "Deployed: http://${IP}${SUFFIX}"
if [ -n "$NEW_LOGIN" ]; then
  echo
  echo "  Login (shown only once, also stored in .env):"
  echo "    username: $(get_kv ADMIN_USERNAME)"
  echo "    password: ${NEW_LOGIN}"
fi
echo
