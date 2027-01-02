"""Unified CLI entry point (`music`) for music-ops."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table
from typer.core import TyperGroup

from music_ops import __version__
from music_ops.audit import AuditError, LmsAlbumIssue, audit_lms_library, audit_pi_playlists
from music_ops.backup import (
    BackupError,
    deploy_pi_rclone_config,
    run_pi_backup,
)
from music_ops.config import load_genres, load_settings, setup_laptop_configs
from music_ops.doctor import run_doctor
from music_ops.ingest import (
    AlbumSummary,
    cleanup_empty_inbox_dirs,
    find_audio_zips,
    inspect_album_dir,
    inspect_directory,
    run_beet_import,
    safe_extract_zip,
)
from music_ops.lms import LmsClient, LmsError
from music_ops.mount import MountError, mount_pi, unmount_pi
from music_ops.retag import (
    PathInvariantError,
    RetagError,
    TagEdits,
    apply_tag_edits,
    assert_paths_unchanged,
    launch_edit_shell,
    normalize_album_relpath,
    pull_album,
    push_retagged_album,
    run_replaygain,
    snapshot_relative_paths,
)
from music_ops.rip import (
    build_calibrate_commands,
    build_rip_command,
    detect_optical_drives,
    is_whipper_calibrated,
    run_interactive,
)
from music_ops.sync import (
    SyncError,
    cleanup_staged_albums,
    discover_staged_albums,
    find_pi_collisions,
    prune_beets_staging_entries,
    run_push_rsync,
    verify_pi_music_mount,
)


class AlphabeticalGroup(TyperGroup):
    """Typer command group that lists subcommands alphabetically in --help."""

    def list_commands(self, ctx: Any) -> list[str]:
        return sorted(super().list_commands(ctx))


app = typer.Typer(
    name="music",
    cls=AlphabeticalGroup,
    help="Manage CD ripping, Bandcamp ingest, beets tagging, piCorePlayer/LMS sync, and backups.",
    no_args_is_help=True,
)
audit_app = typer.Typer(
    cls=AlphabeticalGroup,
    help=(
        "Audit LMS library tags/RG/art/artists (`lms`), "
        "playlists (`playlists`), or folders (`dir`)."
    ),
    no_args_is_help=True,
)
app.add_typer(audit_app, name="audit")

console = Console()


def _print_album_table(title: str, albums: list[AlbumSummary], base_dir: Path) -> None:
    if not albums:
        console.print(f"[dim]{title}: empty ({base_dir})[/dim]")
        return

    table = Table(title=f"{title} ({len(albums)} album(s) in {base_dir})", show_lines=False)
    table.add_column("Folder", style="cyan")
    table.add_column("Tracks", justify="right")
    table.add_column("Format")
    table.add_column("Genre")
    table.add_column("RG", justify="center")
    table.add_column("Art", justify="center")
    table.add_column("Notes")

    for alb in albums:
        try:
            rel = str(alb.path.relative_to(base_dir))
        except ValueError:
            rel = str(alb.path)
        genre_str = ", ".join(alb.genres) if alb.genres else "-"
        rg_badge = "[green]OK[/green]" if alb.has_replaygain else "[yellow]MISS[/yellow]"
        art_badge = "[green]OK[/green]" if alb.has_cover_art else "[yellow]MISS[/yellow]"
        notes = (
            "[green]ready[/green]"
            if not alb.issues
            else "[yellow]" + "; ".join(alb.issues) + "[/yellow]"
        )
        table.add_row(
            rel,
            str(alb.track_count),
            ",".join(alb.formats),
            genre_str,
            rg_badge,
            art_badge,
            notes,
        )
    console.print(table)


@app.command()
def version() -> None:
    """Show music-ops version."""
    console.print(f"music-ops {__version__}")


@app.command()
def setup(
    pi: Annotated[
        bool,
        typer.Option("--pi", help="Also push rendered rclone.conf (600) and exclude.txt to Pi."),
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview config changes without writing.")
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help=(
                "Overwrite whipper.conf even if it already exists (caution: resets drive offsets)."
            ),
        ),
    ] = False,
) -> None:
    """Create staging folders and render laptop (and optionally Pi rclone) configs from .env."""
    settings = load_settings()
    actions = setup_laptop_configs(settings, force=force, dry_run=dry_run)

    table = Table(title="Laptop Setup" + (" (dry run)" if dry_run else ""))
    table.add_column("Status", style="bold")
    table.add_column("Target", style="cyan")
    table.add_column("Detail")

    colours = {
        "created": "green",
        "updated": "blue",
        "skipped": "dim",
        "would_write": "yellow",
    }
    for action in actions:
        colour = colours.get(action.status, "white")
        table.add_row(f"[{colour}]{action.status}[/{colour}]", str(action.target), action.detail)
    console.print(table)

    if not settings.lastfm_api_key:
        console.print(
            "[yellow]Note:[/yellow] LASTFM_API_KEY is blank in .env — fill it in and re-run "
            "`music setup` before using beets `lastgenre`."
        )

    if pi:
        try:
            deploy_pi_rclone_config(settings, dry_run=dry_run)
        except BackupError as exc:
            console.print(f"[red]Pi rclone config error:[/red] {exc}")
            raise typer.Exit(code=1) from exc
        if dry_run:
            console.print(
                f"[yellow]Would deploy[/yellow] rclone.conf (600) & exclude.txt to "
                f"{settings.pi_ssh_host} and run `pcp bu`."
            )
        else:
            console.print(
                f"[green]Deployed[/green] rclone.conf (600) & exclude.txt to "
                f"{settings.pi_ssh_host} and persisted with `pcp bu`."
            )


@app.command()
def doctor(
    offline: Annotated[
        bool, typer.Option("--offline", help="Skip Raspberry Pi SSH and LMS API checks.")
    ] = False,
) -> None:
    """Verify laptop tools, configs, staging dirs, Pi SSH, and LMS API."""
    settings = load_settings()
    results = run_doctor(settings, skip_network=offline)

    table = Table(title="music-ops Doctor")
    table.add_column("Category", style="bold")
    table.add_column("Check", style="cyan")
    table.add_column("Status")
    table.add_column("Detail")

    style_map = {
        "ok": "[green]OK[/green]",
        "warn": "[yellow]WARN[/yellow]",
        "fail": "[red]FAIL[/red]",
        "info": "[blue]INFO[/blue]",
    }
    failures = 0
    for item in results:
        if item.status == "fail":
            failures += 1
        table.add_row(
            item.category, item.name, style_map.get(item.status, item.status), item.detail
        )

    console.print(table)
    if failures:
        raise typer.Exit(code=1)


@app.command()
def status() -> None:
    """Show albums currently waiting in inbox and staged folders."""
    settings = load_settings()
    genres = load_genres(settings.repo_root)

    inbox_albums = inspect_directory(settings.local_inbox_dir, genres)
    staged_albums = inspect_directory(settings.local_staged_dir, genres)

    _print_album_table("Inbox (awaiting `music ingest`)", inbox_albums, settings.local_inbox_dir)
    _print_album_table("Staged (ready for `music push`)", staged_albums, settings.local_staged_dir)


@app.command()
def rip(
    ripper: Annotated[
        str | None,
        typer.Option("--ripper", "-r", help="Ripper to use: whipper or abcde (defaults to .env)."),
    ] = None,
    device: Annotated[
        str | None,
        typer.Option("--device", "-d", help="Optical drive device path (e.g. /dev/sr0)."),
    ] = None,
    calibrate: Annotated[
        bool,
        typer.Option(
            "--calibrate",
            help="Run one-time whipper drive analysis & read-offset calibration.",
        ),
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the rip command without running it.")
    ] = False,
) -> None:
    """Rip an audio CD into ~/Music/inbox using whipper (or abcde fallback)."""
    settings = load_settings()
    drives = detect_optical_drives()
    if not drives and not dry_run:
        console.print(
            "[yellow]No optical drive detected at /dev/sr*.[/yellow] "
            "Plug in your USB CD drive and try again."
        )
        raise typer.Exit(code=1)

    if calibrate:
        cmds = build_calibrate_commands(device=device)
        for cmd in cmds:
            console.print(f"[cyan]$ {' '.join(cmd)}[/cyan]")
            if not dry_run:
                rc = run_interactive(cmd)
                if rc != 0:
                    raise typer.Exit(code=rc)
        return

    chosen = (ripper or settings.default_ripper).lower()
    if chosen == "whipper" and not is_whipper_calibrated(settings):
        console.print(
            "[yellow]Tip:[/yellow] whipper hasn't calibrated your drive offset yet. "
            "Insert a well-known pressed CD and run `music rip --calibrate` once for AccurateRip."
        )

    settings.local_inbox_dir.mkdir(parents=True, exist_ok=True)
    cmd = build_rip_command(settings, ripper=chosen, device=device)
    console.print(f"[cyan]$ {' '.join(cmd)}[/cyan]")
    if dry_run:
        return

    rc = run_interactive(cmd)
    if rc != 0:
        raise typer.Exit(code=rc)


@app.command()
def unpack(
    source: Annotated[
        Path | None,
        typer.Argument(
            help=(
                "Path to a Bandcamp .zip or folder of downloads "
                "(defaults to BANDCAMP_DOWNLOADS_DIR)."
            )
        ),
    ] = None,
    delete_zip: Annotated[
        bool, typer.Option("--delete-zip", help="Remove source .zip after successful extraction.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="List detected audio zips without extracting.")
    ] = False,
) -> None:
    """Detect and safely extract Bandcamp (or other audio) .zip files into ~/Music/inbox."""
    settings = load_settings()
    search_target = source.expanduser().resolve() if source else settings.bandcamp_downloads_dir
    zips = find_audio_zips(search_target)

    if not zips:
        console.print(f"[dim]No audio .zip archives found in {search_target}.[/dim]")
        return

    for zp in zips:
        try:
            dest = safe_extract_zip(zp, settings.local_inbox_dir, dry_run=dry_run)
        except (FileExistsError, ValueError) as exc:
            console.print(f"[yellow]Skipped {zp.name}:[/yellow] {exc}")
            continue

        if dry_run:
            console.print(f"[yellow]Would extract[/yellow] {zp.name} -> {dest}")
        else:
            console.print(f"[green]Extracted[/green] {zp.name} -> {dest}")
            if delete_zip:
                zp.unlink()
                console.print(f"[dim]Removed {zp}[/dim]")


@app.command()
def ingest(
    path: Annotated[
        Path | None,
        typer.Argument(help="Album folder to import (defaults to ~/Music/inbox)."),
    ] = None,
    pretend: Annotated[
        bool,
        typer.Option(
            "--pretend",
            "-p",
            help="True read-only beets match preview (writes nothing to DB or disk).",
        ),
    ] = False,
    no_autotag: Annotated[
        bool,
        typer.Option(
            "--no-autotag", "-A", help="Import as-is without MusicBrainz/Bandcamp lookup."
        ),
    ] = False,
) -> None:
    """Tag, fetch art, apply ReplayGain, and move albums from inbox to staged via beets."""
    settings = load_settings()
    target = path.expanduser().resolve() if path else settings.local_inbox_dir
    if not target.exists():
        console.print(f"[red]Target path does not exist:[/red] {target}")
        raise typer.Exit(code=1)

    if not settings.beets_config_path.is_file():
        console.print("[yellow]beets config not found — run `music setup` first.[/yellow]")
        raise typer.Exit(code=1)

    mode = "PRETEND (read-only)" if pretend else "IMPORT (move + write tags)"
    console.print(f"[bold]Running beets [{mode}] on {target}[/bold]")
    rc = run_beet_import(target, pretend=pretend, autotag=not no_autotag)
    if rc != 0:
        raise typer.Exit(code=rc)

    if not pretend:
        if target == settings.local_inbox_dir:
            removed = cleanup_empty_inbox_dirs(settings.local_inbox_dir)
            for folder in removed:
                console.print(f"[dim]Cleaned leftover inbox folder: {folder.name}[/dim]")
        genres = load_genres(settings.repo_root)
        staged_albums = inspect_directory(settings.local_staged_dir, genres)
        _print_album_table(
            "Post-ingest verification (staged)", staged_albums, settings.local_staged_dir
        )


@app.command()
def push(
    target: Annotated[
        Path | None,
        typer.Argument(
            help="Optional subfolder inside ~/Music/staged to push (defaults to all staged albums)."
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", "-n", help="Preview rsync diff without transferring.")
    ] = False,
    overwrite: Annotated[
        bool,
        typer.Option(
            "--overwrite",
            help="Allow pushing albums whose folder already exists on the Pi.",
        ),
    ] = False,
    allow_issues: Annotated[
        bool,
        typer.Option(
            "--allow-issues",
            help="Allow pushing albums with missing ReplayGain, cover art, or non-canonical genre.",
        ),
    ] = False,
    clean_staged: Annotated[
        bool,
        typer.Option(
            "--clean-staged",
            help="Remove pushed albums from ~/Music/staged after a successful transfer.",
        ),
    ] = False,
    no_rescan: Annotated[
        bool, typer.Option("--no-rescan", help="Skip triggering LMS incremental rescan after push.")
    ] = False,
) -> None:
    """Additively sync ~/Music/staged to the Pi over SSH/rsync and trigger an LMS rescan."""
    settings = load_settings()
    genres = load_genres(settings.repo_root)

    try:
        relpaths = discover_staged_albums(
            settings.local_staged_dir,
            target.expanduser().resolve() if target else None,
        )
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if not relpaths:
        console.print(f"[dim]No staged albums found in {settings.local_staged_dir}.[/dim]")
        return

    # 1. Inspect metadata readiness before touching the Pi
    summaries = [inspect_album_dir(settings.local_staged_dir / r, genres) for r in relpaths]
    _print_album_table("Staged albums to push", summaries, settings.local_staged_dir)
    flagged = [s for s in summaries if s.issues]
    if flagged and not allow_issues:
        console.print(
            "[yellow]Aborted:[/yellow] Some staged albums have tag/ReplayGain/genre issues. "
            "Fix them first or re-run with `--allow-issues`."
        )
        raise typer.Exit(code=1)

    # 2. Verify Pi USB SSD mount and check destination collisions
    try:
        entry_count = verify_pi_music_mount(settings)
        console.print(
            f"[green]Pi mount verified:[/green] {settings.pi_music_dir} ({entry_count} entries)"
        )
        collisions = find_pi_collisions(settings, relpaths)
    except SyncError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    if collisions:
        console.print("[yellow]Destination collisions already on Pi:[/yellow]")
        for col in collisions:
            console.print(f"  - {settings.pi_music_dir}/{col.as_posix()}")
        if not overwrite:
            console.print(
                "[yellow]Refusing to overwrite existing Pi albums[/yellow] "
                "(protects LMS playlists). Remove colliding albums from ~/Music/staged, "
                "push a specific subfolder, or pass `--overwrite` if intentional."
            )
            raise typer.Exit(code=1)

    # 3. Additive rsync over SSH
    mode = "DRY RUN" if dry_run else "PUSH"
    console.print(
        f"[bold]Running additive rsync [{mode}] -> "
        f"{settings.pi_ssh_host}:{settings.pi_music_dir}[/bold]"
    )
    try:
        rc = run_push_rsync(settings, relpaths, dry_run=dry_run)
    except SyncError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    if rc != 0:
        console.print(f"[red]rsync exited with code {rc}[/red]")
        raise typer.Exit(code=rc)

    if dry_run:
        console.print("[dim]Dry run complete — no files transferred, LMS not rescanned.[/dim]")
        return

    # 4. Trigger LMS incremental rescan
    if not no_rescan:
        try:
            LmsClient(settings.lms_url).trigger_rescan("rescan")
            console.print(f"[green]Triggered LMS incremental rescan[/green] ({settings.lms_url})")
        except LmsError as exc:
            console.print(f"[yellow]Push succeeded, but LMS rescan failed:[/yellow] {exc}")

    # 5. Optional staging cleanup (files + laptop beets staging DB)
    if clean_staged:
        prune_beets_staging_entries(settings.local_staged_dir, relpaths)
        removed = cleanup_staged_albums(settings.local_staged_dir, relpaths)
        console.print(
            f"[dim]Cleaned {len(removed)} album(s) from {settings.local_staged_dir} "
            "and pruned staging beets DB[/dim]"
        )


@app.command()
def retag(
    album_path: Annotated[
        str,
        typer.Argument(
            help="Relative album path under /mnt/lms/music (e.g. 'New_Order/Get_Ready')."
        ),
    ],
    genre: Annotated[str | None, typer.Option("--genre", help="Set genre tag.")] = None,
    artist: Annotated[str | None, typer.Option("--artist", help="Set artist tag.")] = None,
    albumartist: Annotated[
        str | None, typer.Option("--albumartist", help="Set albumartist tag.")
    ] = None,
    album: Annotated[str | None, typer.Option("--album", help="Set album title tag.")] = None,
    year: Annotated[str | None, typer.Option("--year", help="Set date/year tag.")] = None,
    replaygain: Annotated[
        bool, typer.Option("--replaygain", help="Scan & write ReplayGain tags in place via rsgain.")
    ] = False,
    shell: Annotated[
        bool,
        typer.Option(
            "--shell",
            help="Open an interactive shell inside the pulled album folder for manual tag edits.",
        ),
    ] = False,
    allow_noncanonical: Annotated[
        bool,
        typer.Option("--allow-noncanonical", help="Allow setting a genre outside genres.txt."),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", "-n", help="Apply edits locally and preview rsync without pushing."
        ),
    ] = False,
    no_rescan: Annotated[
        bool, typer.Option("--no-rescan", help="Skip triggering LMS rescan after pushing changes.")
    ] = False,
) -> None:
    """Playlist-safe in-place editor: pull album -> edit tags/ReplayGain -> verify paths -> push."""
    settings = load_settings()
    genres = load_genres(settings.repo_root)

    try:
        relpath = normalize_album_relpath(album_path, settings.pi_music_dir)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    edits = TagEdits(
        genre=genre,
        artist=artist,
        albumartist=albumartist,
        album=album,
        year=year,
    )
    if genre is not None and not allow_noncanonical and genre.strip().lower() not in genres:
        console.print(
            f"[red]Genre {genre!r} is not in your canonical genres "
            f"({len(genres)} in genres.txt).[/red] "
            "Pass `--allow-noncanonical` to override."
        )
        raise typer.Exit(code=1)

    if edits.is_empty and not replaygain and not shell:
        console.print(
            "[yellow]No edits specified.[/yellow] Pass at least one of "
            "`--genre`, `--artist`, `--albumartist`, `--album`, `--year`, "
            "`--replaygain`, or `--shell`."
        )
        raise typer.Exit(code=1)

    with tempfile.TemporaryDirectory(prefix="music-ops-retag-") as tmp_dir:
        work_dir = Path(tmp_dir) / "album"
        try:
            console.print(f"[bold]Pulling[/bold] {relpath} from {settings.pi_ssh_host}...")
            pull_album(settings, relpath, work_dir)

            before_paths = snapshot_relative_paths(work_dir)
            if not before_paths:
                console.print(f"[red]No files found under {relpath} on Pi.[/red]")
                raise typer.Exit(code=1)

            before_summary = inspect_album_dir(work_dir, genres)
            _print_album_table("Before edit", [before_summary], work_dir.parent)

            if not edits.is_empty:
                updated = apply_tag_edits(work_dir, edits)
                console.print(f"[green]Updated tags on {updated} track(s) via mutagen.[/green]")

            if replaygain:
                rc = run_replaygain(work_dir)
                if rc != 0:
                    console.print(f"[red]rsgain exited with code {rc}[/red]")
                    raise typer.Exit(code=rc)

            if shell:
                console.print(
                    "[cyan]Opening shell in pulled album folder.[/cyan] "
                    "Edit tags only (do NOT rename/add/delete files); exit shell to continue."
                )
                launch_edit_shell(work_dir)

            # Enforce strict zero-rename invariant before touching the Pi
            after_paths = snapshot_relative_paths(work_dir)
            assert_paths_unchanged(before_paths, after_paths)
            console.print(
                "[green]Filename-invariance check passed[/green] "
                f"({len(after_paths)} files unchanged)."
            )

            after_summary = inspect_album_dir(work_dir, genres)
            _print_album_table("After edit", [after_summary], work_dir.parent)

            push_retagged_album(settings, work_dir, relpath, dry_run=dry_run)
        except (RetagError, PathInvariantError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc

    if dry_run:
        console.print("[dim]Dry run complete — Pi files untouched.[/dim]")
        return

    if not no_rescan:
        try:
            LmsClient(settings.lms_url).trigger_rescan("rescan")
            console.print(f"[green]Triggered LMS incremental rescan[/green] ({settings.lms_url})")
        except LmsError as exc:
            console.print(f"[yellow]Push succeeded, but LMS rescan failed:[/yellow] {exc}")


@app.command()
def mount(
    read_only: Annotated[
        bool, typer.Option("--read-only", "-r", help="Mount read-only for safe browsing.")
    ] = False,
) -> None:
    """Mount /mnt/lms in userspace via sshfs (no sudo)."""
    settings = load_settings()
    try:
        mounted = mount_pi(settings, read_only=read_only)
    except MountError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    if mounted:
        mode = " (read-only)" if read_only else ""
        console.print(
            f"[green]Mounted[/green] {settings.pi_ssh_host}:{settings.pi_lms_root} -> "
            f"{settings.mount_point}{mode}"
        )
    else:
        console.print(f"[dim]Already mounted at {settings.mount_point}[/dim]")


@app.command()
def umount(
    lazy: Annotated[
        bool,
        typer.Option(
            "--lazy",
            "-z",
            help="Lazy unmount (detach immediately when a desktop portal holds the mount busy).",
        ),
    ] = False,
) -> None:
    """Unmount the userspace sshfs Pi mount."""
    settings = load_settings()
    try:
        unmounted = unmount_pi(settings, lazy=lazy)
    except MountError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    if unmounted:
        suffix = " (lazy)" if lazy else ""
        console.print(f"[green]Unmounted[/green] {settings.mount_point}{suffix}")
    else:
        console.print(f"[dim]{settings.mount_point} is not mounted.[/dim]")


@audit_app.command("playlists")
def audit_playlists() -> None:
    """Verify every track path referenced across all LMS .m3u playlists exists on the Pi."""
    settings = load_settings()
    try:
        report = audit_pi_playlists(settings)
    except AuditError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(
        f"Checked [bold]{report.playlists_checked}[/bold] playlists "
        f"([bold]{report.tracks_checked:,}[/bold] local track paths, "
        f"[dim]{report.skipped_uris:,} non-file URIs skipped[/dim])."
    )
    if not report.broken:
        console.print("[green]All playlist references resolve to existing files on disk![/green]")
        return

    table = Table(title=f"Broken Playlist References ({len(report.broken)})")
    table.add_column("Playlist", style="cyan")
    table.add_column("Missing Path", style="yellow")
    for ref in report.broken:
        table.add_row(ref.playlist, ref.missing_path)
    console.print(table)
    raise typer.Exit(code=1)


@audit_app.command("dir")
def audit_dir(
    path: Annotated[
        Path, typer.Argument(help="Local or sshfs-mounted directory to scan for tag/RG/art issues.")
    ],
    issues_only: Annotated[
        bool, typer.Option("--issues-only", help="Only display albums with detected issues.")
    ] = False,
) -> None:
    """Scan a directory for missing ReplayGain, missing artwork, or non-canonical genres."""
    settings = load_settings()
    genres = load_genres(settings.repo_root)
    target = path.expanduser().resolve()
    if not target.is_dir():
        console.print(f"[red]Directory not found:[/red] {target}")
        raise typer.Exit(code=1)

    albums = inspect_directory(target, genres)
    if issues_only:
        albums = [a for a in albums if a.issues]
    _print_album_table("Library Audit", albums, target)


def _print_lms_issues(title: str, issues: tuple[LmsAlbumIssue, ...], limit: int) -> None:
    if not issues:
        console.print(f"[green]{title}: 0 issues[/green]")
        return
    table = Table(title=f"{title} (showing {min(len(issues), limit)} of {len(issues)})")
    table.add_column("Pi Album Path (for `music retag`)", style="cyan")
    table.add_column("Artist")
    table.add_column("Album")
    table.add_column("Detail", style="yellow")
    for item in issues[:limit]:
        table.add_row(item.album_relpath, item.artist, item.album, item.detail)
    console.print(table)


@audit_app.command("lms")
def audit_lms(
    missing_rg: Annotated[
        bool, typer.Option("--missing-rg", help="Show albums missing ReplayGain.")
    ] = False,
    missing_art: Annotated[
        bool, typer.Option("--missing-art", help="Show albums missing cover art.")
    ] = False,
    missing_year: Annotated[
        bool, typer.Option("--missing-year", help="Show albums missing release year.")
    ] = False,
    bad_genre: Annotated[
        bool, typer.Option("--bad-genre", help="Show albums with missing/non-canonical genres.")
    ] = False,
    artists: Annotated[
        bool,
        typer.Option("--artists", help="Show potential inconsistently spelled artist duplicates."),
    ] = False,
    limit: Annotated[int, typer.Option("--limit", ge=1, le=500, help="Max rows per section.")] = 25,
) -> None:
    """Fast whole-library audit via LMS JSON-RPC (ReplayGain, art, year, genre, artists)."""
    settings = load_settings()
    genres = load_genres(settings.repo_root)
    show_all = not any((missing_rg, missing_art, missing_year, bad_genre, artists))

    try:
        report = audit_lms_library(settings, genres, include_artists=show_all or artists)
    except LmsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    summary = Table(
        title=(
            f"LMS Library Audit ({report.tracks_scanned:,} tracks / "
            f"{report.albums_scanned:,} albums)"
        )
    )
    summary.add_column("Check", style="cyan")
    summary.add_column("Count", justify="right", style="bold")
    summary.add_row("Missing ReplayGain (albums)", str(len(report.missing_replaygain)))
    summary.add_row("Missing Cover Art (albums)", str(len(report.missing_coverart)))
    summary.add_row("Missing Year (albums)", str(len(report.missing_year)))
    summary.add_row("Bad / Missing Genre (albums)", str(len(report.bad_genre)))
    if show_all or artists:
        summary.add_row("Near-Duplicate Artist Groups", str(len(report.similar_artists)))
    console.print(summary)

    if show_all or missing_rg:
        _print_lms_issues("Missing ReplayGain", report.missing_replaygain, limit)
    if show_all or missing_art:
        _print_lms_issues("Missing Cover Art", report.missing_coverart, limit)
    if show_all or missing_year:
        _print_lms_issues("Missing Year", report.missing_year, limit)
    if show_all or bad_genre:
        _print_lms_issues("Bad / Missing Genre", report.bad_genre, limit)
    if show_all or artists:
        if not report.similar_artists:
            console.print("[green]Near-Duplicate Artists: 0 groups[/green]")
        else:
            art_table = Table(
                title=(
                    f"Potential Inconsistent Artist Names "
                    f"(showing {min(len(report.similar_artists), limit)} of "
                    f"{len(report.similar_artists)})"
                )
            )
            art_table.add_column("Variant Spellings", style="yellow")
            for group in report.similar_artists[:limit]:
                art_table.add_row("  |  ".join(group))
            console.print(art_table)

    console.print(
        "\n[dim]Tip: fix any album safely in place with: "
        'music retag "<Pi Album Path>" --replaygain | --year YYYY | --genre "..." '
        "(see `music retag --help`)[/dim]"
    )


@app.command()
def backup(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", "-n", help="Preview rclone backup without uploading.")
    ] = False,
    prune: Annotated[
        bool,
        typer.Option(
            "--prune",
            help=(
                "Use `rclone sync --backup-dir remote:Slim_Archive/<date>` instead of "
                "additive `rclone copy`."
            ),
        ),
    ] = False,
    transfers: Annotated[
        int, typer.Option("--transfers", ge=1, le=16, help="Parallel rclone file transfers.")
    ] = 4,
) -> None:
    """Run mount-guarded rclone Google Drive backup directly on the Pi over SSH."""
    settings = load_settings()
    mode = "SYNC (with archive backup-dir)" if prune else "COPY (additive, safe default)"
    if dry_run:
        mode += " [DRY RUN]"
    console.print(
        f"[bold]Running Pi-direct rclone {mode}[/bold]: "
        f"{settings.pi_lms_root} -> {settings.rclone_remote_name}:{settings.rclone_remote_path}"
    )

    if prune and not dry_run:
        confirmed = typer.confirm(
            "Prune mode runs `rclone sync` (moving removed Drive files to Slim_Archive/<date>). "
            "Continue?",
            default=False,
        )
        if not confirmed:
            console.print("[dim]Cancelled.[/dim]")
            raise typer.Exit(code=0)

    rc = run_pi_backup(settings, dry_run=dry_run, prune=prune, transfers=transfers)
    if rc != 0:
        console.print(f"[red]Pi rclone backup exited with code {rc}[/red]")
        raise typer.Exit(code=rc)


if __name__ == "__main__":
    app()
