#!/usr/bin/env bash
set -euo pipefail

# Bootstrap a clean Fedora Workstation laptop for music-ops.

echo "==> Installing system dependencies via dnf..."
sudo dnf install -y \
    uv \
    just \
    whipper \
    abcde \
    rsgain \
    flac \
    fuse-sshfs \
    cdparanoia \
    cdrdao \
    sox \
    rclone

echo "==> Creating local staging directories..."
mkdir -p "${HOME}/Music/inbox" "${HOME}/Music/staged"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "==> Syncing Python environment and installing global 'music' CLI with uv..."
cd "${REPO_ROOT}"
uv sync
uv tool install --editable "${REPO_ROOT}"

if [[ ! -f "${REPO_ROOT}/.env" ]]; then
    cp "${REPO_ROOT}/.env.example" "${REPO_ROOT}/.env"
    echo "==> Created .env from .env.example — fill in your API keys before running 'music setup'."
fi

echo "==> Done! Next steps:"
echo "    1. Edit ${REPO_ROOT}/.env (at minimum LASTFM_API_KEY)"
echo "    2. Run: music setup"
echo "    3. Run: music doctor"
