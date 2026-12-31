#!/usr/bin/env bash
set -euo pipefail

# Provision persistent rsync.tcz and static rclone binary on piCorePlayer 11 (64-bit).
# Usage: ./scripts/setup-pi.sh [pi_ssh_host] [pi_lms_root]

PI_HOST="${1:-piCoreLMS}"
PI_LMS_ROOT="${2:-/mnt/lms}"

echo "==> Checking SSH connectivity to ${PI_HOST}..."
ssh -o BatchMode=yes -o ConnectTimeout=5 "${PI_HOST}" 'uname -a'

echo "==> Ensuring rsync.tcz is installed persistently..."
ssh "${PI_HOST}" 'command -v rsync >/dev/null 2>&1 || tce-load -wi rsync; rsync --version | head -n 1'

echo "==> Deploying arch-matched static rclone binary to ${PI_LMS_ROOT}/tools/rclone/..."
ssh "${PI_HOST}" "
set -e
if ! grep -qs ' ${PI_LMS_ROOT} ' /proc/mounts; then
    echo 'ERROR: ${PI_LMS_ROOT} is not mounted!' >&2
    exit 1
fi

ARCH=\$(uname -m)
case \"\${ARCH}\" in
    aarch64) RCLONE_ARCH='linux-arm64' ;;
    armv7l)  RCLONE_ARCH='linux-arm-v7' ;;
    x86_64)  RCLONE_ARCH='linux-amd64' ;;
    *) echo \"Unsupported Pi architecture: \${ARCH}\" >&2; exit 1 ;;
esac

TOOLS_DIR='${PI_LMS_ROOT}/tools/rclone'
mkdir -p \"\${TOOLS_DIR}\"

if [ -x \"\${TOOLS_DIR}/rclone\" ]; then
    echo \"rclone already installed at \${TOOLS_DIR}/rclone:\"
    \"\${TOOLS_DIR}/rclone\" version | head -n 1
else
    TMPDIR=\$(mktemp -d)
    trap 'rm -rf \"\${TMPDIR}\"' EXIT
    URL=\"https://downloads.rclone.org/rclone-current-\${RCLONE_ARCH}.zip\"
    echo \"Downloading \${URL}...\"
    curl -fLsS \"\${URL}\" -o \"\${TMPDIR}/rclone.zip\"
    unzip -q -o \"\${TMPDIR}/rclone.zip\" -d \"\${TMPDIR}\"
    BIN=\$(find \"\${TMPDIR}\" -maxdepth 2 -type f -name rclone | head -n 1)
    cp \"\${BIN}\" \"\${TOOLS_DIR}/rclone\"
    chmod 755 \"\${TOOLS_DIR}/rclone\"
    \"\${TOOLS_DIR}/rclone\" version | head -n 1
fi

mkdir -p /home/tc/.config/rclone
pcp bu
"

echo "==> Pi setup complete! Next: fill in RCLONE_GDRIVE_* in .env and run 'uv run music setup --pi'."
