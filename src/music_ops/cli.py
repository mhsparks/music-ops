"""Unified CLI entry point (`music`) for music-ops."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from music_ops import __version__
from music_ops.config import load_genres, load_settings, setup_laptop_configs
from music_ops.doctor import run_doctor
from music_ops.ingest import (
    AlbumSummary,
    cleanup_empty_inbox_dirs,
    find_audio_zips,
    inspect_directory,
    run_beet_import,
    safe_extract_zip,
)
from music_ops.rip import (
    build_calibrate_commands,
    build_rip_command,
    detect_optical_drives,
    is_whipper_calibrated,
    run_interactive,
)

app = typer.Typer(
    name="music",
    help="Manage CD ripping, Bandcamp ingest, beets tagging, piCorePlayer/LMS sync, and backups.",
    no_args_is_help=True,
)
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
    """Create staging folders and render laptop configs from templates + .env."""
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
            help="True read-only beets dry run (writes nothing to DB or disk).",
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


# --- Phase 3-5 commands (implemented after piCorePlayer 11 upgrade) ---


@app.command()
def push() -> None:
    """[Phase 3] Additively sync ~/Music/staged to Pi over SSH/rsync and trigger LMS rescan."""
    console.print("[blue]Phase 3 command — scheduled right after piCorePlayer 11 upgrade.[/blue]")


@app.command()
def retag() -> None:
    """[Phase 4] Playlist-safe in-place tag/ReplayGain editor (pull -> edit -> verify -> push)."""
    console.print("[blue]Phase 4 command — scheduled right after Phase 3.[/blue]")


@app.command()
def mount() -> None:
    """[Phase 4] Mount /mnt/lms in userspace via sshfs (no sudo)."""
    console.print("[blue]Phase 4 command — scheduled right after Phase 3.[/blue]")


@app.command()
def audit() -> None:
    """[Phase 4] Audit LMS .m3u playlists for broken paths and scan folders for missing tags."""
    console.print("[blue]Phase 4 command — scheduled right after Phase 3.[/blue]")


@app.command()
def backup() -> None:
    """[Phase 5] Run guarded rclone Google Drive backup directly on the Pi over SSH."""
    console.print("[blue]Phase 5 command — scheduled after piCorePlayer 11 upgrade.[/blue]")


if __name__ == "__main__":
    app()
