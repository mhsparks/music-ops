"""Tests for userspace sshfs mount and unmount helpers."""

from __future__ import annotations

from pathlib import Path

from music_ops.config import load_settings
from music_ops.mount import build_sshfs_command, build_unmount_command

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_build_sshfs_command_normal_and_readonly(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"PI_SSH_HOST=piCoreLMS\nPI_LMS_ROOT=/mnt/lms\nMOUNT_POINT={tmp_path}/mnt\n",
        encoding="utf-8",
    )
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    rw_cmd = build_sshfs_command(settings, read_only=False)
    assert rw_cmd[:3] == ["sshfs", "piCoreLMS:/mnt/lms", str(tmp_path / "mnt")]
    assert "ro" not in rw_cmd[-1].split(",")

    ro_cmd = build_sshfs_command(settings, read_only=True)
    assert "ro" in ro_cmd[-1].split(",")


def test_build_unmount_command_normal_and_lazy(tmp_path: Path) -> None:
    mp = tmp_path / "mnt"
    assert build_unmount_command(mp, unmount_bin="fusermount3", lazy=False) == [
        "fusermount3",
        "-u",
        str(mp),
    ]
    assert build_unmount_command(mp, unmount_bin="fusermount3", lazy=True) == [
        "fusermount3",
        "-uz",
        str(mp),
    ]
