"""Environment, config, Raspberry Pi, and LMS health checks."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from music_ops.config import Settings, file_is_owner_only, resolve_executable
from music_ops.lms import LmsClient, LmsError
from music_ops.rip import is_whipper_calibrated


@dataclass(frozen=True)
class CheckResult:
    category: str
    name: str
    status: str  # "ok", "warn", "fail", "info"
    detail: str


REQUIRED_TOOLS: list[tuple[str, str]] = [
    ("uv", "Python package/project manager"),
    ("git", "Version control"),
    ("rsync", "SSH file transfer to Pi"),
    ("ssh", "Remote access to Pi"),
    ("ffmpeg", "Audio decoding / beets ReplayGain backend"),
    ("beet", "beets music tagger"),
]

OPTIONAL_TOOLS: list[tuple[str, str]] = [
    ("whipper", "AccurateRip CD ripper (recommended)"),
    ("abcde", "Fallback CD ripper"),
    ("rsgain", "Fast cross-format ReplayGain scanner"),
    ("metaflac", "FLAC tag utility"),
    ("sshfs", "On-demand userspace Pi mount"),
    ("rclone", "Local rclone fallback / OAuth helper"),
    ("cdparanoia", "CD audio extraction backend"),
]


def _count_subdirs(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(1 for entry in path.iterdir() if entry.is_dir())


def _check_gitignored(repo_root: Path, rel_path: str) -> bool | None:
    if not (repo_root / ".git").exists():
        return None
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "check-ignore", "-q", rel_path],
        check=False,
        capture_output=True,
    )
    return proc.returncode == 0


def run_doctor(settings: Settings, *, skip_network: bool = False) -> list[CheckResult]:
    """Run all local and (optionally) Pi/LMS diagnostics."""
    results: list[CheckResult] = []

    # 1. Laptop tools
    for binary, purpose in REQUIRED_TOOLS:
        found = resolve_executable(binary)
        if found:
            results.append(CheckResult("Laptop Tools", binary, "ok", found))
        else:
            results.append(CheckResult("Laptop Tools", binary, "fail", f"Missing ({purpose})"))

    for binary, purpose in OPTIONAL_TOOLS:
        found = resolve_executable(binary)
        if found:
            results.append(CheckResult("Laptop Tools", binary, "ok", found))
        else:
            results.append(
                CheckResult("Laptop Tools", binary, "warn", f"Not installed ({purpose})")
            )

    # 2. Secrets & Configs
    if settings.env_file and settings.env_file.is_file():
        ignored = _check_gitignored(settings.repo_root, ".env")
        if ignored is False:
            results.append(CheckResult("Config", ".env", "fail", "Present but NOT gitignored!"))
        else:
            results.append(CheckResult("Config", ".env", "ok", str(settings.env_file)))
    else:
        results.append(
            CheckResult(
                "Config",
                ".env",
                "warn",
                "Missing — copy .env.example to .env and fill in LASTFM_API_KEY",
            )
        )

    if settings.lastfm_api_key:
        results.append(CheckResult("Config", "LASTFM_API_KEY", "ok", "Configured"))
    else:
        results.append(
            CheckResult("Config", "LASTFM_API_KEY", "warn", "Blank (needed for lastgenre)")
        )

    if settings.beets_config_path.is_file():
        if file_is_owner_only(settings.beets_config_path):
            results.append(
                CheckResult("Config", "beets config", "ok", f"{settings.beets_config_path} (600)")
            )
        else:
            results.append(
                CheckResult(
                    "Config",
                    "beets config",
                    "warn",
                    (
                        f"{settings.beets_config_path} is readable by group/others "
                        "— re-run `music setup`"
                    ),
                )
            )
    else:
        results.append(
            CheckResult("Config", "beets config", "warn", "Not rendered yet — run `music setup`")
        )

    if settings.beets_genres_path.is_file():
        count = sum(
            1
            for line in settings.beets_genres_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        )
        results.append(
            CheckResult("Config", "genres.txt", "ok", f"{count} canonical genres installed")
        )
    else:
        results.append(
            CheckResult("Config", "genres.txt", "warn", "Not installed yet — run `music setup`")
        )

    if settings.whipper_config_path.is_file():
        if is_whipper_calibrated(settings):
            results.append(
                CheckResult("Config", "whipper config", "ok", "Installed & drive offset calibrated")
            )
        else:
            results.append(
                CheckResult(
                    "Config",
                    "whipper config",
                    "info",
                    "Installed (run `music rip --calibrate` when CD drive is attached)",
                )
            )
    else:
        results.append(
            CheckResult("Config", "whipper config", "warn", "Not installed yet — run `music setup`")
        )

    # 3. Staging directories & hardware
    for label, path in (
        ("inbox dir", settings.local_inbox_dir),
        ("staged dir", settings.local_staged_dir),
    ):
        if path.is_dir():
            items = _count_subdirs(path)
            results.append(CheckResult("Staging", label, "ok", f"{path} ({items} folders)"))
        else:
            results.append(
                CheckResult("Staging", label, "warn", f"{path} missing — run `music setup`")
            )

    drives = sorted(Path("/dev").glob("sr[0-9]*"))
    if drives:
        drive_list = ", ".join(str(d) for d in drives)
        results.append(CheckResult("Hardware", "Optical drive", "ok", drive_list))
    else:
        results.append(
            CheckResult("Hardware", "Optical drive", "info", "No /dev/sr* drive attached")
        )

    if skip_network:
        results.append(CheckResult("Pi / LMS", "Network checks", "info", "Skipped (--offline)"))
        return results

    # 4. Raspberry Pi SSH check
    ssh_cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=5",
        settings.pi_ssh_host,
        (
            f"df -h {settings.pi_lms_root} | tail -n 1; "
            f"echo '---'; which rsync || echo MISSING_RSYNC; "
            f"echo '---'; which rclone || test -x {settings.pi_lms_root}/tools/rclone/rclone "
            f"&& echo FOUND_RCLONE || echo MISSING_RCLONE"
        ),
    ]
    proc = subprocess.run(ssh_cmd, check=False, capture_output=True, text=True)
    if proc.returncode == 0:
        parts = [p.strip() for p in proc.stdout.split("---")]
        disk_line = parts[0] if len(parts) > 0 else "connected"
        rsync_info = parts[1] if len(parts) > 1 else ""
        rclone_info = parts[2] if len(parts) > 2 else ""

        results.append(
            CheckResult("Pi (SSH)", settings.pi_ssh_host, "ok", f"Connected ({disk_line})")
        )
        if "MISSING_RSYNC" in rsync_info:
            results.append(
                CheckResult(
                    "Pi (SSH)", "Pi rsync", "warn", "Not installed yet — run scripts/setup-pi.sh"
                )
            )
        else:
            results.append(CheckResult("Pi (SSH)", "Pi rsync", "ok", rsync_info))

        if "MISSING_RCLONE" in rclone_info:
            results.append(
                CheckResult(
                    "Pi (SSH)", "Pi rclone", "info", "Not deployed yet — run scripts/setup-pi.sh"
                )
            )
        else:
            results.append(CheckResult("Pi (SSH)", "Pi rclone", "ok", "Available"))
    else:
        err = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "Connection failed"
        results.append(CheckResult("Pi (SSH)", settings.pi_ssh_host, "fail", err))

    # 5. Lyrion Music Server API check
    lms = LmsClient(settings.lms_url)
    try:
        status = lms.server_status()
        playlists = lms.playlist_count()
        results.append(
            CheckResult(
                "LMS API",
                settings.lms_url,
                "ok",
                (
                    f"v{status.version} — {status.songs:,} tracks, {status.albums:,} albums, "
                    f"{status.genres} genres, {playlists} playlists"
                ),
            )
        )
    except LmsError as exc:
        results.append(CheckResult("LMS API", settings.lms_url, "fail", str(exc)))

    return results
