<p align="center">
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
