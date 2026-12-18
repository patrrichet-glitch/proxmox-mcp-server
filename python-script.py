#!/usr/bin/env python3
from pathlib import Path
import textwrap, zipfile, os

base = Path(__file__).resolve().parent / "generated"
base.mkdir(parents=True, exist_ok=True)

files = {}

files["01-create-proxmox-api-reader.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Run as root on any Proxmox cluster node.
# Creates a read-only PVE user and privilege-separated API token.
#
# Optional overrides:
#   PVE_USER=mcp-reader@pve
#   TOKEN_NAME=proxmox-mcp
#   ROLE=PVEAuditor
#   ACL_PATH=/
#   OUTPUT_FILE=/root/proxmox-mcp-token.env

PVE_USER="${PVE_USER:-mcp-reader@pve}"
TOKEN_NAME="${TOKEN_NAME:-proxmox-mcp}"
ROLE="${ROLE:-PVEAuditor}"
ACL_PATH="${ACL_PATH:-/}"
OUTPUT_FILE="${OUTPUT_FILE:-/root/proxmox-mcp-token.env}"

require_root() {
  [[ "${EUID}" -eq 0 ]] || {
    echo "ERROR: Run this script as root on a Proxmox node." >&2
    exit 1
  }
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "ERROR: Required command not found: $1" >&2
    exit 1
  }
}

user_exists() {
  pveum user list --output-format json 2>/dev/null |
    python3 -c 'import json,sys; u=sys.argv[1]; data=json.load(sys.stdin); raise SystemExit(0 if any(x.get("userid")==u for x in data) else 1)' "${PVE_USER}"
}

token_exists() {
  pveum user token list "${PVE_USER}" --output-format json 2>/dev/null |
    python3 -c 'import json,sys; t=sys.argv[1]; data=json.load(sys.stdin); raise SystemExit(0 if any(x.get("tokenid")==t for x in data) else 1)' "${TOKEN_NAME}"
}

require_root
require_command pveum
require_command python3
require_command curl

echo "==> Proxmox version"
pveversion

if user_exists; then
  echo "==> User already exists: ${PVE_USER}"
else
  echo "==> Creating read-only service user: ${PVE_USER}"
  pveum user add "${PVE_USER}" \
    --comment "Read-only account for Proxmox MCP"
fi

echo "==> Assigning ${ROLE} to the user at ${ACL_PATH}"
pveum acl modify "${ACL_PATH}" \
  --users "${PVE_USER}" \
  --roles "${ROLE}"

if token_exists; then
  echo "ERROR: Token ${PVE_USER}!${TOKEN_NAME} already exists." >&2
  echo "Its secret cannot be displayed again." >&2
  echo "Delete it first only if you intend to rotate it:" >&2
  echo "  pveum user token remove '${PVE_USER}' '${TOKEN_NAME}'" >&2
  exit 2
fi

echo "==> Creating privilege-separated API token"
TOKEN_JSON="$(
  pveum user token add "${PVE_USER}" "${TOKEN_NAME}" \
    --privsep 1 \
    --output-format json
)"

TOKEN_SECRET="$(
  python3 -c 'import json,sys; print(json.load(sys.stdin)["value"])' <<<"${TOKEN_JSON}"
)"

FULL_TOKEN_ID="${PVE_USER}!${TOKEN_NAME}"

echo "==> Assigning ${ROLE} to the token at ${ACL_PATH}"
pveum acl modify "${ACL_PATH}" \
  --tokens "${FULL_TOKEN_ID}" \
  --roles "${ROLE}"

cat >"${OUTPUT_FILE}" <<EOF
# Generated on $(date -Is)
# Keep this file secret and delete it after copying the values into CT 901.
PROXMOX_TOKEN_ID='${FULL_TOKEN_ID}'
PROXMOX_TOKEN_SECRET='${TOKEN_SECRET}'
EOF
chmod 600 "${OUTPUT_FILE}"

echo
echo "==> User permissions"
pveum user permissions "${PVE_USER}"

echo
echo "==> Token permissions"
pveum user token permissions "${PVE_USER}" "${TOKEN_NAME}"

echo
echo "SUCCESS: Token details saved to ${OUTPUT_FILE}"
echo "Token ID: ${FULL_TOKEN_ID}"
echo "The secret itself was never printed to this terminal — Proxmox only"
echo "reveals it once, at creation, so this script captured it directly into"
echo "the file above instead. Read it with:"
echo "  cat ${OUTPUT_FILE}"
'''

files["02-create-or-configure-lxc-901.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail

# Run as root on the chosen Proxmox node.
# Creates CT 901 when absent, or configures the existing CT for Docker.
#
# Required review/overrides for your environment:
#   STORAGE=local-lvm
#   BRIDGE=vmbr0
#   IP_CONFIG=ip=dhcp
#
# Optional:
#   CTID=901
#   CT_HOSTNAME=baigan-MCP-LXC
#   TEMPLATE_STORAGE=local
#   TEMPLATE=ubuntu-24.04-standard_24.04-2_amd64.tar.zst
#   MEMORY=2048
#   SWAP=512
#   CORES=2
#   DISK_GB=12
#   START_CT=1
#   CT_USER=baigan      # non-root login user to create inside the CT
#   CT_PASSWORD=passwd  # password for CT_USER (and for root, if CT_USER is empty)
#                        # CHANGE THIS to something stronger for anything but a
#                        # throwaway lab: e.g. `openssl rand -base64 18`.

CTID="${CTID:-901}"
# NOTE: intentionally named CT_HOSTNAME, not HOSTNAME. Bash auto-populates
# $HOSTNAME with the local machine's real hostname at shell startup, which
# silently clobbers any value passed in via `HOSTNAME=... bash script.sh`.
CT_HOSTNAME="${CT_HOSTNAME:-baigan-MCP-LXC}"
STORAGE="${STORAGE:-local-lvm}"
TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-local}"
TEMPLATE="${TEMPLATE:-ubuntu-24.04-standard_24.04-2_amd64.tar.zst}"
BRIDGE="${BRIDGE:-vmbr0}"
IP_CONFIG="${IP_CONFIG:-ip=dhcp}"
MEMORY="${MEMORY:-2048}"
SWAP="${SWAP:-512}"
CORES="${CORES:-2}"
DISK_GB="${DISK_GB:-12}"
START_CT="${START_CT:-1}"
CT_USER="${CT_USER:-baigan}"
CT_PASSWORD="${CT_PASSWORD:-passwd}"

[[ "${EUID}" -eq 0 ]] || {
  echo "ERROR: Run as root on a Proxmox node." >&2
  exit 1
}

for cmd in pct pveam pvesm; do
  command -v "${cmd}" >/dev/null || {
    echo "ERROR: Missing command: ${cmd}" >&2
    exit 1
  }
done

echo "==> Checking storages"
pvesm status

if pct status "${CTID}" >/dev/null 2>&1; then
  echo "==> CT ${CTID} already exists; it will not be recreated."
else
  echo "==> Updating template catalogue"
  pveam update

  TEMPLATE_VOL="${TEMPLATE_STORAGE}:vztmpl/${TEMPLATE}"

  if ! pveam list "${TEMPLATE_STORAGE}" | awk '{print $1}' | grep -Fxq "${TEMPLATE_VOL}"; then
    echo "==> Downloading ${TEMPLATE}"
    pveam download "${TEMPLATE_STORAGE}" "${TEMPLATE}"
  else
    echo "==> Template already downloaded: ${TEMPLATE_VOL}"
  fi

  echo "==> Creating unprivileged Ubuntu LXC CT ${CTID}"
  pct create "${CTID}" "${TEMPLATE_VOL}" \
    --hostname "${CT_HOSTNAME}" \
    --unprivileged 1 \
    --features nesting=1,keyctl=1 \
    --cores "${CORES}" \
    --memory "${MEMORY}" \
    --swap "${SWAP}" \
    --rootfs "${STORAGE}:${DISK_GB}" \
    --net0 "name=eth0,bridge=${BRIDGE},${IP_CONFIG},type=veth" \
    --onboot 1 \
    --start 0
fi

echo "==> Enabling the LXC features required for nested Docker"
# NOTE: 'unprivileged' is fixed at creation time and cannot be changed via
# 'pct set' (Proxmox rejects it as a read-only option), so it is only ever
# passed to 'pct create' above.
pct set "${CTID}" --hostname "${CT_HOSTNAME}"
pct set "${CTID}" --features nesting=1,keyctl=1
pct set "${CTID}" --onboot 1

# Docker's overlay2 normally works with current kernels and unprivileged LXC.
# We deliberately do not set:
#   lxc.apparmor.profile: unconfined
#   privileged mode
#   device passthrough
# because they weaken isolation and are unnecessary for this simple MCP service.

if [[ "${START_CT}" == "1" ]]; then
  CURRENT_STATUS="$(pct status "${CTID}" | awk '{print $2}')"
  if [[ "${CURRENT_STATUS}" != "running" ]]; then
    echo "==> Starting CT ${CTID}"
    pct start "${CTID}"
  fi

  echo "==> Waiting for systemd/network"
  for _ in {1..30}; do
    if pct exec "${CTID}" -- systemctl is-system-running --wait >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done

  if [[ -n "${CT_USER}" ]]; then
    echo "==> Ensuring login user '${CT_USER}' exists inside CT ${CTID}"
    if ! pct exec "${CTID}" -- id "${CT_USER}" >/dev/null 2>&1; then
      pct exec "${CTID}" -- useradd -m -s /bin/bash "${CT_USER}"
    fi
    if [[ -n "${CT_PASSWORD}" ]]; then
      printf '%s:%s\n' "${CT_USER}" "${CT_PASSWORD}" | pct exec "${CTID}" -- chpasswd
    fi
    echo "==> Granting '${CT_USER}' passwordless sudo"
    pct exec "${CTID}" -- bash -c '
      command -v sudo >/dev/null 2>&1 || (apt-get update && apt-get install -y sudo)
      usermod -aG sudo '"${CT_USER}"'
    '
    printf '%s ALL=(ALL) NOPASSWD:ALL\n' "${CT_USER}" |
      pct exec "${CTID}" -- tee "/etc/sudoers.d/90-${CT_USER}" >/dev/null
    pct exec "${CTID}" -- chmod 440 "/etc/sudoers.d/90-${CT_USER}"
  elif [[ -n "${CT_PASSWORD}" ]]; then
    echo "==> Setting root password inside CT ${CTID}"
    printf 'root:%s\n' "${CT_PASSWORD}" | pct exec "${CTID}" -- chpasswd
  fi

  echo "==> CT address information"
  pct exec "${CTID}" -- ip -br address || true
fi

echo
echo "SUCCESS: CT ${CTID} is configured with nesting=1,keyctl=1."
echo "Review:"
pct config "${CTID}" | grep -E '^(hostname|unprivileged|features|cores|memory|swap|rootfs|net0|onboot):'

if [[ "${START_CT}" == "1" && ( -n "${CT_USER}" || -n "${CT_PASSWORD}" ) ]]; then
  echo
  echo "Console login (Proxmox web UI -> CT ${CTID} -> Console):"
  echo "  Username: ${CT_USER:-root}"
  echo "  Password: ${CT_PASSWORD:-<not changed>}"
fi
'''

files["03-install-docker-and-create-mcp-project.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Run as root INSIDE Ubuntu CT 901.
#
# Required environment values can be passed non-interactively:
#   PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006
#   PROXMOX_TOKEN_ID='mcp-reader@pve!proxmox-mcp'
#   PROXMOX_TOKEN_SECRET='secret'
#
# Optional:
#   PROJECT_DIR=/opt/proxmox-mcp
#   MCP_PORT=8000
#   PROXMOX_VERIFY_SSL=false
#
# If you are already root (e.g. via `pct enter 901`), prefix the values
# directly:
#   PROXMOX_URL=... PROXMOX_TOKEN_ID=... PROXMOX_TOKEN_SECRET=... bash ./this-script.sh
#
# If you are logged in as a non-root user and using sudo, `sudo` resets the
# environment by default, so plain `sudo ./this-script.sh` falls back to the
# interactive prompts below — and the token secret prompt is masked, making
# typos invisible. Prefer passing values through explicitly instead:
#   sudo env PROXMOX_URL=... PROXMOX_TOKEN_ID=... PROXMOX_TOKEN_SECRET=... ./this-script.sh

PROJECT_DIR="${PROJECT_DIR:-/opt/proxmox-mcp}"
MCP_PORT="${MCP_PORT:-8000}"
PROXMOX_VERIFY_SSL="${PROXMOX_VERIFY_SSL:-false}"

[[ "${EUID}" -eq 0 ]] || {
  echo "ERROR: Run as root inside CT 901." >&2
  exit 1
}

if [[ -z "${PROXMOX_URL:-}" ]]; then
  read -r -p "Proxmox URL [https://PASTE_EXACT_NODE_IP_ADDRESS:8006]: " PROXMOX_URL
  PROXMOX_URL="${PROXMOX_URL:-https://PASTE_EXACT_NODE_IP_ADDRESS:8006}"
fi

if [[ -z "${PROXMOX_TOKEN_ID:-}" ]]; then
  read -r -p "Proxmox token ID [mcp-reader@pve!proxmox-mcp]: " PROXMOX_TOKEN_ID
  PROXMOX_TOKEN_ID="${PROXMOX_TOKEN_ID:-mcp-reader@pve!proxmox-mcp}"
fi

if [[ -z "${PROXMOX_TOKEN_SECRET:-}" ]]; then
  read -r -s -p "Proxmox token secret: " PROXMOX_TOKEN_SECRET
  echo
fi

[[ -n "${PROXMOX_TOKEN_SECRET}" ]] || {
  echo "ERROR: Token secret cannot be empty." >&2
  exit 1
}

echo "==> Installing prerequisites"
apt-get update
apt-get install -y ca-certificates curl gnupg python3

echo "==> Removing conflicting distribution packages when present"
for pkg in docker.io docker-doc docker-compose podman-docker containerd runc; do
  apt-get remove -y "${pkg}" >/dev/null 2>&1 || true
done

echo "==> Configuring Docker's official Ubuntu repository"
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc

. /etc/os-release
ARCH="$(dpkg --print-architecture)"
cat >/etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: ${ARCH}
Signed-By: /etc/apt/keyrings/docker.asc
EOF

apt-get update
apt-get install -y \
  docker-ce \
  docker-ce-cli \
  containerd.io \
  docker-buildx-plugin \
  docker-compose-plugin

systemctl enable --now docker

echo "==> Verifying Docker"
docker version
docker compose version

echo "==> Creating MCP project at ${PROJECT_DIR}"
install -d -m 0750 "${PROJECT_DIR}"

cat >"${PROJECT_DIR}/requirements.txt" <<'EOF'
mcp[cli]>=1.12,<2
requests>=2.32,<3
EOF

cat >"${PROJECT_DIR}/server.py" <<'PYEOF'
import os
from typing import Any

import requests
import urllib3
from mcp.server.fastmcp import FastMCP

PROXMOX_URL = os.environ["PROXMOX_URL"].rstrip("/")
PROXMOX_TOKEN_ID = os.environ["PROXMOX_TOKEN_ID"]
PROXMOX_TOKEN_SECRET = os.environ["PROXMOX_TOKEN_SECRET"]
VERIFY_SSL = os.getenv("PROXMOX_VERIFY_SSL", "true").lower() == "true"
TIMEOUT = int(os.getenv("PROXMOX_TIMEOUT", "10"))

if not VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

mcp = FastMCP(
    "Proxmox Cluster MCP",
    instructions="Read-only Proxmox cluster health and inventory tools.",
    host="0.0.0.0",
    port=8000,
    stateless_http=True,
    json_response=True,
)

def pve_get(path: str) -> list[dict[str, Any]] | dict[str, Any]:
    url = f"{PROXMOX_URL}/api2/json/{path.lstrip('/')}"
    headers = {
        "Authorization":
            f"PVEAPIToken={PROXMOX_TOKEN_ID}={PROXMOX_TOKEN_SECRET}"
    }
    try:
        response = requests.get(
            url,
            headers=headers,
            verify=VERIFY_SSL,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()["data"]
    except requests.exceptions.RequestException as exc:
        detail = getattr(exc.response, "text", "")[:500] if getattr(exc, "response", None) else ""
        raise RuntimeError(f"Proxmox API request failed: {exc}. {detail}") from exc

def gib(value: int | float) -> float:
    return round(float(value or 0) / (1024 ** 3), 2)

def percent(used: int | float, total: int | float) -> float:
    return round((float(used or 0) / float(total)) * 100, 2) if total else 0.0

@mcp.tool()
def list_proxmox_nodes() -> dict[str, Any]:
    """List node status, CPU, memory and uptime for every Proxmox node."""
    rows = pve_get("/cluster/resources?type=node")
    nodes = []
    for row in rows:
        used = row.get("mem", 0)
        total = row.get("maxmem", 0)
        nodes.append({
            "node": row.get("node"),
            "status": row.get("status", "unknown"),
            "cpu_usage_percent": round(float(row.get("cpu", 0)) * 100, 2),
            "cpu_cores": row.get("maxcpu", 0),
            "memory_used_gib": gib(used),
            "memory_total_gib": gib(total),
            "memory_usage_percent": percent(used, total),
            "uptime_seconds": row.get("uptime", 0),
        })
    return {"node_count": len(nodes), "nodes": nodes}

@mcp.tool()
def list_virtual_machines(include_stopped: bool = True) -> dict[str, Any]:
    """List QEMU VMs, including status, node, CPU and memory."""
    rows = pve_get("/cluster/resources?type=vm")
    vms = []
    for row in rows:
        if row.get("type") != "qemu":
            continue
        if not include_stopped and row.get("status") != "running":
            continue
        used = row.get("mem", 0)
        total = row.get("maxmem", 0)
        vms.append({
            "vmid": row.get("vmid"),
            "name": row.get("name", "unnamed"),
            "node": row.get("node"),
            "status": row.get("status", "unknown"),
            "cpu_usage_percent": round(float(row.get("cpu", 0)) * 100, 2),
            "cpu_cores": row.get("maxcpu", 0),
            "memory_used_gib": gib(used),
            "memory_total_gib": gib(total),
            "memory_usage_percent": percent(used, total),
        })
    return {"vm_count": len(vms), "virtual_machines": vms}

@mcp.tool()
def get_cluster_summary() -> dict[str, Any]:
    """Return overall live Proxmox cluster health and resource usage."""
    rows = pve_get("/cluster/resources")
    nodes = [x for x in rows if x.get("type") == "node"]
    vms = [x for x in rows if x.get("type") == "qemu"]
    lxcs = [x for x in rows if x.get("type") == "lxc"]
    online = [x for x in nodes if x.get("status") == "online"]
    used_mem = sum(int(x.get("mem", 0)) for x in nodes)
    total_mem = sum(int(x.get("maxmem", 0)) for x in nodes)
    avg_cpu = (
        round(sum(float(x.get("cpu", 0)) for x in nodes) / len(nodes) * 100, 2)
        if nodes else 0.0
    )
    return {
        "cluster_health": "healthy" if len(online) == len(nodes) else "degraded",
        "nodes": {
            "total": len(nodes),
            "online": len(online),
            "offline": len(nodes) - len(online),
        },
        "compute": {
            "total_cpu_cores": sum(int(x.get("maxcpu", 0)) for x in nodes),
            "average_node_cpu_usage_percent": avg_cpu,
            "memory_used_gib": gib(used_mem),
            "memory_total_gib": gib(total_mem),
            "memory_usage_percent": percent(used_mem, total_mem),
        },
        "workloads": {
            "virtual_machines_total": len(vms),
            "virtual_machines_running": sum(x.get("status") == "running" for x in vms),
            "containers_total": len(lxcs),
            "containers_running": sum(x.get("status") == "running" for x in lxcs),
        },
    }

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
PYEOF

cat >"${PROJECT_DIR}/Dockerfile" <<'EOF'
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system mcp \
 && useradd --system --gid mcp --home-dir /app mcp

COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install -r requirements.txt

COPY --chown=mcp:mcp server.py .
USER mcp

EXPOSE 8000
CMD ["python", "server.py"]
EOF

cat >"${PROJECT_DIR}/compose.yaml" <<EOF
services:
  proxmox-mcp:
    build:
      context: .
    container_name: proxmox-mcp
    restart: unless-stopped
    env_file:
      - .env
    ports:
      - "${MCP_PORT}:8000"
    read_only: true
    tmpfs:
      - /tmp:size=16m,noexec,nosuid
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    mem_limit: 256m
    cpus: 0.50
EOF

cat >"${PROJECT_DIR}/.env" <<EOF
PROXMOX_URL=${PROXMOX_URL}
PROXMOX_TOKEN_ID=${PROXMOX_TOKEN_ID}
PROXMOX_TOKEN_SECRET=${PROXMOX_TOKEN_SECRET}
PROXMOX_VERIFY_SSL=${PROXMOX_VERIFY_SSL}
PROXMOX_TIMEOUT=10
EOF
chmod 600 "${PROJECT_DIR}/.env"

cat >"${PROJECT_DIR}/.gitignore" <<'EOF'
.env
__pycache__/
*.pyc
EOF

echo "==> Testing the Proxmox API directly from the LXC"
curl_opts=(-fsS)
if [[ "${PROXMOX_VERIFY_SSL}" != "true" ]]; then
  curl_opts+=(-k)
fi

curl "${curl_opts[@]}" \
  -H "Authorization: PVEAPIToken=${PROXMOX_TOKEN_ID}=${PROXMOX_TOKEN_SECRET}" \
  "${PROXMOX_URL}/api2/json/version" |
  python3 -m json.tool

echo "==> Building and starting the MCP Docker container"
cd "${PROJECT_DIR}"
docker compose up -d --build

echo "==> Container status"
docker compose ps
docker compose logs --tail=50 proxmox-mcp

echo
echo "SUCCESS: MCP server is running."
echo "Endpoint inside the LXC: http://127.0.0.1:${MCP_PORT}/mcp"
echo "Find the LXC IP with: ip -4 -br address"
'''

files["04-run-all-from-proxmox-node.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Run as root on the Proxmox node that will host CT 901.
# This orchestrates:
#   1. Read-only API user/token
#   2. LXC CT 901 creation/configuration
#   3. Docker installation inside CT 901
#   4. MCP project creation and startup
#
# Review network/storage defaults before running:
#   STORAGE=local-lvm
#   BRIDGE=vmbr0
#   IP_CONFIG=ip=dhcp
#   PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006
#
# Example:
#   PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006 \
#   STORAGE=local-lvm BRIDGE=vmbr0 \
#   bash 04-run-all-from-proxmox-node.sh

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CTID="${CTID:-901}"
TOKEN_ENV="${TOKEN_ENV:-/root/proxmox-mcp-token.env}"
PROXMOX_URL="${PROXMOX_URL:-https://PASTE_EXACT_NODE_IP_ADDRESS:8006}"

[[ "${EUID}" -eq 0 ]] || {
  echo "ERROR: Run as root on a Proxmox node." >&2
  exit 1
}

echo "===== Stage 1: API account and token ====="
OUTPUT_FILE="${TOKEN_ENV}" \
  bash "${SCRIPT_DIR}/01-create-proxmox-api-reader.sh"

# shellcheck disable=SC1090
source "${TOKEN_ENV}"

echo "===== Stage 2: Create/configure CT ${CTID} ====="
CTID="${CTID}" \
  STORAGE="${STORAGE:-local-lvm}" \
  TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-local}" \
  BRIDGE="${BRIDGE:-vmbr0}" \
  IP_CONFIG="${IP_CONFIG:-ip=dhcp}" \
  CT_HOSTNAME="${CT_HOSTNAME:-baigan-MCP-LXC}" \
  CT_USER="${CT_USER:-baigan}" \
  CT_PASSWORD="${CT_PASSWORD:-passwd}" \
  bash "${SCRIPT_DIR}/02-create-or-configure-lxc-901.sh"

echo "===== Stage 3: Copy bootstrap into CT ${CTID} ====="
pct push "${CTID}" \
  "${SCRIPT_DIR}/03-install-docker-and-create-mcp-project.sh" \
  /root/03-install-docker-and-create-mcp-project.sh \
  --perms 0700

echo "===== Stage 4: Install Docker and MCP server inside CT ====="
pct exec "${CTID}" -- env \
  "PROXMOX_URL=${PROXMOX_URL}" \
  "PROXMOX_TOKEN_ID=${PROXMOX_TOKEN_ID}" \
  "PROXMOX_TOKEN_SECRET=${PROXMOX_TOKEN_SECRET}" \
  "PROXMOX_VERIFY_SSL=${PROXMOX_VERIFY_SSL:-false}" \
  bash /root/03-install-docker-and-create-mcp-project.sh

echo "===== Stage 5: Final checks ====="
pct exec "${CTID}" -- docker ps
pct exec "${CTID}" -- ip -4 -br address

CT_IP="$(pct exec "${CTID}" -- hostname -I 2>/dev/null | awk '{print $1}')"

echo
echo "SETUP COMPLETE"
echo "CT ${CTID} LAN IP: ${CT_IP:-<could not auto-detect - run: pct exec ${CTID} -- ip -4 -br address>}"
echo
if [[ -n "${CT_IP}" ]]; then
  echo "Next step - run this on your Mac:"
  echo "  bash 05-test-and-connect-from-mac.sh ${CT_IP}"
  echo
  echo "Or add it to Claude Code manually:"
  echo "  claude mcp add --transport http --scope user proxmox-lab http://${CT_IP}:8000/mcp"
else
  echo "Find the IP with: pct exec ${CTID} -- ip -4 -br address"
  echo "Then run: bash 05-test-and-connect-from-mac.sh PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS"
fi
echo
echo "Console login (Proxmox web UI -> CT ${CTID} -> Console):"
echo "  Username: ${CT_USER:-baigan}"
echo "  Password: ${CT_PASSWORD:-passwd}"
echo
echo "SECURITY CLEANUP:"
echo "  rm -f '${TOKEN_ENV}'"
echo "The active secret remains in CT ${CTID} at /opt/proxmox-mcp/.env."
'''

files["05-test-and-connect-from-mac.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail

# Run on macOS after CT 901 and the MCP service are running.
#
# Usage:
#   bash 05-test-and-connect-from-mac.sh PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS
#
# Optional:
#   MCP_PORT=8000
#   MCP_NAME=proxmox-lab
#   SCOPE=user

CT_IP="${1:-}"
MCP_PORT="${MCP_PORT:-8000}"
MCP_NAME="${MCP_NAME:-proxmox-lab}"
SCOPE="${SCOPE:-user}"

if [[ -z "${CT_IP}" ]]; then
  echo "Usage: $0 PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS" >&2
  exit 1
fi

echo "==> Testing TCP access to ${CT_IP}:${MCP_PORT}"
nc -vz -G 5 "${CT_IP}" "${MCP_PORT}"

echo "==> Probing the MCP HTTP endpoint"
echo "A 400/405/406 response can be normal because this is not a web page."
curl --max-time 10 -i "http://${CT_IP}:${MCP_PORT}/mcp" || true

if ! command -v claude >/dev/null 2>&1; then
  echo
  echo "Claude Code is not installed or is not in PATH."
  echo "Install it (no Node/npm required):"
  echo "  curl -fsSL https://claude.ai/install.sh | bash"
  echo "If 'claude' isn't found after installing, add it to your PATH:"
  echo '  export PATH="$HOME/.local/bin:$PATH"'
  echo "Then open a NEW terminal window and run:"
  echo "  claude mcp add --transport http --scope ${SCOPE} ${MCP_NAME} http://${CT_IP}:${MCP_PORT}/mcp"
  exit 0
fi

if claude mcp get "${MCP_NAME}" >/dev/null 2>&1; then
  echo "==> MCP entry ${MCP_NAME} already exists; removing it first"
  claude mcp remove --scope "${SCOPE}" "${MCP_NAME}"
fi

echo "==> Adding MCP server to Claude Code"
claude mcp add \
  --transport http \
  --scope "${SCOPE}" \
  "${MCP_NAME}" \
  "http://${CT_IP}:${MCP_PORT}/mcp"

echo "==> Claude MCP configuration"
claude mcp get "${MCP_NAME}"
claude mcp list

cat <<EOF

Test prompt:

Use the ${MCP_NAME} MCP tools to check my live Proxmox cluster.
Report whether all nodes are online, CPU and memory usage per node,
and the number of running VMs. Do not estimate.
EOF
'''

files["06-cleanup-teardown.sh"] = r'''#!/usr/bin/env bash
set -Eeuo pipefail

# Run as root on the Proxmox node.
# Tears down everything created by 01-04-*.sh:
#   - CT 901 (and everything inside it: Docker, the MCP project, all data)
#   - the mcp-reader@pve user and its proxmox-mcp API token
#   - the leftover /root/proxmox-mcp-token.env file
#
# This is destructive and irreversible for the CT. By default it asks for
# interactive confirmation first.
#
# Optional overrides:
#   CTID=901
#   PVE_USER=mcp-reader@pve
#   TOKEN_NAME=proxmox-mcp
#   TOKEN_ENV=/root/proxmox-mcp-token.env
#   KEEP_CT=0      # set 1 to leave CT 901 alone, only clean up the API side
#   KEEP_USER=0    # set 1 to leave the mcp-reader@pve user/token alone
#   FORCE=0        # set 1 to skip the interactive confirmation prompt
#
# Examples:
#   bash 06-cleanup-teardown.sh                 # full teardown, asks to confirm
#   FORCE=1 bash 06-cleanup-teardown.sh          # full teardown, no prompt
#   KEEP_CT=1 bash 06-cleanup-teardown.sh        # only remove the API user/token
#   KEEP_USER=1 bash 06-cleanup-teardown.sh      # only destroy CT 901

CTID="${CTID:-901}"
PVE_USER="${PVE_USER:-mcp-reader@pve}"
TOKEN_NAME="${TOKEN_NAME:-proxmox-mcp}"
TOKEN_ENV="${TOKEN_ENV:-/root/proxmox-mcp-token.env}"
KEEP_CT="${KEEP_CT:-0}"
KEEP_USER="${KEEP_USER:-0}"
FORCE="${FORCE:-0}"

[[ "${EUID}" -eq 0 ]] || {
  echo "ERROR: Run as root on a Proxmox node." >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "ERROR: Required command not found: $1" >&2
    exit 1
  }
}
require_command pct
require_command pveum
require_command python3

user_exists() {
  pveum user list --output-format json 2>/dev/null |
    python3 -c 'import json,sys; u=sys.argv[1]; data=json.load(sys.stdin); raise SystemExit(0 if any(x.get("userid")==u for x in data) else 1)' "${PVE_USER}"
}

token_exists() {
  pveum user token list "${PVE_USER}" --output-format json 2>/dev/null |
    python3 -c 'import json,sys; t=sys.argv[1]; data=json.load(sys.stdin); raise SystemExit(0 if any(x.get("tokenid")==t for x in data) else 1)' "${TOKEN_NAME}"
}

echo "This will permanently remove:"
if [[ "${KEEP_CT}" != "1" ]]; then
  echo "  - CT ${CTID} and ALL data inside it (Docker, the MCP project, everything)"
fi
if [[ "${KEEP_USER}" != "1" ]]; then
  echo "  - Proxmox user ${PVE_USER} and its API token '${TOKEN_NAME}'"
fi
echo "  - ${TOKEN_ENV} (if present)"
echo

if [[ "${KEEP_CT}" == "1" && "${KEEP_USER}" == "1" ]]; then
  echo "Both KEEP_CT=1 and KEEP_USER=1 were set; nothing to do."
  exit 0
fi

if [[ "${FORCE}" != "1" ]]; then
  read -r -p "Type 'yes' to continue: " CONFIRM
  [[ "${CONFIRM}" == "yes" ]] || {
    echo "Aborted. Nothing was changed."
    exit 1
  }
fi

if [[ "${KEEP_CT}" != "1" ]]; then
  if pct status "${CTID}" >/dev/null 2>&1; then
    echo "==> Stopping CT ${CTID} (if running)"
    pct stop "${CTID}" >/dev/null 2>&1 || true
    echo "==> Destroying CT ${CTID}"
    pct destroy "${CTID}" --purge 1
  else
    echo "==> CT ${CTID} does not exist; nothing to destroy"
  fi
fi

if [[ "${KEEP_USER}" != "1" ]]; then
  if token_exists; then
    echo "==> Removing API token ${PVE_USER}!${TOKEN_NAME}"
    pveum user token remove "${PVE_USER}" "${TOKEN_NAME}"
  else
    echo "==> Token ${PVE_USER}!${TOKEN_NAME} not found; nothing to remove"
  fi

  if user_exists; then
    echo "==> Removing Proxmox user ${PVE_USER}"
    pveum user delete "${PVE_USER}"
  else
    echo "==> User ${PVE_USER} not found; nothing to remove"
  fi
fi

if [[ -f "${TOKEN_ENV}" ]]; then
  echo "==> Removing ${TOKEN_ENV}"
  rm -f "${TOKEN_ENV}"
else
  echo "==> ${TOKEN_ENV} not present; nothing to remove"
fi

echo
echo "SUCCESS: Cleanup complete."
echo
echo "One manual step remains, on your Mac, if you registered the MCP server"
echo "with Claude Code:"
echo "  claude mcp remove --scope user proxmox-lab"
'''

files["README.md"] = r'''<p align="center">
  <img src="assets/proxmox-logo.svg" alt="Proxmox" height="48">
  &nbsp;&nbsp;&nbsp;
  <img src="assets/docker-logo.png" alt="Docker" height="48">
  &nbsp;&nbsp;&nbsp;
  <img src="assets/mcp-logo.png" alt="Model Context Protocol" height="48">
  &nbsp;&nbsp;&nbsp;
  <img src="assets/claude-logo.svg" alt="Claude" height="48">
</p>

```
  _____ _    _ _____   _____ _    _ _    _ _____  _____
 / ____| |  | |  __ \ / ____| |  | | |  | |_   _|/ ____|
| |  __| |  | | |  | | (___ | |__| | |  | | | | | (___
| | |_ | |  | | |  | |\___ \|  __  | |  | | | |  \___ \
| |__| | |__| | |__| |____) | |  | | |__| |_| |_ ____) |
 \_____|\____/|_____/|_____/|_|  |_|\____/|_____|_____/
```

# Proxmox MCP in Docker inside LXC CT 901

This deploys an MCP (Model Context Protocol) server, running in Docker inside
an unprivileged Proxmox LXC container (CT 901), that lets Claude Code query
your live Proxmox cluster (nodes, CPU/RAM usage, running VMs, etc.) over
Streamable HTTP.

---

## Setup — generate the scripts

The six deployment scripts (`01-*.sh` through `06-*.sh`) are **not stored
directly in this repo** — they're generated locally from `python-script.py`,
which is the single source of truth for their content. Right after cloning,
generate them once:

```bash
python3 python-script.py
```

This writes all six shell scripts into this same directory and makes each
one executable (`chmod +x`), and also rewrites this `README.md` itself from
the same source (it comes out byte-identical — that's expected, the two are
kept in sync). No arguments, no third-party dependencies — pure Python
standard library, so it runs anywhere `python3` is installed. Re-run it any
time you want to reset the scripts back to this repo's tracked baseline.

Verify it worked before continuing:

```bash
ls -la *.sh
bash -n *.sh && echo "All scripts OK"
```

---

## How it works

```mermaid
flowchart LR
    A["Your Mac\n1. python3 python-script.py\ngenerates 01-06 .sh"] -->|scp| B["Proxmox Node\n2. Creates mcp-reader@pve\n+ API token (PVEAuditor)"]
    B --> C["Proxmox Node\n3. Creates CT 901\nunprivileged LXC"]
    C --> D["CT 901\n4. Installs Docker\nBuilds MCP server :8000"]
    D --> E["Your Mac\n5. 05-test-and-connect...\nregisters MCP with Claude Code"]
    E --> F["Claude Code\n6. Queries live Proxmox\ncluster via MCP"]
    F -.->|PVEAuditor token,\nread-only| G[("Proxmox API")]
    D -.->|read-only query| G
```

`06-cleanup-teardown.sh` reverses steps 2–4: it destroys CT 901 and removes
the API user/token, for a clean slate.

---

There are 6 scripts. Each one runs in a **different place** — read the table
below before running anything.

| Script | Runs on | Runs as |
|---|---|---|
| `01-create-proxmox-api-reader.sh` | Proxmox node | root |
| `02-create-or-configure-lxc-901.sh` | Proxmox node | root |
| `03-install-docker-and-create-mcp-project.sh` | **Inside** CT 901 | root |
| `04-run-all-from-proxmox-node.sh` | Proxmox node (orchestrates 01–03 for you) | root |
| `05-test-and-connect-from-mac.sh` | Your Mac | your user |
| `06-cleanup-teardown.sh` | Proxmox node | root |

`03-install-docker-and-create-mcp-project.sh` needs Proxmox credentials in
its environment. If you're logged in as a non-root user via the console
(e.g. `baigan`), pass them through `sudo env` rather than plain `sudo`, since
plain `sudo` resets the environment and falls back to error-prone masked
prompts (see Stage 3 below for the full explanation):

```bash
sudo env \
  PROXMOX_URL='https://PASTE_EXACT_NODE_IP_ADDRESS:8006' \
  PROXMOX_TOKEN_ID='mcp-reader@pve!proxmox-mcp' \
  PROXMOX_TOKEN_SECRET='PASTE_EXACT_SECRET_HERE' \
  PROXMOX_VERIFY_SSL=false \
  ./03-install-docker-and-create-mcp-project.sh
```

You only need **either** Option A (one command) **or** Option B (step by
step) — not both.

---

## Prerequisites

- A working Proxmox VE cluster/node you can SSH into as root.
- Know your Proxmox web UI URL, e.g. `https://PASTE_EXACT_NODE_IP_ADDRESS:8006`.
- Know your storage name for the container's disk (check with `pvesm status`).
- Know your network bridge name, usually `vmbr0`.
- On the Mac: [Claude Code](https://claude.com/claude-code) installed and on your `PATH`.
  Install it without needing Node/npm:
  ```bash
  curl -fsSL https://claude.ai/install.sh | bash
  ```
  Open a **new** terminal window afterward so your `PATH` picks it up, then
  confirm with `claude --version`.

---

## Option A — one command from the Proxmox node (recommended)

This runs everything (API token creation, CT 901 creation, Docker install,
MCP server build/start) in one shot via `04-run-all-from-proxmox-node.sh`.

### Step 1 — Copy the scripts to the Proxmox node

From your Mac, `cd` into this repo's directory, then copy it to the Proxmox
node:

```bash
scp -r "$(pwd)" root@PASTE_EXACT_NODE_IP_ADDRESS:/root/proxmox-mcp-lxc-901
```

### Step 2 — SSH into the Proxmox node

```bash
ssh root@PASTE_EXACT_NODE_IP_ADDRESS
cd /root/proxmox-mcp-lxc-901
chmod +x *.sh
```

### Step 3 — Sanity-check your environment (still on the Proxmox node)

```bash
pvesm status
pveam update
pveam available --section system | grep ubuntu-24.04
```

- `pvesm status` shows valid storage names for `STORAGE=`.
- The `pveam` commands confirm the Ubuntu 24.04 template filename. If it
  differs from the script's default, you'll pass it via `TEMPLATE=...`.

### Step 4 — Run the master installer (still on the Proxmox node, as root)

```bash
PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006 \
STORAGE=local-lvm \
TEMPLATE_STORAGE=local \
BRIDGE=vmbr0 \
IP_CONFIG=ip=dhcp \
bash 04-run-all-from-proxmox-node.sh
```

This single command does all of the following automatically:

1. Runs `01-create-proxmox-api-reader.sh` → creates a read-only
   `mcp-reader@pve` user + API token (`PVEAuditor` role only), saved to
   `/root/proxmox-mcp-token.env`.
2. Runs `02-create-or-configure-lxc-901.sh` → creates/configures unprivileged
   CT 901 (Ubuntu 24.04, nesting + keyctl enabled for Docker).
3. Copies `03-install-docker-and-create-mcp-project.sh` into CT 901 and runs
   it there → installs Docker, builds the MCP server, starts it on port 8000.
4. Prints CT 901's IP and confirms the Docker container is running.

**Wait for it to finish** — it prints `SETUP COMPLETE` at the end along with
CT 901's LAN IP, its console login (`baigan` / `passwd` by default), and the
exact `bash 05-test-and-connect-from-mac.sh <IP>` command to run next. Note
the IP down; you need it for Step 5.

### Step 5 — Connect from your Mac

Back on your **Mac** (not the Proxmox node), in this repo's directory:

```bash
chmod +x 05-test-and-connect-from-mac.sh
bash 05-test-and-connect-from-mac.sh PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS
```

Replace `PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS` with CT 901's actual LAN IP,
printed at the end of Step 4 — or just copy-paste the exact command Step 4
already printed for you.

This script:
- Tests TCP connectivity to CT 901 on port 8000.
- Probes the `/mcp` HTTP endpoint.
- Registers the server with Claude Code (`claude mcp add ...`).
- Prints the config and a ready-to-use test prompt.

### Step 6 — Verify inside Claude Code

```bash
claude
```

Then inside the Claude Code session:

```
/mcp
```

And try the test prompt it printed, e.g.:

```
Use the proxmox-lab MCP tools to check my live Proxmox cluster.
Report:
1. Whether all nodes are online
2. CPU usage on every node
3. Memory usage on every node
4. The number of running virtual machines
Do not estimate. Use the live Proxmox data.
```

### Step 7 — Security cleanup (on the Proxmox node)

The token secret temporarily exists in two places. Delete the copy on the
host once you've confirmed everything works (the active copy stays inside
CT 901 at `/opt/proxmox-mcp/.env`, mode 600):

```bash
rm -f /root/proxmox-mcp-token.env
```

---

## Option B — run each stage separately (manual / more control)

Use this if you want to inspect each stage, re-run a single step, or don't
want the fully automated flow.

### Stage 1 — Create the API reader account (Proxmox node, as root)

```bash
ssh root@PASTE_EXACT_NODE_IP_ADDRESS
cd /root/proxmox-mcp-lxc-901
bash 01-create-proxmox-api-reader.sh
```

Creates `mcp-reader@pve` with the `PVEAuditor` role and a privilege-separated
API token. The secret is written once to `/root/proxmox-mcp-token.env`
(mode 600) — it cannot be displayed again, so don't lose this file before
Stage 3.

### Stage 2 — Create/configure CT 901 (Proxmox node, as root)

```bash
bash 02-create-or-configure-lxc-901.sh
```

Creates the unprivileged Ubuntu 24.04 LXC container 901 with
`nesting=1,keyctl=1` (required for Docker-in-LXC), sets CPU/RAM/disk/network,
and starts it.

Optional overrides for this script:

| Variable | Default | Purpose |
|---|---|---|
| `CTID` | `901` | Numeric container ID (Proxmox's internal ID — not the hostname) |
| `CT_HOSTNAME` | `baigan-MCP-LXC` | The container's name |
| `CT_USER` | `baigan` | Non-root login username to create inside the CT |
| `CT_PASSWORD` | `passwd` | Password for `CT_USER` (or for `root` if `CT_USER` is empty) |

> **Why `CT_HOSTNAME` and not `HOSTNAME`?** Bash auto-populates a variable
> named `HOSTNAME` with the local machine's real hostname at shell startup.
> If you write `HOSTNAME=baigan-MCP-LXC bash script.sh`, bash silently
> overwrites your value with the Proxmox node's own hostname before the
> script ever runs — that's why an earlier attempt at this ended up naming
> the CT after the Proxmox node instead of what was typed. `CT_HOSTNAME`
> avoids the collision.

`CT_HOSTNAME`, `CT_USER`, and `CT_PASSWORD` now default to `baigan-MCP-LXC` /
`baigan` / `passwd`, so running the script with no overrides at all already
sets these up:

```bash
bash 02-create-or-configure-lxc-901.sh
```

To use different values, override them the same way as before:

```bash
CT_HOSTNAME=baigan-MCP-LXC \
CT_USER=baigan \
CT_PASSWORD='use-a-strong-password-here' \
bash 02-create-or-configure-lxc-901.sh
```

> **Security note:** `passwd` is a weak, easily-guessable literal password.
> It's fine as a placeholder for a throwaway lab, but if this CT is
> reachable by anyone else on your network, override `CT_PASSWORD` with
> something stronger — e.g. `CT_PASSWORD="$(openssl rand -base64 18)"`
> (and save the generated value somewhere, since it won't be shown again).

This works whether CT 901 already exists (it renames it and adds the user in
place) or is being created fresh. You do **not** need to destroy and recreate
CT 901 just to rename it or add a user — see below.

### Stage 3 — Install Docker + MCP server (inside CT 901, as root)

First, copy the installer script from the Proxmox node into the container:

```bash
pct push 901 \
  03-install-docker-and-create-mcp-project.sh \
  /root/03-install-docker-and-create-mcp-project.sh \
  --perms 0700
```

Read the token you generated in Stage 1:

```bash
cat /root/proxmox-mcp-token.env
```

You have two ways to run the installer — pick one.

**Option 1 (simplest): enter the container as root from the Proxmox host.**
`pct enter` always gives you a root shell directly, so you can pass values
inline safely, no `sudo` involved:

```bash
pct enter 901

PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006 \
PROXMOX_TOKEN_ID='mcp-reader@pve!proxmox-mcp' \
PROXMOX_TOKEN_SECRET='PASTE_SECRET' \
PROXMOX_VERIFY_SSL=false \
bash /root/03-install-docker-and-create-mcp-project.sh
```

Type `exit` to leave the container shell once it finishes.

**Option 2: logged in via the Proxmox web console as the `baigan` user.**
`sudo` resets the environment by default, so plain `sudo ./script.sh` falls
back to interactive prompts — and the token secret prompt is masked, so a
typo there is invisible and silently produces a `401 Unauthorized` later.
Pass the values through explicitly with `sudo env` instead:

```bash
sudo env \
  PROXMOX_URL='https://PASTE_EXACT_NODE_IP_ADDRESS:8006' \
  PROXMOX_TOKEN_ID='mcp-reader@pve!proxmox-mcp' \
  PROXMOX_TOKEN_SECRET='PASTE_SECRET' \
  PROXMOX_VERIFY_SSL=false \
  /root/03-install-docker-and-create-mcp-project.sh
```

> **Tip:** always wrap the token ID in **single quotes**, never double quotes,
> when typing it directly at an interactive shell prompt. It contains a
> literal `!` (`mcp-reader@pve!proxmox-mcp`), and interactive bash treats `!`
> inside double quotes as history expansion — it will silently mangle the
> value and produce a confusing `401`/`No ticket` error. Single quotes fully
> protect against this.

Either way, this installs Docker Engine (official repo), Docker Compose +
Buildx, creates `/opt/proxmox-mcp` with `server.py`, `Dockerfile`,
`compose.yaml`, and a protected `.env`, then builds and starts the MCP
container listening on `http://CT901-IP:8000/mcp`.

### Stage 4 — Connect from your Mac

Same as Option A, Step 5–6 above:

```bash
bash 05-test-and-connect-from-mac.sh PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS
```

---

## Renaming CT 901 / adding a login user

You have two options — pick one.

### Option 1: In-place (fast, keeps Docker/MCP setup already installed)

```bash
CT_HOSTNAME=baigan-MCP-LXC \
CT_USER=baigan \
CT_PASSWORD='use-a-strong-password-here' \
bash 02-create-or-configure-lxc-901.sh
```

This renames the existing CT 901 and creates the `baigan` user with the
given password, without touching Docker or the MCP container already running
inside it.

### Option 2: Full rebuild from scratch

Only do this if you actually want a clean container (e.g. you suspect the CT
is in a bad state). This destroys CT 901 and everything inside it, including
the Docker install and MCP project — you'll need to redo Stage 3 afterward.

```bash
pct stop 901
pct destroy 901
```

Then recreate it with the new name/user, and reinstall Docker + the MCP
server:

```bash
# Stage 2 again, with the new name/user
CT_HOSTNAME=baigan-MCP-LXC \
CT_USER=baigan \
CT_PASSWORD='use-a-strong-password-here' \
bash 02-create-or-configure-lxc-901.sh

# Stage 3 again (see "Stage 3" above for the full command)
pct push 901 03-install-docker-and-create-mcp-project.sh \
  /root/03-install-docker-and-create-mcp-project.sh --perms 0700
pct enter 901
# ...then run 03-install-docker-and-create-mcp-project.sh as documented above
```

Or, simplest: just re-run the whole Option A master installer, since it
recreates CT 901 automatically if absent:

```bash
PROXMOX_URL=https://PASTE_EXACT_NODE_IP_ADDRESS:8006 \
STORAGE=local-lvm TEMPLATE_STORAGE=local BRIDGE=vmbr0 IP_CONFIG=ip=dhcp \
CT_HOSTNAME=baigan-MCP-LXC CT_USER=baigan CT_PASSWORD='use-a-strong-password-here' \
bash 04-run-all-from-proxmox-node.sh
```

**Note:** `CTID` stays `901` either way — that's Proxmox's internal numeric
ID, separate from the container's name (`CT_HOSTNAME`). You don't need to
change it to rename the container.

**Security note:** `passwd` as an actual password is weak and easy to guess.
Since this account can log into a container on your network, use a stronger
password, e.g. via `openssl rand -base64 18` to generate one.

## Verifying the deployment (all on the Proxmox node unless noted)

You should see CT 901 listed as `running` in the Proxmox web UI (Datacenter
→ your node → 901):

<p align="center">
  <img src="assets/proxmox-ui-screenshot.png" alt="Proxmox web UI showing CT 901 running" width="800">
</p>

```bash
# CT status
pct status 901                 # expect: status: running
pct config 901                 # check unprivileged: 1, features: keyctl=1,nesting=1, onboot: 1
pct exec 901 -- ip -4 -br address   # find CT's IP

# Docker inside CT 901
pct exec 901 -- docker version
pct exec 901 -- docker compose version
pct exec 901 -- docker ps            # expect container "proxmox-mcp" Up, 0.0.0.0:8000->8000/tcp
pct exec 901 -- docker logs --tail=100 proxmox-mcp
```

Test the Proxmox API directly from inside CT 901:

```bash
pct enter 901
cd /opt/proxmox-mcp
set -a; source .env; set +a

curl -k -H "Authorization: PVEAPIToken=${PROXMOX_TOKEN_ID}=${PROXMOX_TOKEN_SECRET}" \
  "${PROXMOX_URL}/api2/json/version"

curl -k -H "Authorization: PVEAPIToken=${PROXMOX_TOKEN_ID}=${PROXMOX_TOKEN_SECRET}" \
  "${PROXMOX_URL}/api2/json/cluster/resources"
```

---

## Cleanup / teardown

To remove everything these scripts create — CT 901 (and everything inside
it), the `mcp-reader@pve` Proxmox user and its API token, and the leftover
token file — run on the **Proxmox node**:

```bash
bash 06-cleanup-teardown.sh
```

It prints exactly what it's about to delete and asks for a typed `yes`
confirmation before touching anything (this is irreversible for CT 901 and
everything inside it — Docker, the MCP project, all of it).

Options:

| Variable | Default | Purpose |
|---|---|---|
| `CTID` | `901` | Which container to destroy |
| `KEEP_CT` | `0` | Set `1` to only remove the API user/token, leave CT 901 alone |
| `KEEP_USER` | `0` | Set `1` to only destroy CT 901, leave the Proxmox user/token alone |
| `FORCE` | `0` | Set `1` to skip the confirmation prompt (for scripting) |

Examples:

```bash
bash 06-cleanup-teardown.sh              # tear down everything, asks to confirm
FORCE=1 bash 06-cleanup-teardown.sh      # tear down everything, no prompt
KEEP_CT=1 bash 06-cleanup-teardown.sh    # only remove the API user/token
KEEP_USER=1 bash 06-cleanup-teardown.sh  # only destroy CT 901
```

After it finishes, one manual step remains on your **Mac** if you'd
registered the server with Claude Code:

```bash
claude mcp remove --scope user proxmox-lab
```

Once cleaned up, you can start completely fresh from Option A or Option B
above with no leftover state to conflict with a new run.

---

## Troubleshooting

**"Token ... already exists" when running Stage 1 / `04-run-all...` again**
(Proxmox node): expected — Proxmox only reveals a token's secret once, at
creation, so the script refuses to silently overwrite an existing token. If
you still have the original secret (`cat /root/proxmox-mcp-token.env`), you
don't need to do anything; the rest of the pipeline can reuse it. To force a
clean, guaranteed-correct token (recommended if you're troubleshooting auth
errors), rotate it and re-run:
```bash
pveum user token remove 'mcp-reader@pve' 'proxmox-mcp'
bash 04-run-all-from-proxmox-node.sh   # or just 01-create-proxmox-api-reader.sh
```

**"baigan is not in the sudoers file"** when running Stage 3 via `sudo`
inside the console: means CT 901 was created before sudo access was added to
`CT_USER`. Fix it in place from the Proxmox node — this is idempotent and
safe to run against an already-running CT:
```bash
bash 02-create-or-configure-lxc-901.sh
```
It grants `CT_USER` passwordless sudo via `/etc/sudoers.d/`, which applies
immediately (no logout/login needed).

**Probing `/mcp` returns `406 Not Acceptable` with a JSON-RPC error body
like `"Client must accept text/event-stream"`:** this is expected and
healthy, not a failure — `05-test-and-connect-from-mac.sh` already prints a
warning about this. It means the MCP server is up and responding correctly;
plain `curl`/browser requests don't send the streaming `Accept` header that
MCP's Streamable HTTP transport expects, but Claude Code's MCP client does.

**Docker fails with "operation not permitted"** (Proxmox node):
```bash
pct config 901 | grep features      # expect: features: keyctl=1,nesting=1
pct stop 901
pct set 901 --features nesting=1,keyctl=1
pct start 901
pct exec 901 -- systemctl restart docker
```

**Docker overlay filesystem fails** (inside/via CT 901):
```bash
pct exec 901 -- docker info | grep -i "Storage Driver"   # ideally overlay2
```
If `overlay2` doesn't work, fall back to `fuse-overlayfs`:
```bash
pct exec 901 -- apt-get update
pct exec 901 -- apt-get install -y fuse-overlayfs
pct exec 901 -- bash -c '
mkdir -p /etc/docker
cat >/etc/docker/daemon.json <<EOF
{ "storage-driver": "fuse-overlayfs" }
EOF
systemctl restart docker
'
```

**CT can reach the internet but not Proxmox** (Proxmox node):
```bash
pct exec 901 -- curl -k https://PASTE_EXACT_NODE_IP_ADDRESS:8006/api2/json/version
pct exec 901 -- bash -c 'timeout 5 bash -c "</dev/tcp/PASTE_EXACT_NODE_IP_ADDRESS/8006"'
```
Check Proxmox/datacenter/node/CT firewall rules, VLAN routing, and the IP in
`/opt/proxmox-mcp/.env`.

**Mac cannot access port 8000:**
```bash
nc -vz PASTE_EXACT_LXC_CONTAINER_IP_ADDRESS 8000                       # from the Mac
pct exec 901 -- ss -lntp | grep 8000         # from Proxmox node, expect LISTEN 0.0.0.0:8000
pct exec 901 -- docker port proxmox-mcp      # expect 8000/tcp -> 0.0.0.0:8000
```

**API returns 401 Unauthorized (or curl shows `401 No ticket`):**
```bash
grep PROXMOX_TOKEN_ID /opt/proxmox-mcp/.env
```
Must include both realm and token name: `mcp-reader@pve!proxmox-mcp`. If it
looks right but still fails, the most common causes are:
- **A typo in the token secret.** If it was entered at the masked
  `03-install-docker-and-create-mcp-project.sh` prompt (input isn't echoed
  back, so mistakes are invisible), re-run non-interactively instead — see
  Stage 3 above — or re-verify against `cat /root/proxmox-mcp-token.env` on
  the Proxmox node.
- **Bash history expansion mangling a manually-typed token.** If you're
  testing with `curl -H "Authorization: ...!proxmox-mcp..."` typed directly
  into an interactive terminal, double quotes do **not** protect a literal
  `!` from bash's history expansion — it gets silently stripped, breaking
  the header. Always use single quotes for values containing `!`:
  `curl -H 'Authorization: PVEAPIToken=mcp-reader@pve!proxmox-mcp=SECRET' ...`
- **A stale/rotated token.** If you deleted and recreated the token at any
  point, `/opt/proxmox-mcp/.env` inside CT 901 still has the old secret until
  you re-run Stage 3 with the new one.

**API returns 403 Permission check failed** (Proxmox node):
```bash
pveum user permissions mcp-reader@pve
pveum user token permissions mcp-reader@pve proxmox-mcp
pveum acl modify / --tokens 'mcp-reader@pve!proxmox-mcp' --roles PVEAuditor
```

---

## Security notes

- CT 901 is an **unprivileged** LXC — never made privileged, never given
  `lxc.apparmor.profile: unconfined`, no host device passthrough, no host
  networking.
- The Proxmox account and token are granted **PVEAuditor only** (read-only).
- The `.env` file holding the token secret is mode `600`.
- Do **not** expose TCP port 8000 directly to the public internet — this
  setup assumes private-LAN access only and has no MCP OAuth layer.
- After setup, delete the temporary token file on the Proxmox host:
  `rm -f /root/proxmox-mcp-token.env`. The live copy stays inside CT 901 at
  `/opt/proxmox-mcp/.env`.
- For stronger workload isolation than LXC gives you, consider a QEMU VM
  instead — see `proxmox-mcp.txt` for more background/rationale.
'''

output_dir = Path(__file__).resolve().parent
output_dir.mkdir(parents=True, exist_ok=True)

for filename, content in files.items():
        target = output_dir / filename
        target.write_text(content, encoding='utf-8')
        if filename.endswith('.sh'):
                target.chmod(0o755)

print(f"Created {len(files)} files in {output_dir}")
