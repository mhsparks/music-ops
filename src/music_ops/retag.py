"""Playlist-safe in-place re-tagging for existing albums on the Raspberry Pi.

Workflow:
  1. Pull target album folder from Pi over SSH/rsync into a temp directory.
  2. Snapshot exact relative file paths BEFORE any edit.
  3. Apply tag edits (mutagen) and/or ReplayGain (rsgain) and/or interactive shell.
  4. Assert relative file paths are 100% identical (zero renames, additions, or deletes).
  5. Push updated files back with `rsync --existing` so LMS playlists can never break.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import mutagen

from music_ops.config import Settings
from music_ops.ingest import AUDIO_EXTENSIONS


class PathInvariantError(RuntimeError):
    """Raised if an in-place edit renamed, added, or removed any file."""


class RetagError(RuntimeError):
    """Raised when pulling, editing, or pushing an album fails."""


@dataclass(frozen=True)
class TagEdits:
    genre: str | None = None
    artist: str | None = None
    albumartist: str | None = None
    album: str | None = None
    year: str | None = None

    @property
    def is_empty(self) -> bool:
        return not any((self.genre, self.artist, self.albumartist, self.album, self.year))


def normalize_album_relpath(raw: str, pi_music_dir: str) -> str:
    """Normalize an album path to a safe relative POSIX path beneath PI_MUSIC_DIR."""
    cleaned = raw.strip()
    prefix = pi_music_dir.rstrip("/") + "/"
    if cleaned.startswith(prefix):
        cleaned = cleaned[len(prefix) :]
    cleaned = cleaned.strip("/")
    if not cleaned:
        raise ValueError("Album path cannot be empty (refusing to pull the entire music root).")
    parts = Path(cleaned).parts
    if ".." in parts or Path(cleaned).is_absolute():
        raise ValueError(f"Unsafe album path: {raw!r}")
    return Path(*parts).as_posix()


def snapshot_relative_paths(root: Path) -> tuple[str, ...]:
    """Return a sorted tuple of every file's POSIX path relative to root."""
    return tuple(sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()))


def assert_paths_unchanged(before: tuple[str, ...], after: tuple[str, ...]) -> None:
    """Abort if any file was added, removed, or renamed during editing."""
    if before == after:
        return
    before_set = set(before)
    after_set = set(after)
    removed = sorted(before_set - after_set)
    added = sorted(after_set - before_set)
    parts: list[str] = ["Refusing to push — album file paths changed (LMS playlist protection):"]
    if removed:
        parts.append(f"  Removed/renamed away: {', '.join(removed)}")
    if added:
        parts.append(f"  Added/renamed to:     {', '.join(added)}")
    raise PathInvariantError("\n".join(parts))


def apply_tag_edits(album_dir: Path, edits: TagEdits) -> int:
    """Apply tag updates across all audio tracks in album_dir using mutagen easy mode."""
    if edits.is_empty:
        return 0

    field_map = {
        "genre": edits.genre,
        "artist": edits.artist,
        "albumartist": edits.albumartist,
        "album": edits.album,
        "date": edits.year,
    }
    updates = {k: v for k, v in field_map.items() if v is not None}
    updated_count = 0

    for track in sorted(album_dir.rglob("*")):
        if not track.is_file() or track.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        audio = mutagen.File(track, easy=True)
        if audio is None:
            continue
        if audio.tags is None:
            audio.add_tags()
        for key, value in updates.items():
            audio[key] = [value]
        audio.save()
        updated_count += 1

    return updated_count


def run_replaygain(album_dir: Path, *, skip_existing: bool = False) -> int:
    """Scan and write ReplayGain tags in place using rsgain across FLAC/MP3/etc."""
    if shutil.which("rsgain") is None:
        raise RetagError("`rsgain` is not installed. Run scripts/bootstrap-laptop.sh first.")
    cmd = ["rsgain", "easy", "-m", "4"]
    if skip_existing:
        cmd.append("-S")
    cmd.append(str(album_dir))
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def build_pull_command(settings: Settings, album_relpath: str, local_dir: Path) -> list[str]:
    """Build rsync command to pull a single album directory from the Pi."""
    remote = f"{settings.pi_ssh_host}:{settings.pi_music_dir.rstrip('/')}/{album_relpath}/"
    return ["rsync", "-avh", "--progress", remote, f"{local_dir}/"]


def build_retag_push_command(
    settings: Settings,
    local_dir: Path,
    album_relpath: str,
    *,
    dry_run: bool = False,
) -> list[str]:
    """Build an in-place-only rsync push command (`--existing`, NEVER `--delete`)."""
    cmd = [
        "rsync",
        "-avh",
        "--existing",
        "--progress",
        "--no-perms",
        "--no-owner",
        "--no-group",
    ]
    if dry_run:
        cmd.extend(["-n", "--itemize-changes"])
    remote = f"{settings.pi_ssh_host}:{settings.pi_music_dir.rstrip('/')}/{album_relpath}/"
    cmd.extend([f"{local_dir}/", remote])
    return cmd


def pull_album(settings: Settings, album_relpath: str, local_dir: Path) -> None:
    """Pull target album directory from the Pi into local_dir."""
    local_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_pull_command(settings, album_relpath, local_dir)
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise RetagError(f"Failed pulling {album_relpath!r} from {settings.pi_ssh_host}.")


def push_retagged_album(
    settings: Settings,
    local_dir: Path,
    album_relpath: str,
    *,
    dry_run: bool = False,
) -> None:
    """Push modified album files back in place using `rsync --existing`."""
    cmd = build_retag_push_command(settings, local_dir, album_relpath, dry_run=dry_run)
    proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        raise RetagError(f"Failed pushing updated tags for {album_relpath!r}.")


def launch_edit_shell(local_dir: Path) -> int:
    """Open an interactive shell inside local_dir for manual tag inspection/editing."""
    shell = os.environ.get("SHELL", "/bin/bash")
    proc = subprocess.run([shell], cwd=local_dir, check=False)
    return proc.returncode
