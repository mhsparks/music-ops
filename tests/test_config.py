"""Tests for config loading, template rendering, and secret hygiene."""

from __future__ import annotations

import configparser
from pathlib import Path

import yaml

from music_ops.config import (
    file_is_owner_only,
    load_genres,
    load_settings,
    render_template,
    resolve_executable,
    setup_laptop_configs,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_load_genres_contains_19_canonical_entries() -> None:
    genres = load_genres(REPO_ROOT)
    assert len(genres) == 19
    assert "indie rock" in genres
    assert "synthpop" in genres
    assert "r&b" in genres


def test_beets_template_renders_valid_yaml_with_dollar_paths(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LOCAL_STAGED_DIR=/tmp/staged-music\nLASTFM_API_KEY=test-key-123\n",
        encoding="utf-8",
    )
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)
    rendered = render_template(
        REPO_ROOT / "config" / "beets" / "config.yaml.tmpl",
        settings.template_vars(),
    )
    parsed = yaml.safe_load(rendered)

    assert parsed["directory"] == "/tmp/staged-music"
    assert parsed["lastfm"]["api_key"] == "test-key-123"
    assert parsed["paths"]["default"] == "$albumartist/$album%aunique{}/$track-$title"
    assert parsed["paths"]["comp"] == "Various/$album%aunique{}/$track-$title"
    assert parsed["replace"][r"\s+"] == "_"
    assert "bandcamp" in parsed["plugins"]
    assert not isinstance(parsed["bandcamp"].get("genre"), bool)
    assert parsed["lastgenre"]["force"] is True
    assert parsed["lastgenre"]["keep_existing"] is True
    assert parsed["lastgenre"]["prefer_specific"] is True
    assert parsed["replaygain"]["backend"] == "ffmpeg"


def test_rclone_template_renders_placeholders(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "RCLONE_REMOTE_NAME=myremote",
                "RCLONE_GDRIVE_CLIENT_ID=cid",
                "RCLONE_GDRIVE_CLIENT_SECRET=csec",
                "RCLONE_GDRIVE_ROOT_FOLDER_ID=root123",
                'RCLONE_GDRIVE_TOKEN={"access_token":"abc"}',
            ]
        ),
        encoding="utf-8",
    )
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)
    rendered = render_template(
        REPO_ROOT / "config" / "rclone" / "rclone.conf.tmpl",
        settings.template_vars(),
    )
    assert "[myremote]" in rendered
    assert "client_id = cid" in rendered
    assert "client_secret = csec" in rendered
    assert "root_folder_id = root123" in rendered


def test_whipper_template_parses_with_configparser(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(f"LOCAL_INBOX_DIR={tmp_path}/inbox\n", encoding="utf-8")
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)
    rendered = render_template(
        REPO_ROOT / "config" / "whipper" / "whipper.conf.tmpl",
        settings.template_vars(),
    )
    parser = configparser.ConfigParser()
    parser.read_string(rendered)
    assert parser.get("whipper.cd.rip", "track_template") == "%A/%d/%t_%n"
    assert parser.get("whipper.cd.rip", "disc_template") == "%A/%d/%A - %d"


def test_setup_laptop_configs_preserves_existing_whipper_offsets(
    tmp_path: Path, monkeypatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    env_file = tmp_path / ".env"
    env_file.write_text(
        f"LOCAL_INBOX_DIR={fake_home}/Music/inbox\n"
        f"LOCAL_STAGED_DIR={fake_home}/Music/staged\n"
        "LASTFM_API_KEY=secret-abc\n",
        encoding="utf-8",
    )
    settings = load_settings(repo_root=REPO_ROOT, env_path=env_file)

    actions = setup_laptop_configs(settings)
    assert any(a.status == "created" for a in actions)
    assert settings.beets_config_path.is_file()
    assert file_is_owner_only(settings.beets_config_path)
    assert settings.beets_genres_path.is_file()
    assert settings.abcde_config_path.is_file()
    assert settings.whipper_config_path.is_file()

    # Simulate calibrated drive offset written by `whipper offset find`
    settings.whipper_config_path.write_text("[drive:HL-DT-ST]\nread_offset = 6\n", encoding="utf-8")
    second_actions = setup_laptop_configs(settings, force=False)
    whipper_action = next(a for a in second_actions if a.target == settings.whipper_config_path)
    assert whipper_action.status == "skipped"
    assert "read_offset = 6" in settings.whipper_config_path.read_text(encoding="utf-8")


def test_resolve_executable_finds_venv_sibling(tmp_path: Path, monkeypatch) -> None:
    fake_bin = tmp_path / "venv" / "bin"
    fake_bin.mkdir(parents=True)
    fake_python = fake_bin / "python"
    fake_python.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_beet = fake_bin / "beet"
    fake_beet.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_beet.chmod(0o755)

    monkeypatch.setattr("music_ops.config.sys.executable", str(fake_python))
    monkeypatch.setenv("PATH", "")
    assert resolve_executable("beet") == str(fake_beet)
