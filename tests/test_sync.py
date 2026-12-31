"""Tests for safe additive rsync push and collision guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from music_ops.config import load_settings
from music_ops.sync import (
    build_beets_prune_command,
    build_pi_mount_check_script,
    build_push_rsync_command,
    cleanup_staged_albums,
    discover_staged_albums,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_discover_staged_albums_finds_nested_audio_folders(tmp_path: Path) -> None:
    staged = tmp_path / "staged"
    alb1 = staged / "The_Sophs" / "Goldstar"
    alb2 = staged / "Kristin_Hersh" / "Sugar_on_Blackstone"
    empty = staged / "Empty_Artist" / "No_Audio"
    for d in (alb1, alb2, empty):
        d.mkdir(parents=True)
    (alb1 / "01.flac").write_bytes(b"a")
    (alb2 / "01.mp3").write_bytes(b"b")
    (empty / "cover.jpg").write_bytes(b"c")

    found = discover_staged_albums(staged)
    assert found == [
        Path("Kristin_Hersh/Sugar_on_Blackstone"),
        Path("The_Sophs/Goldstar"),
    ]


def test_build_push_rsync_command_never_includes_delete(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("PI_SSH_HOST=piCoreLMS\nPI_MUSIC_DIR=/mnt/lms/music\n", encoding="utf-8")
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    cmd = build_push_rsync_command(
        settings,
        [Path("The_Sophs/Goldstar")],
        dry_run=False,
    )
    assert not any(arg.startswith("--delete") for arg in cmd)
    assert "--chmod=F644,D755" in cmd
    assert "--relative" in cmd
    assert "./The_Sophs/Goldstar" in cmd
    assert cmd[-1] == "piCoreLMS:/mnt/lms/music/"

    dry_cmd = build_push_rsync_command(settings, [Path("The_Sophs/Goldstar")], dry_run=True)
    assert "-n" in dry_cmd
    assert "--itemize-changes" in dry_cmd


def test_build_push_rsync_command_rejects_empty_list(tmp_path: Path) -> None:
    settings = load_settings(repo_root=REPO_ROOT, env_path=tmp_path / "missing.env")
    with pytest.raises(ValueError, match="empty album list"):
        build_push_rsync_command(settings, [])


def test_build_pi_mount_check_script_uses_proc_mounts() -> None:
    script = build_pi_mount_check_script("/mnt/lms", "/mnt/lms/music", min_entries=50)
    assert "/proc/mounts" in script
    assert "mountpoint" not in script
    assert "-ge 50" in script


def test_build_beets_prune_command_never_deletes_files(tmp_path: Path) -> None:
    album_dir = tmp_path / "staged" / "The_Sophs" / "Goldstar"
    cmd = build_beets_prune_command(album_dir)
    assert cmd[:4] == ["beet", "remove", "-f", "-a"]
    assert "-d" not in cmd
    assert "--delete" not in cmd
    assert cmd[4] == f"path:{album_dir.resolve()}"


def test_cleanup_staged_albums_prunes_empty_artist_parents(tmp_path: Path) -> None:
    staged = tmp_path / "staged"
    alb1 = staged / "Artist_A" / "Album_1"
    alb2 = staged / "Artist_B" / "Album_1"
    alb3 = staged / "Artist_B" / "Album_2"
    for d in (alb1, alb2, alb3):
        d.mkdir(parents=True)
        (d / "01.flac").write_bytes(b"x")

    removed = cleanup_staged_albums(staged, [Path("Artist_A/Album_1"), Path("Artist_B/Album_1")])
    assert removed == [Path("Artist_A/Album_1"), Path("Artist_B/Album_1")]
    assert not (staged / "Artist_A").exists()
    assert (staged / "Artist_B" / "Album_2").is_dir()
    assert staged.is_dir()
