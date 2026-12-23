"""Command line entry point for StemStudio AI Terminal."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from . import paths as path_helpers


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stemstudio",
        description=(
            "StemStudio AI Terminal — cross-platform Textual TUI that separates "
            "vocals and guitar with the existing separate_stems.py DSP script."
        ),
    )
    parser.add_argument(
        "input",
        nargs="?",
        help="Optional audio/video file to preselect (.wav .mp3 .flac .m4a .mp4 .mkv .mov)",
    )
    parser.add_argument(
        "--layout",
        choices=("wizard", "pro"),
        help="Start in Simple Wizard or Pro Dashboard (saved as default layout)",
    )
    parser.add_argument(
        "--mode",
        choices=("low", "high"),
        help="Quality mode: low = MDX (fast), high = RoFormer (best)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print environment diagnostics (models, worker Python, FFmpeg, DSP) and exit",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"StemStudio AI Terminal {__version__}",
    )
    return parser


_ASCII_FALLBACK = {
    "✓": "",
    "✔": "",
    "—": "-",
    "–": "-",
    "·": "-",
    "▶": ">",
    "●": "*",
    "○": "o",
    "→": "->",
    "↑": "^",
    "↓": "v",
}


def _emit(text: str = "") -> None:
    """Print a line even on legacy consoles that cannot encode ✓ or —."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        safe = text
        for fancy, plain in _ASCII_FALLBACK.items():
            safe = safe.replace(fancy, plain)
        safe = safe.encode(encoding, "replace").decode(encoding, "replace")
        print(safe)


def run_check() -> int:
    """Print diagnostics used by --check and tests. Returns 0 when ready."""
    models = path_helpers.inspect_models()
    worker = path_helpers.resolve_worker_python()
    ffmpeg = path_helpers.find_ffmpeg()
    try:
        dsp: Path | None = path_helpers.resolve_dsp_script()
        dsp_error = ""
    except FileNotFoundError as exc:
        dsp = None
        dsp_error = str(exc)

    _emit(f"StemStudio AI Terminal {__version__}")
    _emit(f"Platform: {path_helpers.current_platform()} ({sys.platform})")
    _emit(f"Config dir: {path_helpers.config_dir()}")
    _emit(f"Models dir: {models.path} ({'exists' if models.path_exists else 'missing'})")
    _emit(f"Models status: {models.label} — {models.detail}")
    _emit(f"Worker Python: {worker if worker else 'NOT FOUND'}")
    _emit(f"FFmpeg: {ffmpeg if ffmpeg else 'NOT FOUND'}")
    _emit(f"DSP script: {dsp if dsp else 'NOT FOUND — ' + dsp_error}")
    ready = bool(worker and ffmpeg and dsp)
    if ready:
        _emit("Status: READY")
        return 0
    _emit("Status: NOT READY — run scripts/install.ps1 (Windows) or scripts/install.sh (macOS/Linux)")
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.check:
        return run_check()

    if args.input:
        candidate = Path(args.input).expanduser()
        if not candidate.exists():
            parser.error(f"input file not found: {args.input}")
        if candidate.is_dir():
            parser.error(f"input is a folder, not a file: {args.input}")
        if not path_helpers.is_supported_media(candidate):
            parser.error(
                f"unsupported file type '{candidate.suffix or '(none)'}'. Supported: "
                + " ".join(path_helpers.SUPPORTED_EXTENSIONS)
            )

    try:
        from .app import StemStudioApp
    except ImportError as exc:  # pragma: no cover - only when dependencies are missing
        print(
            f"StemStudio Terminal needs its Python dependencies ({exc}).\n"
            "Install with: pip install \"stemstudio-tui[worker]\"  (or run the installer).",
            file=sys.stderr,
        )
        return 1

    app = StemStudioApp(
        input_path=args.input,
        layout_override=args.layout,
        mode_override=args.mode,
    )
    try:
        result = app.run()
    except KeyboardInterrupt:
        return 130
    return int(result or 0)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
