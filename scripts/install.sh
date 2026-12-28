#!/usr/bin/env bash
# StemStudio AI Terminal (TUI) - one-line installer for macOS and Linux.
#
# Checks OS/architecture, Python 3.10+, and FFmpeg, then installs the Textual
# TUI package into an isolated virtual environment. It never overwrites the
# shared models folder or any existing Desktop app data.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.sh | bash
#   bash scripts/install.sh [--dry-run] [--install-root DIR] [--source-dir DIR]
#
# Options:
#   --install-root DIR     Install into DIR (default: per-user data folder).
#   --source-dir DIR       Install from a local checkout instead of downloading.
#   --ref REF              Git branch/tag to download (default: main).
#   --skip-ffmpeg-check    Continue even if FFmpeg is missing.
#   --no-path-update       Do not create a launcher in ~/.local/bin.
#   --dry-run              Print the plan and exit without changing anything.
#   -h, --help             Show this help.

set -euo pipefail

REPO="mrchanchanppth-pixel/AWER"
REF="main"
INSTALL_ROOT=""
SOURCE_DIR=""
SKIP_FFMPEG_CHECK=0
NO_PATH_UPDATE=0
DRY_RUN=0

say() { printf '[stemstudio] %s\n' "$*"; }
ok() { printf '[stemstudio] %s\n' "$*"; }
warn() { printf '[stemstudio] Warning: %s\n' "$*" >&2; }
die() { printf '[stemstudio] ERROR: %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,22p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//' || true
}

while [ $# -gt 0 ]; do
    case "$1" in
        --install-root)
            [ $# -ge 2 ] || die "--install-root needs a directory"
            INSTALL_ROOT="$2"; shift 2 ;;
        --source-dir)
            [ $# -ge 2 ] || die "--source-dir needs a directory"
            SOURCE_DIR="$2"; shift 2 ;;
        --ref)
            [ $# -ge 2 ] || die "--ref needs a branch or tag"
            REF="$2"; shift 2 ;;
        --skip-ffmpeg-check) SKIP_FFMPEG_CHECK=1; shift ;;
        --no-path-update) NO_PATH_UPDATE=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "Unknown option: $1 (try --help)" ;;
    esac
done

# ------------------------------------------------------------------ OS / arch

OS_NAME="$(uname -s 2>/dev/null || echo unknown)"
ARCH_NAME="$(uname -m 2>/dev/null || echo unknown)"

case "$OS_NAME" in
    Darwin)
        PLATFORM="macos"
        case "$ARCH_NAME" in
            arm64|aarch64)
                PLATFORM_LABEL="macOS $(sw_vers -productVersion 2>/dev/null || echo '12+') (Apple Silicon, arm64)"
                ;;
            x86_64|amd64)
                PLATFORM_LABEL="macOS $(sw_vers -productVersion 2>/dev/null || echo '12+') (Intel, x86_64)"
                ;;
            *)
                die "Unsupported macOS architecture: $ARCH_NAME. StemStudio AI Terminal needs Apple Silicon (arm64) or Intel (x86_64)."
                ;;
        esac
        if [ -z "$INSTALL_ROOT" ]; then
            INSTALL_ROOT="$HOME/Library/Application Support/StemStudioAI"
        fi
        MODELS_DIR="$HOME/Library/Application Support/StemStudioAI/models"
        FFMPEG_HINT="brew install ffmpeg"
        ;;
    Linux)
        PLATFORM="linux"
        case "$ARCH_NAME" in
            x86_64|amd64)
                PLATFORM_LABEL="Linux (x86_64)"
                ;;
            aarch64|arm64)
                PLATFORM_LABEL="Linux (arm64)"
                ;;
            *)
                die "Unsupported Linux architecture: $ARCH_NAME. StemStudio AI Terminal needs x86_64 or arm64."
                ;;
        esac
        if [ -z "$INSTALL_ROOT" ]; then
            INSTALL_ROOT="${XDG_DATA_HOME:-$HOME/.local/share}/StemStudioAI"
        fi
        MODELS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/StemStudioAI/models"
        FFMPEG_HINT="sudo apt install ffmpeg  (or: sudo dnf install ffmpeg / sudo pacman -S ffmpeg)"
        ;;
    *)
        die "Unsupported operating system: $OS_NAME. This installer supports macOS 12+ and Linux. On Windows use scripts/install.ps1."
        ;;
esac

ok "Platform detected: $PLATFORM_LABEL"
if [ "$PLATFORM" = "macos" ]; then
    if [ "$ARCH_NAME" = "arm64" ] || [ "$ARCH_NAME" = "aarch64" ]; then
        say "Apple Silicon note: High (RoFormer) runs fastest with PyTorch MPS acceleration when available; CPU works on every Mac."
    else
        say "Intel Mac note: separation runs on CPU with MPS acceleration when PyTorch supports it; expect slower High-quality runs."
    fi
else
    say "Linux note: CPU works everywhere. NVIDIA CUDA can be enabled by installing a CUDA build of PyTorch (see docs)."
fi

# ------------------------------------------------------------------ Python 3.10+

PYTHON_BIN=""
PYTHON_VERSION=""
for candidate in "${STEMSTUDIO_SETUP_PYTHON:-}" python3 python; do
    [ -n "$candidate" ] || continue
    command -v "$candidate" >/dev/null 2>&1 || continue
    if probe="$("$candidate" -c 'import sys; print(sys.version_info[0]); print(sys.version_info[1]); print(sys.executable)' 2>/dev/null)"; then
        major="$(printf '%s\n' "$probe" | sed -n '1p')"
        minor="$(printf '%s\n' "$probe" | sed -n '2p')"
        real="$(printf '%s\n' "$probe" | sed -n '3p')"
        if [ "$major" = "3" ] && [ "$minor" -ge 10 ] 2>/dev/null; then
            PYTHON_BIN="$real"
            PYTHON_VERSION="3.$minor"
            break
        fi
    fi
done
[ -n "$PYTHON_BIN" ] || die "Python 3.10 or newer was not found. On macOS install it from https://www.python.org/downloads/ or 'brew install python@3.12'; on Linux use your package manager (python3 + python3-venv), then re-run this installer."
ok "Python $PYTHON_VERSION found: $PYTHON_BIN"
if [ "${PYTHON_VERSION#3.}" -ge 13 ] 2>/dev/null; then
    warn "Python $PYTHON_VERSION detected. audio-separator 0.49.2 is best supported on Python 3.10-3.12; the TUI will still install."
fi
"$PYTHON_BIN" -c 'import venv, ensurepip' >/dev/null 2>&1 || die "Python $PYTHON_VERSION is missing the venv/ensurepip modules. On Debian/Ubuntu install 'python3-venv' and re-run."

# ------------------------------------------------------------------ FFmpeg

FFMPEG_LABEL=""
if [ -n "${STEMSTUDIO_FFMPEG:-}" ] && [ -x "${STEMSTUDIO_FFMPEG}" ]; then
    FFMPEG_LABEL="${STEMSTUDIO_FFMPEG} (STEMSTUDIO_FFMPEG)"
elif command -v ffmpeg >/dev/null 2>&1; then
    FFMPEG_LABEL="$(command -v ffmpeg)"
fi
if [ -z "$FFMPEG_LABEL" ]; then
    if [ "$SKIP_FFMPEG_CHECK" -eq 1 ]; then
        warn "FFmpeg was not found (check skipped). Install it before running a separation: $FFMPEG_HINT"
    else
        die "FFmpeg was not found. Install it first: $FFMPEG_HINT - then re-run this installer."
    fi
else
    ok "FFmpeg found: $FFMPEG_LABEL"
fi

# ------------------------------------------------------------------ locate source

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)"
SOURCE=""
if [ -n "$SOURCE_DIR" ]; then
    [ -f "$SOURCE_DIR/pyproject.toml" ] || die "SourceDir does not contain pyproject.toml: $SOURCE_DIR"
    SOURCE="$(cd "$SOURCE_DIR" && pwd)"
elif [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/../pyproject.toml" ] && [ -d "$SCRIPT_DIR/../stemstudio_tui" ]; then
    SOURCE="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
LOCAL_SOURCE=0
if [ -n "$SOURCE" ]; then LOCAL_SOURCE=1; fi

DOWNLOAD_URL="https://github.com/${REPO}/archive/refs/heads/${REF}.tar.gz"
if [ "$LOCAL_SOURCE" -eq 0 ]; then
    SOURCE_LABEL="GitHub branch '${REF}' (${DOWNLOAD_URL})"
else
    SOURCE_LABEL="$SOURCE"
fi

VENV_DIR="$INSTALL_ROOT/tui-venv"
VENV_PYTHON="$VENV_DIR/bin/python"
LAUNCHER="$VENV_DIR/bin/stemstudio"
BIN_DIR="$INSTALL_ROOT/bin"
LINK_PATH="$HOME/.local/bin/stemstudio"

# ------------------------------------------------------------------ plan / dry run

say "StemStudio AI Terminal installer (${PLATFORM})"
printf '  Install root : %s\n' "$INSTALL_ROOT"
printf '  Virtual env  : %s\n' "$VENV_DIR"
printf '  Source       : %s\n' "$SOURCE_LABEL"
printf '  Worker       : TUI virtual environment worker (audio-separator[cpu]==0.49.2, audioread==3.1.0, numpy, soundfile)\n'
printf '  FFmpeg       : %s\n' "${FFMPEG_LABEL:-not checked}"
printf '  Models folder: %s (shared across runs, never overwritten by this installer)\n' "$MODELS_DIR"
if [ "$NO_PATH_UPDATE" -eq 0 ]; then
    printf '  Launcher     : %s (linked from %s if possible)\n' "$BIN_DIR/stemstudio" "$LINK_PATH"
fi
if [ "$DRY_RUN" -eq 1 ]; then
    ok "Dry run complete - no changes were made."
    exit 0
fi

# ------------------------------------------------------------------ download source (one-line install)

TEMP_ROOT=""
cleanup() {
    if [ -n "$TEMP_ROOT" ] && [ -d "$TEMP_ROOT" ]; then
        rm -rf "$TEMP_ROOT"
    fi
}
trap cleanup EXIT

if [ "$LOCAL_SOURCE" -eq 0 ]; then
    say "Downloading StemStudio AI source (${REF}) from GitHub..."
    TEMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/stemstudio-install-XXXXXX")"
    ARCHIVE="$TEMP_ROOT/source.tar.gz"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$DOWNLOAD_URL" -o "$ARCHIVE" || die "Could not download $DOWNLOAD_URL"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$ARCHIVE" "$DOWNLOAD_URL" || die "Could not download $DOWNLOAD_URL"
    else
        die "Neither curl nor wget is available. Install one, or clone the repository and run scripts/install.sh from it."
    fi
    mkdir -p "$TEMP_ROOT/src"
    tar -xzf "$ARCHIVE" -C "$TEMP_ROOT/src" || die "Could not extract the downloaded archive."
    SOURCE="$(find "$TEMP_ROOT/src" -maxdepth 2 -name pyproject.toml -print -quit | sed 's#/pyproject.toml$##')"
    [ -n "$SOURCE" ] && [ -f "$SOURCE/pyproject.toml" ] || die "The downloaded archive did not contain pyproject.toml."
fi

# ------------------------------------------------------------------ isolated venv + install

mkdir -p "$INSTALL_ROOT"

if [ ! -x "$VENV_PYTHON" ]; then
    say "Creating an isolated virtual environment at $VENV_DIR ..."
    "$PYTHON_BIN" -m venv "$VENV_DIR" || die "Could not create the virtual environment."
else
    say "Reusing existing virtual environment at $VENV_DIR"
    if ! "$VENV_PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
        warn "Existing virtual environment looks broken; recreating it."
        rm -rf "$VENV_DIR"
        "$PYTHON_BIN" -m venv "$VENV_DIR" || die "Could not recreate the virtual environment."
    fi
fi

say "Updating pip inside the isolated environment..."
"$VENV_PYTHON" -m pip install --upgrade --quiet --disable-pip-version-check pip || die "Could not upgrade pip inside the virtual environment."

say "Installing StemStudio AI Terminal (textual, psutil, rich)..."
"$VENV_PYTHON" -m pip install --upgrade --quiet --disable-pip-version-check "$SOURCE" || die "pip install of StemStudio AI Terminal failed (see the pip output above)."

say "Installing separation worker dependencies (audio-separator[cpu]==0.49.2, audioread==3.1.0, numpy, soundfile)..."
say "This is a one-time download and can take several minutes on a new machine."
"$VENV_PYTHON" -m pip install --quiet --disable-pip-version-check "audio-separator[cpu]==0.49.2" "audioread==3.1.0" "numpy>=2.0" "soundfile>=0.12" || die "pip install of the worker dependencies failed. Check your network connection and re-run this installer."

[ -x "$LAUNCHER" ] || die "Installation finished but the stemstudio launcher was not created at $LAUNCHER."

# ------------------------------------------------------------------ launcher / PATH

mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/stemstudio" <<EOF
#!/usr/bin/env sh
exec "$LAUNCHER" "\$@"
EOF
chmod +x "$BIN_DIR/stemstudio"

PATH_NOTE="$BIN_DIR is not on your PATH. Add this to your shell profile: export PATH=\"$BIN_DIR:\$PATH\""
if [ "$NO_PATH_UPDATE" -eq 0 ]; then
    if mkdir -p "$HOME/.local/bin" 2>/dev/null; then
        if ln -sf "$LAUNCHER" "$LINK_PATH" 2>/dev/null; then
            case ":${PATH:-}:" in
                *":$HOME/.local/bin:"*)
                    ok "Launcher linked at $LINK_PATH (already on your PATH)."
                    PATH_NOTE=""
                    ;;
                *)
                    PATH_NOTE="$HOME/.local/bin is not on your PATH yet. Add this to your shell profile (~/.zshrc or ~/.bashrc): export PATH=\"\$HOME/.local/bin:\$PATH\""
                    ;;
            esac
        else
            warn "Could not create symlink $LINK_PATH; use $BIN_DIR/stemstudio instead."
        fi
    fi
fi

printf '\n'
ok "StemStudio AI Terminal installed successfully."
printf '  Run the TUI now : %s\n' "$LAUNCHER"
printf '  Command         : stemstudio        (or "%s" if PATH is not updated)\n' "$BIN_DIR/stemstudio"
printf '  Shared models   : %s (reused when present, never modified by this installer)\n' "$MODELS_DIR"
printf '  Output folder   : %s/Downloads/StemStudioAI\n' "$HOME"
printf '  Switch layouts  : press V inside the TUI; first launch lets you pick Simple Wizard or Pro Dashboard\n'
if [ -n "$PATH_NOTE" ]; then
    warn "$PATH_NOTE"
fi
printf '\n'

say "Running 'stemstudio --check'..."
if "$LAUNCHER" --check; then
    ok "Ready! Launch with 'stemstudio' or the launcher path above."
else
    warn "Installed, but '--check' reported something missing above. Fix it and run 'stemstudio --check' again."
    exit 1
fi
