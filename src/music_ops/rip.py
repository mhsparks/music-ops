"""CD ripping helpers wrapping whipper (AccurateRip) and abcde (fallback)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from music_ops.config import Settings

SUPPORTED_RIPPERS = ("whipper", "abcde")
_DRIVE_SECTION_RE = re.compile(r"(?m)^\[drive:")


def detect_optical_drives() -> list[Path]:
    """Return attached Linux optical drive block devices (/dev/sr*)."""
    return sorted(Path("/dev").glob("sr[0-9]*"))


def is_whipper_calibrated(settings: Settings) -> bool:
    """Check whether whipper.conf already contains an uncommented [drive:...] section."""
    if not settings.whipper_config_path.is_file():
        return False
    return bool(_DRIVE_SECTION_RE.search(settings.whipper_config_path.read_text(encoding="utf-8")))


def build_rip_command(
    settings: Settings,
    *,
    ripper: str | None = None,
    device: str | None = None,
) -> list[str]:
    """Build the subprocess argv for ripping an audio CD into LOCAL_INBOX_DIR."""
    chosen = (ripper or settings.default_ripper).lower()
    if chosen not in SUPPORTED_RIPPERS:
        raise ValueError(
            f"Unsupported ripper {chosen!r}; expected one of {', '.join(SUPPORTED_RIPPERS)}."
        )

    if chosen == "whipper":
        cmd = [
            "whipper",
            "cd",
            "rip",
            "--output-directory",
            str(settings.local_inbox_dir),
        ]
        if device:
            cmd.extend(["--device", device])
        return cmd

    cmd = ["abcde", "-c", str(settings.abcde_config_path)]
    if device:
        cmd.extend(["-d", device])
    return cmd


def build_calibrate_commands(device: str | None = None) -> list[list[str]]:
    """Return the one-time whipper drive analysis & read-offset commands."""
    analyze = ["whipper", "drive", "analyze"]
    offset = ["whipper", "offset", "find"]
    if device:
        analyze.extend(["--device", device])
        offset.extend(["--device", device])
    return [analyze, offset]


def run_interactive(cmd: list[str]) -> int:
    """Execute a CLI tool interactively, ensuring its binary exists first."""
    if shutil.which(cmd[0]) is None:
        raise FileNotFoundError(
            f"Required binary {cmd[0]!r} is not installed. Run scripts/bootstrap-laptop.sh first."
        )
    proc = subprocess.run(cmd, check=False)
    return proc.returncode
