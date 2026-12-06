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
# Replace development defaults (never the DB password of an existing install).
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
docker image prune -f >/dev/null 2>&1 || true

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
