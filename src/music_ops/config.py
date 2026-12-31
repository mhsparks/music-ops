"""Configuration loading and secret-safe template rendering."""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import dotenv_values

_PLACEHOLDER_RE = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def find_repo_root(start: Path | None = None) -> Path:
    """Locate the music-ops repository root containing pyproject.toml and config/."""
    candidates = [start] if start else [Path.cwd(), Path(__file__).resolve().parent]
    for origin in candidates:
        if origin is None:
            continue
        for parent in (origin, *origin.parents):
            if (parent / "pyproject.toml").is_file() and (parent / "config").is_dir():
                return parent
    raise FileNotFoundError(
        "Could not locate music-ops repository root (expected pyproject.toml and config/)."
    )


def _expand(path_str: str) -> Path:
    return Path(os.path.expanduser(path_str)).resolve()


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from .env and environment variables."""

    repo_root: Path
    env_file: Path | None

    pi_ssh_host: str
    pi_lms_root: str
    pi_music_dir: str
    pi_playlists_dir: str
    lms_url: str

    local_music_root: Path
    local_inbox_dir: Path
    local_staged_dir: Path
    bandcamp_downloads_dir: Path
    mount_point: Path

    default_ripper: str

    lastfm_api_key: str
    fanarttv_api_key: str

    rclone_remote_name: str
    rclone_remote_path: str
    rclone_gdrive_client_id: str
    rclone_gdrive_client_secret: str
    rclone_gdrive_root_folder_id: str
    rclone_gdrive_token: str

    @property
    def beets_config_dir(self) -> Path:
        return Path.home() / ".config" / "beets"

    @property
    def beets_config_path(self) -> Path:
        return self.beets_config_dir / "config.yaml"

    @property
    def beets_genres_path(self) -> Path:
        return self.beets_config_dir / "genres.txt"

    @property
    def whipper_config_path(self) -> Path:
        return Path.home() / ".config" / "whipper" / "whipper.conf"

    @property
    def abcde_config_path(self) -> Path:
        return Path.home() / ".abcde.conf"

    def template_vars(self) -> dict[str, str]:
        """Variables available to config/*.tmpl files."""
        return {
            "PI_SSH_HOST": self.pi_ssh_host,
            "PI_LMS_ROOT": self.pi_lms_root,
            "PI_MUSIC_DIR": self.pi_music_dir,
            "PI_PLAYLISTS_DIR": self.pi_playlists_dir,
            "LMS_URL": self.lms_url,
            "LOCAL_MUSIC_ROOT": str(self.local_music_root),
            "LOCAL_INBOX_DIR": str(self.local_inbox_dir),
            "LOCAL_STAGED_DIR": str(self.local_staged_dir),
            "BANDCAMP_DOWNLOADS_DIR": str(self.bandcamp_downloads_dir),
            "MOUNT_POINT": str(self.mount_point),
            "DEFAULT_RIPPER": self.default_ripper,
            "LASTFM_API_KEY": self.lastfm_api_key,
            "FANARTTV_API_KEY": self.fanarttv_api_key,
            "RCLONE_REMOTE_NAME": self.rclone_remote_name,
            "RCLONE_REMOTE_PATH": self.rclone_remote_path,
            "RCLONE_GDRIVE_CLIENT_ID": self.rclone_gdrive_client_id,
            "RCLONE_GDRIVE_CLIENT_SECRET": self.rclone_gdrive_client_secret,
            "RCLONE_GDRIVE_ROOT_FOLDER_ID": self.rclone_gdrive_root_folder_id,
            "RCLONE_GDRIVE_TOKEN": self.rclone_gdrive_token,
        }


def load_settings(repo_root: Path | None = None, env_path: Path | None = None) -> Settings:
    """Load Settings from .env (if present) overridden by process environment variables."""
    root = repo_root or find_repo_root()
    candidate_env = env_path or (root / ".env")
    actual_env = candidate_env if candidate_env.is_file() else None

    file_values = dotenv_values(actual_env) if actual_env else {}

    def get(key: str, default: str = "") -> str:
        if key in os.environ:
            return os.environ[key]
        val = file_values.get(key)
        return val if val is not None else default

    return Settings(
        repo_root=root,
        env_file=actual_env,
        pi_ssh_host=get("PI_SSH_HOST", "piCoreLMS"),
        pi_lms_root=get("PI_LMS_ROOT", "/mnt/lms"),
        pi_music_dir=get("PI_MUSIC_DIR", "/mnt/lms/music"),
        pi_playlists_dir=get("PI_PLAYLISTS_DIR", "/mnt/lms/playlists"),
        lms_url=get("LMS_URL", "http://192.168.11.11:9000").rstrip("/"),
        local_music_root=_expand(get("LOCAL_MUSIC_ROOT", "~/Music")),
        local_inbox_dir=_expand(get("LOCAL_INBOX_DIR", "~/Music/inbox")),
        local_staged_dir=_expand(get("LOCAL_STAGED_DIR", "~/Music/staged")),
        bandcamp_downloads_dir=_expand(get("BANDCAMP_DOWNLOADS_DIR", "~/Downloads")),
        mount_point=_expand(get("MOUNT_POINT", "~/SlimMedia")),
        default_ripper=get("DEFAULT_RIPPER", "whipper").lower(),
        lastfm_api_key=get("LASTFM_API_KEY", ""),
        fanarttv_api_key=get("FANARTTV_API_KEY", ""),
        rclone_remote_name=get("RCLONE_REMOTE_NAME", "remote"),
        rclone_remote_path=get("RCLONE_REMOTE_PATH", "Slim"),
        rclone_gdrive_client_id=get("RCLONE_GDRIVE_CLIENT_ID", ""),
        rclone_gdrive_client_secret=get("RCLONE_GDRIVE_CLIENT_SECRET", ""),
        rclone_gdrive_root_folder_id=get("RCLONE_GDRIVE_ROOT_FOLDER_ID", ""),
        rclone_gdrive_token=get("RCLONE_GDRIVE_TOKEN", ""),
    )


def load_genres(repo_root: Path | None = None) -> set[str]:
    """Load the curated canonical genre whitelist as lowercase strings."""
    root = repo_root or find_repo_root()
    genres_file = root / "config" / "beets" / "genres.txt"
    lines = genres_file.read_text(encoding="utf-8").splitlines()
    return {line.strip().lower() for line in lines if line.strip() and not line.startswith("#")}


def render_template(template_path: Path, variables: dict[str, str]) -> str:
    """Render a {{VAR}} template file strictly, failing on unknown placeholders."""
    raw = template_path.read_text(encoding="utf-8")

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in variables:
            raise KeyError(f"Unknown template placeholder {{{{{key}}}}} in {template_path}")
        return variables[key]

    return _PLACEHOLDER_RE.sub(replace, raw)


@dataclass(frozen=True)
class SetupAction:
    target: Path
    status: str  # "created", "updated", "skipped", "would_write"
    detail: str


def _write_secure(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chmod(path, mode)


def setup_laptop_configs(
    settings: Settings,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> list[SetupAction]:
    """Create staging directories and render/install laptop config files."""
    actions: list[SetupAction] = []
    vars_map = settings.template_vars()

    # 1. Local staging directories
    for directory in (settings.local_inbox_dir, settings.local_staged_dir):
        if directory.exists():
            actions.append(SetupAction(directory, "skipped", "Directory already exists"))
        elif dry_run:
            actions.append(SetupAction(directory, "would_write", "Would create directory"))
        else:
            directory.mkdir(parents=True, exist_ok=True)
            actions.append(SetupAction(directory, "created", "Created directory"))

    # 2. Rendered beets config.yaml (validate YAML before writing, chmod 600)
    beets_tmpl = settings.repo_root / "config" / "beets" / "config.yaml.tmpl"
    rendered_beets = render_template(beets_tmpl, vars_map)
    parsed = yaml.safe_load(rendered_beets)
    if not isinstance(parsed, dict) or "directory" not in parsed:
        raise ValueError("Rendered beets config.yaml failed YAML sanity validation.")

    beets_dest = settings.beets_config_path
    if dry_run:
        actions.append(
            SetupAction(beets_dest, "would_write", "Would render beets config.yaml (mode 600)")
        )
    else:
        existed = beets_dest.exists()
        _write_secure(beets_dest, rendered_beets, mode=0o600)
        actions.append(
            SetupAction(
                beets_dest,
                "updated" if existed else "created",
                "Rendered from config.yaml.tmpl (mode 600)",
            )
        )

    # 3. Canonical genres.txt
    genres_src = settings.repo_root / "config" / "beets" / "genres.txt"
    genres_dest = settings.beets_genres_path
    if dry_run:
        actions.append(SetupAction(genres_dest, "would_write", "Would install genres.txt"))
    else:
        existed = genres_dest.exists()
        genres_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(genres_src, genres_dest)
        actions.append(
            SetupAction(
                genres_dest,
                "updated" if existed else "created",
                "Copied canonical 19-genre whitelist",
            )
        )

    # 4. Fallback abcde.conf
    abcde_src = settings.repo_root / "config" / "abcde" / "abcde.conf"
    abcde_dest = settings.abcde_config_path
    if dry_run:
        actions.append(SetupAction(abcde_dest, "would_write", "Would install ~/.abcde.conf"))
    else:
        existed = abcde_dest.exists()
        shutil.copy2(abcde_src, abcde_dest)
        actions.append(
            SetupAction(
                abcde_dest,
                "updated" if existed else "created",
                "Copied fallback abcde config",
            )
        )

    # 5. whipper.conf (never clobber calibrated [drive:...] offsets unless --force)
    whipper_tmpl = settings.repo_root / "config" / "whipper" / "whipper.conf.tmpl"
    rendered_whipper = render_template(whipper_tmpl, vars_map)
    whipper_dest = settings.whipper_config_path
    if whipper_dest.exists() and not force:
        actions.append(
            SetupAction(
                whipper_dest,
                "skipped",
                "Already exists (preserving drive offsets; pass --force to overwrite)",
            )
        )
    elif dry_run:
        actions.append(SetupAction(whipper_dest, "would_write", "Would render whipper.conf"))
    else:
        existed = whipper_dest.exists()
        _write_secure(whipper_dest, rendered_whipper, mode=0o644)
        actions.append(
            SetupAction(
                whipper_dest,
                "updated" if existed else "created",
                "Rendered from whipper.conf.tmpl",
            )
        )

    return actions


def resolve_executable(name: str) -> str | None:
    """Locate a CLI binary alongside the current Python venv first, then on PATH."""
    # Do NOT .resolve() sys.executable — in a venv it is a symlink to system Python.
    venv_bin = Path(sys.executable).parent / name
    if venv_bin.is_file() and os.access(venv_bin, os.X_OK):
        return str(venv_bin)
    return shutil.which(name)


def file_is_owner_only(path: Path) -> bool:
    """Return True if path has no group or world permission bits set."""
    mode = stat.S_IMODE(path.stat().st_mode)
    return (mode & 0o077) == 0
