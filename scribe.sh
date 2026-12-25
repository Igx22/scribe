#!/bin/bash
set -euo pipefail

# Keep the caller's cwd: relative input/output paths are resolved from there.
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="$APP_DIR/data"
VENV_DIR="$DATA_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python3"
REQUIREMENTS="$APP_DIR/requirements.txt"
FFMPEG_REQUIREMENTS="$APP_DIR/requirements-ffmpeg.txt"
JUDGE_REQUIREMENTS="$APP_DIR/src/judge/requirements.txt"
LAUNCHER_REQUIREMENTS="$APP_DIR/requirements-launcher.txt"
STAMP="$VENV_DIR/.requirements-sha256"
LEGACY_PYTHON="$DATA_DIR/runtime/python/bin/python3"
# Start before platform/setup checks, and keep one supervisor across launcher
# and Python execs. Any available Python 3 can run this standard-library helper.
if [[ "${_SCRIBE_CONSOLE_PARENT:-}" != "$PPID" ]]; then
    for logger_python in "$VENV_PYTHON" "$LEGACY_PYTHON" python3.13 python3.12 python3; do
        if command -v "$logger_python" >/dev/null 2>&1 && \
            "$logger_python" -I -B -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
            if [[ -f "$APP_DIR/src/console_log.py" ]]; then
                exec "$logger_python" -I -B "$APP_DIR/src/console_log.py" /bin/bash "$APP_DIR/scribe.sh" "$@"
            fi
            break
        fi
    done
    echo "WARNING: Console file logging unavailable: Python 3.9+ or src/console_log.py is missing." >&2
fi
OFFLINE=false
SETUP=false
YOUTUBE=false
TG_VIDEO=false
TG_DOWNLOAD=false
JUDGE=false
# No arguments open the launcher window, like --ui.
LAUNCHER=false
[[ "$#" -eq 0 ]] && LAUNCHER=true
for option in "$@"; do
    case "$option" in
        --judge) JUDGE=true ;;
        --offline) OFFLINE=true ;;
        --setup) SETUP=true ;;
        --ui) LAUNCHER=true ;;
        --youtube|--youtube=*) YOUTUBE=true ;;
        --tg-video|--tg-video=*) TG_VIDEO=true ;;
        --tg-video-download|--tg-video-download=*) TG_DOWNLOAD=true ;;
    esac
done

if $OFFLINE && $YOUTUBE; then
    echo "ERROR: --youtube requires online mode. Use -f with the saved video in --offline mode." >&2
    exit 2
fi
if $OFFLINE && { $TG_VIDEO || $TG_DOWNLOAD; }; then
    echo "ERROR: A Telegram download requires online mode. Use -f with the saved video in --offline mode." >&2
    exit 2
fi
# --tg-video-download only saves a video and accepts none of these options, --tg-video only the
# judge. scribe.py rejects the others with a message; install nothing for them before that.
if $TG_DOWNLOAD; then
    JUDGE=false
fi
if $TG_VIDEO || $TG_DOWNLOAD; then
    SETUP=false
    LAUNCHER=false
fi

SYSTEM="$(uname -s)"
# The processor every Python check below expects: platform.machine() of this system.
MACHINE="$(uname -m)"
PROCESSOR="$MACHINE"
if [[ "$SYSTEM" == Darwin && "$MACHINE" == arm64 ]]; then
    PROCESSOR="Apple Silicon"
    MACOS_VERSION="$(sw_vers -productVersion)"
    if [[ "${MACOS_VERSION%%.*}" -lt 14 ]]; then
        echo "Scribe requires macOS 14 or newer." >&2
        exit 2
    fi
elif [[ "$SYSTEM" != Linux || "$MACHINE" != x86_64 ]]; then
    echo "Scribe runs on macOS 14+ with Apple Silicon (M1 or newer) and on Linux x86_64." >&2
    case "$SYSTEM" in
        MINGW*|MSYS*|CYGWIN*)
            echo "On Windows, run Scribe inside WSL2: see \"Windows 11 through WSL2\" in docs/USAGE.md." >&2 ;;
    esac
    exit 2
fi
# Linux takes the CPU builds of torch, torchaudio and torchvision from the PyTorch index:
# PyPI's Linux builds pull in about 3 GB of CUDA packages that Scribe never uses.
PIP_PLATFORM_OPTIONS=()
if [[ "$SYSTEM" == Linux ]]; then
    PIP_PLATFORM_OPTIONS=(--extra-index-url https://download.pytorch.org/whl/cpu)
fi

# The window needs a graphical session; over SSH, for example, Linux has none.
if $LAUNCHER && [[ "$SYSTEM" == Linux && -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
    echo "The launcher window needs a graphical session, and DISPLAY and WAYLAND_DISPLAY are not set." >&2
    echo "Run Scribe from the command line instead, for example:" >&2
    echo "  ./scribe.sh -f ~/Videos/meeting.mkv" >&2
    echo "  ./scribe.sh --youtube \"https://www.youtube.com/watch?v=VIDEO_ID\"" >&2
    echo "  ./scribe.sh --tg-video \"https://t.me/CHANNEL/123\"" >&2
    echo "See ./scribe.sh --help for every option." >&2
    exit 2
fi

# A ready environment can run offline without pip, downloads, or shell activation.
environment_ready() {
    [[ -x "$VENV_PYTHON" && -f "$STAMP" ]] || return 1
    "$VENV_PYTHON" -I -B -c '
import hashlib, platform, sys
from pathlib import Path
valid = (3, 12) <= sys.version_info[:2] < (3, 14) and platform.machine() == sys.argv[3]
valid = valid and sys.prefix != sys.base_prefix
valid = valid and Path(sys.argv[2]).read_text().strip() == hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()
sys.exit(not valid)
' "$REQUIREMENTS" "$STAMP" "$MACHINE" 2>/dev/null
}

prepare_ffmpeg() {
    if "$VENV_PYTHON" -I -B "$APP_DIR/src/media_input.py" --prepare-ffmpeg; then
        return
    fi
    echo "Installing bundled FFmpeg (no compatible system FFmpeg found)..."
    "$VENV_PYTHON" -I -B -m pip install --disable-pip-version-check --no-input --force-reinstall \
        --only-binary=:all: --cache-dir "$DATA_DIR/.cache/pip" -r "$FFMPEG_REQUIREMENTS"
}

# The debate judge's two packages stay out of requirements.txt: only --judge runs need them.
prepare_judge() {
    if ! $JUDGE || $OFFLINE || "$VENV_PYTHON" -I -B -c 'import jinja2, jsonschema' 2>/dev/null; then
        return
    fi
    echo "Installing debate judge dependencies (internet required on the first run)..."
    "$VENV_PYTHON" -I -B -m pip install --disable-pip-version-check --no-input \
        --cache-dir "$DATA_DIR/.cache/pip" -r "$JUDGE_REQUIREMENTS"
}

# The launcher window's packages stay out of requirements.txt, which installs wheels only:
# proxy_tools, and PyGObject on Linux, exist only as source. An existing installation gets
# them on the first window, without reinstalling everything.
prepare_launcher() {
    if ! { $SETUP || $LAUNCHER; } || "$VENV_PYTHON" -I -B -c 'import webview' 2>/dev/null; then
        return
    fi
    if $OFFLINE; then
        if $LAUNCHER; then
            echo "The launcher window is not installed. Run ./scribe.sh --setup online first." >&2
            exit 2
        fi
        return
    fi
    # PyGObject builds from source on Linux: without a compiler and pkg-config the build cannot
    # start, so skip pip's wall of build errors and the minutes it spends on every --setup.
    if [[ "$SYSTEM" == Linux ]] && ! linux_build_tools; then
        linux_launcher_unavailable "The launcher window is not installed: no C compiler (cc or gcc) or no pkg-config in PATH."
        return
    fi
    echo "Installing the launcher window (internet required on the first run)..."
    if "$VENV_PYTHON" -I -B -m pip install --disable-pip-version-check --no-input \
        --cache-dir "$DATA_DIR/.cache/pip" -r "$LAUNCHER_REQUIREMENTS"; then
        return
    fi
    if [[ "$SYSTEM" == Linux ]]; then
        linux_launcher_unavailable "Cannot install the launcher window." \
            "If those packages are installed, connect to the internet."
        return
    fi
    echo "Cannot install the launcher window. Connect to the internet and run ./scribe.sh --setup," >&2
    echo "or pass -f FILE, --youtube URL or --tg-video URL to run without the window." >&2
    exit 2
}

linux_build_tools() {
    { command -v cc || command -v gcc; } >/dev/null 2>&1 && command -v pkg-config >/dev/null 2>&1
}

# The command line works without the window: --setup goes on, the window itself cannot open.
# $1 says what happened; an optional $2 adds a cause to check before running --setup again.
linux_launcher_unavailable() {
    echo "$1" >&2
    echo "The window on Linux builds PyGObject, which needs the system GTK, WebKitGTK and compiler packages." >&2
    echo "On Ubuntu: sudo apt install build-essential pkg-config python3-dev libcairo2-dev" >&2
    echo "libgirepository1.0-dev gir1.2-gtk-3.0 gir1.2-webkit2-4.1" >&2
    if [[ -n "${2:-}" ]]; then
        echo "$2" >&2
    fi
    echo "Then run ./scribe.sh --setup again." >&2
    if ! $LAUNCHER; then
        echo "WARNING: Setup continues without the window; pass -f FILE, --youtube URL or --tg-video URL to run Scribe." >&2
        return
    fi
    echo "Until then, pass -f FILE, --youtube URL or --tg-video URL to run without the window." >&2
    exit 2
}

if environment_ready; then
    if $SETUP && ! $OFFLINE; then
        prepare_ffmpeg
    fi
    prepare_judge
    prepare_launcher
    exec "$VENV_PYTHON" -I -B "$APP_DIR/src/scribe.py" "$@"
fi

# Compatibility for an existing prepared bundle. A new Git clone has no runtime/.
# --setup always builds the new environment from a separately installed Python.
if ! $SETUP && [[ ! -d "$VENV_DIR" && -x "$LEGACY_PYTHON" ]]; then
    exec "$LEGACY_PYTHON" -I -B "$APP_DIR/src/scribe.py" "$@"
fi

if $OFFLINE; then
    echo "Offline environment is not ready. Run ./scribe.sh --setup online first." >&2
    exit 2
fi
if [[ ! -x "$VENV_PYTHON" ]]; then
    SYSTEM_PYTHON=""
    for candidate in python3.13 python3.12 python3; do
        if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -I -B -c \
           'import platform,sys; sys.exit(not ((3,12) <= sys.version_info[:2] < (3,14) and platform.machine()==sys.argv[1]))' \
           "$MACHINE" 2>/dev/null; then
            SYSTEM_PYTHON="$(command -v "$candidate")"
            break
        fi
    done
    if [[ -z "$SYSTEM_PYTHON" && "$SYSTEM" == Linux ]]; then
        echo "Python 3.12–3.13 is required by WhisperX; none was found in PATH as python3.13, python3.12 or python3." >&2
        echo "On Ubuntu 24.04: sudo apt install python3 python3-venv" >&2
        echo "On a newer Ubuntu, whose python3 is 3.14 or later, install Python 3.13 in your home folder" >&2
        echo "without touching the system one, for example with uv: uv python install 3.13" >&2
        echo "and make sure the folder holding python3.13, usually ~/.local/bin, is in PATH." >&2
        echo "Then run ./scribe.sh --setup. See README.md for installation from scratch." >&2
        exit 2
    elif [[ -z "$SYSTEM_PYTHON" ]]; then
        echo "Python 3.12–3.13 for Apple Silicon is required by WhisperX." >&2
        echo "Install it with: brew install python@3.13" >&2
        echo "Then run ./scribe.sh --setup. See README.md for installation from scratch." >&2
        exit 2
    fi
    if ! "$SYSTEM_PYTHON" -I -B -c 'import ensurepip, venv' 2>/dev/null; then
        echo "$SYSTEM_PYTHON cannot create a virtual environment: its venv or ensurepip module is missing." >&2
        if [[ "$SYSTEM" == Linux ]]; then
            echo "On Ubuntu: sudo apt install python3-venv, or the python3.X-venv package of that Python." >&2
        fi
        echo "Then run ./scribe.sh --setup again." >&2
        exit 2
    fi
    mkdir -p "$DATA_DIR"
    echo "Creating an isolated Python environment in $VENV_DIR..."
    "$SYSTEM_PYTHON" -I -B -m venv --symlinks "$VENV_DIR"
fi

if ! "$VENV_PYTHON" -I -B -c \
    'import platform,sys; sys.exit(not ((3,12) <= sys.version_info[:2] < (3,14) and platform.machine()==sys.argv[1]))' \
    "$MACHINE"; then
    echo "data/.venv uses an unsupported Python. Recreate it using Python 3.12–3.13 for $PROCESSOR." >&2
    exit 2
fi
mkdir -p "$DATA_DIR/.cache/pip"
echo "Installing Scribe dependencies (internet required on the first run)..."
"$VENV_PYTHON" -I -B -m pip install --disable-pip-version-check --no-input \
    --only-binary=:all: --cache-dir "$DATA_DIR/.cache/pip" ${PIP_PLATFORM_OPTIONS[@]+"${PIP_PLATFORM_OPTIONS[@]}"} \
    -r "$REQUIREMENTS"
prepare_ffmpeg
"$VENV_PYTHON" -I -B -c \
    'import hashlib,sys; from pathlib import Path; Path(sys.argv[2]).write_text(hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest()+"\n")' \
    "$REQUIREMENTS" "$STAMP"
prepare_judge
prepare_launcher
exec "$VENV_PYTHON" -I -B "$APP_DIR/src/scribe.py" "$@"
