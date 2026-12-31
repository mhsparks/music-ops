# Default recipe: show available tasks
default:
    @just --list

# Run all quality checks (ruff lint, ruff format, ty, pytest)
check:
    uv run ruff check .
    uv run ruff format --check .
    uv run ty check
    uv run pytest -v

# Auto-fix lint issues and format code with ruff
fix:
    uv run ruff check --fix .
    uv run ruff format .

# Run pytest (pass extra pytest flags, e.g. `just test -k lms`)
test *args:
    uv run pytest {{args}}

# Run all prek git hooks across tracked files
hooks:
    uv run prek run --all-files

# Sync uv environment and install prek git hook
init:
    uv sync
    uv run prek install

# Render laptop configs from templates + .env
setup *args:
    uv run music setup {{args}}

# Run laptop, Pi SSH, and LMS diagnostics
doctor *args:
    uv run music doctor {{args}}

# Show albums queued in inbox and staged folders
status:
    uv run music status

# Push staged albums to Pi (pass --dry-run, --clean-staged, etc.)
push *args:
    uv run music push {{args}}

# Playlist-safe in-place tag/ReplayGain fix on Pi (`uv run music retag --help`)
retag *args:
    uv run music retag {{args}}

# Audit all LMS .m3u playlists on the Pi for broken paths
audit-playlists:
    uv run music audit playlists

# Fast whole-library LMS audit (pass --missing-rg, --missing-art, --artists, etc.)
audit-lms *args:
    uv run music audit lms {{args}}

# Run Pi-direct Google Drive rclone backup (pass --dry-run, --prune, etc.)
backup *args:
    uv run music backup {{args}}
