"""Mount-guarded Google Drive backups running rclone directly on the Raspberry Pi."""

from __future__ import annotations

import datetime
import shlex
import subprocess
import sys

from music_ops.config import Settings, render_template
from music_ops.sync import build_pi_mount_check_script

PI_RCLONE_CONF = "/home/tc/.config/rclone/rclone.conf"
PI_RCLONE_EXCLUDE = "/home/tc/.config/rclone/exclude.txt"
MIN_BACKUP_MUSIC_ENTRIES = 100


class BackupError(RuntimeError):
    """Raised when rclone config deployment or backup execution fails."""


def pi_rclone_bin(settings: Settings) -> str:
    """Return the persistent static rclone binary path on the Pi USB SSD."""
    return f"{settings.pi_lms_root.rstrip('/')}/tools/rclone/rclone"


def missing_rclone_env_vars(settings: Settings) -> list[str]:
    """Return names of required RCLONE_GDRIVE_* variables that are blank."""
    required = {
        "RCLONE_GDRIVE_CLIENT_ID": settings.rclone_gdrive_client_id,
        "RCLONE_GDRIVE_CLIENT_SECRET": settings.rclone_gdrive_client_secret,
        "RCLONE_GDRIVE_ROOT_FOLDER_ID": settings.rclone_gdrive_root_folder_id,
        "RCLONE_GDRIVE_TOKEN": settings.rclone_gdrive_token,
    }
    return [name for name, val in required.items() if not val.strip()]


def deploy_pi_rclone_config(settings: Settings, *, dry_run: bool = False) -> None:
    """Render rclone.conf from .env and install it (chmod 600) + exclude.txt on the Pi."""
    missing = missing_rclone_env_vars(settings)
    if missing:
        raise BackupError(
            "Missing required Google Drive rclone variables in .env: " + ", ".join(missing)
        )

    tmpl_path = settings.repo_root / "config" / "rclone" / "rclone.conf.tmpl"
    exclude_path = settings.repo_root / "config" / "rclone" / "exclude.txt"
    rendered_conf = render_template(tmpl_path, settings.template_vars())
    exclude_text = exclude_path.read_text(encoding="utf-8")

    if dry_run:
        return

    # Stream rclone.conf over SSH stdin so secrets never appear in argv/process lists.
    conf_proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            settings.pi_ssh_host,
            (
                f"mkdir -p /home/tc/.config/rclone && umask 077 && "
                f"cat > {shlex.quote(PI_RCLONE_CONF)} && chmod 600 {shlex.quote(PI_RCLONE_CONF)}"
            ),
        ],
        input=rendered_conf,
        text=True,
        check=False,
        capture_output=True,
    )
    if conf_proc.returncode != 0:
        raise BackupError(f"Failed writing {PI_RCLONE_CONF} on Pi: {conf_proc.stderr.strip()}")

    excl_proc = subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            settings.pi_ssh_host,
            f"cat > {shlex.quote(PI_RCLONE_EXCLUDE)} && pcp bu",
        ],
        input=exclude_text,
        text=True,
        check=False,
        capture_output=True,
    )
    if excl_proc.returncode != 0:
        raise BackupError(
            f"Failed writing {PI_RCLONE_EXCLUDE} or running pcp bu: {excl_proc.stderr.strip()}"
        )


def build_pi_rclone_script(
    settings: Settings,
    *,
    dry_run: bool = False,
    prune: bool = False,
    transfers: int = 4,
    archive_date: str | None = None,
) -> str:
    """Build the remote shell script enforcing mount sanity before running rclone on the Pi."""
    guard = build_pi_mount_check_script(
        settings.pi_lms_root,
        settings.pi_music_dir,
        min_entries=MIN_BACKUP_MUSIC_ENTRIES,
    )
    rclone_bin = pi_rclone_bin(settings)
    remote_dest = f"{settings.rclone_remote_name}:{settings.rclone_remote_path}"

    args = [
        shlex.quote(rclone_bin),
        "--config",
        shlex.quote(PI_RCLONE_CONF),
        "--progress",
        "--fast-list",
        "--transfers",
        str(transfers),
        "--exclude-from",
        shlex.quote(PI_RCLONE_EXCLUDE),
    ]
    if dry_run:
        args.append("--dry-run")

    if prune:
        date_stamp = archive_date or datetime.date.today().isoformat()
        archive_dest = (
            f"{settings.rclone_remote_name}:{settings.rclone_remote_path}_Archive/{date_stamp}"
        )
        args.extend(["sync", "--backup-dir", shlex.quote(archive_dest)])
    else:
        args.append("copy")

    args.extend([shlex.quote(settings.pi_lms_root), shlex.quote(remote_dest)])

    return (
        f"set -e; "
        f"{guard}; "
        f"test -x {shlex.quote(rclone_bin)} || "
        f"{{ echo 'RCLONE_MISSING:{rclone_bin} (run scripts/setup-pi.sh)' >&2; exit 5; }}; "
        f"test -f {shlex.quote(PI_RCLONE_CONF)} || "
        f"{{ echo 'RCLONE_CONF_MISSING:{PI_RCLONE_CONF} (run music setup --pi)' >&2; exit 6; }}; "
        f"{' '.join(args)}"
    )


def run_pi_backup(
    settings: Settings,
    *,
    dry_run: bool = False,
    prune: bool = False,
    transfers: int = 4,
) -> int:
    """Execute the mount-guarded rclone backup directly on the Pi over SSH."""
    script = build_pi_rclone_script(settings, dry_run=dry_run, prune=prune, transfers=transfers)
    ssh_cmd = ["ssh"]
    if sys.stdout.isatty():
        ssh_cmd.append("-t")
    ssh_cmd.extend(
        [
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            settings.pi_ssh_host,
            script,
        ]
    )
    proc = subprocess.run(ssh_cmd, check=False)
    return proc.returncode
