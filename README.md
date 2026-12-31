# music-ops

A personal, reproducible toolkit and configuration repo for managing a ~1 TB FLAC/MP3 music collection hosted on a **Raspberry Pi ([piCorePlayer](https://www.picoreplayer.org/) + [Lyrion Music Server](https://lyrion.org/))**, managed from a Linux laptop using **Python ([uv](https://docs.astral.sh/uv/))**, **[beets](https://beets.io/) + [beetcamp](https://github.com/snejus/beetcamp)**, **[whipper](https://github.com/whipper-team/whipper) / [abcde](https://abcde.einval.com/)**, **[mutagen](https://mutagen.readthedocs.io/)**, and **[rclone](https://rclone.org/)**.

## Architecture Overview

- **Master library (~1 TB):** USB SSD mounted at `/mnt/lms/music/` on a Raspberry Pi 4 running piCorePlayer & Lyrion Music Server (LMS).
- **Playlists:** Saved as `#EXTM3U` files under `/mnt/lms/playlists/`. Existing tracks on the Pi are **never renamed or moved** so playlists stay intact.
- **Laptop (management & staging only):** Never mirrors the full library. New CD rips and Bandcamp downloads pass through `~/Music/inbox` → `beets` (`~/Music/staged`) → additive `rsync` over SSH to the Pi → automatic LMS incremental rescan.
- **Cloud backup:** `rclone copy` running directly on the Pi over Ethernet to Google Drive (backing up music, playlists, and LMS prefs while excluding caches), behind a mount/sanity pre-flight guard.

```text
Audio CD (whipper / abcde) ─┐
                            ├─► ~/Music/inbox ─► beets + beetcamp ─► ~/Music/staged
Bandcamp .zip (unpack)     ─┘                                              │
                                                        additive SSH rsync │ + LMS JSON-RPC rescan
                                                                           ▼
                                             Pi USB SSD (/mnt/lms/music) ──► Google Drive (rclone on Pi)
```

## Quickstart (Fedora Workstation)

1. **Install system packages and sync the Python environment:**
   ```bash
   ./scripts/bootstrap-laptop.sh
   ```
2. **Configure local environment & secrets:**
   Edit `.env` (created from `.env.example`, gitignored — keep a copy in Bitwarden or your password manager) and set `LASTFM_API_KEY` and your Pi/LMS settings.
3. **Render configs & create staging directories:**
   ```bash
   uv run music setup
   ```
4. **Verify laptop, SSH, and LMS connectivity:**
   ```bash
   uv run music doctor
   ```

*(Tip: run `uv tool install --editable .` if you want `music` available globally on your `PATH` without prefixing `uv run`.)*

## Daily Workflow

| Step | Command | What it does |
| --- | --- | --- |
| Rip a CD | `uv run music rip` | Rips inserted CD to `~/Music/inbox` via `whipper` (or `--ripper abcde`). First time with a drive: `uv run music rip --calibrate`. |
| Unpack Bandcamp | `uv run music unpack` | Finds audio `.zip` downloads in `~/Downloads` (ignoring non-music zips) and extracts each cleanly into `~/Music/inbox/`. |
| Preview tagging | `uv run music ingest -p` | Runs `beets` in true read-only `--pretend` mode (writes nothing to DB or disk). |
| Tag & stage | `uv run music ingest` | Interactive `beets` import (`musicbrainz`, `bandcamp`/`beetcamp`, `lastgenre` against `config/beets/genres.txt`, `fetchart`, `embedart`, `ffmpeg` ReplayGain) into `~/Music/staged`, followed by a `mutagen` readiness report. |
| Check queue | `uv run music status` | Lists albums waiting in `inbox` and `staged` with ReplayGain, cover art, and canonical genre checks. |
| Push to Pi | `uv run music push` | *(Phase 3)* Additive `rsync` over SSH + automatic LMS incremental rescan. |
| Fix existing tags | `uv run music retag` | *(Phase 4)* Pull album → edit with `mutagen`/`rsgain` → assert zero filename changes → `rsync --existing` push back. |
| Cloud backup | `uv run music backup` | *(Phase 5)* Mount-guarded `rclone copy` directly on the Pi over SSH. |

## CD Ripping: `whipper` vs `abcde`

`music rip` wraps both tools into the same `~/Music/inbox` → `beets` pipeline so you can pick the right trade-off per disc (configure `DEFAULT_RIPPER` in `.env`, or override per run with `--ripper abcde` / `--ripper whipper`):

| Tool | Best for | Trade-offs |
| --- | --- | --- |
| **[whipper](https://github.com/whipper-team/whipper)** | Verified, bit-perfect archival rips. Calibrates drive read-offset, defeats audio caching, runs test-and-copy CRC checks, and verifies tracks against [AccurateRip](https://www.accuraterip.com/). | Slower (~6–12 min/disc), requires one-time drive calibration (`music rip --calibrate`), and strictly rejects tracks that fail CRC matching (e.g. heavily scratched second-hand CDs). |
| **[abcde](https://abcde.einval.com/)** | Fast, forgiving rips (including worn or scratched discs where a best-effort `cdparanoia` pass is preferred). Configured non-interactively (`INTERACTIVE=n`) so `beets` handles final tagging once. | Single-pass rip without AccurateRip verification or rip logs, so quiet read glitches can go unnoticed. |

## Config & Secret Hygiene

- Real secrets (`LASTFM_API_KEY`, `rclone` OAuth credentials/tokens) live **only** in `.env` (gitignored).
- `music setup` renders `~/.config/beets/config.yaml` with `chmod 600` from `config/beets/config.yaml.tmpl` and installs `config/beets/genres.txt`, `~/.abcde.conf`, and `~/.config/whipper/whipper.conf` (without clobbering existing calibrated drive offsets).
- Filenames keep `replace: \s+: _` in `beets` so newly ingested albums merge cleanly into existing `Artist_Name/` directories on the Pi and Google Drive.

## Development

Run all checks (`ruff`, `ty`, `pytest`) in one command with **`just`**:

```bash
just          # list all recipes
just check    # ruff check + ruff format --check + ty check + pytest
just fix      # auto-fix & format with ruff
just hooks    # run all prek pre-commit hooks across tracked files
```

Install the git pre-commit hook once (via **`prek`**, the Rust `pre-commit` replacement):

```bash
just init     # runs `uv sync` and `uv run prek install`
```
