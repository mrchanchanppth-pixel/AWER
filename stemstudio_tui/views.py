"""Layout views: Simple Wizard (Concept 4) and Pro Dashboard (Concept 3)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TYPE_CHECKING

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical
from textual.widgets import Button, ProgressBar, RichLog, Static

from .browser import FileBrowser
from .util import estimate_eta, format_duration, format_size

if TYPE_CHECKING:
    from .app import StemStudioApp

ACCENT = "#e5484d"
TEAL = "#2dd4bf"
GREEN = "#34d399"
AMBER = "#f0b429"
RED = "#f87171"
MUTED = "#7d8896"
SOFT = "#b6c0cc"
TEXT = "#e6edf3"


@dataclass
class UiSnapshot:
    file_path: Path | None
    file_size: int
    mode: str
    status: str  # idle | running | cancelling | done | cancelled | error
    progress: int
    stage: str
    elapsed: float
    eta: float | None
    outputs: list[dict[str, Any]]
    output_dir: Path
    error: str
    models_label: str
    models_detail: str
    models_low_ready: bool
    models_high_ready: bool
    models_low_present: int
    models_low_total: int
    models_high_present: int
    models_high_total: int
    auto_clean: bool
    keep_raw: bool


@dataclass
class MeterMetrics:
    cpu_percent: float = 0.0
    cores: int = 0
    ram_percent: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0


def sanitize_base_name(name: str) -> str:
    """Same filename sanitizing as separate_stems.py:sanitize_stem_name."""
    stem = Path(name).stem
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", stem).strip("_")
    return cleaned or "audio"


def display_path(path: Path) -> str:
    """Shorten the user's home directory to '~' for display."""
    try:
        home = Path.home().resolve()
        resolved = path.expanduser().resolve()
        rel = resolved.relative_to(home)
        posix = rel.as_posix()
        return "~" if posix == "." else f"~/{posix}"
    except (OSError, ValueError):
        return str(path)


def short_path(path: Path, max_len: int = 38) -> str:
    """Compact a path for one-line log / meter rows (keeps the file name)."""
    text = display_path(path)
    if len(text) <= max_len:
        return text
    head = 8 if max_len >= 28 else 4
    tail = max_len - head - 1
    return f"{text[:head]}…{text[-tail:]}"


def mode_title(mode: str) -> str:
    return "High (RoFormer)" if mode == "high" else "Low (MDX)"


def quality_desc(mode: str) -> str:
    if mode == "high":
        return "Studio Max RoFormer ensembles · best quality"
    return "MDX-Net dual ensemble · fast CPU-friendly"


def model_line(mode: str) -> str:
    if mode == "high":
        return "Model: Revive V2 + Kim FT2 · Fv7z + Resurrection (High)"
    return "Model: MDX-Net dual ensemble (Low)"


def locked_status(status: str) -> bool:
    return status in ("running", "cancelling")


def models_checked(label: str) -> bool:
    return label.startswith("✓")


def models_line_text(label: str, detail: str = "") -> Text:
    color = GREEN if models_checked(label) else AMBER
    text = Text()
    text.append(label, style=f"bold {color}")
    return text


def status_prefix(status: str, stage: str, progress: int, elapsed: float, outputs: list[dict[str, Any]], error: str) -> tuple[str, str]:
    """Return (prefix, message) for status lines."""
    if status == "running":
        return "RUNNING:", stage or "Starting worker..."
    if status == "cancelling":
        return "CANCELLING:", "Stopping process tree and cleaning temporary files..."
    if status == "done":
        count = len(outputs)
        plural = "stem" if count == 1 else "stems"
        return "DONE:", f"{count} {plural} saved in {format_duration(elapsed)}"
    if status == "cancelled":
        return "CANCELLED:", "Temporary files removed — press Start Processing to retry"
    if status == "error":
        return "ERROR:", error or "Processing failed — see Output & Log"
    return "READY:", "Press Start Processing" if progress == 0 else "Ready"


def status_color(status: str) -> str:
    if status in ("running", "cancelling", "cancelled"):
        return AMBER
    if status == "done":
        return GREEN
    if status == "error":
        return RED
    return TEAL


def render_status_line(snapshot: UiSnapshot) -> Text:
    prefix, message = status_prefix(
        snapshot.status,
        snapshot.stage,
        snapshot.progress,
        snapshot.elapsed,
        snapshot.outputs,
        snapshot.error,
    )
    color = status_color(snapshot.status)
    text = Text()
    text.append(prefix + " ", style=f"bold {color}")
    text.append(message, style=TEXT if snapshot.status != "idle" else MUTED)
    return text


def timing_text(snapshot: UiSnapshot) -> str:
    if snapshot.status == "running":
        eta = snapshot.eta
        eta_text = f"~{format_duration(eta)}" if eta is not None else "calculating…"
        return f"{snapshot.progress}% · {format_duration(snapshot.elapsed)} elapsed · ETA {eta_text}"
    if snapshot.status == "cancelling":
        return f"{snapshot.progress}% · {format_duration(snapshot.elapsed)} elapsed · stopping…"
    if snapshot.status == "done":
        return f"100% · {format_duration(snapshot.elapsed)} elapsed · ETA 00:00"
    if snapshot.status in ("cancelled", "error"):
        return f"{snapshot.progress}% · {format_duration(snapshot.elapsed)} elapsed"
    return f"{snapshot.progress}% · 00:00 elapsed"


def bar_text(percent: float, width: int = 16) -> Text:
    pct = max(0.0, min(100.0, float(percent)))
    filled = int(round(pct / 100.0 * width))
    color = TEAL if pct < 60 else (AMBER if pct < 85 else RED)
    text = Text()
    text.append("[", style="#5b6472")
    text.append("|" * filled, style=f"bold {color}")
    text.append("." * (width - filled), style="#2c333d")
    text.append("]", style="#5b6472")
    return text


def output_names(snapshot: UiSnapshot) -> list[str]:
    return [str(item.get("name") or Path(str(item.get("path", ""))).name) for item in snapshot.outputs]


class WizardView(Vertical):
    """Concept 4: clean 3-step File / Quality / Output card + Start."""

    BINDINGS = [
        Binding("up", "focus_previous_control", "Previous control", show=False),
        Binding("down", "focus_next_control", "Next control", show=False),
    ]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(id="wizard-view", **kwargs)

    def _focusable_buttons(self) -> list[Button]:
        buttons: list[Button] = []
        for button_id in ("wiz-browse", "wiz-low", "wiz-high", "wiz-open-output", "wiz-run"):
            try:
                button = self.query_one(f"#{button_id}", Button)
            except Exception:
                continue
            if not button.disabled:
                buttons.append(button)
        return buttons

    def _move_focus(self, step: int) -> None:
        buttons = self._focusable_buttons()
        if not buttons:
            return
        focused = self.screen.focused
        if focused in buttons:
            index = buttons.index(focused)
            target = buttons[(index + step) % len(buttons)]
        else:
            target = buttons[0] if step > 0 else buttons[-1]
        target.focus()

    def action_focus_previous_control(self) -> None:
        self._move_focus(-1)

    def action_focus_next_control(self) -> None:
        self._move_focus(1)

    def compose(self) -> ComposeResult:
        with Vertical(id="wizard-card"):
            with Horizontal(classes="wiz-header"):
                yield Static("StemStudio AI — Terminal Studio", classes="wiz-title")
                yield Static("[ TUI v1.0.0 ]", classes="wiz-version")
            yield Static("", classes="wiz-rule")
            with Horizontal(id="wiz-row-file", classes="wiz-row"):
                yield Static("▌", id="wiz-bar-file", classes="row-bar")
                yield Static("1. File:", classes="row-label")
                yield Button(Text("[ Browse... ]"), id="wiz-browse", classes="inline-btn browse-btn")
                yield Static("", id="wiz-file-name", classes="file-name")
                yield Static("", id="wiz-file-size", classes="file-size")
            with Horizontal(id="wiz-row-quality", classes="wiz-row"):
                yield Static("▌", id="wiz-bar-quality", classes="row-bar")
                yield Static("2. Quality:", classes="row-label")
                yield Button("", id="wiz-low", classes="inline-btn mode-btn")
                yield Button("", id="wiz-high", classes="inline-btn mode-btn")
                yield Static("", id="wiz-lock-hint", classes="lock-hint")
            yield Static("", id="wiz-quality-desc", classes="row-desc")
            with Horizontal(id="wiz-row-output", classes="wiz-row"):
                yield Static("▌", id="wiz-bar-output", classes="row-bar")
                yield Static("3. Output:", classes="row-label")
                yield Static("", id="wiz-output-path", classes="output-path")
                yield Button(Text("[ Open ]"), id="wiz-open-output", classes="inline-btn output-open-btn")
            yield Static("", id="wiz-options-line", classes="wiz-options")
            yield Static("", classes="wiz-rule")
            yield Static("", id="wiz-models-line", classes="models-line")
            with Vertical(id="wiz-progress-box", classes="wiz-progress-box -hidden"):
                with Horizontal(classes="wiz-progress-head"):
                    yield Static("", id="wiz-status", classes="status-line")
                    yield Static("", id="wiz-timing", classes="timing")
                yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="wiz-progress")
            yield Static("", id="wiz-result", classes="wiz-result -hidden")
            yield Button("▶  START PROCESSING", id="wiz-run", classes="start-btn")
            yield Static(
                "↑/↓ Navigate · Enter Confirm · V Switch Layout · H History · S Settings · Q Quit",
                classes="wiz-hints",
            )

    def on_mount(self) -> None:
        self.query_one("#wiz-file-name", Static).update(Text("No file selected", style=MUTED))

    def _app(self) -> "StemStudioApp":
        return self.app  # type: ignore[return-value]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        app = self._app()
        if button_id == "wiz-browse":
            app.action_browse()
        elif button_id == "wiz-low":
            app.set_mode("low")
        elif button_id == "wiz-high":
            app.set_mode("high")
        elif button_id == "wiz-open-output":
            app.action_open_output()
        elif button_id == "wiz-run":
            app.action_start_cancel()

    def _apply_mode_buttons(self, mode: str, locked: bool) -> None:
        low = self.query_one("#wiz-low", Button)
        high = self.query_one("#wiz-high", Button)
        low.label = Text(f"[ {'●' if mode == 'low' else '○'} Low (MDX) ]")
        high.label = Text(f"[ {'●' if mode == 'high' else '○'} High (RoFormer) ]")
        low.set_class(mode == "low", "mode-active")
        high.set_class(mode == "high", "mode-active")
        low.disabled = locked
        high.disabled = locked

    def sync_state(self, s: UiSnapshot) -> None:
        if not self.is_mounted:
            return
        running_like = locked_status(s.status)
        locked = running_like

        # 1. File
        file_row = self.query_one("#wiz-row-file", Horizontal)
        bar_file = self.query_one("#wiz-bar-file", Static)
        name_widget = self.query_one("#wiz-file-name", Static)
        size_widget = self.query_one("#wiz-file-size", Static)
        browse = self.query_one("#wiz-browse", Button)
        if s.file_path is not None:
            file_row.set_class(True, "-active")
            bar_file.set_class(True, "-active")
            name_widget.update(Text(s.file_path.name, style=f"bold {TEXT}"))
            size_widget.update(Text(f"({format_size(s.file_size)})", style=MUTED))
            browse.label = Text("[ Change... ]")
        else:
            file_row.set_class(False, "-active")
            bar_file.set_class(False, "-active")
            name_widget.update(Text("No file selected", style=MUTED))
            size_widget.update(Text("", style=MUTED))
            browse.label = Text("[ Browse... ]")
        browse.disabled = locked

        # 2. Quality
        self._apply_mode_buttons(s.mode, locked)
        self.query_one("#wiz-quality-desc", Static).update(Text(quality_desc(s.mode), style=MUTED))
        lock_hint = self.query_one("#wiz-lock-hint", Static)
        lock_hint.update(Text("· locked while running", style=AMBER) if running_like else Text(""))

        # 3. Output
        self.query_one("#wiz-output-path", Static).update(Text(str(s.output_dir), style=TEXT))
        open_btn = self.query_one("#wiz-open-output", Button)
        open_btn.disabled = False
        opts = f"Auto-clean temp: {'ON' if s.auto_clean else 'OFF'} · Keep raw vocals: {'ON' if s.keep_raw else 'OFF'} · 24-bit WAV"
        self.query_one("#wiz-options-line", Static).update(Text(opts, style=MUTED))

        # Models
        models_line = self.query_one("#wiz-models-line", Static)
        if models_checked(s.models_label):
            models_line.update(
                Text.assemble(
                    (s.models_label, f"bold {GREEN}"),
                    ("  (no extra download)", MUTED),
                )
            )
        else:
            models_line.update(Text(f"{s.models_label} · {s.models_detail}", style=AMBER))

        # Progress box (visible while running and on done)
        progress_box = self.query_one("#wiz-progress-box", Vertical)
        show_progress = s.status in ("running", "cancelling", "done")
        progress_box.set_class(not show_progress, "-hidden")
        self.query_one("#wiz-status", Static).update(render_status_line(s))
        self.query_one("#wiz-timing", Static).update(Text(timing_text(s), style=MUTED))
        progress = self.query_one("#wiz-progress", ProgressBar)
        progress.update(progress=s.progress if show_progress else 0)

        # Result line (done / cancelled / error)
        result = self.query_one("#wiz-result", Static)
        if s.status == "done":
            names = output_names(s)
            text = Text()
            for index, name in enumerate(names):
                if index:
                    text.append("  ")
                text.append(f"✓ {name}", style=f"bold {GREEN}")
            text.append(f"  →  {display_path(s.output_dir)}", style=MUTED)
            result.update(text)
            result.set_class(False, "-hidden")
            result.set_class(True, "-done")
            result.set_class(False, "-error")
            result.set_class(False, "-cancelled")
        elif s.status == "cancelled":
            result.update(
                Text(
                    "Cancelled — temporary files removed. Press Start Processing to try again.",
                    style=AMBER,
                )
            )
            result.set_class(False, "-hidden")
            result.set_class(False, "-done")
            result.set_class(False, "-error")
            result.set_class(True, "-cancelled")
        elif s.status == "error":
            result.update(Text(f"Error: {s.error}", style=RED))
            result.set_class(False, "-hidden")
            result.set_class(False, "-done")
            result.set_class(True, "-error")
            result.set_class(False, "-cancelled")
        else:
            result.update(Text(""))
            result.set_class(True, "-hidden")

        # Main button: Start Processing <-> Cancel <-> Start Processing retry
        run = self.query_one("#wiz-run", Button)
        if s.status == "running":
            run.label = "■  CANCEL"
            run.disabled = False
            run.set_class(True, "-cancel")
        elif s.status == "cancelling":
            run.label = "CANCELLING…"
            run.disabled = True
            run.set_class(True, "-cancel")
        else:
            run.label = "▶  START PROCESSING"
            run.disabled = s.file_path is None
            run.set_class(False, "-cancel")


class ProView(Vertical):
    """Concept 3: 4-panel Files / Process & Progress / System Resources / Output & Log."""

    def __init__(self, initial_dir: str | os.PathLike[str] | None = None, **kwargs: Any) -> None:
        super().__init__(id="pro-view", **kwargs)
        self._initial_dir = initial_dir
        self._log_lines: list[str] = []

    def compose(self) -> ComposeResult:
        with Grid(id="pro-grid"):
            # 1. Files
            with Vertical(classes="panel", id="pro-files-panel"):
                with Horizontal(classes="panel-head"):
                    yield Static("FILES", classes="panel-title")
                    yield Static("[ Selected / Active ]", classes="panel-tag")
                yield FileBrowser(start_dir=self._initial_dir, id="pro-browser")
                yield Static("", id="pro-selected-strip", classes="selected-strip")
            # 2. Process & Progress
            with Vertical(classes="panel", id="pro-process-panel"):
                with Horizontal(classes="panel-head"):
                    yield Static("PROCESS & PROGRESS", classes="panel-title")
                    yield Static("", id="pro-lock-tag", classes="panel-tag")
                yield Static("", id="pro-file-line", classes="pro-line")
                yield Static("", id="pro-model-line", classes="pro-line")
                with Horizontal(id="pro-quality-row", classes="pro-quality-row"):
                    yield Static("Quality:", classes="pro-quality-label")
                    yield Button("", id="pro-low", classes="inline-btn mode-btn pro-mode-btn")
                    yield Button("", id="pro-high", classes="inline-btn mode-btn pro-mode-btn")
                yield Static("", id="pro-quality-desc", classes="pro-desc")
                yield Static("", id="pro-status", classes="pro-status")
                yield Static("Progress:", classes="pro-progress-label")
                with Horizontal(id="pro-progress-row"):
                    yield ProgressBar(total=100, show_eta=False, show_percentage=False, id="pro-progress")
                    yield Static("0%", id="pro-percent", classes="pro-percent")
                yield Static("", id="pro-timing", classes="pro-timing")
                yield Button("▶  Start Processing", id="pro-run", classes="start-btn pro-run-btn")
            # 3. System Resources
            with Vertical(classes="panel", id="pro-system-panel"):
                yield Static("SYSTEM RESOURCES", classes="panel-title")
                yield Static("", id="pro-cpu-line", classes="meter-line")
                yield Static("", id="pro-ram-line", classes="meter-line")
                yield Static("", id="pro-models-line", classes="sys-line")
                yield Static("", id="pro-models-detail", classes="sys-line")
                yield Static("", id="pro-models-path", classes="sys-line")
                yield Static("", id="pro-output-line", classes="sys-line")
                yield Static("", id="pro-dsp-line", classes="sys-line")
            # 4. Output & Log
            with Vertical(classes="panel", id="pro-output-panel"):
                yield Static("OUTPUT & LOG", classes="panel-title")
                yield Static("", id="pro-outputs", classes="pro-outputs")
                yield RichLog(
                    id="pro-log",
                    max_lines=500,
                    min_width=10,
                    wrap=True,
                    highlight=False,
                    markup=False,
                )

    def on_mount(self) -> None:
        self.query_one("#pro-file-line", Static).update(Text("File: no file selected", style=MUTED))
        self.query_one("#pro-status", Static).update(
            Text.assemble(("READY: ", f"bold {TEAL}"), ("Choose a file to begin", MUTED))
        )
        self.query_one("#pro-outputs", Static).update(
            Text("No outputs yet — completed stems appear here.", style=MUTED)
        )

    def _app(self) -> "StemStudioApp":
        return self.app  # type: ignore[return-value]

    def on_file_browser_file_selected(self, event: FileBrowser.FileSelected) -> None:
        event.stop()
        self._app().select_file(event.path)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        app = self._app()
        if button_id == "pro-low":
            app.set_mode("low")
        elif button_id == "pro-high":
            app.set_mode("high")
        elif button_id == "pro-run":
            app.action_start_cancel()

    def _apply_mode_buttons(self, mode: str, locked: bool) -> None:
        low = self.query_one("#pro-low", Button)
        high = self.query_one("#pro-high", Button)
        low.label = Text(f"[{'●' if mode == 'low' else '○'} Low (MDX)]")
        high.label = Text(f"[{'●' if mode == 'high' else '○'} High (RoFormer)]")
        low.set_class(mode == "low", "mode-active")
        high.set_class(mode == "high", "mode-active")
        low.disabled = locked
        high.disabled = locked

    def sync_state(self, s: UiSnapshot) -> None:
        if not self.is_mounted:
            return
        locked = locked_status(s.status)

        # Files selected strip + process file line
        strip = self.query_one("#pro-selected-strip", Static)
        file_line = self.query_one("#pro-file-line", Static)
        if s.file_path is not None:
            strip.update(
                Text.assemble(
                    ("Selected: ", MUTED),
                    (s.file_path.name, f"bold {TEAL}"),
                    (f"  ·  {format_size(s.file_size)}", MUTED),
                )
            )
            file_line.update(
                Text.assemble(
                    ("File: ", MUTED),
                    (s.file_path.name, f"bold {TEXT}"),
                    (f" ({format_size(s.file_size)})", MUTED),
                )
            )
        else:
            strip.update(Text("Selected: none — choose an audio or video file", style=MUTED))
            file_line.update(Text("File: no file selected", style=MUTED))

        # Process & Progress
        self.query_one("#pro-model-line", Static).update(Text(model_line(s.mode), style=SOFT))
        self._apply_mode_buttons(s.mode, locked)
        self.query_one("#pro-quality-desc", Static).update(Text(quality_desc(s.mode), style=MUTED))
        self.query_one("#pro-lock-tag", Static).update(
            Text("LIVE · locked while running", style=AMBER) if locked else Text("")
        )
        self.query_one("#pro-status", Static).update(render_status_line(s))
        self.query_one("#pro-timing", Static).update(Text(timing_text(s), style=MUTED))
        progress = self.query_one("#pro-progress", ProgressBar)
        progress.update(progress=s.progress)
        percent_color = AMBER if s.status in ("running", "cancelling") else (GREEN if s.status == "done" else SOFT)
        self.query_one("#pro-percent", Static).update(Text(f"{s.progress}%", style=f"bold {percent_color}"))

        run = self.query_one("#pro-run", Button)
        if s.status == "running":
            run.label = "■  CANCEL"
            run.disabled = False
            run.set_class(True, "-cancel")
        elif s.status == "cancelling":
            run.label = "CANCELLING…"
            run.disabled = True
            run.set_class(True, "-cancel")
        else:
            run.label = "▶  Start Processing"
            run.disabled = s.file_path is None
            run.set_class(False, "-cancel")

        # System resources (models / output / dsp lines; CPU/RAM updated live)
        models_color = GREEN if models_checked(s.models_label) else AMBER
        self.query_one("#pro-models-line", Static).update(
            Text.assemble(("Models: ", MUTED), (s.models_label, f"bold {models_color}"))
        )
        self.query_one("#pro-models-detail", Static).update(
            Text.assemble(
                ("Files: ", MUTED),
                (f"Low {s.models_low_present}/{s.models_low_total}", SOFT),
                ("  ·  ", "#3a4350"),
                (f"High {s.models_high_present}/{s.models_high_total}", SOFT),
            )
        )
        self.query_one("#pro-models-path", Static).update(
            Text.assemble(
                ("Path:  ", MUTED),
                (short_path(self._app().models_status.path, 44), MUTED),
            )
        )
        self.query_one("#pro-output-line", Static).update(
            Text.assemble(
                ("Output: ", MUTED),
                (short_path(s.output_dir, 32), SOFT),
                (f"  ·  clean temp {'ON' if s.auto_clean else 'OFF'}", MUTED),
            )
        )
        self.query_one("#pro-dsp-line", Static).update(
            Text.assemble(
                ("DSP: ", MUTED),
                ("separate_stems.py", SOFT),
                (f"  ·  raw vocals {'ON' if s.keep_raw else 'OFF'}", MUTED),
            )
        )

        # Output & Log
        outputs_widget = self.query_one("#pro-outputs", Static)
        if s.status == "done" and s.outputs:
            text = Text()
            for index, item in enumerate(s.outputs):
                if index:
                    text.append("\n")
                name = str(item.get("name") or Path(str(item.get("path", ""))).name)
                size = int(item.get("size") or 0)
                text.append("✓ ", style=f"bold {GREEN}")
                text.append(name, style=TEXT)
                text.append(f"  ·  {format_size(size)}", style=MUTED)
            text.append("\n→ ", style=MUTED)
            text.append(display_path(s.output_dir), style=MUTED)
            outputs_widget.update(text)
        elif s.status == "running" and s.file_path is not None:
            base = sanitize_base_name(s.file_path.name)
            text = Text()
            text.append(f"… {base}_vocals.wav    [pending]\n", style=MUTED)
            text.append(f"… {base}_guitar.wav    [pending]", style=MUTED)
            if s.keep_raw:
                text.append(f"\n… {base}_vocals_raw.wav  [pending]", style=MUTED)
            outputs_widget.update(text)
        elif s.status == "cancelled":
            outputs_widget.update(
                Text("Cancelled — no outputs copied; temporary files removed.", style=AMBER)
            )
        elif s.status == "error":
            outputs_widget.update(Text(f"Failed — {s.error}", style=RED))
        elif s.status == "cancelling":
            outputs_widget.update(Text("Stopping worker and cleaning temporary files…", style=AMBER))
        else:
            outputs_widget.update(Text("No outputs yet — completed stems appear here.", style=MUTED))

    def update_meter(self, metrics: MeterMetrics) -> None:
        if not self.is_mounted:
            return
        cpu_color = TEAL if metrics.cpu_percent < 60 else (AMBER if metrics.cpu_percent < 85 else RED)
        cpu = Text.assemble(
            ("CPU   ", MUTED),
            bar_text(metrics.cpu_percent),
            (f" {metrics.cpu_percent:5.1f}%", f"bold {cpu_color}"),
            (f"  ({metrics.cores} logical)", MUTED),
        )
        ram_color = TEAL if metrics.ram_percent < 60 else (AMBER if metrics.ram_percent < 85 else RED)
        ram = Text.assemble(
            ("RAM   ", MUTED),
            bar_text(metrics.ram_percent),
            (f" {metrics.ram_percent:5.1f}%", f"bold {ram_color}"),
            (f"  ({metrics.ram_used_gb:.1f} / {metrics.ram_total_gb:.1f} GB)", MUTED),
        )
        self.query_one("#pro-cpu-line", Static).update(cpu)
        self.query_one("#pro-ram-line", Static).update(ram)

    def append_log(self, line: str, kind: str = "info") -> None:
        colors = {
            "info": SOFT,
            "progress": TEAL,
            "success": GREEN,
            "warn": AMBER,
            "error": RED,
            "stderr": AMBER,
        }
        self._log_lines.append(line)
        if len(self._log_lines) > 500:
            self._log_lines = self._log_lines[-500:]
        if not self.is_mounted:
            return
        log = self.query_one("#pro-log", RichLog)
        log.write(Text(line, style=colors.get(kind, SOFT)))

    def clear_log(self) -> None:
        self._log_lines.clear()
        if not self.is_mounted:
            return
        try:
            self.query_one("#pro-log", RichLog).clear()
        except Exception:
            pass

    def log_text(self) -> str:
        return "\n".join(self._log_lines)
