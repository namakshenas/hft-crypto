#!/usr/bin/env bash
# Production deploy on Ubuntu 22.04. Safe to re-run for updates:
#   git pull && sudo bash deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Run as root: sudo bash deploy.sh"
COMPOSE_FILE=docker-compose.prod.yml

# ---- Docker Engine + Compose plugin
# The official Docker apt repository first. Where Docker refuses the server (download.docker.com
# answers 403 in sanctioned regions such as Iran), Ubuntu's own packages instead: docker.io and
# docker-compose-v2 come from the Ubuntu mirror the server already uses.
export DEBIAN_FRONTEND=noninteractive
DOCKER_LIST=/etc/apt/sources.list.d/docker.list
DOCKER_KEY=/etc/apt/keyrings/docker.asc

install_docker_official() {
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL -m 30 https://download.docker.com/linux/ubuntu/gpg -o "$DOCKER_KEY" || return 1
  chmod a+r "$DOCKER_KEY"
  # shellcheck disable=SC1091
  codename="$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
  echo "deb [arch=$(dpkg --print-architecture) signed-by=$DOCKER_KEY] https://download.docker.com/linux/ubuntu ${codename} stable" \
    > "$DOCKER_LIST"
  apt-get update -y || return 1
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin || return 1
}

drop_official_repo() {  # a refused repository would make every later apt-get update fail
  rm -f "$DOCKER_LIST" "$DOCKER_KEY"
  apt-get update -y
}

# Compose from Ubuntu's archive, else the release binary from GitHub (checked against its sha256).
install_compose_fallback() {
  if apt-get install -y docker-compose-v2; then return 0; fi
  say "docker-compose-v2 is not in the Ubuntu archive here: installing Compose from GitHub"
  local arch tmp
  arch="$(uname -m)"; tmp="$(mktemp -d)"
  ( cd "$tmp" \
    && curl -fsSL -m 120 -O "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${arch}" \
    && curl -fsSL -m 30 -O "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-${arch}.sha256" \
    && sha256sum -c "docker-compose-linux-${arch}.sha256" ) || { rm -rf "$tmp"; return 1; }
  install -D -m 0755 "$tmp/docker-compose-linux-${arch}" /usr/local/lib/docker/cli-plugins/docker-compose
  rm -rf "$tmp"
}

install_docker() {
  say "Installing Docker Engine and the Compose plugin"
  apt-get update -y
  apt-get install -y ca-certificates curl openssl
  if install_docker_official; then
    say "Docker installed from download.docker.com"
  else
    say "download.docker.com refused this server (blocked region?): installing Docker from Ubuntu's archive"
    drop_official_repo
    apt-get install -y docker.io
    apt-get install -y docker-buildx 2>/dev/null || true   # optional: Compose builds without it
    install_compose_fallback || die "Could not install Docker Compose."
  fi
  systemctl enable --now docker
}

if ! command -v docker >/dev/null; then
  install_docker
elif ! docker compose version >/dev/null 2>&1; then
  say "Docker is installed but the Compose plugin is not: installing it"
  apt-get update -y
  if dpkg -s docker-ce >/dev/null 2>&1 && apt-get install -y docker-compose-plugin; then :
  else install_compose_fallback || die "Could not install Docker Compose."
  fi
fi
# a repository left by an earlier refused attempt would break apt-get update
if [ -f "$DOCKER_LIST" ] && ! dpkg -s docker-ce >/dev/null 2>&1; then
  drop_official_repo || true
fi
command -v openssl >/dev/null || apt-get install -y openssl
docker compose version >/dev/null 2>&1 || die "docker compose does not work after the install."

# ---- Docker Hub images (python, node, timescaledb)
# Docker Hub refuses pulls from sanctioned regions too. When it does, pull through the docker.ir
# mirror (registry-mirrors in /etc/docker/daemon.json; Docker still tries Docker Hub when the
# mirror fails). Set REGISTRY_MIRROR (environment or .env) to use another mirror, or "off".
HUB_MIRROR_DEFAULT=https://registry.docker.ir
registry_answers() {  # a registry answers /v2/ with 200, or 401 (log in first)
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' -m 15 "$1/v2/" || true)"
  [ "$code" = "200" ] || [ "$code" = "401" ]
}
set_registry_mirror() {  # set_registry_mirror URL|"" ; returns 0 when daemon.json changed
  command -v python3 >/dev/null || apt-get install -y python3
  python3 - "$1" <<'PY'
import json, os, sys
path, mirror = "/etc/docker/daemon.json", sys.argv[1]
cfg = {}
if os.path.exists(path):
    with open(path) as f:
        text = f.read().strip()
    cfg = json.loads(text) if text else {}
want = [mirror] if mirror else []
if cfg.get("registry-mirrors", []) == want:
    sys.exit(3)                                   # unchanged
if want:
    cfg["registry-mirrors"] = want
else:
    cfg.pop("registry-mirrors", None)
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w") as f:
    json.dump(cfg, f, indent=2)
    f.write("\n")
PY
}
configure_hub_mirror() {
  local mirror="${REGISTRY_MIRROR:-}"
  [ -n "$mirror" ] || mirror="$(get_kv REGISTRY_MIRROR)"
  if [ "$mirror" = "off" ]; then
    mirror=""
  elif [ -z "$mirror" ]; then
    if registry_answers https://registry-1.docker.io; then
      say "Docker Hub is reachable: pulling images directly"
      return 0                                    # leave daemon.json as it is
    else
      mirror="$HUB_MIRROR_DEFAULT"
      say "Docker Hub is blocked from this server: pulling images through ${mirror}"
      registry_answers "$mirror" || die "Docker Hub is blocked and ${mirror} does not answer either. Set REGISTRY_MIRROR in .env to a Docker Hub mirror that works here and re-run."
    fi
  else
    say "Pulling Docker Hub images through ${mirror} (REGISTRY_MIRROR)"
  fi
  local rc=0
  set_registry_mirror "$mirror" || rc=$?
  case "$rc" in
    0) say "Restarting Docker to apply the registry mirror setting"; systemctl restart docker ;;
    3) ;;
    *) die "Could not update /etc/docker/daemon.json (is it valid JSON?)." ;;
  esac
}

# ---- disk: small servers (10 GB) fit, but keep the build headroom and cap system logs
free_mb() { df -Pm / | awk 'NR==2 {print $4}'; }
apt-get clean >/dev/null 2>&1 || true
if [ ! -f /etc/systemd/journald.conf.d/size.conf ]; then
  mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nSystemMaxUse=200M\n' > /etc/systemd/journald.conf.d/size.conf
  systemctl restart systemd-journald 2>/dev/null || true
  journalctl --vacuum-size=200M >/dev/null 2>&1 || true
fi
FREE="$(free_mb)"
# The build cache of the last deploy is kept: with it only what changed is built again (the
# package downloads, the slow part, are skipped while the lock files are unchanged). It is
# given up only when the disk is too full to build with it.
if [ "$FREE" -lt 2500 ]; then
  say "Only ${FREE} MB free: dropping the build cache (this build starts from nothing)"
  docker builder prune -af >/dev/null 2>&1 || true
  FREE="$(free_mb)"
fi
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

configure_hub_mirror

# ---- build and start
say "Building and starting containers"
docker compose -f "$COMPOSE_FILE" up -d --build --remove-orphans \
  || die "Build or start failed (see above). If an image pull was refused (403 / denied / forbidden), Docker Hub or its mirror is blocked from this server: set REGISTRY_MIRROR in .env to a Docker Hub mirror that works here and re-run."

say "Waiting for the app to become healthy"
for _ in $(seq 1 60); do
  id="$(docker compose -f "$COMPOSE_FILE" ps -q frontend)"
  status="$(docker inspect --format '{{.State.Health.Status}}' "$id" 2>/dev/null || echo starting)"
  [ "$status" = "healthy" ] && break
  sleep 3
done
docker compose -f "$COMPOSE_FILE" ps
# Drop the images this build replaced, and build cache no deploy has used for a week. The rest
# of the cache (1-2 GB) stays for the next deploy; a run that finds the disk too full drops it.
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -af --filter "until=168h" >/dev/null 2>&1 || true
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
