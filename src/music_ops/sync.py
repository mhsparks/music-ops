"""Safe, strictly additive SSH/rsync push from laptop staging to Raspberry Pi."""

from __future__ import annotations

import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from music_ops.config import Settings, resolve_executable
from music_ops.ingest import AUDIO_EXTENSIONS

MIN_EXPECTED_PI_ENTRIES = 10


class SyncError(RuntimeError):
    """Raised when a Pi pre-flight guard or rsync transfer fails."""


@dataclass(frozen=True)
class PushPlan:
    staged_root: Path
    albums: tuple[Path, ...]  # Relative to staged_root (e.g. Artist/Album)
    collisions: tuple[Path, ...]


def discover_staged_albums(staged_root: Path, target: Path | None = None) -> list[Path]:
    """Return sorted album paths relative to staged_root containing audio files."""
    if not staged_root.is_dir():
        return []
    search_root = target.resolve() if target else staged_root.resolve()
    staged_resolved = staged_root.resolve()
    if search_root != staged_resolved and staged_resolved not in search_root.parents:
        raise ValueError(f"Target {search_root} must be inside staged directory {staged_resolved}.")
    if not search_root.exists():
        return []

    album_dirs: set[Path] = set()
    for path in search_root.rglob("*"):
        if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS:
            album_dirs.add(path.parent.relative_to(staged_resolved))
    return sorted(album_dirs)


def build_pi_mount_check_script(
    pi_lms_root: str,
    pi_music_dir: str,
    *,
    min_entries: int = MIN_EXPECTED_PI_ENTRIES,
) -> str:
    """Return a POSIX/BusyBox shell script verifying /mnt/lms is mounted and populated."""
    q_root = shlex.quote(pi_lms_root)
    q_music = shlex.quote(pi_music_dir)
    return (
        f"grep -qs ' {pi_lms_root} ' /proc/mounts || "
        f"{{ echo 'MOUNT_MISSING:{pi_lms_root}' >&2; exit 2; }}; "
        f"test -d {q_music} || {{ echo 'DIR_MISSING:{pi_music_dir}' >&2; exit 3; }}; "
        f"COUNT=$(ls -1 {q_music} | wc -l); "
        f'test "$COUNT" -ge {min_entries} || '
        f'{{ echo "TOO_FEW_ENTRIES:$COUNT" >&2; exit 4; }}; '
        f'echo "OK:$COUNT:{q_root}"'
    )


def verify_pi_music_mount(settings: Settings, *, min_entries: int = MIN_EXPECTED_PI_ENTRIES) -> int:
    """Verify over SSH that the Pi USB SSD is mounted and contains the music library."""
    script = build_pi_mount_check_script(
        settings.pi_lms_root, settings.pi_music_dir, min_entries=min_entries
    )
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            settings.pi_ssh_host,
            script,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
        raise SyncError(f"Pi mount sanity check failed on {settings.pi_ssh_host}: {detail}")

    out = proc.stdout.strip()
    if out.startswith("OK:"):
        parts = out.split(":")
        if len(parts) >= 2 and parts[1].isdigit():
            return int(parts[1])
    return min_entries


def find_pi_collisions(settings: Settings, relpaths: list[Path]) -> list[Path]:
    """Return the subset of album relative paths that already exist under PI_MUSIC_DIR."""
    if not relpaths:
        return []

    checks = []
    for rel in relpaths:
        rel_posix = rel.as_posix()
        remote_path = f"{settings.pi_music_dir.rstrip('/')}/{rel_posix}"
        checks.append(
            f"if [ -e {shlex.quote(remote_path)} ]; then "
            f"printf '%s\\n' {shlex.quote(rel_posix)}; fi"
        )
    remote_script = "; ".join(checks)

    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            settings.pi_ssh_host,
            remote_script,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip() or f"SSH exit {proc.returncode}"
        raise SyncError(f"Failed checking destination collisions on {settings.pi_ssh_host}: {err}")

    existing = {line.strip() for line in proc.stdout.splitlines() if line.strip()}
    return [rel for rel in relpaths if rel.as_posix() in existing]


def build_push_rsync_command(
    settings: Settings,
    relpaths: list[Path],
    *,
    dry_run: bool = False,
) -> list[str]:
    """Build a strictly additive rsync-over-SSH command (NEVER passes --delete).

    Must be executed with cwd=settings.local_staged_dir so `--relative` mirrors
    exact `Artist/Album/...` trees into `PI_MUSIC_DIR`.
    """
    if not relpaths:
        raise ValueError("Cannot build rsync command with an empty album list.")

    cmd = [
        "rsync",
        "-avh",
        "--relative",
        "--progress",
        "--chmod=F644,D755",
        "--exclude=.venv",
        "--exclude=.DS_Store",
    ]
    if dry_run:
        cmd.extend(["-n", "--itemize-changes"])

    for rel in relpaths:
        cmd.append(f"./{rel.as_posix()}")

    dest = f"{settings.pi_ssh_host}:{settings.pi_music_dir.rstrip('/')}/"
    cmd.append(dest)
    return cmd


def run_push_rsync(
    settings: Settings,
    relpaths: list[Path],
    *,
    dry_run: bool = False,
) -> int:
    """Execute the additive rsync push with cwd=settings.local_staged_dir."""
    if shutil.which("rsync") is None:
        raise SyncError("`rsync` is not installed on this laptop.")
    cmd = build_push_rsync_command(settings, relpaths, dry_run=dry_run)
    proc = subprocess.run(cmd, cwd=settings.local_staged_dir, check=False)
    return proc.returncode


def build_beets_prune_command(album_dir: Path, *, beet_bin: str = "beet") -> list[str]:
    """Build a `beet remove` command that drops only DB records (NEVER passes -d/--delete)."""
    return [beet_bin, "remove", "-f", "-a", f"path:{album_dir.resolve()}"]


def prune_beets_staging_entries(staged_root: Path, relpaths: list[Path]) -> int:
    """Drop pushed albums from the laptop staging beets DB without deleting files."""
    beet_bin = resolve_executable("beet")
    if beet_bin is None:
        return 0
    staged_resolved = staged_root.resolve()
    pruned = 0
    for rel in relpaths:
        album_dir = (staged_resolved / rel).resolve()
        if staged_resolved not in album_dir.parents:
            continue
        cmd = build_beets_prune_command(album_dir, beet_bin=beet_bin)
        proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
        if proc.returncode == 0:
            pruned += 1
    return pruned


def cleanup_staged_albums(staged_root: Path, relpaths: list[Path]) -> list[Path]:
    """Remove pushed album folders from staged_root and prune empty artist parents."""
    removed: list[Path] = []
    staged_resolved = staged_root.resolve()

    for rel in relpaths:
        album_dir = (staged_resolved / rel).resolve()
        if staged_resolved not in album_dir.parents or not album_dir.exists():
            continue
        shutil.rmtree(album_dir)
        removed.append(rel)

        # Prune now-empty parent directories up to (but never including) staged_root.
        parent = album_dir.parent
        while parent != staged_resolved and parent.is_dir():
            if any(parent.iterdir()):
                break
            parent.rmdir()
            parent = parent.parent

    return removed
