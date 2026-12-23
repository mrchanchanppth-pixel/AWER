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

DSP_SCRIPT = REPO_ROOT / "separate_stems.py"
MODELS_MANIFEST = REPO_ROOT / "models.json"
LOGO_PATH = REPO_ROOT / "assets" / "logo.svg"

# Palette: dark obsidian with red accent; toggles are blue ON / green OFF.
COLOR_BG = "#111214"
COLOR_PANEL = "#1A1B1F"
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
  --input-background-fill: #15161A;
  --border-color-primary: #2A2C33;
  --border-color-accent: {COLOR_ACCENT};
  --color-accent: {COLOR_ACCENT};
  --color-accent-soft: rgba(220, 38, 38, 0.14);
  --button-primary-background-fill: {COLOR_ACCENT};
  --button-primary-background-fill-hover: #B91C1C;
  --button-primary-text-color: #FFFFFF;
  --button-secondary-background-fill: #1A1B1F;
  --button-secondary-background-fill-hover: #22242A;
  --button-secondary-border-color: #2A2C33;
  --button-secondary-text-color: #E5E7EB;
  --body-text-color: #F3F4F6;
  --body-text-color-subdued: #9CA3AF;
  --block-label-text-color: #E5E7EB;
  --block-border-color: #2A2C33;
  --link-text-color: #F87171;
  --checkbox-background-color: {COLOR_TOGGLE_OFF};
  --checkbox-background-color-selected: {COLOR_TOGGLE_ON};
  --checkbox-border-color: {COLOR_TOGGLE_OFF};
  --checkbox-border-color-selected: {COLOR_TOGGLE_ON};
  --checkbox-label-text-color: #E5E7EB;
  --checkbox-label-background-fill: {COLOR_PANEL};
  --slider-color: {COLOR_ACCENT};
  --loader-color: {COLOR_ACCENT};
}}

html, body, gradio-app, .gradio-container {{
  background: {COLOR_BG} !important;
  color: #F3F4F6 !important;
}}

.gradio-container {{
  width: 100% !important;
  max-width: 900px !important;
  box-sizing: border-box !important;
  margin: 0 auto !important;
  padding: 20px 16px 32px !important;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif !important;
}}

.gradio-container .main {{
  padding: 14px 18px !important;
}}

/* Hide Gradio's default footer links (Built with Gradio, Use via API, Settings). */
footer,
.gradio-container footer,
.built-with-gradio,
#footer,
.gradio-container .footer {{
  display: none !important;
}}

/* Gradio 6 wraps form components in .form containers; keep them invisible so
   every component owns its own card styling (Gradio 5 has no .form wrappers). */
.gradio-container .form {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

/* Keep header/status/footer HTML wrappers unboxed. */
.gradio-container .hero-wrap,
.gradio-container .hero-wrap .html-container,
.gradio-container .status-wrap,
.gradio-container .status-wrap .html-container,
.gradio-container .footer-wrap,
.gradio-container .footer-wrap .html-container {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  border-radius: 0 !important;
  padding: 0 !important;
}}

.hero {{
  padding: 6px 0 10px;
}}

.brand-row {{
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  flex-wrap: wrap;
}}

.brand-logo {{
  width: 46px;
  height: 46px;
  border-radius: 13px;
  flex: 0 0 auto;
  display: block;
}}

.brand-logo-fallback {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: {COLOR_PANEL};
  border: 1px solid #2A2C33;
  color: #F87171;
  font-weight: 800;
  font-size: 0.9rem;
}}

.brand-copy {{ text-align: left; }}

.hero-title {{
  font-size: 1.85rem;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #FFFFFF;
  line-height: 1.15;
  margin: 0;
}}

.hero-sub {{
  color: #9CA3AF;
  font-size: 0.9rem;
  margin-top: 3px;
}}

.device-pill {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  background: {COLOR_PANEL};
  border: 1px solid #2A2C33;
  border-radius: 999px;
  padding: 5px 12px;
  color: #E5E7EB;
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.02em;
  white-space: nowrap;
}}

.device-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  display: inline-block;
  background: #9CA3AF;
}}

.device-pill.is-gpu .device-dot {{ background: {COLOR_TOGGLE_ON}; }}
.device-pill.is-gpu {{ border-color: rgba(37, 99, 235, 0.45); }}
.device-pill.is-cpu {{ color: #9CA3AF; }}

/* Rounded upload card */
.gradio-container .upload-box {{
  background: {COLOR_PANEL} !important;
  border: 1px dashed #34363D !important;
  border-radius: 18px !important;
  box-shadow: none !important;
  padding: 12px !important;
  overflow: hidden;
}}

.gradio-container .upload-box:hover {{
  border-color: {COLOR_ACCENT} !important;
}}

.gradio-container .upload-box > label {{
  background: #111214 !important;
  color: #9CA3AF !important;
  border-radius: 6px !important;
  padding: 3px 8px !important;
  font-size: 0.78rem !important;
  font-weight: 600 !important;
}}

.gradio-container textarea,
.gradio-container input[type="text"],
.gradio-container input[type="number"] {{
  background: #15161A !important;
  color: #F3F4F6 !important;
  border-color: #2A2C33 !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace !important;
}}

/* Low | High compact segmented selector */
.gradio-container .mode-radio {{
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  padding: 0 !important;
  min-width: 0 !important;
}}

.gradio-container .mode-radio .wrap:not([data-testid="status-tracker"]) {{
  display: inline-flex !important;
  gap: 4px !important;
  width: auto !important;
  background: #111214 !important;
  border: 1px solid #2A2C33 !important;
  border-radius: 999px !important;
  padding: 4px !important;
}}

.gradio-container .mode-radio .wrap:not([data-testid="status-tracker"]) label {{
  border-radius: 999px !important;
  padding: 5px 18px !important;
  margin: 0 !important;
  color: #9CA3AF !important;
  background: transparent !important;
  box-shadow: none !important;
  font-weight: 700 !important;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}}

.gradio-container .mode-radio .wrap label.selected,
.gradio-container .mode-radio .wrap label:has(input:checked) {{
  background: {COLOR_ACCENT} !important;
  color: #FFFFFF !important;
}}

.gradio-container .mode-radio input[type="radio"] {{
  accent-color: {COLOR_ACCENT} !important;
  background-color: {COLOR_BG} !important;
  border-color: #4B5563 !important;
  background-image: none !important;
}}

.gradio-container .mode-radio input[type="radio"]:checked {{
  background-color: {COLOR_ACCENT} !important;
  border-color: {COLOR_ACCENT} !important;
  background-image: var(--radio-circle) !important;
}}

/* Compact toggle row: Blue ON (#2563EB) / Green OFF (#16A34A) */
.gradio-container .toggle-row {{
  gap: 10px !important;
  align-items: stretch !important;
}}

.gradio-container .toggle-row > .form {{
  gap: 10px !important;
  background: transparent !important;
  border: none !important;
  box-shadow: none !important;
  border-radius: 0 !important;
  overflow: visible !important;
}}

.gradio-container .toggle-row > .form > .gpu-toggle,
.gradio-container .toggle-row > .form > .stem-toggle,
.gradio-container .gpu-toggle,
.gradio-container .stem-toggle {{
  background: #15161A !important;
  border: 1px solid #2A2C33 !important;
  border-radius: 14px !important;
  padding: 9px 12px !important;
  min-width: 0 !important;
  box-shadow: none !important;
}}

.gradio-container .gpu-toggle label,
.gradio-container .stem-toggle label {{
  color: #E5E7EB !important;
  font-weight: 600 !important;
}}

.gradio-container .gpu-toggle .info-text {{
  color: #9CA3AF !important;
  font-size: 0.76rem !important;
  margin-top: 4px !important;
}}

.gradio-container .gpu-toggle input[type="checkbox"],
.gradio-container .stem-toggle input[type="checkbox"] {{
  accent-color: {COLOR_TOGGLE_OFF} !important;
  background-color: {COLOR_TOGGLE_OFF} !important;
  border-color: {COLOR_TOGGLE_OFF} !important;
}}

.gradio-container .gpu-toggle input[type="checkbox"]:checked,
.gradio-container .stem-toggle input[type="checkbox"]:checked {{
  accent-color: {COLOR_TOGGLE_ON} !important;
  background-color: {COLOR_TOGGLE_ON} !important;
  border-color: {COLOR_TOGGLE_ON} !important;
}}

/* Deep red primary action */
.gradio-container button.primary,
.gradio-container button.start-btn,
.gradio-container .start-btn button {{
  width: 100%;
  background: {COLOR_ACCENT} !important;
  border: 1px solid #B91C1C !important;
  color: #FFFFFF !important;
  font-weight: 800 !important;
  font-size: 1rem !important;
  letter-spacing: 0.01em !important;
  border-radius: 14px !important;
  padding: 12px 18px !important;
  box-shadow: 0 8px 22px rgba(220, 38, 38, 0.22) !important;
  transition: background 0.15s ease, transform 0.15s ease !important;
}}

.gradio-container button.primary:hover,
.gradio-container button.start-btn:hover,
.gradio-container .start-btn button:hover {{
  background: #B91C1C !important;
  border-color: #991B1B !important;
  transform: translateY(-1px);
}}

.status-card {{
  background: {COLOR_PANEL};
  border: 1px solid #2A2C33;
  border-radius: 16px;
  padding: 14px 16px;
}}

.status-line {{
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  color: #E5E7EB;
  font-weight: 600;
}}

.status-dot {{
  width: 9px;
  height: 9px;
  border-radius: 50%;
  display: inline-block;
}}

.status-message {{ flex: 1; }}
.status-percent {{ color: #F87171; font-variant-numeric: tabular-nums; }}

.progress-track {{
  height: 8px;
  border-radius: 999px;
  background: #0C0D0F;
  overflow: hidden;
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.45);
}}

.progress-fill {{
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #991B1B 0%, {COLOR_ACCENT} 55%, #EF4444 100%);
  transition: width 0.35s cubic-bezier(0.22, 1, 0.36, 1);
}}

.gradio-container .log-box {{
  background: {COLOR_PANEL} !important;
}}

.gradio-container .log-box textarea {{
  background: #111214 !important;
  color: #D1D5DB !important;
  border: 1px solid #2A2C33 !important;
  border-radius: 12px !important;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace !important;
  font-size: 0.82rem !important;
  line-height: 1.5 !important;
}}

/* Preview + Download cards for _vocals.wav / _guitar.wav */
.stem-grid {{ gap: 14px !important; }}

.gradio-container .stem-card {{
  background: {COLOR_PANEL} !important;
  border: 1px solid #2A2C33 !important;
  border-radius: 18px !important;
  padding: 14px !important;
  gap: 10px !important;
  box-shadow: 0 8px 20px rgba(0, 0, 0, 0.18) !important;
}}

.gradio-container .stem-card .block {{
  background: #15161A !important;
  border-color: #24262C !important;
  box-shadow: none !important;
}}

.stem-card-title {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: #F3F4F6;
  font-weight: 700;
  font-size: 0.95rem;
}}

.stem-file {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.76rem;
  font-weight: 600;
  color: #FCA5A5;
  background: rgba(220, 38, 38, 0.12);
  border: 1px solid rgba(220, 38, 38, 0.25);
  border-radius: 999px;
  padding: 2px 8px;
}}

.settings-line {{ color: #9CA3AF !important; font-size: 0.82rem; }}

.gradio-container .settings-line p,
.gradio-container .settings-line .md,
.gradio-container .settings-line span {{
  color: #9CA3AF !important;
  margin: 0 !important;
}}

.gradio-container .settings-line strong {{ color: #E5E7EB !important; }}

.gradio-container .settings-line code {{
  background: #1A1B1F !important;
  color: #9CA3AF !important;
  border: 1px solid #2A2C33 !important;
  border-radius: 6px !important;
  padding: 1px 6px !important;
  font-size: 0.76rem !important;
}}

.footer-note {{
  text-align: center;
  color: #6B7280;
  font-size: 0.8rem;
  padding-top: 8px;
}}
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
    """Clean header: StemStudio AI logo + title + compact device pill."""
    logo_uri = _logo_data_uri()
    if logo_uri:
        logo = (
            f'<img class="brand-logo" src="{logo_uri}" '
            'alt="StemStudio AI logo" width="46" height="46" />'
        )
    else:
        logo = '<span class="brand-logo brand-logo-fallback" aria-hidden="true">SS</span>'
    return (
        '<div class="hero">'
        '<div class="brand-row">'
        f"{logo}"
        '<div class="brand-copy">'
        '<div class="hero-title">StemStudio AI</div>'
        '<div class="hero-sub">AI vocal &amp; guitar stem separator · Low / High</div>'
        "</div>"
        f"{render_device_pill(device, gpu_enabled)}"
        "</div>"
        "</div>"
    )


def render_status(state: str, percent: int, message: str) -> str:
    percent = max(0, min(100, int(percent)))
    dot = {
        "done": "#22C55E",
        "error": COLOR_ACCENT,
        "running": COLOR_ACCENT,
        "idle": "#9CA3AF",
    }.get(state, COLOR_ACCENT)
    return (
        '<div class="status-card">'
        '<div class="status-line">'
        f'<span class="status-dot" style="background:{dot}"></span>'
        f'<span class="status-message">{html.escape(message)}</span>'
        f'<span class="status-percent">{percent}%</span>'
        "</div>"
        '<div class="progress-track">'
        f'<div class="progress-fill" style="width:{percent}%"></div>'
        "</div>"
        "</div>"
    )


def render_footer(storage: StorageInfo) -> str:
    if storage.using_drive:
        text = "Models &amp; settings saved in Google Drive · Audio is temporary"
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
    """Yield live status/log/audio updates while running separate_stems.py."""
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

    def _emit(
        state: str,
        percent: int,
        message: str,
        vocals: Path | None = None,
        guitar: Path | None = None,
    ) -> tuple[Any, ...]:
        vocals_text = str(vocals) if vocals is not None and vocals_enabled else None
        guitar_text = str(guitar) if guitar is not None and guitar_enabled else None
        return (
            render_status(state, percent, message),
            "\n".join(log_lines),
            vocals_text,
            vocals_text,
            guitar_text,
            guitar_text,
            device_html_value,
        )

    def _fail(message: str) -> Iterator[tuple[Any, ...]]:
        _append_log(log_lines, f"ERROR: {message}")
        yield _emit("error", 0, message)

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
    yield _emit(
        "done",
        100,
        "Processing complete — vocals and guitar stems are ready.",
        vocals_path if vocals_enabled else None,
        guitar_path if guitar_enabled else None,
    )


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
    """Download button API differs between Gradio 5 and Gradio 6."""
    params = inspect.signature(gr.Audio.__init__).parameters
    if "buttons" in params:
        return {"buttons": ["download"]}
    if "show_download_button" in params:
        return {"show_download_button": True}
    return {}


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

    def settings_line(mode: str, gpu: bool, vocals: bool, guitar: bool) -> str:
        stems = " + ".join(
            name for name, enabled in (("Vocals", vocals), ("Guitar", guitar)) if enabled
        ) or "None"
        return (
            f"Auto-saved · **{normalize_mode(mode)}** · GPU {'ON' if gpu else 'OFF'} · "
            f"Stems: {stems} · `{storage.settings_path}`"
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

    def on_mode_change(mode: str, gpu: bool, vocals: bool, guitar: bool) -> str:
        payload = persist_settings(mode, gpu, vocals, guitar)
        return settings_line(
            payload["mode"],
            payload["gpu_acceleration"],
            payload["vocals"],
            payload["guitar"],
        )

    def on_gpu_change(
        gpu: bool, mode: str, vocals: bool, guitar: bool
    ) -> tuple[str, str]:
        payload = persist_settings(mode, gpu, vocals, guitar)
        info = detect_device()
        return (
            render_header(info, bool(gpu)),
            settings_line(
                payload["mode"],
                payload["gpu_acceleration"],
                payload["vocals"],
                payload["guitar"],
            ),
        )

    def on_stems_change(
        vocals: bool, guitar: bool, mode: str, gpu: bool
    ) -> str:
        payload = persist_settings(mode, gpu, vocals, guitar)
        return settings_line(
            payload["mode"],
            payload["gpu_acceleration"],
            payload["vocals"],
            payload["guitar"],
        )

    blocks_kwargs: dict[str, Any] = {"title": "StemStudio AI"}
    if not _launch_supports_css(gr.Blocks):
        blocks_kwargs["css"] = CUSTOM_CSS
    with gr.Blocks(**blocks_kwargs) as demo:
        header_html = gr.HTML(
            render_header(device, initial_gpu), elem_classes=["hero-wrap"]
        )
        file_input = gr.File(
            label="Source Track (.mp4 .mkv .mov .wav .mp3 .flac .m4a)",
            file_types=list(ALLOWED_EXTENSIONS),
            type="filepath",
            elem_classes=["upload-box"],
        )
        mode_input = gr.Radio(
            choices=list(MODES),
            value=initial_mode,
            label="Separation Quality",
            elem_classes=["mode-radio"],
        )
        with gr.Row(elem_classes=["toggle-row"]):
            gpu_input = gr.Checkbox(
                label="GPU Acceleration",
                value=initial_gpu,
                info="Uses CUDA GPU when available; automatically falls back to CPU Mode.",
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
        settings_md = gr.Markdown(
            settings_line(initial_mode, initial_gpu, initial_vocals, initial_guitar),
            elem_classes=["settings-line"],
        )
        start_btn = gr.Button(
            "Start Processing", variant="primary", elem_classes=["start-btn"]
        )
        status_html = gr.HTML(
            render_status("idle", 0, "Ready — upload a track to begin."),
            elem_classes=["status-wrap"],
        )
        with gr.Row(elem_classes=["stem-grid"]):
            with gr.Column(elem_classes=["stem-card"]):
                gr.HTML(
                    '<div class="stem-card-title"><span>Vocals</span>'
                    '<span class="stem-file">_vocals.wav</span></div>'
                )
                vocals_audio = gr.Audio(
                    label="Vocals Preview",
                    type="filepath",
                    interactive=False,
                    elem_classes=["stem-audio"],
                    **_audio_preview_kwargs(gr),
                )
                vocals_file = gr.File(
                    label="Download _vocals.wav",
                    interactive=False,
                    elem_classes=["stem-download"],
                )
            with gr.Column(elem_classes=["stem-card"]):
                gr.HTML(
                    '<div class="stem-card-title"><span>Guitar</span>'
                    '<span class="stem-file">_guitar.wav</span></div>'
                )
                guitar_audio = gr.Audio(
                    label="Guitar Preview",
                    type="filepath",
                    interactive=False,
                    elem_classes=["stem-audio"],
                    **_audio_preview_kwargs(gr),
                )
                guitar_file = gr.File(
                    label="Download _guitar.wav",
                    interactive=False,
                    elem_classes=["stem-download"],
                )
        log_box = gr.Textbox(
            value=initial_log,
            label="Live Status Log",
            lines=10,
            interactive=False,
            elem_classes=["log-box"],
        )
        gr.HTML(render_footer(storage), elem_classes=["footer-wrap"])

        mode_input.change(
            on_mode_change,
            inputs=[mode_input, gpu_input, vocals_input, guitar_input],
            outputs=[settings_md],
        )
        gpu_input.change(
            on_gpu_change,
            inputs=[gpu_input, mode_input, vocals_input, guitar_input],
            outputs=[header_html, settings_md],
        )
        vocals_input.change(
            on_stems_change,
            inputs=[vocals_input, guitar_input, mode_input, gpu_input],
            outputs=[settings_md],
        )
        guitar_input.change(
            on_stems_change,
            inputs=[vocals_input, guitar_input, mode_input, gpu_input],
            outputs=[settings_md],
        )
        start_btn.click(
            process_audio,
            inputs=[file_input, mode_input, gpu_input, vocals_input, guitar_input],
            outputs=[
                status_html,
                log_box,
                vocals_audio,
                vocals_file,
                guitar_audio,
                guitar_file,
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
    if _launch_supports_param(demo, "footer_links"):
        launch_options["footer_links"] = []
    try:
        demo.launch(**launch_options)
    finally:
        cleanup_session()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
