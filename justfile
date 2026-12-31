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
