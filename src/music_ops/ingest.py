"""Bandcamp archive unpacking, beets ingest wrapper, and mutagen verification."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

import mutagen

from music_ops.config import resolve_executable

AUDIO_EXTENSIONS = frozenset(
    {".flac", ".mp3", ".ogg", ".opus", ".m4a", ".wav", ".aiff", ".aif", ".alac"}
)
COVER_FILENAMES = frozenset(
    {"cover.jpg", "cover.jpeg", "cover.png", "folder.jpg", "front.jpg", "front.png"}
)


def is_audio_zip(zip_path: Path) -> bool:
    """Return True if zip_path is a valid zip archive containing at least one audio file."""
    if not zip_path.is_file() or zip_path.suffix.lower() != ".zip":
        return False
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if Path(info.filename).suffix.lower() in AUDIO_EXTENSIONS:
                    return True
    except zipfile.BadZipFile:
        return False
    return False


def find_audio_zips(search_path: Path) -> list[Path]:
    """Find audio zip archives (single zip file or all audio zips in a directory)."""
    if search_path.is_file():
        return [search_path] if is_audio_zip(search_path) else []
    if not search_path.is_dir():
        return []
    return sorted(p for p in search_path.glob("*.zip") if is_audio_zip(p))


def _validate_zip_member(member_name: str, dest_root: Path) -> Path:
    """Prevent zip-slip path traversal when extracting archive entries."""
    member_path = Path(member_name)
    if member_path.is_absolute() or ".." in member_path.parts:
        raise ValueError(f"Unsafe path in zip archive: {member_name!r}")
    resolved = (dest_root / member_path).resolve()
    root_resolved = dest_root.resolve()
    if root_resolved != resolved and root_resolved not in resolved.parents:
        raise ValueError(f"Zip entry escapes target directory: {member_name!r}")
    return resolved


def safe_extract_zip(
    zip_path: Path,
    inbox_dir: Path,
    *,
    dry_run: bool = False,
) -> Path:
    """Extract a Bandcamp (or generic audio) zip into a single clean inbox folder.

    Handles both flat archives (standard Bandcamp format, tracks at zip root)
    and archives that already wrap all files in a single top-level directory.
    """
    with zipfile.ZipFile(zip_path) as zf:
        file_infos = [i for i in zf.infolist() if not i.is_dir()]
        if not file_infos:
            raise ValueError(f"Archive contains no files: {zip_path}")

        top_levels = {Path(i.filename).parts[0] for i in file_infos if Path(i.filename).parts}
        has_single_root = len(top_levels) == 1 and all(
            len(Path(i.filename).parts) > 1 for i in file_infos
        )

        if has_single_root:
            folder_name = next(iter(top_levels))
            dest_album_dir = inbox_dir / folder_name
            extract_root = inbox_dir
        else:
            dest_album_dir = inbox_dir / zip_path.stem
            extract_root = dest_album_dir

        if dest_album_dir.exists() and any(dest_album_dir.iterdir()):
            raise FileExistsError(
                f"Destination folder already exists and is non-empty: {dest_album_dir}"
            )

        # Validate every member before writing anything to disk.
        targets = [(info, _validate_zip_member(info.filename, extract_root)) for info in file_infos]

        if dry_run:
            return dest_album_dir

        extract_root.mkdir(parents=True, exist_ok=True)
        for info, target_path in targets:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target_path.open("wb") as dst:
                shutil.copyfileobj(src, dst)

    return dest_album_dir


@dataclass(frozen=True)
class AlbumSummary:
    path: Path
    track_count: int
    formats: tuple[str, ...]
    artist: str
    album: str
    genres: tuple[str, ...]
    has_replaygain: bool
    has_cover_art: bool
    genre_valid: bool

    @property
    def issues(self) -> list[str]:
        problems: list[str] = []
        if not self.has_replaygain:
            problems.append("missing ReplayGain")
        if not self.has_cover_art:
            problems.append("missing cover art")
        if not self.genres:
            problems.append("missing genre")
        elif not self.genre_valid:
            problems.append(f"non-canonical genre ({', '.join(self.genres)})")
        return problems


def _extract_tag_values(audio: mutagen.FileType, *keys: str) -> list[str]:
    """Extract case-insensitive tag values across Vorbis/FLAC, ID3/MP3, and MP4."""
    tags = getattr(audio, "tags", None)
    if not tags:
        return []
    wanted = {k.lower() for k in keys}
    values: list[str] = []

    for raw_key, raw_val in tags.items():
        key_lower = str(raw_key).lower()
        if key_lower in wanted:
            if isinstance(raw_val, list):
                values.extend(str(v).strip() for v in raw_val if str(v).strip())
            elif hasattr(raw_val, "text"):
                values.extend(str(v).strip() for v in raw_val.text if str(v).strip())
            else:
                text = str(raw_val).strip()
                if text:
                    values.append(text)
    return values


def _track_has_replaygain(audio: mutagen.FileType) -> bool:
    tags = getattr(audio, "tags", None)
    if not tags:
        return False
    for raw_key in tags:
        key_lower = str(raw_key).lower()
        if "replaygain_" in key_lower or key_lower.startswith("r128_"):
            return True
    return False


def _track_has_embedded_art(audio: mutagen.FileType) -> bool:
    if getattr(audio, "pictures", None):
        return True
    tags = getattr(audio, "tags", None)
    if not tags:
        return False
    for raw_key in tags:
        key_lower = str(raw_key).lower()
        if (
            key_lower.startswith("apic")
            or key_lower == "covr"
            or key_lower == "metadata_block_picture"
        ):
            return True
    return False


def inspect_album_dir(album_dir: Path, canonical_genres: set[str]) -> AlbumSummary:
    """Inspect all audio files directly inside album_dir using mutagen."""
    audio_files = sorted(
        p for p in album_dir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
    )
    formats: set[str] = set()
    artists: list[str] = []
    albums: list[str] = []
    genres: set[str] = set()
    rg_hits = 0
    embedded_art_hits = 0

    for track in audio_files:
        formats.add(track.suffix.lstrip(".").upper())
        audio = mutagen.File(track)
        if audio is None:
            continue
        artists.extend(
            _extract_tag_values(audio, "albumartist", "artist", "tpe2", "tpe1", "aart", "\xa9art")
        )
        albums.extend(_extract_tag_values(audio, "album", "talb", "\xa9alb"))
        genres.update(_extract_tag_values(audio, "genre", "tcon", "\xa9gen"))
        if _track_has_replaygain(audio):
            rg_hits += 1
        if _track_has_embedded_art(audio):
            embedded_art_hits += 1

    has_folder_cover = any(
        p.is_file() and p.name.lower() in COVER_FILENAMES for p in album_dir.iterdir()
    )
    has_replaygain = bool(audio_files) and rg_hits == len(audio_files)
    has_cover_art = has_folder_cover or (bool(audio_files) and embedded_art_hits > 0)
    genre_valid = bool(genres) and all(g.lower() in canonical_genres for g in genres)

    return AlbumSummary(
        path=album_dir,
        track_count=len(audio_files),
        formats=tuple(sorted(formats)),
        artist=artists[0] if artists else album_dir.parent.name,
        album=albums[0] if albums else album_dir.name,
        genres=tuple(sorted(genres)),
        has_replaygain=has_replaygain,
        has_cover_art=has_cover_art,
        genre_valid=genre_valid,
    )


def inspect_directory(root_dir: Path, canonical_genres: set[str]) -> list[AlbumSummary]:
    """Walk root_dir and inspect every folder containing audio tracks."""
    if not root_dir.is_dir():
        return []
    album_dirs: set[Path] = set()
    for path in root_dir.rglob("*"):
        if path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS:
            album_dirs.add(path.parent)
    return [inspect_album_dir(d, canonical_genres) for d in sorted(album_dirs)]


def build_beet_import_command(
    target: Path,
    *,
    pretend: bool = False,
    autotag: bool = True,
    library_path: Path | None = None,
    beet_bin: str = "beet",
) -> list[str]:
    """Construct a safe `beet import` command.

    Note: on `beet import`, `-p` means `--resume` (NOT pretend). For a true read-only
    match preview that writes nothing to files or the real library DB, pass a disposable
    `library_path` alongside `-C -M -W -t`.
    """
    cmd = [beet_bin]
    if library_path is not None:
        cmd.extend(["-l", str(library_path)])
    cmd.append("import")
    if pretend:
        cmd.extend(["-C", "-M", "-W", "-t"])
    else:
        cmd.append("-t")
    if not autotag:
        cmd.append("-A")
    cmd.append(str(target))
    return cmd


def cleanup_empty_inbox_dirs(inbox_dir: Path) -> list[Path]:
    """Remove inbox subdirectories that contain no audio files left after beets move."""
    if not inbox_dir.is_dir():
        return []
    removed: list[Path] = []
    for child in sorted(inbox_dir.iterdir()):
        if not child.is_dir():
            continue
        has_audio = any(
            p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS for p in child.rglob("*")
        )
        if not has_audio:
            shutil.rmtree(child)
            removed.append(child)
    return removed


def run_beet_import(
    target: Path,
    *,
    pretend: bool = False,
    autotag: bool = True,
) -> int:
    """Run `beet import` interactively (using a disposable DB in pretend mode)."""
    beet_bin = resolve_executable("beet")
    if beet_bin is None:
        raise FileNotFoundError(
            "`beet` was not found in the active environment or PATH. Run `uv sync` first."
        )
    if pretend:
        with tempfile.TemporaryDirectory(prefix="music-ops-preview-") as tmp_dir:
            temp_db = Path(tmp_dir) / "preview.db"
            cmd = build_beet_import_command(
                target, pretend=True, autotag=autotag, library_path=temp_db, beet_bin=beet_bin
            )
            proc = subprocess.run(cmd, check=False)
            return proc.returncode

    cmd = build_beet_import_command(target, pretend=False, autotag=autotag, beet_bin=beet_bin)
    proc = subprocess.run(cmd, check=False)
    return proc.returncode
