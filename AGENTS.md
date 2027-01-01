# AGENTS.md

Concise invariants, platform gotchas, and repo conventions for AI coding agents.
For architecture and user-facing usage, read `README.md` instead of duplicating it here.

## Hard Safety Invariants

- **Never rename, move, or delete existing tracks on the Pi (`/mnt/lms/music`).** 159 LMS `.m3u` playlists depend on exact `/mnt/lms/music/...` file paths.
- **`music push` must stay strictly additive:** never pass `--delete` (the laptop only holds staged albums, not the 1 TB master library). Always keep the Pi mount guard and destination collision check.
- **`music retag` must preserve paths:** keep the before/after `snapshot_relative_paths` invariance guard and `rsync --existing`.
- **`music backup` must default to additive `rclone copy`** behind the `/proc/mounts` + entry-count guard. Destructive pruning stays opt-in (`--prune`) with `--backup-dir`.
- **Public repo secret hygiene:** real hosts/keys/OAuth tokens belong only in gitignored `.env`. Never commit `.env` or rendered `rclone.conf`.

## Platform & Tooling Gotchas

- **piCorePlayer 11 (TinyCore / BusyBox in RAM):**
  - No `mountpoint` binary — always check mounts via `/proc/mounts`.
  - Changes under `/home/tc` only survive reboot after running `pcp bu`; `rsync.tcz` is managed via `tce-load -wi`.
  - Persistent static `rclone` lives on the USB SSD at `/mnt/lms/tools/rclone/rclone` (excluded from Google Drive backups).
- **Config templates use `{{VAR}}`** (not `$VAR`) because `beets` paths and `replace` regexes use `$`. Keep `replace: \s+: _` for legacy artist folder continuity.
- **`beets` quirks:** on `beet import`, `-p` is `--resume` (not pretend) — read-only previews use a disposable temp library DB with `-C -M -W -t`. Keep `beetcamp` `genre` unset/dict (never bool) and `lastgenre` `force: yes`, `keep_existing: yes`, `prefer_specific: yes`.
- **Editable `uv tool` install:** use `resolve_executable()` (checking `Path(sys.executable).parent` without `.resolve()`) when invoking bundled tools like `beet` so global `music` works outside `uv run`.
- **System audio CLIs stay outside `uv`:** Fedora's packaged `whipper`, `abcde`, `rsgain`, `flac`, `ffmpeg`, `sshfs`, and `rclone` are invoked as system binaries.
- **LMS JSON-RPC quirks:** `playlists` requires `itemsPerResponse >= 1` (`["playlists", 0, 1]`) to return `count`; track tags use `X` (`album_replay_gain`), `Y` (`replay_gain`), and `J` (`artwork_track_id`).

## Repo & Workflow Conventions

- **Boundary:** `music` is for library operations; `just` is strictly for repository dev tasks (`check`, `fix`, `test`, `hooks`, `init`). Keep the CLI lean — avoid speculative flags.
- **Quality gate:** run `just check` (`ruff check`, `ruff format --check`, `ty check`, `pytest`) before committing. Add regression tests for new guards or bug fixes.
- **Git & PRs:** use Conventional Commits (`feat:`, `fix:`, `docs:`, `ci:`, `chore:`) on feature branches and open PRs via `gh` rather than pushing directly to `main`.
