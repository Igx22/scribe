#!/bin/bash
set -euo pipefail

# Keep the caller's cwd: relative transcript, cache and report paths are resolved from there.
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$APP_DIR/data"
VENV_PYTHON="$DATA_DIR/.venv/bin/python3"
REQUIREMENTS="$APP_DIR/src/judge/requirements.txt"

if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "The Python environment is not ready. Run ./scribe.sh --setup first." >&2
    exit 2
fi
if ! "$VENV_PYTHON" -I -B -c 'import jinja2, jsonschema' 2>/dev/null; then
    echo "Installing judge dependencies (internet required on the first run)..."
    "$VENV_PYTHON" -I -B -m pip install --disable-pip-version-check --no-input \
        --cache-dir "$DATA_DIR/.cache/pip" -r "$REQUIREMENTS"
fi
exec "$VENV_PYTHON" -I -B "$APP_DIR/src/judge" "$@"
