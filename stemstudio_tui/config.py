"""TUI config and history persistence (separate from desktop settings.json)."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .paths import default_output_dir

HISTORY_LIMIT = 50
VALID_LAYOUTS = ("wizard", "pro")
VALID_MODES = ("low", "high")


def _bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


@dataclass
class TuiConfig:
    """User settings for StemStudio Terminal.

    layout is "" until the first-launch picker saves a choice.
    """

    layout: str = ""
    mode: str = "low"
    output_dir: str = field(default_factory=lambda: str(default_output_dir()))
    auto_clean_temp: bool = True
    keep_raw_vocals: bool = False
    last_dir: str = ""

    def resolved_output_dir(self) -> Path:
        raw = (self.output_dir or "").strip()
        if not raw:
            return default_output_dir()
        return Path(os.path.expandvars(raw)).expanduser().resolve()

    def normalized(self) -> "TuiConfig":
        layout = self.layout if self.layout in VALID_LAYOUTS else ""
        mode = self.mode if self.mode in VALID_MODES else "low"
        raw_out = (self.output_dir or "").strip()
        if raw_out:
            out = str(Path(os.path.expandvars(raw_out)).expanduser().resolve())
        else:
            out = str(default_output_dir())
        return TuiConfig(
            layout=layout,
            mode=mode,
            output_dir=out,
            auto_clean_temp=bool(self.auto_clean_temp),
            keep_raw_vocals=bool(self.keep_raw_vocals),
            last_dir=str(self.last_dir or ""),
        )


def load_config(path: str | os.PathLike[str]) -> TuiConfig:
    """Load config.json, falling back to defaults if missing or corrupt."""
    config_path = Path(path)
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return TuiConfig()
    if not isinstance(raw, dict):
        return TuiConfig()
    layout = raw.get("layout") if raw.get("layout") in VALID_LAYOUTS else ""
    mode = raw.get("mode") if raw.get("mode") in VALID_MODES else "low"
    output_dir = raw.get("output_dir")
    if not isinstance(output_dir, str) or not output_dir.strip():
        output_dir = str(default_output_dir())
    last_dir = raw.get("last_dir") if isinstance(raw.get("last_dir"), str) else ""
    return TuiConfig(
        layout=layout,
        mode=mode,
        output_dir=output_dir,
        auto_clean_temp=_bool(raw.get("auto_clean_temp"), True),
        keep_raw_vocals=_bool(raw.get("keep_raw_vocals"), False),
        last_dir=last_dir,
    ).normalized()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_config(config: TuiConfig, path: str | os.PathLike[str]) -> None:
    _atomic_write_json(Path(path), asdict(config.normalized()))


@dataclass
class HistoryEntry:
    id: str
    timestamp: str
    input_path: str
    input_name: str
    mode: str
    elapsed_sec: float
    output_dir: str
    outputs: list[str] = field(default_factory=list)
    models_used: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "HistoryEntry | None":
        try:
            entry_id = str(raw["id"])
            timestamp = str(raw["timestamp"])
            input_path = str(raw["input_path"])
            input_name = str(raw["input_name"])
            mode = str(raw["mode"])
            elapsed_sec = float(raw["elapsed_sec"])
            output_dir = str(raw["output_dir"])
        except (KeyError, TypeError, ValueError):
            return None
        outputs = raw.get("outputs")
        models_used = raw.get("models_used")
        return cls(
            id=entry_id,
            timestamp=timestamp,
            input_path=input_path,
            input_name=input_name,
            mode=mode if mode in VALID_MODES else "low",
            elapsed_sec=max(0.0, elapsed_sec),
            output_dir=output_dir,
            outputs=[str(p) for p in outputs] if isinstance(outputs, list) else [],
            models_used=[str(m) for m in models_used] if isinstance(models_used, list) else [],
        )


def load_history(path: str | os.PathLike[str]) -> list[HistoryEntry]:
    history_path = Path(path)
    try:
        raw = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(raw, list):
        return []
    entries: list[HistoryEntry] = []
    for item in raw:
        if isinstance(item, dict):
            entry = HistoryEntry.from_dict(item)
            if entry is not None:
                entries.append(entry)
    return entries[:HISTORY_LIMIT]


def save_history(entries: list[HistoryEntry], path: str | os.PathLike[str]) -> None:
    _atomic_write_json(Path(path), [entry.to_dict() for entry in entries[:HISTORY_LIMIT]])


def new_history_entry(
    *,
    input_path: str | os.PathLike[str],
    mode: str,
    elapsed_sec: float,
    output_dir: str | os.PathLike[str],
    outputs: list[str],
    models_used: list[str] | None = None,
) -> HistoryEntry:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    return HistoryEntry(
        id=uuid.uuid4().hex[:12],
        timestamp=now,
        input_path=str(input_path),
        input_name=Path(input_path).name,
        mode=mode if mode in VALID_MODES else "low",
        elapsed_sec=round(max(0.0, float(elapsed_sec)), 1),
        output_dir=str(output_dir),
        outputs=[str(p) for p in outputs],
        models_used=list(models_used or []),
    )


def add_history_entry(entries: list[HistoryEntry], entry: HistoryEntry) -> list[HistoryEntry]:
    """Return newest-first history capped at HISTORY_LIMIT."""
    return [entry, *[e for e in entries if e.id != entry.id]][:HISTORY_LIMIT]


def remove_history_entry(entries: list[HistoryEntry], entry_id: str) -> list[HistoryEntry]:
    return [e for e in entries if e.id != entry_id]
