#!/usr/bin/env bash
# install-docker-rhel.sh
# Installs Docker Engine + Compose v2 (plugin) on RHEL 10.
# Also creates a "docker-compose" -> "docker compose" wrapper for compatibility.
set -euo pipefail

RED=$'\e[31m'; GRN=$'\e[32m'; YLW=$'\e[33m'; BLU=$'\e[34m'; RST=$'\e[0m'
log() { echo "${BLU}[*]${RST} $*"; }
ok()  { echo "${GRN}[✓]${RST} $*"; }
warn(){ echo "${YLW}[!]${RST} $*"; }
die() { echo "${RED}[x]${RST} $*"; exit 1; }

# "Real" user who invoked sudo (or current user if already root)
TARGET_USER="${SUDO_USER:-$USER}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"

[[ -f /etc/os-release ]] || die "Unrecognized system (missing /etc/os-release)."
. /etc/os-release
[[ "${ID:-}" == "rhel" && "${VERSION_ID%%.*}" == "10" ]] || die "This installer requires Red Hat Enterprise Linux 10 (detected: ${PRETTY_NAME:-${ID:-unknown}})."

log "Installing RHEL prerequisites…"
sudo dnf -y install dnf-plugins-core ca-certificates curl python3 jq util-linux cronie bind-utils

log "Configuring the official Docker RHEL repository…"
sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo

log "Installing Docker Engine + Buildx + Compose v2 plugin…"
sudo dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Make sure Docker service is active (if installed from repo)
if systemctl list-unit-files | grep -q docker.service; then
  log "Enabling and starting Docker daemon…"
  sudo systemctl enable --now docker || warn "Unable to start Docker now (continuing anyway)."
fi

# Add user to docker group (no sudo needed to use docker)
if getent group docker >/dev/null 2>&1; then
  log "Adding ${TARGET_USER} to docker group…"
  sudo usermod -aG docker "$TARGET_USER" || warn "Could not add ${TARGET_USER} to docker group."
else
  log "Creating docker group and adding ${TARGET_USER}…"
  sudo groupadd -f docker
  sudo usermod -aG docker "$TARGET_USER" || warn "Could not add ${TARGET_USER} to docker group."
fi

# Compat wrapper: docker-compose -> docker compose
log "Creating compatible 'docker-compose' wrapper to use Compose v2…"
LOCAL_BIN="${TARGET_HOME}/.local/bin"
sudo -u "$TARGET_USER" mkdir -p "$LOCAL_BIN"
cat <<'WRAP' | sudo -u "$TARGET_USER" tee "${LOCAL_BIN}/docker-compose" >/dev/null
#!/usr/bin/env bash
# Compat wrapper: redirects docker-compose to docker compose
exec docker compose "$@"
WRAP
sudo -u "$TARGET_USER" chmod +x "${LOCAL_BIN}/docker-compose"
ok "Created ${LOCAL_BIN}/docker-compose"

# Ensure ~/.local/bin is in PATH for the user
BASHRC="${TARGET_HOME}/.bashrc"
if ! sudo -u "$TARGET_USER" grep -q 'export PATH="$HOME/.local/bin:$PATH"' "$BASHRC" 2>/dev/null; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' | sudo -u "$TARGET_USER" tee -a "$BASHRC" >/dev/null
  ok "Added ~/.local/bin to PATH in ${BASHRC}"
fi

# Final test
echo
log "Checks:"
if command -v docker >/dev/null 2>&1; then
  docker --version || warn "docker --version returned error (maybe need to re-login for permissions)."
else
  warn "'docker' command not in PATH. Close and reopen session, or run: 'newgrp docker'."
fi

if docker compose version >/dev/null 2>&1; then
  ok "docker compose works: $(docker compose version | head -n1)"
else
  warn "docker compose not yet available in current PATH (reopen session or add PATH)."
fi

if "${LOCAL_BIN}/docker-compose" version >/dev/null 2>&1; then
  ok "docker-compose (wrapper) works: $(${LOCAL_BIN}/docker-compose version | head -n1)"
else
  warn "docker-compose (wrapper) not in current PATH; will be found after logout/login."
fi

echo
ok "Installation completed."
warn "You may need to ${YLW}close and reopen your session${RST} (or run 'newgrp docker') to use Docker without sudo."
