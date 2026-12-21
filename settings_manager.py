"""Local JSON settings persistence for StemStudio AI."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

APP_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DIR / "settings.json"
DEFAULT_MODELS_DIR = r"%LOCALAPPDATA%\StemStudioAI\models"


def default_output_dir() -> str:
    """Return Windows-standard absolute default output directory in user's Downloads."""
    return os.path.normpath(os.path.join(os.path.expanduser("~"), "Downloads", "StemStudioAI"))


def _is_legacy_relative_output(value: str) -> bool:
    """Return True for legacy relative output defaults like './output'."""
    norm = (value or "").strip().replace("/", "\\").lower()
    return norm in ("", ".\\output", "output", ".\\output\\", "output\\")


@dataclass
class AppSettings:
    """User-configurable application settings stored in settings.json."""

    output_dir: str = ""
    compute_device: str = "auto"  # "auto" | "cpu" | "cuda"
    auto_clean_work: bool = True
    keep_raw_vocals: bool = False
    mdx_overlap: float = 0.25
    roformer_overlap: int = 4
    mode: str = "low"  # "low" | "high"
    dry_vocals: bool = True
    preserve_guitar: bool = True
    auto_check_updates: bool = True
    models_dir: str = DEFAULT_MODELS_DIR

    def __post_init__(self) -> None:
        if _is_legacy_relative_output(self.output_dir):
            self.output_dir = default_output_dir()
        else:
            expanded = os.path.expandvars(self.output_dir.strip())
            if not os.path.isabs(expanded):
                self.output_dir = default_output_dir()
            else:
                self.output_dir = os.path.normpath(os.path.abspath(expanded))

    def resolved_output_dir(self, base_dir: Path = APP_DIR) -> Path:
        raw = (self.output_dir or "").strip()
        if _is_legacy_relative_output(raw):
            return Path(default_output_dir())
        expanded = os.path.expandvars(raw)
        p = Path(expanded)
        if not p.is_absolute():
            p = base_dir / p
        return Path(os.path.normpath(os.path.abspath(str(p))))

    def resolved_models_dir(self) -> Path:
        expanded = os.path.expandvars(self.models_dir.strip() or DEFAULT_MODELS_DIR)
        return Path(os.path.normpath(os.path.abspath(expanded)))


def _clamp_mdx_overlap(value: Any, default: float = 0.25) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if f <= 0.0 or f >= 1.0:
        return max(0.01, min(0.99, f if f > 0.0 else default))
    return round(f, 3)


def _clamp_roformer_overlap(value: Any, default: int = 4) -> int:
    try:
        i = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(1, min(16, i))


def _sanitize_dict(raw: Dict[str, Any]) -> AppSettings:
    raw_out = str(raw.get("output_dir") or "").strip()
    if _is_legacy_relative_output(raw_out):
        output_dir = default_output_dir()
    else:
        expanded = os.path.expandvars(raw_out)
        output_dir = (
            os.path.normpath(os.path.abspath(expanded))
            if os.path.isabs(expanded)
            else default_output_dir()
        )
    compute_device = str(raw.get("compute_device") or "auto").strip().lower()
    if compute_device not in ("auto", "cpu", "cuda"):
        compute_device = "auto"
    mode = str(raw.get("mode") or "low").strip().lower()
    if mode not in ("low", "high"):
        mode = "low"
    models_dir = str(raw.get("models_dir") or DEFAULT_MODELS_DIR).strip() or DEFAULT_MODELS_DIR

    return AppSettings(
        output_dir=output_dir,
        compute_device=compute_device,
        auto_clean_work=bool(raw.get("auto_clean_work", True)),
        keep_raw_vocals=bool(raw.get("keep_raw_vocals", False)),
        mdx_overlap=_clamp_mdx_overlap(raw.get("mdx_overlap", 0.25)),
        roformer_overlap=_clamp_roformer_overlap(raw.get("roformer_overlap", 4)),
        mode=mode,
        dry_vocals=bool(raw.get("dry_vocals", True)),
        preserve_guitar=bool(raw.get("preserve_guitar", True)),
        auto_check_updates=bool(raw.get("auto_check_updates", True)),
        models_dir=models_dir,
    )


def load_settings(path: Path = SETTINGS_PATH) -> AppSettings:
    """Load settings from JSON, migrating legacy relative './output' to Downloads\\StemStudioAI."""
    if not path.exists():
        return AppSettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return AppSettings()
        raw_out = str(data.get("output_dir") or "").strip()
        needs_migration = _is_legacy_relative_output(raw_out) or (
            raw_out != "" and not os.path.isabs(os.path.expandvars(raw_out))
        )
        settings = _sanitize_dict(data)
        if needs_migration:
            try:
                Path(settings.output_dir).mkdir(parents=True, exist_ok=True)
                save_settings(settings, path)
            except Exception:
                pass
        return settings
    except Exception:
        return AppSettings()


def save_settings(settings: AppSettings, path: Path = SETTINGS_PATH) -> None:
    """Atomically write validated settings to JSON."""
    clean = _sanitize_dict(asdict(settings))
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(asdict(clean), indent=2)

    fd, tmp_name = tempfile.mkstemp(prefix=".settings_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
