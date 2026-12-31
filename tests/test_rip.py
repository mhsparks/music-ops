"""Tests for CD ripper command builders."""

from __future__ import annotations

from pathlib import Path

import pytest

from music_ops.config import load_settings
from music_ops.rip import build_calibrate_commands, build_rip_command, is_whipper_calibrated

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_build_rip_command_whipper_and_abcde(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"LOCAL_INBOX_DIR={tmp_path}/inbox\n", encoding="utf-8")
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    whipper_cmd = build_rip_command(settings, ripper="whipper", device="/dev/sr0")
    assert whipper_cmd[:3] == ["whipper", "cd", "rip"]
    assert "--output-directory" in whipper_cmd
    assert "/dev/sr0" in whipper_cmd

    abcde_cmd = build_rip_command(settings, ripper="abcde", device="/dev/sr0")
    assert abcde_cmd[0] == "abcde"
    assert "-d" in abcde_cmd


def test_build_rip_command_rejects_unknown_ripper(tmp_path: Path) -> None:
    settings = load_settings(repo_root=REPO_ROOT, env_path=tmp_path / "missing.env")
    with pytest.raises(ValueError, match="Unsupported ripper"):
        build_rip_command(settings, ripper="unknown")


def test_build_calibrate_commands() -> None:
    cmds = build_calibrate_commands(device="/dev/sr0")
    assert cmds == [
        ["whipper", "drive", "analyze", "--device", "/dev/sr0"],
        ["whipper", "offset", "find", "--device", "/dev/sr0"],
    ]


def test_is_whipper_calibrated_ignores_comments(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    settings = load_settings(repo_root=REPO_ROOT, env_path=tmp_path / "missing.env")
    settings.whipper_config_path.parent.mkdir(parents=True)

    settings.whipper_config_path.write_text("# comment mentioning [drive:...]\n", encoding="utf-8")
    assert not is_whipper_calibrated(settings)

    settings.whipper_config_path.write_text("[drive:HL-DT-ST]\nread_offset = 6\n", encoding="utf-8")
    assert is_whipper_calibrated(settings)
