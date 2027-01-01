# music-ops

A personal, reproducible toolkit and configuration repo for managing a large FLAC/MP3 music collection hosted on a **Raspberry Pi ([piCorePlayer](https://www.picoreplayer.org/) + [Lyrion Music Server](https://lyrion.org/))**, managed from a Linux laptop using **Python ([uv](https://docs.astral.sh/uv/))**, **[beets](https://beets.io/) + [beetcamp](https://github.com/snejus/beetcamp)**, **[whipper](https://github.com/whipper-team/whipper) / [abcde](https://abcde.einval.com/)**, **[mutagen](https://mutagen.readthedocs.io/)**, and **[rclone](https://rclone.org/)**.

## Architecture Overview

- **Master library:** USB SSD mounted at `/mnt/lms/music/` on a Raspberry Pi 4 running piCorePlayer & Lyrion Music Server (LMS) — too large to mirror on the laptop.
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

## Quickstart

### 1. Laptop setup (Fedora Workstation)
1. **Install system packages, sync dependencies, and install the `music` CLI globally:**
   ```bash
   ./scripts/bootstrap-laptop.sh
   ```
   *(This runs `uv tool install --editable .` so `music` is available on your `PATH` from any directory while tracking edits in this repo. Optional: run `music --install-completion` for shell tab completion.)*
2. **Configure local environment & secrets:**
   Edit `.env` (created from `.env.example`, gitignored — keep a copy in Bitwarden or your password manager) and set `LASTFM_API_KEY`, Pi/LMS settings, and `RCLONE_GDRIVE_*` credentials.
3. **Render laptop configs & create staging directories:**
   ```bash
   music setup
   ```

### 2. Raspberry Pi setup (piCorePlayer 11, 64-bit)
1. **Install `rsync.tcz` and persistent static `rclone` on the Pi USB SSD:**
   ```bash
   ./scripts/setup-pi.sh
   ```
2. **Deploy `rclone.conf` (`chmod 600`) & `exclude.txt` to the Pi and persist via `pcp bu`:**
   ```bash
   music setup --pi
   ```
3. **Verify laptop, SSH, Pi tools, and LMS connectivity:**
   ```bash
   music doctor
   ```

## Daily Workflow

Use **`music`** from any directory for all library operations (`music --help` lists all commands alphabetically):

| Step | Command | What it does |
| --- | --- | --- |
| Rip a CD | `music rip` | Rips inserted CD to `~/Music/inbox` via `whipper` (or `--ripper abcde`). First time with a drive: `music rip --calibrate`. |
| Unpack Bandcamp | `music unpack` | Finds audio `.zip` downloads in `~/Downloads` (ignoring non-music zips) and extracts each cleanly into `~/Music/inbox/`. |
| Preview tagging | `music ingest -p` | True read-only `beets` match preview (uses a disposable temp DB + `-C -M -W -t`). |
| Tag & stage | `music ingest` | Interactive `beets` import (`musicbrainz`, `bandcamp`/`beetcamp`, `lastgenre` against `config/beets/genres.txt`, `fetchart`, `embedart`, `ffmpeg` ReplayGain) into `~/Music/staged`, auto-cleans leftover inbox dirs, and prints a `mutagen` readiness report. |
| Check queue | `music status` | Lists albums waiting in `inbox` and `staged` with ReplayGain, cover art, and canonical genre checks. |
| Push to Pi | `music push --dry-run` / `music push` | Verifies Pi SSD mount & checks destination collisions, runs strictly additive `rsync` over SSH (`--chmod=F644,D755`, never `--delete`), triggers an LMS incremental rescan, and optionally cleans staging (`--clean-staged`). |
| Fix existing tags | `music retag Artist/Album --genre "Indie Pop" --replaygain` | Pulls album locally, applies `mutagen`/`rsgain` (or `--shell`) edits, **asserts zero filename changes** (protecting LMS playlists), pushes back with `rsync --existing`, and rescans LMS. |
| Browse Pi (ad-hoc) | `music mount` / `music umount` | Userspace `sshfs` mount (no `sudo`, supports `--read-only`). |
| Audit playlists | `music audit playlists` | Checks every local track reference across all `/mnt/lms/playlists/*.m3u` files on the Pi for missing/broken paths. |
| Audit library | `music audit lms` | Fast whole-library scan via LMS JSON-RPC for missing ReplayGain, cover art, years, bad genres, and near-duplicate artist names (`--missing-rg`, `--missing-art`, `--missing-year`, `--bad-genre`, `--artists`). |
| Cloud backup | `music backup --dry-run` / `music backup` | Runs mount-guarded `rclone copy` directly on the Pi over Ethernet (`Pi -> Google Drive`, zero laptop round-trip). Optional `--prune` uses `rclone sync --backup-dir remote:Slim_Archive/<date>`. |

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

Use **`just`** strictly for repository development tasks (`music` handles all library operations):

```bash
just          # list all dev recipes
just check    # ruff check + ruff format --check + ty check + pytest
just fix      # auto-fix & format with ruff
just test     # run pytest (accepts extra flags, e.g. `just test -k lms`)
just hooks    # run all prek pre-commit hooks across tracked files
just init     # uv sync + editable global `music` install + prek git hook
```
