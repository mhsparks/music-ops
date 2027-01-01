# Repository development tasks (`music` CLI handles all library operations).

# Default recipe: show available dev tasks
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

# Sync dev venv, install editable global `music` CLI, and install prek git hook
init:
    uv sync
    uv tool install --editable .
    uv run prek install
