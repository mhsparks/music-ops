"""Tests for Pi-direct rclone backup guards and command generation."""

from __future__ import annotations

from pathlib import Path

from music_ops.backup import (
    build_pi_rclone_script,
    missing_rclone_env_vars,
    pi_rclone_bin,
)
from music_ops.config import load_settings

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_missing_rclone_env_vars_detects_blanks(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("RCLONE_GDRIVE_CLIENT_ID=abc\n", encoding="utf-8")
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    missing = missing_rclone_env_vars(settings)
    assert "RCLONE_GDRIVE_CLIENT_ID" not in missing
    assert "RCLONE_GDRIVE_CLIENT_SECRET" in missing
    assert "RCLONE_GDRIVE_ROOT_FOLDER_ID" in missing
    assert "RCLONE_GDRIVE_TOKEN" in missing


def test_build_pi_rclone_script_defaults_to_safe_copy_with_mount_guard(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "PI_LMS_ROOT=/mnt/lms\nPI_MUSIC_DIR=/mnt/lms/music\n"
        "RCLONE_REMOTE_NAME=remote\nRCLONE_REMOTE_PATH=Slim\n",
        encoding="utf-8",
    )
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)
    script = build_pi_rclone_script(settings, dry_run=True, prune=False)

    assert "/proc/mounts" in script
    assert "-ge 100" in script
    assert pi_rclone_bin(settings) in script
    assert " copy " in script
    assert " sync " not in script
    assert "--dry-run" in script
    assert "--fast-list" in script
    assert "remote:Slim" in script


def test_build_pi_rclone_script_prune_uses_dated_backup_dir(tmp_path: Path) -> None:
    settings = load_settings(repo_root=REPO_ROOT, env_path=tmp_path / "missing.env")
    script = build_pi_rclone_script(settings, dry_run=False, prune=True, archive_date="2026-12-31")
    assert " sync " in script
    assert "--backup-dir remote:Slim_Archive/2026-12-31" in script
    assert "--dry-run" not in script
