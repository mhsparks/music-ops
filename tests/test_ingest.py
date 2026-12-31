"""Tests for Bandcamp zip detection, safe extraction, and ingest helpers."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from music_ops.ingest import (
    build_beet_import_command,
    cleanup_empty_inbox_dirs,
    find_audio_zips,
    safe_extract_zip,
)


def _make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


def test_find_audio_zips_ignores_non_music_archives(tmp_path: Path) -> None:
    music_zip = _make_zip(tmp_path / "Artist - Album.zip", {"01_track.flac": b"fake"})
    _make_zip(tmp_path / "documents.zip", {"notes.pdf": b"pdf", "readme.txt": b"hi"})

    found = find_audio_zips(tmp_path)
    assert found == [music_zip]


def test_safe_extract_flat_bandcamp_zip_creates_album_folder(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    zp = _make_zip(
        tmp_path / "Boards_of_Canada_-_Geogaddi.zip",
        {"01_Ready_Lets_Go.flac": b"audio1", "cover.jpg": b"jpg"},
    )
    dest = safe_extract_zip(zp, inbox)
    assert dest == inbox / "Boards_of_Canada_-_Geogaddi"
    assert (dest / "01_Ready_Lets_Go.flac").read_bytes() == b"audio1"
    assert (dest / "cover.jpg").read_bytes() == b"jpg"


def test_safe_extract_nested_zip_avoids_double_nesting(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    zp = _make_zip(
        tmp_path / "download.zip",
        {"My_Album/01_Song.flac": b"audio", "My_Album/cover.jpg": b"img"},
    )
    dest = safe_extract_zip(zp, inbox)
    assert dest == inbox / "My_Album"
    assert (dest / "01_Song.flac").is_file()


def test_safe_extract_rejects_zip_slip_traversal(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    evil_zip = _make_zip(tmp_path / "evil.zip", {"../escaped.flac": b"nope"})

    with pytest.raises(ValueError, match="Unsafe path"):
        safe_extract_zip(evil_zip, inbox)


def test_safe_extract_refuses_to_overwrite_existing_folder(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    existing = inbox / "Album"
    existing.mkdir(parents=True)
    (existing / "01.flac").write_bytes(b"old")

    zp = _make_zip(tmp_path / "Album.zip", {"01.flac": b"new"})
    with pytest.raises(FileExistsError):
        safe_extract_zip(zp, inbox)


def test_beet_import_command_pretend_and_noautotag(tmp_path: Path) -> None:
    fake_db = tmp_path / "preview.db"
    preview_cmd = build_beet_import_command(tmp_path, pretend=True, library_path=fake_db)
    assert preview_cmd == [
        "beet",
        "-l",
        str(fake_db),
        "import",
        "-C",
        "-M",
        "-W",
        "-t",
        str(tmp_path),
    ]
    assert "-p" not in preview_cmd

    assert build_beet_import_command(tmp_path, pretend=False, autotag=False) == [
        "beet",
        "import",
        "-t",
        "-A",
        str(tmp_path),
    ]


def test_cleanup_empty_inbox_dirs_preserves_audio_folders(tmp_path: Path) -> None:
    leftover = tmp_path / "Imported Album"
    leftover.mkdir()
    (leftover / "cover.jpg").write_bytes(b"img")

    still_queued = tmp_path / "Queued Album"
    still_queued.mkdir()
    (still_queued / "01.flac").write_bytes(b"audio")

    removed = cleanup_empty_inbox_dirs(tmp_path)
    assert removed == [leftover]
    assert not leftover.exists()
    assert still_queued.exists()
