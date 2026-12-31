"""LMS playlist integrity checks and library tag/ReplayGain audits."""

from __future__ import annotations

import re
import shlex
import subprocess
import unicodedata
import urllib.parse
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from music_ops.config import Settings
from music_ops.lms import LmsClient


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


@dataclass(frozen=True)
class LmsAlbumIssue:
    album_relpath: str
    artist: str
    album: str
    detail: str


@dataclass(frozen=True)
class LmsAuditReport:
    tracks_scanned: int
    albums_scanned: int
    missing_replaygain: tuple[LmsAlbumIssue, ...]
    missing_coverart: tuple[LmsAlbumIssue, ...]
    missing_year: tuple[LmsAlbumIssue, ...]
    bad_genre: tuple[LmsAlbumIssue, ...]
    similar_artists: tuple[tuple[str, ...], ...]


_STRIP_PUNCT_RE = re.compile(r"[.'’`]+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_artist_key(name: str) -> str:
    """Fold accents, case, '&'/'and', punctuation, and leading 'the ' for duplicate detection."""
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_folded = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lower = ascii_folded.lower().replace("&", " and ").replace("+", " and ")
    lower = _STRIP_PUNCT_RE.sub("", lower)
    cleaned = _NON_ALNUM_RE.sub(" ", lower)
    collapsed = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if collapsed.startswith("the ") and len(collapsed) > 4:
        collapsed = collapsed[4:]
    return collapsed


def find_similar_artists(artist_names: Iterable[str]) -> tuple[tuple[str, ...], ...]:
    """Group distinct artist spellings that normalize to the same canonical key."""
    buckets: dict[str, set[str]] = defaultdict(set)
    for name in artist_names:
        stripped = name.strip()
        if not stripped:
            continue
        key = normalize_artist_key(stripped)
        if len(key) < 2:
            continue
        buckets[key].add(stripped)

    groups = [tuple(sorted(names)) for names in buckets.values() if len(names) > 1]
    groups.sort(key=lambda grp: grp[0].lower())
    return tuple(groups)


def _album_relpath_from_lms_url(url: str, pi_music_dir: str) -> str | None:
    prefix = f"file://{pi_music_dir.rstrip('/')}/"
    if not url.startswith(prefix):
        return None
    rel = urllib.parse.unquote(url[len(prefix) :])
    if "/" not in rel:
        return rel
    return rel.rsplit("/", 1)[0]


def analyze_lms_tracks(
    tracks: list[dict[str, Any]],
    *,
    pi_music_dir: str,
    canonical_genres: set[str],
    artist_names: Iterable[str] = (),
) -> LmsAuditReport:
    """Group LMS track records by album folder and detect missing RG, art, year, and bad genres."""
    album_tracks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for track in tracks:
        url = str(track.get("url", ""))
        rel = _album_relpath_from_lms_url(url, pi_music_dir)
        if rel is None:
            continue
        album_tracks[rel].append(track)

    missing_rg: list[LmsAlbumIssue] = []
    missing_art: list[LmsAlbumIssue] = []
    missing_year: list[LmsAlbumIssue] = []
    bad_genre: list[LmsAlbumIssue] = []

    for rel in sorted(album_tracks):
        items = album_tracks[rel]
        first = items[0]
        artist = str(first.get("artist") or first.get("albumartist") or "")
        album = str(first.get("album") or "")

        no_rg = sum(
            1 for t in items if t.get("replay_gain") is None and t.get("album_replay_gain") is None
        )
        if no_rg:
            missing_rg.append(
                LmsAlbumIssue(rel, artist, album, f"{no_rg}/{len(items)} tracks missing RG")
            )

        no_art = all(
            not str(t.get("artwork_track_id") or "").strip() and str(t.get("coverart", "0")) != "1"
            for t in items
        )
        if no_art:
            missing_art.append(LmsAlbumIssue(rel, artist, album, "no cover art"))

        no_year = sum(
            1 for t in items if not str(t.get("year") or "").strip() or str(t.get("year")) == "0"
        )
        if no_year:
            missing_year.append(
                LmsAlbumIssue(rel, artist, album, f"{no_year}/{len(items)} tracks missing year")
            )

        invalid_genres = sorted(
            {
                str(t.get("genre") or "").strip()
                for t in items
                if str(t.get("genre") or "").strip().lower() not in canonical_genres
            }
        )
        if invalid_genres:
            labels = ", ".join(g or "<blank>" for g in invalid_genres)
            bad_genre.append(LmsAlbumIssue(rel, artist, album, f"genre: {labels}"))

    return LmsAuditReport(
        tracks_scanned=len(tracks),
        albums_scanned=len(album_tracks),
        missing_replaygain=tuple(missing_rg),
        missing_coverart=tuple(missing_art),
        missing_year=tuple(missing_year),
        bad_genre=tuple(bad_genre),
        similar_artists=find_similar_artists(artist_names),
    )


def audit_lms_library(
    settings: Settings,
    canonical_genres: set[str],
    *,
    include_artists: bool = True,
) -> LmsAuditReport:
    """Query LMS over JSON-RPC to audit all tracks/albums for tag and metadata gaps."""
    client = LmsClient(settings.lms_url, timeout=15.0)
    tracks = client.list_titles(tags="alugyXYJ")
    artists = client.list_artists() if include_artists else []
    return analyze_lms_tracks(
        tracks,
        pi_music_dir=settings.pi_music_dir,
        canonical_genres=canonical_genres,
        artist_names=artists,
    )
