"""On-demand userspace sshfs mount/unmount helpers for /mnt/lms (no sudo)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from music_ops.config import Settings


class MountError(RuntimeError):
    """Raised when mounting or unmounting via sshfs fails."""


def is_mounted(mount_point: Path) -> bool:
    """Return True if mount_point appears in /proc/mounts."""
    resolved = str(mount_point.resolve())
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8")
    except OSError:
        return False
    return any(line.split(" ")[1] == resolved for line in mounts.splitlines() if " " in line)


def build_sshfs_command(settings: Settings, *, read_only: bool = False) -> list[str]:
    """Build the userspace sshfs mount command."""
    options = ["reconnect", "ServerAliveInterval=15", "ServerAliveCountMax=3"]
    if read_only:
        options.append("ro")
    remote = f"{settings.pi_ssh_host}:{settings.pi_lms_root}"
    return ["sshfs", remote, str(settings.mount_point), "-o", ",".join(options)]


def mount_pi(settings: Settings, *, read_only: bool = False) -> bool:
    """Mount PI_LMS_ROOT at MOUNT_POINT using sshfs. Returns False if already mounted."""
    if is_mounted(settings.mount_point):
        return False
    if shutil.which("sshfs") is None:
        raise MountError("`sshfs` is not installed. Run scripts/bootstrap-laptop.sh first.")

    settings.mount_point.mkdir(parents=True, exist_ok=True)
    cmd = build_sshfs_command(settings, read_only=read_only)
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        err = proc.stderr.strip() or f"sshfs exited with code {proc.returncode}"
        raise MountError(f"Failed mounting {settings.pi_ssh_host}:{settings.pi_lms_root}: {err}")
    return True


def build_unmount_command(
    mount_point: Path,
    *,
    unmount_bin: str = "fusermount3",
    lazy: bool = False,
) -> list[str]:
    """Build the userspace fusermount unmount command."""
    flag = "-uz" if lazy else "-u"
    return [unmount_bin, flag, str(mount_point)]


def unmount_pi(settings: Settings, *, lazy: bool = False) -> bool:
    """Unmount MOUNT_POINT using fusermount3/fusermount. Returns False if not mounted."""
    if not is_mounted(settings.mount_point):
        return False
    unmount_bin = shutil.which("fusermount3") or shutil.which("fusermount")
    if unmount_bin is None:
        raise MountError("Neither `fusermount3` nor `fusermount` is installed.")

    cmd = build_unmount_command(settings.mount_point, unmount_bin=unmount_bin, lazy=lazy)
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        err = proc.stderr.strip() or f"{unmount_bin} exited with code {proc.returncode}"
        msg = f"Failed unmounting {settings.mount_point}: {err}"
        if not lazy and "busy" in err.lower():
            msg += (
                f"\nHint: run `fuser -vm {settings.mount_point}` to see what is holding it "
                "open, or retry with `music umount --lazy`."
            )
        raise MountError(msg)
    return True
