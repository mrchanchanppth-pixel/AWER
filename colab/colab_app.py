#!/usr/bin/env python3
"""StemStudio AI Web UI for Google Colab and GitHub Codespaces.

This app is a thin Gradio front end around the repository's existing DSP
pipeline. It reuses:
  * separate_stems.py (never modified) for audio separation,
  * models.json for tier metadata / cache status,
  * stemstudio_tui.worker for the exact Low/High CLI flags, progress parsing,
    and JSON report parsing,
  * the same shared model layout as the Desktop app and Terminal TUI.

Only Low and High modes exist. Audio uploads and generated stems live strictly
under /tmp/stemstudio_session/ and are cleared on every run and on restart.
When Google Drive is mounted, only models/ and settings.json are persisted at
/content/drive/MyDrive/StemStudioAI/; otherwise the same two items live in a
local temp folder (/tmp/stemstudio_local/).
"""

from __future__ import annotations

import argparse
import atexit
import base64
import html
import inspect
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from stemstudio_tui.paths import find_ffmpeg  # noqa: E402
from stemstudio_tui.worker import (  # noqa: E402
    build_separation_command,
    parse_progress_line,
    parse_report,
)

APP_NAME = "StemStudio AI"
MODES = ("Low", "High")

# Input allowlist matches the Desktop app and Terminal TUI.
ALLOWED_EXTENSIONS = (".mp4", ".mkv", ".mov", ".wav", ".mp3", ".flac", ".m4a")

# Ephemeral workspace: every upload and every generated WAV stays inside this tree.
SESSION_DIR = Path("/tmp/stemstudio_session")
RUNS_DIR = SESSION_DIR / "runs"
GRADIO_TEMP_DIR = SESSION_DIR / "gradio_tmp"

# Persistent data (ONLY models/ and settings.json are stored here).
DRIVE_ROOT = Path("/content/drive/MyDrive")
DRIVE_STORAGE_DIR = DRIVE_ROOT / "StemStudioAI"
LOCAL_STORAGE_DIR = Path("/tmp/stemstudio_local")
DEFAULT_OUTPUT_NAME = "StemStudioAI"

DSP_SCRIPT = REPO_ROOT / "backend" / "separate_stems.py"
MODELS_MANIFEST = REPO_ROOT / "backend" / "models.json"
LOGO_PATH = REPO_ROOT / "assets" / "logo.svg"

# Palette: neutral obsidian with crisp white text, red accent; blue ON / green OFF.
COLOR_BG = "#111214"
COLOR_PANEL = "#1A1B1F"
COLOR_BORDER = "#2A2B32"
COLOR_ACCENT = "#DC2626"
COLOR_TOGGLE_ON = "#2563EB"
COLOR_TOGGLE_OFF = "#16A34A"

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


# ---------------------------------------------------------------------------
# Session / storage helpers
# ---------------------------------------------------------------------------


def configure_gradio_env() -> None:
    """Keep Gradio's own upload/temp cache inside the ephemeral session tree."""
    os.environ["GRADIO_TEMP_DIR"] = str(GRADIO_TEMP_DIR)
    os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")


def _remove_path(path: Path) -> None:
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def reset_session() -> None:
    """Wipe /tmp/stemstudio_session completely and recreate it (on startup)."""
    shutil.rmtree(SESSION_DIR, ignore_errors=True)
    SESSION_DIR.mkdir(parents=True, exist_ok=True)


def cleanup_session() -> None:
    """Remove every upload, work folder, and output stem (on exit/restart)."""
    shutil.rmtree(SESSION_DIR, ignore_errors=True)


def prepare_run_workspace(source: Path, safe_name: str) -> Path:
    """Copy the upload into a fresh run folder and clear all earlier artifacts."""
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    run_dir = RUNS_DIR / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    input_dir = run_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, input_dir / safe_name)

    # Clear previous run folders (uploads, work dirs, WAV stems).
    for child in list(RUNS_DIR.iterdir()):
        if child != run_dir:
            _remove_path(child)

    # Clear any other ephemeral files directly under the session root.
    for child in list(SESSION_DIR.iterdir()):
        if child in (RUNS_DIR, GRADIO_TEMP_DIR):
            continue
        _remove_path(child)

    # Clear Gradio's upload temp contents while leaving its directory in place.
    if GRADIO_TEMP_DIR.exists():
        for child in list(GRADIO_TEMP_DIR.iterdir()):
            _remove_path(child)
    return run_dir


@dataclass(frozen=True)
class StorageInfo:
    root: Path
    models_dir: Path
    settings_path: Path
    using_drive: bool


def resolve_storage() -> StorageInfo:
    """Persist models/ and settings.json on Drive when mounted, else local temp."""
    root: Path | None = None
    using_drive = False
    if DRIVE_ROOT.is_dir():
        try:
            candidate = DRIVE_STORAGE_DIR
            (candidate / "models").mkdir(parents=True, exist_ok=True)
            root = candidate
            using_drive = True
        except OSError:
            root = None
    if root is None:
        root = LOCAL_STORAGE_DIR
        (root / "models").mkdir(parents=True, exist_ok=True)
    return StorageInfo(
        root=root,
        models_dir=root / "models",
        settings_path=root / "settings.json",
        using_drive=using_drive,
    )


def normalize_mode(value: Any) -> str:
    """Only Low and High are valid modes."""
    return "High" if str(value).strip().lower() == "high" else "Low"


def load_settings(storage: StorageInfo | None = None) -> dict[str, Any]:
    storage = storage or resolve_storage()
    settings: dict[str, Any] = {
        "mode": "Low",
        "gpu_acceleration": True,
        "vocals": True,
        "guitar": True,
    }
    try:
        if storage.settings_path.is_file():
            data = json.loads(storage.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                settings["mode"] = normalize_mode(data.get("mode", "Low"))
                settings["gpu_acceleration"] = bool(data.get("gpu_acceleration", True))
                settings["vocals"] = bool(data.get("vocals", True))
                settings["guitar"] = bool(data.get("guitar", True))
    except (OSError, ValueError):
        pass
    return settings


def save_settings(
    mode: str,
    gpu_acceleration: bool = True,
    storage: StorageInfo | None = None,
    *,
    vocals: bool = True,
    guitar: bool = True,
) -> dict[str, Any]:
    """Auto-save settings.json in the active persistent storage root."""
    storage = storage or resolve_storage()
    payload = {
        "mode": normalize_mode(mode),
        "gpu_acceleration": bool(gpu_acceleration),
        "vocals": bool(vocals),
        "guitar": bool(guitar),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    try:
        storage.root.mkdir(parents=True, exist_ok=True)
        storage.settings_path.write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
    except OSError:
        pass
    return payload


# ---------------------------------------------------------------------------
# Models manifest (models.json)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TierInfo:
    label: str
    approx_total_mb: float
    files: tuple[str, ...]


def load_models_manifest(path: Path = MODELS_MANIFEST) -> dict[str, TierInfo]:
    """Read model tier metadata from the shared models.json manifest."""
    tiers: dict[str, TierInfo] = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw_tiers = data.get("tiers", {}) if isinstance(data, dict) else {}
        for key in ("low", "high"):
            tier = raw_tiers.get(key)
            if not isinstance(tier, dict):
                continue
            files: list[str] = []
            for model in tier.get("models", []):
                if isinstance(model, dict):
                    for name in model.get("required_files", []):
                        if isinstance(name, str) and name and name not in files:
                            files.append(name)
            tiers[key] = TierInfo(
                label=str(tier.get("label") or key.title()),
                approx_total_mb=float(tier.get("approx_total_mb") or 0.0),
                files=tuple(files),
            )
    except (OSError, ValueError, TypeError):
        return {}
    return tiers


def model_cache_summary(models_dir: Path) -> str:
    tiers = load_models_manifest()
    parts: list[str] = []
    high_incomplete = False
    for key, label in (("low", "Low"), ("high", "High")):
        tier = tiers.get(key)
        if tier is None or not tier.files:
            continue
        present = sum(
            1
            for name in tier.files
            if (models_dir / name).is_file() and (models_dir / name).stat().st_size > 0
        )
        parts.append(f"{label} {present}/{len(tier.files)} cached")
        if key == "high" and present < len(tier.files):
            high_incomplete = True
    if not parts:
        return "Models: download automatically on first run"
    suffix = " · High models download on first High run" if high_incomplete else ""
    return "Models: " + " · ".join(parts) + suffix


# ---------------------------------------------------------------------------
# GPU detection with safe CPU fallback
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeviceInfo:
    cuda_available: bool
    gpu_name: str = ""

    def label(self, gpu_enabled: bool = True) -> str:
        if self.cuda_available and gpu_enabled:
            name = self.gpu_name or "NVIDIA CUDA"
            return f"Device: CUDA GPU ({name})"
        return "Device: CPU Mode"

    def pill_label(self, gpu_enabled: bool = True) -> str:
        """Compact header pill: T4 GPU / CUDA GPU / CPU Mode."""
        if not (self.cuda_available and gpu_enabled):
            return "CPU Mode"
        if "T4" in (self.gpu_name or "").upper():
            return "T4 GPU"
        return "CUDA GPU"


def _probe_nvidia_smi() -> tuple[bool, str]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return False, ""
    try:
        result = subprocess.run(
            [exe, "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if result.returncode == 0:
            lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
            if lines:
                return True, lines[0]
    except Exception:
        pass
    return False, ""


def detect_device() -> DeviceInfo:
    """Check nvidia-smi + torch.cuda; fall back to CPU if absent or exhausted."""
    smi_ok, smi_name = _probe_nvidia_smi()
    if not smi_ok:
        return DeviceInfo(False, "")
    try:
        import torch

        if not torch.cuda.is_available():
            return DeviceInfo(False, "")
        # Catch exhausted Colab GPU quota / broken CUDA before launching a job.
        probe = torch.zeros(1, device="cuda")
        torch.cuda.synchronize()
        del probe
        name = smi_name
        if not name:
            try:
                name = str(torch.cuda.get_device_name(0))
            except Exception:
                name = "NVIDIA CUDA"
        return DeviceInfo(True, name)
    except Exception:
        return DeviceInfo(False, "")


# ---------------------------------------------------------------------------
# Worker Python resolution (Colab system Python, TUI venv, or Desktop runtime)
# ---------------------------------------------------------------------------


def _tui_venv_candidates() -> list[Path]:
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    candidates = [
        data_home / "StemStudioAI" / "tui-venv" / "bin" / "python",
        home / "Library" / "Application Support" / "StemStudioAI" / "tui-venv" / "bin" / "python",
    ]
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(
            Path(local_app) / "StemStudioAI" / "tui-venv" / "Scripts" / "python.exe"
        )
    return candidates


@lru_cache(maxsize=16)
def _worker_probe(path_str: str) -> bool:
    path = Path(path_str)
    if not path.is_file():
        return False
    try:
        result = subprocess.run(
            [str(path), "-c", "import audio_separator, numpy, soundfile"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=25,
        )
        return result.returncode == 0
    except Exception:
        return False


def resolve_worker_python() -> tuple[str, bool, str]:
    """Return (python_path, has_worker_deps, source_label)."""
    candidates: list[tuple[Path, str]] = []
    override = os.environ.get("STEMSTUDIO_PYTHON", "").strip()
    if override:
        candidates.append((Path(override).expanduser(), "STEMSTUDIO_PYTHON"))
    candidates.append((Path(sys.executable), "current Python"))
    for path in _tui_venv_candidates():
        candidates.append((path, "TUI virtual environment"))
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(
            (
                Path(local_app) / "StemStudioAI" / "python" / "python.exe",
                "Desktop app runtime",
            )
        )
    seen: set[str] = set()
    for path, label in candidates:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.is_file() and _worker_probe(str(path)):
            return str(path), True, label
    return str(sys.executable), False, "current Python (worker packages missing)"


# ---------------------------------------------------------------------------
# Separation command (reuses separate_stems.py and stemstudio_tui.worker)
# ---------------------------------------------------------------------------


def build_command(
    *,
    worker_python: str,
    input_path: Path,
    output_dir: Path,
    work_dir: Path,
    model_dir: Path,
    mode: str,
) -> list[str]:
    tier = "high" if normalize_mode(mode) == "High" else "low"
    # Reuses the exact same CLI flags as the Desktop app and Terminal TUI.
    return build_separation_command(
        worker_python=worker_python,
        dsp_script=DSP_SCRIPT,
        input_path=input_path,
        output_dir=output_dir,
        work_dir=work_dir,
        model_dir=model_dir,
        mode=tier,
        stem_label="guitar",
    )


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text).replace("\r", " ").strip()


def _is_noise_line(cleaned: str) -> bool:
    if not cleaned:
        return True
    if re.search(r"\d+%\s*\|", cleaned):
        return True
    lowered = cleaned.lower()
    if any(token in lowered for token in ("it/s", "s/it", "b/s")):
        return True
    return False


def _append_log(log_lines: list[str], line: str) -> None:
    cleaned = line.strip()
    if not cleaned:
        return
    log_lines.append(cleaned[:400])
    if len(log_lines) > 200:
        del log_lines[:-200]


def _run_process(
    cmd: list[str],
    env: dict[str, str],
    cwd: Path,
    log_lines: list[str],
) -> Iterator[tuple[int, str]]:
    """Run separate_stems.py, streaming clean progress/log lines.

    Returns (returncode, raw_output, percent, stage) through StopIteration.value.
    """
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    line_queue: queue.Queue[str | None] = queue.Queue()

    def _reader() -> None:
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line_queue.put(raw.rstrip("\r\n"))
        finally:
            line_queue.put(None)

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()

    raw_lines: list[str] = []
    percent = 0
    stage = "Starting..."
    in_json_report = False

    while True:
        try:
            line = line_queue.get(timeout=0.25)
        except queue.Empty:
            if proc.poll() is not None and not thread.is_alive():
                break
            continue
        if line is None:
            break
        raw_lines.append(line)
        cleaned = _strip_ansi(line)
        parsed = parse_progress_line(cleaned)
        if parsed is not None:
            percent, stage = parsed
            _append_log(log_lines, f"[{percent:3d}%] {stage}")
            yield percent, stage
            continue
        if cleaned.startswith("{"):
            in_json_report = True
        if in_json_report:
            continue
        if _is_noise_line(cleaned):
            continue
        _append_log(log_lines, cleaned)
        yield percent, stage

    returncode = proc.wait()
    thread.join(timeout=2)
    return returncode, "\n".join(raw_lines), percent, stage


def _coerce_upload_path(value: Any) -> Path | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return _coerce_upload_path(value[0]) if value else None
    if isinstance(value, dict):
        for key in ("path", "name"):
            if value.get(key):
                return _coerce_upload_path(value[key])
        return None
    if hasattr(value, "name") and not isinstance(value, (str, bytes, os.PathLike)):
        return _coerce_upload_path(value.name)
    text = str(value).strip()
    return Path(text) if text else None


def _existing_output(value: Any) -> Path | None:
    if not isinstance(value, (str, os.PathLike)):
        return None
    path = Path(value)
    try:
        return path if path.is_file() and path.stat().st_size > 0 else None
    except OSError:
        return None


def _first_output(output_dir: Path, pattern: str) -> Path | None:
    for candidate in sorted(output_dir.glob(pattern)):
        found = _existing_output(candidate)
        if found is not None:
            return found
    return None


def _ui_update(**kwargs: Any) -> Any:
    """Build a Gradio partial update (works with Gradio 5 and 6)."""
    try:
        import gradio as gr

        return gr.update(**kwargs)
    except Exception:
        return dict(kwargs)


# ---------------------------------------------------------------------------
# UI rendering
# ---------------------------------------------------------------------------

CUSTOM_CSS = f"""
:root, .dark, .gradio-container {{
  --body-background-fill: {COLOR_BG};
  --background-fill-primary: {COLOR_BG};
  --background-fill-secondary: {COLOR_PANEL};
  --block-background-fill: {COLOR_PANEL};
  --panel-background-fill: {COLOR_PANEL};
  --input-background-fill: #141518;
  --border-color-primary: {COLOR_BORDER};
  --border-color-accent: {COLOR_ACCENT};
  --color-accent: {COLOR_ACCENT};
  --color-accent-soft: rgba(220, 38, 38, 0.14);
  --button-primary-background-fill: {COLOR_ACCENT};
  --button-primary-background-fill-hover: #B91C1C;
  --button-primary-text-color: #FFFFFF;
  --button-secondary-background-fill: {COLOR_PANEL};
  --button-secondary-background-fill-hover: #22242A;
  --button-secondary-border-color: {COLOR_BORDER};
  --button-secondary-text-color: #E5E7EB;
  --body-text-color: #F3F4F6;
  --body-text-color-subdued: #9CA3AF;
  --block-label-text-color: #E5E7EB;
  --block-border-color: {COLOR_BORDER};
  --link-text-color: #F87171;
  --checkbox-background-color: {COLOR_TOGGLE_OFF};
  --checkbox-background-color-selected: {COLOR_TOGGLE_ON};
  --checkbox-border-color: {COLOR_TOGGLE_OFF};
  --checkbox-border-color-selected: {COLOR_TOGGLE_ON};
  --checkbox-label-text-color: #E5E7EB;
  --checkbox-label-background-fill: transparent;
  --slider-color: {COLOR_ACCENT};
  --loader-color: {COLOR_ACCENT};
  --block-border-width: 1px;
  --block-radius: 12px;
  --block-padding: 12px;
  --layout-gap: 12px;
  --form-gap-width: 10px;
}}

html, body, gradio-app, .gradio-container {{
  background: {COLOR_BG} !important;
  color: #F3F4F6 !important;
}}

html, body {{
  margin: 0 !important;
  padding: 0 !important;
}}

.gradio-container {{
  width: 100% !important;
  max-width: min(1280px, 94vw) !important;
  box-sizing: border-box !important;
  margin: 0 auto !important;
  padding: 20px 24px !important;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif !important;
  font-size: 15px !important;
  line-height: 1.45 !important;
}}

.gradio-container .main {{
  width: 100% !important;
  max-width: none !important;
  margin: 0 !important;
  padding: 0 !important;
  background: transparent !important;
}}

.gradio-container .main > .wrap {{
  padding: 0 !important;
  gap: 0 !important;
}}

.gradio-container main.contain {{
  width: 100% !important;
  max-width: none !important;
  padding: 0 !important;
  gap: 0 !important;
}}

/* Hide Gradio's default footer links (Built with Gradio, Use via API, Settings). */
footer,
.gradio-container footer,
.built-with-gradio,
#footer,
.gradio-container .footer {{
  display: none !important;
}}

/* Gradio 6 wraps form components in .form containers; keep every wrapper
   unboxed so each Studio card owns its own surface styling. */
.gradio-container .form {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  border-radius: 0 !important;
  padding: 0 !important;
  overflow: visible !important;
  gap: 10px !important;
  min-width: 0 !important;
  width: 100% !important;
}}

/* Unboxed HTML + status wrappers. */
.gradio-container .hero-wrap,
.gradio-container .hero-wrap .html-container,
.gradio-container .status-wrap,
.gradio-container .status-wrap .html-container,
.gradio-container .footer-wrap,
.gradio-container .footer-wrap .html-container,
.gradio-container .card-head-wrap,
.gradio-container .card-head-wrap .html-container,
.gradio-container .empty-wrap,
.gradio-container .empty-wrap .html-container,
.gradio-container .stem-title-wrap,
.gradio-container .stem-title-wrap .html-container {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  border-radius: 0 !important;
  padding: 0 !important;
  margin: 0 !important;
  min-height: 0 !important;
  overflow: visible !important;
}}

/* ---------------------------------------------------------------- Header */
.hero {{
  padding: 2px 0 10px;
  border-bottom: 1px solid #1E1F24;
  margin-bottom: 12px;
}}

.brand-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}

.brand-left {{
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}}

.brand-logo {{
  width: 32px;
  height: 32px;
  border-radius: 9px;
  flex: 0 0 auto;
  display: block;
}}

.brand-logo-fallback {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: {COLOR_PANEL};
  border: 1px solid {COLOR_BORDER};
  color: #F87171;
  font-weight: 800;
  font-size: 0.78rem;
}}

.hero-title {{
  font-size: 1.38rem;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #FFFFFF;
  line-height: 1.1;
  margin: 0;
  white-space: nowrap;
}}

.device-pill {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.02em;
  white-space: nowrap;
  flex: 0 0 auto;
}}

.device-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
}}

.device-pill.is-gpu {{
  background: rgba(22, 163, 74, 0.12);
  border: 1px solid rgba(34, 197, 94, 0.35);
  color: #86EFAC;
}}

.device-pill.is-gpu .device-dot {{
  background: #22C55E;
  box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.16);
}}

.device-pill.is-cpu {{
  background: {COLOR_PANEL};
  border: 1px solid {COLOR_BORDER};
  color: #9CA3AF;
}}

.device-pill.is-cpu .device-dot {{ background: #6B7280; }}

/* ------------------------------------------------------- Two-column grid */
.gradio-container .studio-grid {{
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: stretch !important;
  gap: 20px !important;
  width: 100% !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

.gradio-container .studio-grid > .form {{
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: stretch !important;
  gap: 20px !important;
  flex: 1 1 auto !important;
  width: 100% !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

.gradio-container .surface-card {{
  flex: 1 1 0 !important;
  min-width: 0 !important;
  display: flex !important;
  flex-direction: column !important;
  gap: 12px !important;
  background: {COLOR_PANEL} !important;
  border: 1px solid {COLOR_BORDER} !important;
  border-radius: 16px !important;
  padding: 16px !important;
  box-shadow: 0 10px 26px rgba(0, 0, 0, 0.22) !important;
  box-sizing: border-box !important;
}}

.gradio-container .surface-card > .form {{
  display: flex !important;
  flex-direction: column !important;
  gap: 12px !important;
  width: 100% !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

/* ------------------------------------------------------------- Card heads */
.card-head {{
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 24px;
}}

.card-icon {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: 7px;
  color: #F87171;
  background: rgba(220, 38, 38, 0.12);
  flex: 0 0 auto;
}}

.card-icon svg {{ display: block; }}

.card-title {{
  color: #F3F4F6;
  font-size: 0.98rem;
  font-weight: 700;
  letter-spacing: -0.01em;
}}

/* ------------------------------------------------------- Source Track UI */
.gradio-container .upload-box {{
  position: relative !important;
  background: #141518 !important;
  border: 1px dashed #34363F !important;
  border-radius: 12px !important;
  box-shadow: none !important;
  padding: 0 !important;
  overflow: hidden !important;
  min-height: 0 !important;
  width: 100% !important;
  transition: border-color 0.15s ease, background 0.15s ease;
}}

.gradio-container .upload-box:hover {{
  border-color: {COLOR_ACCENT} !important;
  background: #16171B !important;
}}

.gradio-container .upload-box > label {{
  display: none !important;
}}

.gradio-container .upload-box .upload-container {{
  min-height: 106px !important;
  height: 106px !important;
  padding: 10px !important;
  margin: 0 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  flex-direction: column !important;
  justify-content: center !important;
  align-items: center !important;
  gap: 5px !important;
  color: #E5E7EB !important;
}}

.gradio-container .upload-box .upload-container span {{
  font-size: 0.84rem !important;
  line-height: 1.35 !important;
  color: #D1D5DB !important;
}}

.gradio-container .upload-box .upload-container svg {{
  color: #9CA3AF !important;
  width: 22px !important;
  height: 22px !important;
}}

/* Compact uploaded-file row inside the dashed zone (Gradio 6 preview table) */
.gradio-container .upload-box .file-preview-holder {{
  background: transparent !important;
  padding: 0 36px 0 12px !important;
  margin: 0 !important;
  overflow: hidden !important;
  max-height: none !important;
}}

.gradio-container .upload-box table.file-preview,
.gradio-container .upload-box table.file-preview tbody {{
  display: block !important;
  width: 100% !important;
  background: transparent !important;
  border: none !important;
  margin: 0 !important;
  padding: 0 !important;
}}

.gradio-container .upload-box tr.file {{
  display: flex !important;
  align-items: center !important;
  justify-content: space-between !important;
  gap: 8px !important;
  width: 100% !important;
  height: 46px !important;
  min-height: 46px !important;
  padding: 0 !important;
  margin: 0 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  box-sizing: border-box !important;
}}

.gradio-container .upload-box tr.file td {{
  background: transparent !important;
  border: none !important;
  padding: 0 !important;
  margin: 0 !important;
  height: auto !important;
}}

.gradio-container .upload-box td.filename {{
  flex: 1 1 auto !important;
  min-width: 0 !important;
  max-width: 100% !important;
  display: flex !important;
  align-items: center !important;
  color: #E5E7EB !important;
  font-size: 0.86rem !important;
  font-weight: 600 !important;
  overflow: hidden !important;
  white-space: nowrap !important;
  text-overflow: ellipsis !important;
}}

.gradio-container .upload-box td.filename .stem {{
  display: block !important;
  min-width: 0 !important;
  color: #F3F4F6 !important;
  font-weight: 600 !important;
  overflow: hidden !important;
  white-space: nowrap !important;
  text-overflow: ellipsis !important;
}}

.gradio-container .upload-box td.filename .ext {{
  display: block !important;
  color: #9CA3AF !important;
  margin-left: 2px !important;
  flex: 0 0 auto !important;
  white-space: nowrap !important;
}}

.gradio-container .upload-box td.download {{
  flex: 0 0 auto !important;
  white-space: nowrap !important;
}}

.gradio-container .upload-box a.download-link {{
  display: inline-flex !important;
  align-items: center !important;
  gap: 3px !important;
  padding: 2px 8px !important;
  border-radius: 999px !important;
  background: rgba(220, 38, 38, 0.10) !important;
  border: 1px solid rgba(220, 38, 38, 0.28) !important;
  color: #FCA5A5 !important;
  font-size: 0.68rem !important;
  font-weight: 600 !important;
  line-height: 1.3 !important;
  text-decoration: none !important;
}}

.gradio-container .upload-box a.download-link:hover {{
  background: rgba(220, 38, 38, 0.18) !important;
  color: #FEE2E2 !important;
}}

/* Clear (X) button parked at the right edge of the uploaded-file row */
.gradio-container .upload-box .icon-button-wrapper.top-panel {{
  position: absolute !important;
  top: 50% !important;
  right: 7px !important;
  left: auto !important;
  transform: translateY(-50%) !important;
  margin: 0 !important;
  padding: 0 !important;
  background: transparent !important;
  z-index: 4 !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
}}

.gradio-container .upload-box .icon-button-wrapper .icon-button {{
  width: 24px !important;
  height: 24px !important;
  padding: 4px !important;
  margin: 0 !important;
  border-radius: 7px !important;
  border: 1px solid {COLOR_BORDER} !important;
  background: #1E2025 !important;
  color: #9CA3AF !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  cursor: pointer !important;
  box-shadow: none !important;
}}

.gradio-container .upload-box .icon-button-wrapper .icon-button:hover {{
  color: #F87171 !important;
  border-color: rgba(220, 38, 38, 0.5) !important;
  background: rgba(220, 38, 38, 0.12) !important;
}}

.gradio-container .upload-box .icon-button-wrapper .icon-button svg {{
  width: 14px !important;
  height: 14px !important;
}}

/* Low | High full-width segmented selector */
.gradio-container .mode-radio {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
  min-width: 0 !important;
  width: 100% !important;
}}

.gradio-container .mode-radio .wrap:not([data-testid="status-tracker"]) {{
  display: flex !important;
  gap: 4px !important;
  width: 100% !important;
  box-sizing: border-box !important;
  background: #141518 !important;
  border: 1px solid {COLOR_BORDER} !important;
  border-radius: 11px !important;
  padding: 3px !important;
}}

.gradio-container .mode-radio .wrap:not([data-testid="status-tracker"]) label {{
  flex: 1 1 0 !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  border-radius: 8px !important;
  padding: 7px 10px !important;
  margin: 0 !important;
  color: #9CA3AF !important;
  background: transparent !important;
  box-shadow: none !important;
  font-weight: 700 !important;
  font-size: 0.9rem !important;
  cursor: pointer !important;
  transition: background 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
  min-width: 0 !important;
  white-space: nowrap !important;
}}

.gradio-container .mode-radio .wrap:not([data-testid="status-tracker"]) label:hover {{
  color: #E5E7EB !important;
}}

.gradio-container .mode-radio .wrap label.selected,
.gradio-container .mode-radio .wrap label:has(input:checked) {{
  background: {COLOR_ACCENT} !important;
  color: #FFFFFF !important;
  box-shadow: 0 2px 8px rgba(220, 38, 38, 0.28) !important;
}}

.gradio-container .mode-radio .wrap label input[type="radio"] {{
  display: none !important;
}}

/* Compact inline toggle chips: Blue ON (#2563EB) / Green OFF (#16A34A) */
.gradio-container .toggle-row {{
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: stretch !important;
  gap: 8px !important;
  width: 100% !important;
  margin: 0 !important;
}}

.gradio-container .toggle-row > .form {{
  display: flex !important;
  flex-direction: row !important;
  flex-wrap: nowrap !important;
  align-items: stretch !important;
  gap: 8px !important;
  width: 100% !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

.gradio-container .toggle-row .gpu-toggle,
.gradio-container .toggle-row .stem-toggle {{
  flex: 1 1 0 !important;
  min-width: 0 !important;
  width: 0 !important;
  background: #141518 !important;
  border: 1px solid {COLOR_BORDER} !important;
  border-radius: 10px !important;
  padding: 7px 9px !important;
  margin: 0 !important;
  min-height: 0 !important;
  box-shadow: none !important;
  display: flex !important;
  align-items: center !important;
  overflow: hidden !important;
  transition: border-color 0.15s ease, background 0.15s ease;
}}

.gradio-container .toggle-row .gpu-toggle:has(input:checked),
.gradio-container .toggle-row .stem-toggle:has(input:checked) {{
  border-color: rgba(37, 99, 235, 0.5) !important;
  background: rgba(37, 99, 235, 0.09) !important;
}}

.gradio-container .toggle-row .gpu-toggle:not(:has(input:checked)),
.gradio-container .toggle-row .stem-toggle:not(:has(input:checked)) {{
  border-color: rgba(22, 163, 74, 0.38) !important;
  background: rgba(22, 163, 74, 0.06) !important;
}}

.gradio-container .gpu-toggle label,
.gradio-container .stem-toggle label {{
  display: flex !important;
  align-items: center !important;
  gap: 6px !important;
  width: 100% !important;
  margin: 0 !important;
  padding: 0 !important;
  color: #E5E7EB !important;
  font-weight: 600 !important;
  font-size: 0.82rem !important;
  line-height: 1.2 !important;
  white-space: nowrap !important;
  overflow: hidden !important;
  cursor: pointer !important;
}}

.gradio-container .gpu-toggle label::after,
.gradio-container .stem-toggle label::after {{
  content: "OFF";
  margin-left: auto;
  padding-left: 2px;
  font-size: 0.64rem;
  font-weight: 800;
  letter-spacing: 0.04em;
  color: #4ADE80;
  flex: 0 0 auto;
}}

.gradio-container .gpu-toggle label:has(input:checked)::after,
.gradio-container .stem-toggle label:has(input:checked)::after {{
  content: "ON";
  color: #93C5FD;
}}

.gradio-container .gpu-toggle .info-text {{
  display: none !important;
}}

.gradio-container .gpu-toggle input[type="checkbox"],
.gradio-container .stem-toggle input[type="checkbox"] {{
  width: 16px !important;
  height: 16px !important;
  min-width: 16px !important;
  margin: 0 !important;
  border-radius: 4px !important;
  flex: 0 0 auto !important;
  accent-color: {COLOR_TOGGLE_OFF} !important;
  background-color: {COLOR_TOGGLE_OFF} !important;
  border-color: {COLOR_TOGGLE_OFF} !important;
  box-shadow: none !important;
}}

.gradio-container .gpu-toggle input[type="checkbox"]:checked,
.gradio-container .stem-toggle input[type="checkbox"]:checked {{
  accent-color: {COLOR_TOGGLE_ON} !important;
  background-color: {COLOR_TOGGLE_ON} !important;
  border-color: {COLOR_TOGGLE_ON} !important;
}}

/* Bold deep-red Start Processing button */
.gradio-container button.primary.start-btn,
.gradio-container button.start-btn,
.gradio-container .start-btn button {{
  width: 100% !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  gap: 8px !important;
  background: {COLOR_ACCENT} !important;
  border: 1px solid #B91C1C !important;
  color: #FFFFFF !important;
  font-weight: 800 !important;
  font-size: 0.98rem !important;
  letter-spacing: 0.01em !important;
  border-radius: 11px !important;
  padding: 10px 16px !important;
  min-height: 44px !important;
  margin: 0 !important;
  box-shadow: 0 6px 18px rgba(220, 38, 38, 0.22) !important;
  transition: background 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease !important;
}}

.gradio-container button.primary.start-btn::before,
.gradio-container button.start-btn::before {{
  content: "";
  width: 15px;
  height: 15px;
  flex: 0 0 auto;
  background-color: currentColor;
  -webkit-mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='black' d='M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-1 14.5v-9l7 4.5-7 4.5Z'/%3E%3C/svg%3E") center / contain no-repeat;
  mask: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Cpath fill='black' d='M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm-1 14.5v-9l7 4.5-7 4.5Z'/%3E%3C/svg%3E") center / contain no-repeat;
}}

.gradio-container button.primary.start-btn:hover,
.gradio-container button.start-btn:hover,
.gradio-container .start-btn button:hover {{
  background: #B91C1C !important;
  border-color: #991B1B !important;
  transform: translateY(-1px);
  box-shadow: 0 8px 22px rgba(220, 38, 38, 0.3) !important;
}}

/* Slim red progress bar + quiet status line */
.status-card {{
  width: 100%;
  background: transparent;
  border: none;
  padding: 0;
  margin: 0;
}}

.status-card .progress-row {{
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
}}

.status-card .progress-track {{
  flex: 1;
  min-width: 0;
  height: 6px;
  border-radius: 999px;
  background: #26272E;
  overflow: hidden;
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.45);
}}

.status-card .progress-fill {{
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #B91C1C 0%, {COLOR_ACCENT} 55%, #EF4444 100%);
  transition: width 0.45s cubic-bezier(0.22, 1, 0.36, 1);
}}

.status-card .status-percent {{
  flex-shrink: 0;
  min-width: 42px;
  text-align: right;
  color: #B6BDC9;
  font-size: 0.78rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  line-height: 1;
}}

.status-card .status-meta {{
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  color: #A7ADB7;
  font-size: 0.8rem;
  line-height: 1.4;
}}

.status-dot {{
  width: 6px;
  height: 6px;
  border-radius: 50%;
  display: inline-block;
  flex: 0 0 auto;
}}

.status-message {{
  flex: 1 1 auto;
  min-width: 0;
}}

/* Collapsed Details & Log accordion */
.gradio-container .details-accordion {{
  background: #141518 !important;
  border: 1px solid {COLOR_BORDER} !important;
  border-radius: 10px !important;
  box-shadow: none !important;
  overflow: hidden !important;
  margin-top: 0 !important;
}}

.gradio-container .details-accordion > button,
.gradio-container .details-accordion .label-wrap {{
  padding: 9px 12px !important;
  min-height: 0 !important;
  color: #D1D5DB !important;
  font-size: 0.86rem !important;
  font-weight: 600 !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  cursor: pointer !important;
}}

/* Closed accordion chevron points right (▶); Gradio rotates ▼ the wrong way. */
.gradio-container .details-accordion .label-wrap:not(.open) .icon {{
  transform: rotate(-90deg) !important;
}}

/* Anchor the secondary log drawer to the bottom of the stretched Source card. */
.gradio-container .source-card > .details-accordion {{
  margin-top: auto !important;
}}

.gradio-container .details-accordion .content {{
  padding: 0 12px 12px !important;
  border: none !important;
  background: transparent !important;
}}

.gradio-container .log-box {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
}}

.gradio-container .log-box textarea {{
  background: #0F1012 !important;
  color: #B4BAC5 !important;
  border: 1px solid #26272E !important;
  border-radius: 8px !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace !important;
  font-size: 0.76rem !important;
  line-height: 1.5 !important;
  padding: 9px 11px !important;
  min-height: 110px !important;
}}

/* ------------------------------------------------------- Output Stems UI */
.gradio-container .output-card {{
  position: relative;
}}

.gradio-container .empty-wrap {{
  flex: 1 1 auto !important;
  display: flex !important;
  width: 100% !important;
}}

.gradio-container .empty-wrap .html-container,
.gradio-container .empty-wrap .prose {{
  display: flex !important;
  flex-direction: column !important;
  width: 100% !important;
  flex: 1 1 auto !important;
}}

.empty-outputs {{
  flex: 1 1 auto;
  width: 100%;
  min-height: 300px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  padding: 28px 16px;
  box-sizing: border-box;
}}

.empty-wave {{
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 4px;
  opacity: 0.9;
}}

.empty-wave svg {{ display: block; }}

.empty-title {{
  color: #F3F4F6;
  font-weight: 700;
  font-size: 0.98rem;
  line-height: 1.35;
}}

.empty-sub {{
  color: #8B93A1;
  font-size: 0.82rem;
  line-height: 1.45;
  max-width: 360px;
}}

.gradio-container .outputs-area {{
  flex: 1 1 auto !important;
  gap: 12px !important;
  width: 100% !important;
  animation: stemReveal 0.32s ease both;
}}

@keyframes stemReveal {{
  from {{ opacity: 0; transform: translateY(6px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}

.gradio-container .stem-list {{
  display: flex !important;
  flex-direction: column !important;
  gap: 12px !important;
  width: 100% !important;
}}

.gradio-container .stem-card {{
  width: 100% !important;
  min-width: 0 !important;
  background: #141518 !important;
  border: 1px solid #26272E !important;
  border-radius: 14px !important;
  padding: 12px 14px !important;
  gap: 10px !important;
  box-shadow: none !important;
}}

.gradio-container .stem-card > .form {{
  display: flex !important;
  flex-direction: column !important;
  gap: 8px !important;
  width: 100% !important;
}}

.stem-card-title {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #F3F4F6;
  font-weight: 700;
  font-size: 0.92rem;
}}

.stem-file {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.7rem;
  font-weight: 600;
  color: #FCA5A5;
  background: rgba(220, 38, 38, 0.12);
  border: 1px solid rgba(220, 38, 38, 0.25);
  border-radius: 999px;
  padding: 1px 7px;
}}

.gradio-container .stem-audio {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  margin: 0 !important;
  min-height: 0 !important;
  width: 100% !important;
}}

.gradio-container .stem-audio .audio-container,
.gradio-container .stem-audio .component-wrap {{
  background: transparent !important;
  border: none !important;
  padding: 0 !important;
  margin: 0 !important;
  min-height: 0 !important;
}}

.gradio-container .stem-download,
.gradio-container .stem-download button {{
  width: 100% !important;
  display: inline-flex !important;
  align-items: center !important;
  justify-content: center !important;
  background: #1E2025 !important;
  border: 1px solid #30323A !important;
  color: #E5E7EB !important;
  font-weight: 600 !important;
  font-size: 0.82rem !important;
  border-radius: 9px !important;
  padding: 8px 12px !important;
  min-height: 36px !important;
  box-shadow: none !important;
  margin: 0 !important;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}}

.gradio-container .stem-download:hover,
.gradio-container .stem-download button:hover {{
  background: rgba(220, 38, 38, 0.10) !important;
  border-color: rgba(220, 38, 38, 0.55) !important;
  color: #FCA5A5 !important;
}}

/* Quiet single-line footer */
.footer-note {{
  text-align: center;
  color: #8B93A1;
  font-size: 0.78rem;
  line-height: 1.35;
  padding: 12px 0 2px;
  margin-top: 14px;
  border-top: 1px solid #1E1F24;
}}

/* Never let custom display rules keep hidden Gradio components visible. */
.hidden,
.hide {{
  display: none !important;
}}

/* Progress is shown in our own status row; hide Gradio's stray pending bars. */
.gradio-container .generating {{
  display: none !important;
}}

/* ----------------------------------------------------------- Responsive
   NOTE: no .gradio-container prefix inside @media — Gradio 6 scopes plain
   selectors under the app container automatically, while a prefixed
   selector would become an unmatchable nested descendant. */
@media (max-width: 860px) {{
  .hero {{
    padding-bottom: 8px;
    margin-bottom: 10px;
  }}

  .brand-logo {{
    width: 28px;
    height: 28px;
    border-radius: 8px;
  }}

  .hero-title {{
    font-size: 1.2rem;
  }}

  .device-pill {{
    font-size: 0.74rem;
    padding: 4px 10px;
  }}

  .studio-grid,
  .studio-grid > .form {{
    flex-direction: column !important;
    flex-wrap: nowrap !important;
    align-items: stretch !important;
    gap: 12px !important;
    width: 100% !important;
  }}

  .surface-card {{
    flex: 0 0 auto !important;
    width: 100% !important;
    max-width: 100% !important;
    padding: 12px !important;
    gap: 10px !important;
    border-radius: 14px !important;
    box-sizing: border-box !important;
  }}

  .surface-card > .form {{
    gap: 10px !important;
  }}

  .upload-box .upload-container {{
    min-height: 96px !important;
    height: 96px !important;
  }}

  .empty-outputs {{
    min-height: 176px;
    padding: 16px 8px;
  }}

  .toggle-row,
  .toggle-row > .form {{
    gap: 6px !important;
  }}

  .toggle-row .gpu-toggle,
  .toggle-row .stem-toggle {{
    padding: 7px 7px !important;
  }}

  .gpu-toggle label,
  .stem-toggle label {{
    font-size: 0.76rem !important;
    gap: 5px !important;
  }}

  .footer-note {{
    margin-top: 12px;
    padding-top: 10px;
  }}
}}

@media (max-width: 380px) {{
  .surface-card {{
    padding: 10px !important;
  }}

  .toggle-row,
  .toggle-row > .form {{
    flex-wrap: wrap !important;
    gap: 5px !important;
  }}

  .toggle-row .gpu-toggle,
  .toggle-row .stem-toggle {{
    flex: 1 1 72px !important;
    width: auto !important;
    padding: 6px 4px !important;
  }}

  .gpu-toggle label,
  .stem-toggle label {{
    font-size: 0.68rem !important;
    gap: 3px !important;
  }}

  .gpu-toggle label::after,
  .stem-toggle label::after {{
    font-size: 0.52rem;
    padding-left: 1px;
  }}

  .gpu-toggle input[type="checkbox"],
  .stem-toggle input[type="checkbox"] {{
    width: 12px !important;
    height: 12px !important;
    min-width: 12px !important;
  }}
}}
"""

# Gradio 6 rewrites selectors inside @media under ".contain", which cannot reach
# the outer .gradio-container. Inject this raw rule through launch(head=...) so
# phones/tablets get the full-width shell with 12px gutters; older Gradio builds
# (unscoped CSS) get the same rule appended to the main stylesheet.
MOBILE_CONTAINER_CSS = """
@media (max-width: 860px) {
  html body .gradio-container {
    width: 100% !important;
    max-width: 100% !important;
    padding: 12px !important;
  }
}
"""


def _logo_data_uri() -> str:
    try:
        raw = LOGO_PATH.read_bytes()
    except OSError:
        return ""
    return "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii")


def render_device_pill(device: DeviceInfo, gpu_enabled: bool = True) -> str:
    """Compact header pill: T4 GPU / CUDA GPU / CPU Mode."""
    pill = html.escape(device.pill_label(gpu_enabled))
    full_label = html.escape(device.label(gpu_enabled))
    pill_class = "is-cpu" if pill == "CPU Mode" else "is-gpu"
    return (
        f'<span class="device-pill {pill_class}" title="{full_label}" '
        f'aria-label="{full_label}">'
        '<span class="device-dot"></span>'
        f"<span>{pill}</span>"
        "</span>"
    )


def render_header(device: DeviceInfo, gpu_enabled: bool = True) -> str:
    """Compact studio header: logo + title on the left, device pill on the right."""
    logo_uri = _logo_data_uri()
    if logo_uri:
        logo = (
            f'<img class="brand-logo" src="{logo_uri}" '
            'alt="StemStudio AI logo" width="32" height="32" />'
        )
    else:
        logo = '<span class="brand-logo brand-logo-fallback" aria-hidden="true">SS</span>'
    return (
        '<div class="hero">'
        '<div class="brand-row">'
        '<div class="brand-left">'
        f"{logo}"
        '<div class="hero-title">StemStudio AI</div>'
        "</div>"
        f"{render_device_pill(device, gpu_enabled)}"
        "</div>"
        "</div>"
    )


def render_card_head(title: str, kind: str = "source") -> str:
    """Small card header: icon tile + title (Source Track / Output Stems)."""
    if kind == "output":
        icon = (
            '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round">'
            '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 10v4"/></svg>'
        )
    else:
        icon = (
            '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" '
            'stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            'stroke-linejoin="round">'
            '<path d="M12 16V4m0 0L8 8m4-4l4 4"/>'
            '<path d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2"/></svg>'
        )
    return (
        '<div class="card-head">'
        f'<span class="card-icon" aria-hidden="true">{icon}</span>'
        f'<span class="card-title">{html.escape(title)}</span>'
        "</div>"
    )


def render_empty_outputs() -> str:
    """Calm empty state shown before real stem WAV files exist."""
    bars = [
        (4, 20, 12, "#7F1D1D"),
        (12, 14, 24, "#991B1B"),
        (20, 7, 38, "#B91C1C"),
        (28, 2, 48, "#DC2626"),
        (36, 10, 32, "#B91C1C"),
        (44, 16, 20, "#991B1B"),
        (52, 21, 10, "#7F1D1D"),
    ]
    rects = "".join(
        f'<rect x="{x}" y="{y}" width="4" height="{h}" rx="2" fill="{color}"/>'
        for x, y, h, color in bars
    )
    return (
        '<div class="empty-outputs">'
        '<div class="empty-wave" aria-hidden="true">'
        '<svg width="60" height="52" viewBox="0 0 60 52" fill="none" '
        f'xmlns="http://www.w3.org/2000/svg">{rects}</svg>'
        "</div>"
        '<div class="empty-title">No stems yet — Upload a file to begin.</div>'
        '<div class="empty-sub">Processed audio stems will appear here for playback and download.</div>'
        "</div>"
    )


def render_stem_title(title: str, filename: str) -> str:
    return (
        '<div class="stem-card-title">'
        f"<span>{html.escape(title)}</span>"
        f'<span class="stem-file">{html.escape(filename)}</span>'
        "</div>"
    )


def render_status(state: str, percent: int, message: str) -> str:
    """Slim red progress bar with a quiet status line."""
    percent = max(0, min(100, int(percent)))
    dot = {
        "done": "#22C55E",
        "error": COLOR_ACCENT,
        "running": COLOR_ACCENT,
        "idle": "#6B7280",
    }.get(state, COLOR_ACCENT)
    return (
        '<div class="status-card">'
        '<div class="progress-row">'
        '<div class="progress-track">'
        f'<div class="progress-fill" style="width:{percent}%"></div>'
        "</div>"
        f'<span class="status-percent">{percent}%</span>'
        "</div>"
        '<div class="status-meta">'
        f'<span class="status-dot" style="background:{dot}"></span>'
        f'<span class="status-message">{html.escape(message)}</span>'
        "</div>"
        "</div>"
    )


def render_footer(storage: StorageInfo) -> str:
    if storage.using_drive:
        text = "Drive: models &amp; settings · Audio is temporary"
    else:
        text = "Temporary cloud session · Audio clears on restart"
    return f'<div class="footer-note">{text}</div>'


def initial_log_lines(
    storage: StorageInfo,
    device: DeviceInfo,
    gpu_enabled: bool,
    worker_python: str,
    worker_ok: bool,
    worker_label: str,
) -> list[str]:
    ffmpeg = find_ffmpeg()
    worker_text = worker_python if worker_ok else f"{worker_python} (worker packages missing)"
    lines = [
        "StemStudio AI ready.",
        device.label(gpu_enabled),
        f"Storage: {'Google Drive' if storage.using_drive else 'Local temp'} ({storage.root})",
        f"Models folder: {storage.models_dir}",
        model_cache_summary(storage.models_dir),
        f"Worker: {worker_text} ({worker_label})",
        f"FFmpeg: {ffmpeg if ffmpeg else 'NOT FOUND — install ffmpeg'}",
        "Upload an audio or video file and press Start Processing.",
    ]
    return lines


# ---------------------------------------------------------------------------
# Main processing handler (Gradio generator)
# ---------------------------------------------------------------------------


def process_audio(
    file_path: Any,
    mode: str,
    gpu_enabled: bool,
    vocals_enabled: bool = True,
    guitar_enabled: bool = True,
) -> Iterator[tuple[Any, ...]]:
    """Yield live status/log updates and reveal stems only when real WAVs exist."""
    mode = normalize_mode(mode)
    gpu_enabled = bool(gpu_enabled)
    vocals_enabled = bool(vocals_enabled)
    guitar_enabled = bool(guitar_enabled)
    storage = resolve_storage()
    device = detect_device()
    save_settings(
        mode,
        gpu_enabled,
        storage,
        vocals=vocals_enabled,
        guitar=guitar_enabled,
    )

    current_device = device
    device_html_value = render_header(current_device, gpu_enabled)
    log_lines: list[str] = []
    ui_state: dict[str, Any] = {
        "empty_visible": True,
        "outputs_visible": False,
        "vocals_visible": False,
        "guitar_visible": False,
        "vocals_audio": None,
        "guitar_audio": None,
        "vocals_download": None,
        "guitar_download": None,
    }

    def _reset_outputs() -> None:
        ui_state.update(
            empty_visible=True,
            outputs_visible=False,
            vocals_visible=False,
            guitar_visible=False,
            vocals_audio=None,
            guitar_audio=None,
            vocals_download=None,
            guitar_download=None,
        )

    def _reveal_outputs(vocals: Path | None, guitar: Path | None) -> None:
        v_path = str(vocals) if vocals is not None and vocals_enabled else None
        g_path = str(guitar) if guitar is not None and guitar_enabled else None
        show_v = v_path is not None
        show_g = g_path is not None
        ui_state.update(
            empty_visible=not (show_v or show_g),
            outputs_visible=show_v or show_g,
            vocals_visible=show_v,
            guitar_visible=show_g,
            vocals_audio=v_path,
            guitar_audio=g_path,
            vocals_download=v_path,
            guitar_download=g_path,
        )

    def _emit(state: str, percent: int, message: str) -> tuple[Any, ...]:
        return (
            render_status(state, percent, message),
            "\n".join(log_lines),
            _ui_update(visible=ui_state["empty_visible"]),
            _ui_update(visible=ui_state["outputs_visible"]),
            _ui_update(visible=ui_state["vocals_visible"]),
            _ui_update(visible=ui_state["guitar_visible"]),
            ui_state["vocals_audio"],
            _ui_update(value=ui_state["vocals_download"]),
            ui_state["guitar_audio"],
            _ui_update(value=ui_state["guitar_download"]),
            device_html_value,
        )

    def _fail(message: str) -> Iterator[tuple[Any, ...]]:
        _append_log(log_lines, f"ERROR: {message}")
        yield _emit("error", 0, message)

    _reset_outputs()

    if not (vocals_enabled or guitar_enabled):
        yield from _fail("Select at least one stem: Vocals or Guitar.")
        return

    source = _coerce_upload_path(file_path)
    if source is None:
        log_lines.append("ERROR: No input file was uploaded.")
        yield _emit("error", 0, "Please upload an audio or video file first.")
        return
    suffix = source.suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        yield from _fail(
            f"Unsupported file type '{suffix or 'unknown'}'. Use: "
            + ", ".join(ALLOWED_EXTENSIONS)
        )
        return
    try:
        if not source.is_file() or source.stat().st_size <= 0:
            raise FileNotFoundError(str(source))
    except OSError:
        yield from _fail("The uploaded file is missing or empty. Please upload it again.")
        return

    worker_python, worker_ok, worker_label = resolve_worker_python()
    if not worker_ok:
        yield from _fail(
            "Worker Python with audio-separator, numpy, and soundfile was not found. "
            "Run Cell 1 in Colab or `bash scripts/install.sh` in Codespaces."
        )
        return
    ffmpeg_path = find_ffmpeg()
    if ffmpeg_path is None:
        yield from _fail("FFmpeg was not found. Install ffmpeg and restart the Web UI.")
        return
    if not DSP_SCRIPT.is_file():
        yield from _fail(f"DSP script not found: {DSP_SCRIPT}")
        return

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", source.name).strip("._") or "input"
    if not safe_name.lower().endswith(suffix):
        safe_name = f"{safe_name}{suffix}"

    try:
        run_dir = prepare_run_workspace(source, safe_name)
    except OSError as exc:
        yield from _fail(f"Could not prepare session workspace: {exc}")
        return

    input_path = run_dir / "input" / safe_name
    output_dir = run_dir / "output"
    work_dir = run_dir / "work"
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    storage.models_dir.mkdir(parents=True, exist_ok=True)

    selected_stems = " + ".join(
        name
        for name, enabled in (("Vocals", vocals_enabled), ("Guitar", guitar_enabled))
        if enabled
    )
    log_lines.extend(
        [
            f"StemStudio AI · {mode} mode",
            current_device.label(gpu_enabled),
            f"Stems: {selected_stems}",
            f"Storage: {'Google Drive' if storage.using_drive else 'Local temp'} ({storage.root})",
            model_cache_summary(storage.models_dir),
            f"Worker: {worker_python} ({worker_label})",
            f"Input: {safe_name}",
        ]
    )
    yield _emit("running", 0, "Starting...")

    base_env = os.environ.copy()
    base_env["PYTHONUNBUFFERED"] = "1"
    # Ensure the resolved FFmpeg is visible to the DSP subprocess on every OS.
    base_env["PATH"] = f"{ffmpeg_path.parent}{os.pathsep}{base_env.get('PATH', '')}"

    attempt = 0
    returncode = -1
    raw_output = ""
    percent = 0
    stage = "Starting..."
    while True:
        attempt += 1
        using_cuda = current_device.cuda_available and gpu_enabled
        env = base_env.copy()
        if not using_cuda:
            env["CUDA_VISIBLE_DEVICES"] = ""
        cmd = build_command(
            worker_python=worker_python,
            input_path=input_path,
            output_dir=output_dir,
            work_dir=work_dir,
            model_dir=storage.models_dir,
            mode=mode,
        )
        _append_log(log_lines, f"Running separate_stems.py in {mode} mode...")
        try:
            runner = _run_process(cmd, env, REPO_ROOT, log_lines)
            while True:
                try:
                    pct, current_stage = next(runner)
                except StopIteration as stop:
                    returncode, raw_output, percent, stage = stop.value
                    break
                yield _emit("running", pct, current_stage or "Processing...")
        except OSError as exc:
            yield from _fail(f"Could not start the worker process: {exc}")
            return
        except Exception as exc:  # never crash the UI on a worker/stream error
            yield from _fail(f"Unexpected worker error: {exc}")
            return

        if returncode == 0:
            break

        combined = (raw_output + "\n" + "\n".join(log_lines)).lower()
        cuda_failure = using_cuda and any(
            token in combined
            for token in ("cuda", "cublas", "cudnn", "out of memory", "quota", "nvml")
        )
        if cuda_failure and attempt == 1:
            current_device = DeviceInfo(False, "")
            device_html_value = render_header(current_device, False)
            _append_log(
                log_lines,
                "CUDA failed or GPU quota was exhausted — falling back to CPU Mode and retrying once...",
            )
            shutil.rmtree(output_dir, ignore_errors=True)
            shutil.rmtree(work_dir, ignore_errors=True)
            output_dir.mkdir(parents=True, exist_ok=True)
            work_dir.mkdir(parents=True, exist_ok=True)
            yield _emit("running", 0, "GPU unavailable — retrying in CPU Mode...")
            continue

        _append_log(log_lines, f"ERROR: separate_stems.py exited with code {returncode}.")
        yield _emit(
            "error",
            max(0, min(99, percent or 0)),
            "Processing failed — check the status log.",
        )
        return

    report = parse_report(raw_output) or {}
    outputs = report.get("outputs") if isinstance(report, dict) else None
    if not isinstance(outputs, dict):
        outputs = {}
    vocals_path = _existing_output(outputs.get("vocals")) or _first_output(
        output_dir, "*_vocals.wav"
    )
    guitar_path = (
        _existing_output(outputs.get("guitar"))
        or _existing_output(outputs.get("instrumental"))
        or _first_output(output_dir, "*_guitar.wav")
    )
    if vocals_path is None or guitar_path is None:
        yield from _fail("Processing finished but a stem WAV file is missing.")
        return

    for label, stem in (("vocals", vocals_path), ("guitar", guitar_path)):
        size_mb = stem.stat().st_size / (1024 * 1024)
        _append_log(log_lines, f"Saved {label}: {stem.name} ({size_mb:.1f} MB)")
    elapsed = report.get("elapsed_sec") if isinstance(report, dict) else None
    if elapsed is not None:
        _append_log(log_lines, f"Finished in {elapsed} s")
    _append_log(log_lines, "Audio previews and downloads are ready.")
    if vocals_enabled and guitar_enabled:
        done_message = "Processing complete — vocals and guitar stems are ready."
    elif vocals_enabled:
        done_message = "Processing complete — vocals stem is ready."
    else:
        done_message = "Processing complete — guitar stem is ready."
    _reveal_outputs(vocals_path, guitar_path)
    yield _emit("done", 100, done_message)


# ---------------------------------------------------------------------------
# Gradio UI + CLI
# ---------------------------------------------------------------------------


def _launch_supports_param(demo: Any, name: str) -> bool:
    try:
        return name in inspect.signature(demo.launch).parameters
    except (TypeError, ValueError):
        return False


def _launch_supports_css(demo: Any) -> bool:
    """Gradio 6 moved theme/css/head from Blocks() to launch()."""
    return _launch_supports_param(demo, "css")


def _audio_preview_kwargs(gr: Any) -> dict[str, Any]:
    """Keep the preview player compact; the stem card provides its own Download button."""
    params = inspect.signature(gr.Audio.__init__).parameters
    kwargs: dict[str, Any] = {}
    if "buttons" in params:
        kwargs["buttons"] = []
    elif "show_download_button" in params:
        kwargs["show_download_button"] = False
    if "waveform_options" in params and hasattr(gr, "WaveformOptions"):
        try:
            kwargs["waveform_options"] = gr.WaveformOptions(
                waveform_color="#7F1D1D",
                waveform_progress_color="#DC2626",
                skip_length=5,
                trim_region_color="#DC2626",
            )
        except Exception:
            pass
    return kwargs


def build_demo() -> Any:
    configure_gradio_env()
    import gradio as gr

    storage = resolve_storage()
    saved = load_settings(storage)
    save_settings(
        saved["mode"],
        saved["gpu_acceleration"],
        storage,
        vocals=saved["vocals"],
        guitar=saved["guitar"],
    )
    device = detect_device()
    initial_mode = normalize_mode(saved["mode"])
    initial_gpu = bool(saved["gpu_acceleration"]) and device.cuda_available
    initial_vocals = bool(saved["vocals"])
    initial_guitar = bool(saved["guitar"])
    worker_python, worker_ok, worker_label = resolve_worker_python()
    initial_log = "\n".join(
        initial_log_lines(storage, device, initial_gpu, worker_python, worker_ok, worker_label)
    )

    def persist_settings(
        mode: str, gpu: bool, vocals: bool, guitar: bool
    ) -> dict[str, Any]:
        return save_settings(
            normalize_mode(mode),
            bool(gpu),
            storage,
            vocals=bool(vocals),
            guitar=bool(guitar),
        )

    def on_mode_change(mode: str, gpu: bool, vocals: bool, guitar: bool) -> None:
        persist_settings(mode, gpu, vocals, guitar)

    def on_gpu_change(gpu: bool, mode: str, vocals: bool, guitar: bool) -> str:
        persist_settings(mode, gpu, vocals, guitar)
        info = detect_device()
        return render_header(info, bool(gpu))

    def on_stems_change(vocals: bool, guitar: bool, mode: str, gpu: bool) -> None:
        persist_settings(mode, gpu, vocals, guitar)

    blocks_kwargs: dict[str, Any] = {"title": "StemStudio AI"}
    if not _launch_supports_css(gr.Blocks):
        blocks_kwargs["css"] = CUSTOM_CSS + "\n" + MOBILE_CONTAINER_CSS
    with gr.Blocks(**blocks_kwargs) as demo:
        header_html = gr.HTML(
            render_header(device, initial_gpu), elem_classes=["hero-wrap"]
        )
        with gr.Row(elem_classes=["studio-grid"]):
            # Left column: Source Track + controls + collapsed Details & Log
            with gr.Column(elem_classes=["surface-card", "source-card"]):
                gr.HTML(
                    render_card_head("Source Track", "source"),
                    elem_classes=["card-head-wrap"],
                )
                file_input = gr.File(
                    file_types=list(ALLOWED_EXTENSIONS),
                    type="filepath",
                    show_label=False,
                    elem_classes=["upload-box"],
                )
                mode_input = gr.Radio(
                    choices=list(MODES),
                    value=initial_mode,
                    show_label=False,
                    elem_classes=["mode-radio"],
                )
                with gr.Row(elem_classes=["toggle-row"]):
                    gpu_input = gr.Checkbox(
                        label="GPU",
                        value=initial_gpu,
                        elem_classes=["gpu-toggle"],
                    )
                    vocals_input = gr.Checkbox(
                        label="Vocals",
                        value=initial_vocals,
                        elem_classes=["stem-toggle"],
                    )
                    guitar_input = gr.Checkbox(
                        label="Guitar",
                        value=initial_guitar,
                        elem_classes=["stem-toggle"],
                    )
                start_btn = gr.Button(
                    "Start Processing", variant="primary", elem_classes=["start-btn"]
                )
                status_html = gr.HTML(
                    render_status("idle", 0, "Ready — upload a track to begin."),
                    elem_classes=["status-wrap"],
                )
                with gr.Accordion(
                    "Details & Log", open=False, elem_classes=["details-accordion"]
                ):
                    log_box = gr.Textbox(
                        value=initial_log,
                        show_label=False,
                        lines=8,
                        interactive=False,
                        elem_classes=["log-box"],
                    )

            # Right column: Output Stems — calm empty state until real WAVs exist
            with gr.Column(elem_classes=["surface-card", "output-card"]):
                gr.HTML(
                    render_card_head("Output Stems", "output"),
                    elem_classes=["card-head-wrap"],
                )
                empty_state = gr.HTML(
                    render_empty_outputs(), elem_classes=["empty-wrap"]
                )
                with gr.Column(visible=False, elem_classes=["outputs-area"]) as outputs_area:
                    with gr.Column(elem_classes=["stem-list"]):
                        with gr.Column(
                            visible=False, elem_classes=["stem-card"]
                        ) as vocals_card:
                            gr.HTML(
                                render_stem_title("Vocals", "_vocals.wav"),
                                elem_classes=["stem-title-wrap"],
                            )
                            vocals_audio = gr.Audio(
                                type="filepath",
                                interactive=False,
                                show_label=False,
                                container=False,
                                elem_classes=["stem-audio"],
                                **_audio_preview_kwargs(gr),
                            )
                            vocals_download = gr.DownloadButton(
                                "Download _vocals.wav",
                                value=None,
                                size="sm",
                                elem_classes=["stem-download"],
                            )
                        with gr.Column(
                            visible=False, elem_classes=["stem-card"]
                        ) as guitar_card:
                            gr.HTML(
                                render_stem_title("Guitar", "_guitar.wav"),
                                elem_classes=["stem-title-wrap"],
                            )
                            guitar_audio = gr.Audio(
                                type="filepath",
                                interactive=False,
                                show_label=False,
                                container=False,
                                elem_classes=["stem-audio"],
                                **_audio_preview_kwargs(gr),
                            )
                            guitar_download = gr.DownloadButton(
                                "Download _guitar.wav",
                                value=None,
                                size="sm",
                                elem_classes=["stem-download"],
                            )
        gr.HTML(render_footer(storage), elem_classes=["footer-wrap"])

        mode_input.change(
            on_mode_change,
            inputs=[mode_input, gpu_input, vocals_input, guitar_input],
        )
        gpu_input.change(
            on_gpu_change,
            inputs=[gpu_input, mode_input, vocals_input, guitar_input],
            outputs=[header_html],
        )
        vocals_input.change(
            on_stems_change,
            inputs=[vocals_input, guitar_input, mode_input, gpu_input],
        )
        guitar_input.change(
            on_stems_change,
            inputs=[vocals_input, guitar_input, mode_input, gpu_input],
        )
        start_btn.click(
            process_audio,
            inputs=[file_input, mode_input, gpu_input, vocals_input, guitar_input],
            outputs=[
                status_html,
                log_box,
                empty_state,
                outputs_area,
                vocals_card,
                guitar_card,
                vocals_audio,
                vocals_download,
                guitar_audio,
                guitar_download,
                header_html,
            ],
            api_name="separate",
        )
        demo.queue()

    return demo


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="StemStudio AI Web UI for Google Colab and GitHub Codespaces."
    )
    parser.add_argument(
        "--host",
        default=None,
        help=(
            "Interface to bind (default: 0.0.0.0 with --no-share, otherwise "
            "Gradio's default)."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=7860,
        help="Port to listen on (default: 7860)",
    )
    share_group = parser.add_mutually_exclusive_group()
    share_group.add_argument(
        "--share",
        dest="share",
        action="store_true",
        default=None,
        help="Create a public gradio.live link (default for Google Colab).",
    )
    share_group.add_argument(
        "--no-share",
        dest="share",
        action="store_false",
        help=(
            "Disable the public gradio.live link and bind 0.0.0.0 unless "
            "--host is given (used by GitHub Codespaces / port forwarding)."
        ),
    )
    args = parser.parse_args(argv)
    if args.share is None:
        args.share = True
    args.no_share = not args.share
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_gradio_env()
    reset_session()
    atexit.register(cleanup_session)
    try:
        demo = build_demo()
    except ModuleNotFoundError as exc:
        if exc.name == "gradio":
            print(
                "ERROR: gradio is not installed. Run Cell 1 or: "
                "pip install gradio audioread==3.1.0",
                flush=True,
            )
            return 1
        raise

    share = bool(args.share)
    host = args.host or ("0.0.0.0" if not share else None)
    launch_options: dict[str, Any] = {
        "inbrowser": False,
        "show_error": True,
        "server_port": args.port,
        "share": share,
        "allowed_paths": [str(SESSION_DIR)],
    }
    if host is not None:
        launch_options["server_name"] = host
    if _launch_supports_css(demo):
        launch_options["css"] = CUSTOM_CSS
        if _launch_supports_param(demo, "head"):
            launch_options["head"] = f"<style>{MOBILE_CONTAINER_CSS}</style>"
    if _launch_supports_param(demo, "footer_links"):
        launch_options["footer_links"] = []
    try:
        demo.launch(**launch_options)
    finally:
        cleanup_session()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
