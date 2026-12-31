"""Tests for playlist-safe re-tagging and path-invariance guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from music_ops.config import load_settings
from music_ops.retag import (
    PathInvariantError,
    assert_paths_unchanged,
    build_retag_push_command,
    normalize_album_relpath,
    snapshot_relative_paths,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_normalize_album_relpath_strips_prefix_and_rejects_traversal() -> None:
    assert normalize_album_relpath("New_Order/Get_Ready", "/mnt/lms/music") == "New_Order/Get_Ready"
    assert (
        normalize_album_relpath("/mnt/lms/music/New_Order/Get_Ready/", "/mnt/lms/music")
        == "New_Order/Get_Ready"
    )
    with pytest.raises(ValueError, match="cannot be empty"):
        normalize_album_relpath("/", "/mnt/lms/music")
    with pytest.raises(ValueError, match="Unsafe album path"):
        normalize_album_relpath("../slimserver", "/mnt/lms/music")


def test_path_invariance_guard_passes_and_catches_renames(tmp_path: Path) -> None:
    (tmp_path / "01_Track.flac").write_bytes(b"a")
    (tmp_path / "cover.jpg").write_bytes(b"b")
    before = snapshot_relative_paths(tmp_path)

    # Modifying contents without renaming passes cleanly
    (tmp_path / "01_Track.flac").write_bytes(b"updated-tags")
    assert_paths_unchanged(before, snapshot_relative_paths(tmp_path))

    # Renaming a file must abort!
    (tmp_path / "01_Track.flac").rename(tmp_path / "01-Track.flac")
    with pytest.raises(PathInvariantError, match="LMS playlist protection"):
        assert_paths_unchanged(before, snapshot_relative_paths(tmp_path))


def test_retag_push_command_uses_existing_and_never_delete(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("PI_SSH_HOST=piCoreLMS\nPI_MUSIC_DIR=/mnt/lms/music\n", encoding="utf-8")
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    cmd = build_retag_push_command(settings, tmp_path, "New_Order/Get_Ready", dry_run=False)
    assert "--existing" in cmd
    assert not any(arg.startswith("--delete") for arg in cmd)
    assert cmd[-1] == "piCoreLMS:/mnt/lms/music/New_Order/Get_Ready/"
