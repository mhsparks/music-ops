"""LMS playlist integrity checks and library tag/ReplayGain audits."""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass

from music_ops.config import Settings


class AuditError(RuntimeError):
    """Raised when an audit check cannot complete."""


@dataclass(frozen=True)
class BrokenTrackRef:
    playlist: str
    missing_path: str


@dataclass(frozen=True)
class PlaylistAuditReport:
    playlists_checked: int
    tracks_checked: int
    skipped_uris: int
    broken: tuple[BrokenTrackRef, ...]


def parse_m3u_paths(content: str) -> list[str]:
    """Extract local filesystem paths from an #EXTM3U playlist, skipping comments and URIs."""
    paths: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.lstrip("\ufeff").strip()
        if not line or line.startswith("#") or "://" in line:
            continue
        paths.append(line)
    return paths


def build_playlist_audit_script(playlists_dir: str) -> str:
    """Build a BusyBox-compatible shell script to verify all .m3u local paths on the Pi."""
    q_dir = shlex.quote(playlists_dir)
    return (
        f"set -u; "
        f"test -d {q_dir} || {{ echo 'PLAYLISTS_DIR_MISSING' >&2; exit 2; }}; "
        f"PL_COUNT=0; TR_COUNT=0; URI_COUNT=0; "
        f"BOM=$(printf '\\357\\273\\277'); "
        f"CR=$(printf '\\r'); "
        f"for pl in {q_dir}/*.m3u; do "
        f'  [ -f "$pl" ] || continue; '
        f"  PL_COUNT=$((PL_COUNT + 1)); "
        f'  PL_NAME=$(basename "$pl"); '
        f'  while IFS= read -r line || [ -n "$line" ]; do '
        f'    line="${{line#$BOM}}"; '
        f'    line="${{line%$CR}}"; '
        f"    case \"$line\" in ''|'#'*) continue ;; "
        f'*"://"*) URI_COUNT=$((URI_COUNT + 1)); continue ;; esac; '
        f"    TR_COUNT=$((TR_COUNT + 1)); "
        f'    if [ ! -f "$line" ]; then '
        f'      printf \'MISSING\\t%s\\t%s\\n\' "$PL_NAME" "$line"; '
        f"    fi; "
        f'  done < "$pl"; '
        f"done; "
        f'printf \'SUMMARY\\t%d\\t%d\\t%d\\n\' "$PL_COUNT" "$TR_COUNT" "$URI_COUNT"'
    )


def parse_audit_output(stdout: str) -> PlaylistAuditReport:
    """Parse structured output from build_playlist_audit_script."""
    broken: list[BrokenTrackRef] = []
    playlists = 0
    tracks = 0
    skipped_uris = 0

    for line in stdout.splitlines():
        if line.startswith("MISSING\t"):
            parts = line.split("\t", 2)
            if len(parts) == 3:
                broken.append(BrokenTrackRef(playlist=parts[1], missing_path=parts[2]))
        elif line.startswith("SUMMARY\t"):
            parts = line.split("\t")
            if len(parts) >= 3 and parts[1].isdigit() and parts[2].isdigit():
                playlists = int(parts[1])
                tracks = int(parts[2])
            if len(parts) >= 4 and parts[3].isdigit():
                skipped_uris = int(parts[3])

    return PlaylistAuditReport(
        playlists_checked=playlists,
        tracks_checked=tracks,
        skipped_uris=skipped_uris,
        broken=tuple(broken),
    )


def audit_pi_playlists(settings: Settings) -> PlaylistAuditReport:
    """Verify every track path referenced in /mnt/lms/playlists/*.m3u exists on the Pi."""
    script = build_playlist_audit_script(settings.pi_playlists_dir)
    proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            settings.pi_ssh_host,
            script,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = proc.stderr.strip() or f"SSH exit {proc.returncode}"
        raise AuditError(f"Playlist audit failed on {settings.pi_ssh_host}: {err}")
    return parse_audit_output(proc.stdout)
