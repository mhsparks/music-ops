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

## Workflows

Use **`music`** from any directory (`music --help` lists all commands alphabetically). Everything falls into three workflows:

### 1. Add new music (`rip` / `unpack` → `ingest` → `status` → `push`)

```bash
# From CD (one-time per drive: `music rip --calibrate`)
music rip                       # uses whipper by default, or `--ripper abcde`

# Or from Bandcamp downloads (finds audio .zips in ~/Downloads, ignores non-music zips)
music unpack

# Preview matches read-only, then tag/fetch art/ReplayGain into ~/Music/staged
music ingest -p                 # disposable temp DB + -C -M -W -t (writes nothing)
music ingest                    # interactive beets + beetcamp + lastgenre + ffmpeg RG
music status                    # check staged albums for RG, cover art, canonical genres

# Preview & push additively to the Pi, trigger LMS rescan, and clean local staging + beets DB
music push --dry-run
music push --clean-staged
```

### 2. Audit & update existing tags (`audit` → `retag` / `mount` / `umount`)

Existing files on `/mnt/lms/music` are **never renamed or moved** so LMS `.m3u` playlists stay intact.

```bash
# Spot issues across the full LMS library or verify all .m3u playlist paths
music audit lms                 # ReplayGain, cover art, year, genre, near-duplicate artists
music audit playlists           # verifies every local track path in /mnt/lms/playlists/*.m3u

# Album-level playlist-safe fixes (pull -> edit -> verify zero renames -> rsync --existing -> rescan)
music retag "Artist/Album" --replaygain --dry-run
music retag "Artist/Album" --genre "Indie Pop" --year 2024 --replaygain

# Per-track manual edits (still protected by the filename-invariance guard)
music retag "Various/Some_Comp" --shell

# Ad-hoc browsing or batch edits over userspace sshfs (no sudo; supports --read-only)
music mount
music umount
```

**Quick manual tag pointers** (when using `music retag --shell` or `music mount`):
- **FLAC (`metaflac`):**
  ```bash
  metaflac --list --block-type=VORBIS_COMMENT track.flac
  metaflac --remove-tag=ARTIST --set-tag="ARTIST=Correct Artist" track.flac
  ```
- **MP3 (`mid3v2`, bundled with `mutagen`):**
  ```bash
  mid3v2 -l track.mp3
  mid3v2 -a "Correct Artist" track.mp3     # only updates TPE1; leaves TPE2/albumartist alone
  ```
- **Ghost artist/albumartist tags on legacy MP3s (APEv2):** Older `mp3gain` runs can leave `APEv2` blocks at the end of MP3s that `mid3v2` doesn't show but LMS still reads. Strip just the APEv2 block (leaving ID3v2 intact) via `mutagen`:
  ```bash
  python -c "from mutagen.apev2 import delete; delete('track.mp3')"
  ```

### 3. Back up to Google Drive (`backup`)

Run after adding music or updating tags — executes `rclone` directly on the Pi over Ethernet behind a `/proc/mounts` + library-size guard:

```bash
music backup --dry-run          # preview additive `rclone copy`
music backup                    # copy new/updated files Pi -> Google Drive

# Optional: tidy renamed/removed Drive files into remote:Slim_Archive/<YYYY-MM-DD>
music backup --prune --dry-run
music backup --prune
```

**Google Drive OAuth tip:** Follow [rclone's custom client ID guide](https://rclone.org/drive/#making-your-own-client-id) once to create a personal Google Cloud OAuth Desktop App (`RCLONE_GDRIVE_CLIENT_ID` / `RCLONE_GDRIVE_CLIENT_SECRET`), and set the OAuth consent screen Publishing Status to **In production** (otherwise Google expires refresh tokens every 7 days). To generate or refresh `RCLONE_GDRIVE_TOKEN` anytime without touching Cloud Console:

```bash
rclone authorize "drive" "$RCLONE_GDRIVE_CLIENT_ID" "$RCLONE_GDRIVE_CLIENT_SECRET"
```

Paste the returned JSON into `.env` (and your password manager), then run `music setup --pi`.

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
