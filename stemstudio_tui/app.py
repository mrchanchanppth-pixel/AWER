"""StemStudio AI Terminal — Textual app tying the views to the DSP worker."""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.screen import ModalScreen
from textual.widgets import Button, ContentSwitcher, OptionList, Static

from . import __version__
from . import paths as path_helpers
from .browser import FileBrowser, FileBrowserScreen
from .config import (
    HistoryEntry,
    TuiConfig,
    VALID_LAYOUTS,
    add_history_entry,
    load_config,
    load_history,
    new_history_entry,
    remove_history_entry,
    save_config,
    save_history,
)
from .screens import FirstLaunchScreen, HelpScreen, HistoryScreen, SettingsScreen
from .util import estimate_eta, format_duration, format_size
from .views import (
    ACCENT,
    AMBER,
    GREEN,
    MUTED,
    ProView,
    SOFT,
    TEAL,
    TEXT,
    UiSnapshot,
    WizardView,
    locked_status,
    mode_title,
    short_path,
)
from .worker import (
    FinishedEvent,
    JobCancelled,
    JobWorkspace,
    LogEvent,
    ProcessController,
    ProgressEvent,
    build_separation_command,
    copy_report_outputs,
    parse_progress_line,
    parse_report,
)

POLL_INTERVAL = 0.12
CLOCK_INTERVAL = 1.0
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class StemStudioApp(App[int]):
    """Terminal Studio: Simple Wizard and Pro Dashboard over separate_stems.py."""

    TITLE = "StemStudio AI — Terminal Studio"
    CSS_PATH = "theme.tcss"

    BINDINGS = [
        Binding("v", "toggle_layout", "Switch layout"),
        Binding("1", "show_wizard", "Simple Wizard", show=False),
        Binding("2", "show_pro", "Pro Dashboard", show=False),
        Binding("b", "browse", "Browse"),
        Binding("t", "toggle_mode", "Quality"),
        Binding("ctrl+r", "start_cancel", "Start / Cancel"),
        Binding("h", "history", "History"),
        Binding("s", "settings", "Settings"),
        Binding("o", "open_output", "Open output"),
        Binding("question_mark", "help", "Help"),
        Binding("f1", "help", "Help", show=False),
        Binding("q", "quit_app", "Quit"),
        Binding("ctrl+q", "quit_app", "Quit", show=False),
    ]

    def __init__(
        self,
        *,
        input_path: str | os.PathLike[str] | None = None,
        layout_override: str | None = None,
        mode_override: str | None = None,
        config_path: str | os.PathLike[str] | None = None,
        history_path: str | os.PathLike[str] | None = None,
        work_root: str | os.PathLike[str] | None = None,
        models_status: path_helpers.ModelStatus | None = None,
    ) -> None:
        super().__init__()
        self._config_path = Path(config_path) if config_path else path_helpers.config_file()
        self._history_path = Path(history_path) if history_path else path_helpers.history_file()
        self._work_root = Path(work_root) if work_root else path_helpers.work_root()
        self._models_override = models_status is not None
        self.models_status = models_status or path_helpers.inspect_models()
        self.config: TuiConfig = load_config(self._config_path)
        if mode_override in ("low", "high"):
            self.config.mode = mode_override
        self.history: list[HistoryEntry] = load_history(self._history_path)

        self._layout_override = layout_override if layout_override in VALID_LAYOUTS else None
        self._first_launch = not self.config.layout and self._layout_override is None
        self.layout: str = self._layout_override or self.config.layout or "wizard"
        self._layout_chosen = bool(self._layout_override or self.config.layout)

        # Selected file
        self.file_path: Path | None = None
        self.file_size: int = 0
        self._input_error = ""

        # Job / view state
        self.status = "idle"  # idle | running | cancelling | done | cancelled | error
        self.progress = 0
        self.stage = ""
        self.elapsed = 0.0
        self.eta: float | None = None
        self.outputs: list[dict[str, Any]] = []
        self.error = ""

        # Active job internals
        self._job_workspace: JobWorkspace | None = None
        self._job_controller: ProcessController | None = None
        self._job_started_at: float | None = None
        self._job_cancel_event: Any = None
        self._job_input: Path | None = None
        self._job_mode = "low"
        self._job_output_dir: Path | None = None
        self._job_auto_clean = True
        self._job_keep_raw = False
        self._job_models: list[str] = []
        self._cancel_requested = False
        self._last_logged_percent = -10

        self._poll_timer: Any = None
        self._clock_timer: Any = None
        self._mounted = False

        if input_path is not None:
            candidate = Path(input_path).expanduser()
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = candidate
            if not resolved.is_file():
                self._input_error = f"Input file not found: {candidate}"
            elif not path_helpers.is_supported_media(resolved):
                self._input_error = (
                    f"Unsupported file type '{resolved.suffix or '(none)'}'. Supported: "
                    + " ".join(path_helpers.SUPPORTED_EXTENSIONS)
                )
            else:
                self._set_selected_file(resolved)
                self.config.last_dir = str(resolved.parent)

    # ------------------------------------------------------------------ compose

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static(
                Text.assemble(
                    ("StemStudio AI", f"bold {TEAL}"),
                    (f"  v{__version__}", MUTED),
                ),
                id="topbar-logo",
            )
            with Horizontal(id="topbar-tabs"):
                yield Button("Simple Wizard", id="tab-wizard", classes="tab-btn")
                yield Button("Pro Dashboard", id="tab-pro", classes="tab-btn")
                yield Button("History", id="tab-history", classes="tab-btn")
                yield Button("Settings", id="tab-settings", classes="tab-btn")
            yield Static("", id="topbar-right")
        start_dir = self.config.last_dir or str(Path.home())
        initial_view = "pro-view" if self.layout == "pro" else "wizard-view"
        with ContentSwitcher(initial=initial_view, id="layout-switcher"):
            yield WizardView()
            yield ProView(initial_dir=start_dir)
        yield Static("", id="keybar")

    # ------------------------------------------------------------------ lifecycle

    def on_mount(self) -> None:
        self._mounted = True
        try:
            import psutil

            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self._apply_layout(self.layout, save=False, focus=False)
        self._log_discovery()
        if self._input_error:
            self._set_error_state(self._input_error, notify=True)
        self._sync_ui()
        self._tick_clock()
        self._clock_timer = self.set_interval(CLOCK_INTERVAL, self._tick_clock)

        if self._first_launch:
            self.push_screen(
                FirstLaunchScreen(self.models_status.label, self.models_status.detail),
                callback=self._on_first_layout,
            )
        elif not self._layout_chosen:
            self._apply_layout(self.layout, save=True, focus=True)
        else:
            self.call_after_refresh(self._focus_layout, self.layout)

    def on_unmount(self) -> None:
        self._mounted = False
        for timer_name in ("_poll_timer", "_clock_timer"):
            timer = getattr(self, timer_name)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
                setattr(self, timer_name, None)
        controller = self._job_controller
        if controller is not None and controller.running:
            controller.cancel()
            controller.wait_terminated(timeout=6.0)
        self._job_controller = None
        if self._job_workspace is not None:
            self._job_workspace.cleanup()
            self._job_workspace = None

    # ------------------------------------------------------------------ helpers

    def _modal_open(self) -> bool:
        return isinstance(self.screen, ModalScreen)

    def _log(self, line: str, kind: str = "info") -> None:
        if not self._mounted:
            return
        stamp = datetime.now().strftime("%H:%M:%S")
        try:
            pro = self.query_one(ProView)
        except Exception:
            return
        pro.append_log(f"[{stamp}] {line}", kind)

    def _notify(self, message: str, severity: str = "information", timeout: float = 5.0) -> None:
        try:
            self.notify(message, severity=severity, timeout=timeout)
        except Exception:
            pass

    def _save_config(self) -> None:
        try:
            self.config = self.config.normalized()
            save_config(self.config, self._config_path)
        except OSError as exc:
            self._log(f"Could not save config: {exc}", "warn")

    def _save_history(self) -> None:
        try:
            save_history(self.history, self._history_path)
        except OSError as exc:
            self._log(f"Could not save history: {exc}", "warn")

    def _output_dir(self) -> Path:
        try:
            return self.config.resolved_output_dir()
        except (OSError, RuntimeError, ValueError):
            return Path(self.config.output_dir or path_helpers.default_output_dir())

    def _log_discovery(self) -> None:
        models = self.models_status
        self._log(f"StemStudio Terminal v{__version__} · {path_helpers.current_platform()}", "info")
        self._log(
            f"Models: {models.label}",
            "info" if models.label.startswith("✓") else "warn",
        )
        self._log(f"Models folder: {short_path(models.path, 28)}", "info")
        try:
            dsp = path_helpers.resolve_dsp_script()
            self._log(f"DSP: separate_stems.py ({short_path(dsp.parent, 24)})", "info")
        except FileNotFoundError as exc:
            self._log(f"DSP: {exc}", "error")
        worker = path_helpers.resolve_worker_python()
        if worker is None:
            self._log("Worker: not found — run installer or set STEMSTUDIO_PYTHON", "warn")
        elif worker == path_helpers.desktop_runtime_python():
            self._log("Worker: desktop app runtime (shared)", "info")
        else:
            self._log(f"Worker Python: {short_path(worker, 28)}", "info")
        ffmpeg = path_helpers.find_ffmpeg()
        if ffmpeg is None:
            self._log("FFmpeg: not found — install FFmpeg or set STEMSTUDIO_FFMPEG", "warn")
        elif ffmpeg == path_helpers.desktop_ffmpeg_candidate():
            self._log("FFmpeg: desktop app runtime (shared)", "info")
        else:
            self._log(f"FFmpeg: {short_path(ffmpeg, 30)}", "info")

    def _snapshot(self) -> UiSnapshot:
        elapsed = self.elapsed
        if self.status == "running" and self._job_started_at is not None:
            elapsed = max(0.0, time.monotonic() - self._job_started_at)
        return UiSnapshot(
            file_path=self.file_path,
            file_size=self.file_size,
            mode=self.config.mode,
            status=self.status,
            progress=self.progress,
            stage=self.stage,
            elapsed=elapsed,
            eta=self.eta,
            outputs=list(self.outputs),
            output_dir=self._output_dir(),
            error=self.error,
            models_label=self.models_status.label,
            models_detail=self.models_status.detail,
            models_low_ready=self.models_status.low_ready,
            models_high_ready=self.models_status.high_ready,
            models_low_present=self.models_status.low_present,
            models_low_total=self.models_status.low_total,
            models_high_present=self.models_status.high_present,
            models_high_total=self.models_status.high_total,
            auto_clean=self.config.auto_clean_temp,
            keep_raw=self.config.keep_raw_vocals,
        )

    def _sync_ui(self) -> None:
        if not self._mounted:
            return
        snapshot = self._snapshot()
        try:
            wizard = self.query_one(WizardView)
            if wizard.is_mounted:
                wizard.sync_state(snapshot)
            pro = self.query_one(ProView)
            if pro.is_mounted:
                pro.sync_state(snapshot)
        except Exception:
            # UI can be mid-teardown; state stays intact for the next refresh.
            pass

    # ------------------------------------------------------------------ layout

    def _on_first_layout(self, choice: str | None) -> None:
        choice = choice if choice in VALID_LAYOUTS else "wizard"
        self.config.layout = choice
        self._layout_chosen = True
        self._save_config()
        self._apply_layout(choice, save=False, focus=True)
        self._sync_ui()
        self._log(f"Layout: {self._layout_name(choice)} (default saved)", "success")

    def _layout_name(self, layout: str) -> str:
        return "Pro Dashboard" if layout == "pro" else "Simple Wizard"

    def _apply_layout(self, layout: str, *, save: bool, focus: bool) -> None:
        layout = layout if layout in VALID_LAYOUTS else "wizard"
        self.layout = layout
        if save:
            self.config.layout = layout
            self._save_config()
        if not self._mounted:
            return
        try:
            switcher = self.query_one("#layout-switcher", ContentSwitcher)
            switcher.current = "pro-view" if layout == "pro" else "wizard-view"
        except Exception:
            pass
        try:
            self.query_one("#tab-wizard", Button).set_class(layout == "wizard", "-active")
            self.query_one("#tab-pro", Button).set_class(layout == "pro", "-active")
        except Exception:
            pass
        self._update_keybar()
        if focus:
            self.call_after_refresh(self._focus_layout, layout)

    def _focus_layout(self, layout: str) -> None:
        if self._modal_open():
            return
        try:
            if layout == "wizard":
                if self.status == "running":
                    self.query_one("#wiz-run", Button).focus()
                elif self.file_path is not None:
                    self.query_one("#wiz-run", Button).focus()
                else:
                    self.query_one("#wiz-browse", Button).focus()
            else:
                browser = self.query_one("#pro-browser", FileBrowser)
                browser.query_one("#browser-list", OptionList).focus()
        except Exception:
            pass

    def _keybar_parts(self, layout: str) -> list[tuple[str, str]]:
        if layout == "pro":
            return [
                ("Tab", "Focus"),
                ("Enter", "Select/Activate"),
                ("T", "Quality"),
                ("V", "Layout"),
                ("H", "History"),
                ("S", "Settings"),
                ("?", "Help"),
                ("Q", "Quit"),
            ]
        return [
            ("↑/↓", "Navigate"),
            ("Enter", "Confirm"),
            ("B", "Browse"),
            ("T", "Quality"),
            ("V", "Layout"),
            ("H", "History"),
            ("S", "Settings"),
            ("Q", "Quit"),
        ]

    def _update_keybar(self) -> None:
        try:
            keybar = self.query_one("#keybar", Static)
        except Exception:
            return
        text = Text()
        parts = self._keybar_parts(self.layout)
        for index, (key, label) in enumerate(parts):
            if index:
                text.append("  ·  ", style="#3a4350")
            text.append(key, style=f"bold {TEAL}")
            text.append(f" {label}", style=SOFT)
        keybar.update(text)

    # ------------------------------------------------------------------ clock / meters

    def _tick_clock(self) -> None:
        if not self._mounted:
            return
        cpu = 0.0
        cores = os.cpu_count() or 1
        ram_pct = 0.0
        ram_used = 0.0
        ram_total = 0.0
        try:
            import psutil

            cpu = float(psutil.cpu_percent(interval=None))
            cores = psutil.cpu_count(logical=True) or cores
            vm = psutil.virtual_memory()
            ram_pct = float(vm.percent)
            ram_used = vm.used / (1024**3)
            ram_total = vm.total / (1024**3)
        except Exception:
            pass
        try:
            pro = self.query_one(ProView)
            from .views import MeterMetrics

            pro.update_meter(
                MeterMetrics(
                    cpu_percent=cpu,
                    cores=cores,
                    ram_percent=ram_pct,
                    ram_used_gb=ram_used,
                    ram_total_gb=ram_total,
                )
            )
        except Exception:
            pass
        clock = datetime.now().strftime("%H:%M:%S")
        right = Text()
        right.append("CPU ", style=MUTED)
        right.append(f"{cpu:3.0f}%", style=f"bold {AMBER}")
        right.append("  |  ", style="#3a4350")
        right.append("RAM ", style=MUTED)
        right.append(f"{ram_used:4.1f}G", style=f"bold {AMBER}")
        right.append("  |  ", style="#3a4350")
        right.append(clock, style=f"bold {TEAL}")
        try:
            self.query_one("#topbar-right", Static).update(right)
        except Exception:
            pass

    # ------------------------------------------------------------------ selection & settings

    def _set_selected_file(self, path: Path) -> None:
        self.file_path = path
        try:
            self.file_size = path.stat().st_size
        except OSError:
            self.file_size = 0

    def select_file(self, path: str | os.PathLike[str]) -> None:
        if locked_status(self.status):
            self._notify("A job is running — cancel it before changing files.", "warning")
            return
        candidate = Path(path).expanduser()
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if not resolved.is_file():
            self._set_error_state(f"File not found: {candidate}")
            return
        if not path_helpers.is_supported_media(resolved):
            self._set_error_state(
                f"Unsupported file type '{resolved.suffix or '(none)'}'. Supported: "
                + " ".join(path_helpers.SUPPORTED_EXTENSIONS)
            )
            return
        self._set_selected_file(resolved)
        self.config.last_dir = str(resolved.parent)
        if self.status not in ("running", "cancelling"):
            self.status = "idle"
            self.progress = 0
            self.stage = ""
            self.eta = None
            self.elapsed = 0.0
            self.outputs = []
            self.error = ""
        self._save_config()
        self._log(f"Selected: {resolved.name} ({format_size(self.file_size)})", "info")
        self._sync_ui()

    def _on_first_launch_done(self, layout: str | None) -> None:  # pragma: no cover - alias
        self._on_first_layout(layout)

    def action_browse(self) -> None:
        if self._modal_open():
            return
        if self.layout == "pro":
            try:
                browser = self.query_one("#pro-browser", FileBrowser)
                browser.query_one("#browser-list", OptionList).focus()
            except Exception:
                pass
            return
        if locked_status(self.status):
            self._notify("File selection is locked while a job is running.", "warning")
            return
        start_dir = self.config.last_dir or str(Path.home())
        self.push_screen(
            FileBrowserScreen(start_dir=start_dir, selected=self.file_path),
            callback=self._on_browser_result,
        )

    def _on_browser_result(self, result: Path | None) -> None:
        if result is not None:
            self.select_file(result)

    def set_mode(self, mode: str) -> None:
        if mode not in ("low", "high"):
            return
        if self.layout == "wizard" or self.layout == "pro":
            if locked_status(self.status):
                self._notify("Quality is locked while running — cancel first.", "warning")
                return
        if self.config.mode == mode:
            return
        self.config.mode = mode
        self._save_config()
        self._log(f"Quality: {mode_title(mode)}", "info")
        self._sync_ui()

    def action_toggle_mode(self) -> None:
        if self._modal_open():
            return
        if locked_status(self.status):
            self._notify("Quality is locked while running — cancel first.", "warning")
            self._sync_ui()
            return
        self.set_mode("high" if self.config.mode == "low" else "low")

    def action_settings(self) -> None:
        if self._modal_open():
            return
        self.push_screen(
            SettingsScreen(self.config, self.models_status, self.action_open_models),
            callback=self._on_settings_result,
        )

    def _on_settings_result(self, result: TuiConfig | None) -> None:
        if result is None:
            return
        self.config = result.normalized()
        self._save_config()
        if not self._models_override:
            try:
                self.models_status = path_helpers.inspect_models()
            except Exception:
                pass
        self._apply_layout(self.config.layout or "wizard", save=False, focus=True)
        self._sync_ui()
        self._log("Settings saved", "success")

    def _open_folder_path(self, path: Path, *, mkdir: bool = True) -> bool:
        try:
            cmd = path_helpers.open_folder(path, mkdir=mkdir)
            self._log(f"Opened folder: {short_path(path, 28)} ({cmd[0]})", "info")
            return True
        except Exception as exc:
            self._notify(f"Could not open folder: {exc}", "error")
            self._log(f"Could not open folder {path}: {exc}", "error")
            return False

    def action_open_output(self) -> None:
        if self._modal_open():
            return
        self._open_folder_path(self._output_dir(), mkdir=True)

    def action_open_models(self) -> None:
        self._open_folder_path(self.models_status.path, mkdir=True)

    def action_history(self) -> None:
        if self._modal_open():
            return
        self.history = load_history(self._history_path) if not self.history else self.history
        self.push_screen(
            HistoryScreen(
                self.history,
                on_remove=self._remove_history,
                on_open_folder=lambda path: self._open_folder_path(path, mkdir=False),
            )
        )

    def _remove_history(self, entry_id: str) -> None:
        self.history = remove_history_entry(self.history, entry_id)
        self._save_history()
        self._log("Removed run from history (files on disk were kept)", "info")

    def action_help(self) -> None:
        if self._modal_open():
            return
        self.push_screen(HelpScreen())

    # ------------------------------------------------------------------ layout actions

    def action_toggle_layout(self) -> None:
        if self._modal_open():
            return
        new_layout = "pro" if self.layout == "wizard" else "wizard"
        self._apply_layout(new_layout, save=True, focus=True)
        self._sync_ui()
        self._log(f"Layout: {self._layout_name(new_layout)}", "info")

    def action_show_wizard(self) -> None:
        if self._modal_open():
            return
        if self.layout != "wizard":
            self._apply_layout("wizard", save=True, focus=True)
            self._sync_ui()
            self._log("Layout: Simple Wizard", "info")

    def action_show_pro(self) -> None:
        if self._modal_open():
            return
        if self.layout != "pro":
            self._apply_layout("pro", save=True, focus=True)
            self._sync_ui()
            self._log("Layout: Pro Dashboard", "info")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "tab-wizard":
            self.action_show_wizard()
        elif button_id == "tab-pro":
            self.action_show_pro()
        elif button_id == "tab-history":
            self.action_history()
        elif button_id == "tab-settings":
            self.action_settings()

    # ------------------------------------------------------------------ job control

    def _set_error_state(self, message: str, *, notify: bool = False) -> None:
        self.status = "error"
        self.stage = ""
        self.error = message
        self.outputs = []
        self.eta = None
        if self._job_started_at is None:
            self.elapsed = self.elapsed if self.status == "error" else 0.0
        self._log(f"ERROR: {message}", "error")
        if notify:
            self._notify(message, "error", timeout=8.0)
        self._sync_ui()

    def action_start_cancel(self) -> None:
        if self._modal_open():
            return
        if self.status == "running":
            self.action_cancel_job()
        elif self.status == "cancelling":
            return
        else:
            self.start_job()

    def _fail_preflight(self, message: str) -> None:
        if self._job_workspace is not None:
            self._job_workspace.cleanup()
            self._job_workspace = None
        self.status = "error"
        self.progress = 0
        self.stage = ""
        self.elapsed = 0.0
        self.eta = None
        self.outputs = []
        self.error = message
        self._log(f"ERROR: {message}", "error")
        self._notify(message, "error", timeout=8.0)
        self._sync_ui()

    def start_job(self) -> None:
        if self.status in ("running", "cancelling"):
            return
        if self.file_path is None:
            self._fail_preflight("Choose an audio or video file first (press B to browse).")
            return
        if not self.file_path.is_file():
            self._fail_preflight(f"Input file no longer exists: {self.file_path}")
            return
        try:
            dsp_script = path_helpers.resolve_dsp_script()
        except FileNotFoundError as exc:
            self._fail_preflight(str(exc))
            return
        worker_python = path_helpers.resolve_worker_python()
        if worker_python is None:
            self._fail_preflight(
                "No worker Python with audio-separator found. Run scripts/install.ps1 "
                "(Windows) or scripts/install.sh (macOS/Linux), or set STEMSTUDIO_PYTHON."
            )
            return
        ffmpeg = path_helpers.find_ffmpeg()
        if ffmpeg is None:
            self._fail_preflight(
                "FFmpeg not found. Install FFmpeg and add it to PATH, or set STEMSTUDIO_FFMPEG."
            )
            return
        output_dir = self._output_dir()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._fail_preflight(f"Cannot create output folder {output_dir}: {exc}")
            return

        mode = self.config.mode
        workspace = JobWorkspace(self._work_root)
        try:
            workspace.prepare()
        except OSError as exc:
            workspace.cleanup()
            self._fail_preflight(f"Cannot create temporary work folder: {exc}")
            return

        self._job_workspace = workspace
        self._job_input = self.file_path
        self._job_mode = mode
        self._job_output_dir = output_dir
        self._job_auto_clean = bool(self.config.auto_clean_temp)
        self._job_keep_raw = bool(self.config.keep_raw_vocals)
        self._job_models = []
        self._cancel_requested = False
        self._last_logged_percent = -10
        cancel_event = threading.Event()
        self._job_cancel_event = cancel_event

        command = build_separation_command(
            worker_python=worker_python,
            dsp_script=dsp_script,
            input_path=self.file_path,
            output_dir=workspace.render,
            work_dir=workspace.scratch,
            model_dir=self.models_status.path,
            mode=mode,
            keep_raw_vocals=self._job_keep_raw,
        )
        env = path_helpers.worker_environment(ffmpeg)
        controller = ProcessController(command, env=env, cwd=workspace.root)
        try:
            controller.start()
        except OSError as exc:
            workspace.cleanup()
            self._job_workspace = None
            self._fail_preflight(f"Could not start worker: {exc}")
            return

        self._job_controller = controller
        self._job_started_at = time.monotonic()
        self.status = "running"
        self.progress = 0
        self.stage = "Starting worker..."
        self.elapsed = 0.0
        self.eta = None
        self.outputs = []
        self.error = ""

        self._log(
            f"Run started: {self.file_path.name} · {mode_title(mode)} · "
            f"{'24-bit WAV' + (' + raw vocals' if self._job_keep_raw else '')}",
            "info",
        )
        self._log(f"Worker: {Path(worker_python).name} · DSP: {dsp_script.name}", "info")
        self._sync_ui()
        if self._poll_timer is not None:
            try:
                self._poll_timer.stop()
            except Exception:
                pass
        self._poll_timer = self.set_interval(POLL_INTERVAL, self._poll_worker)

    def action_cancel_job(self) -> None:
        controller = self._job_controller
        if self.status != "running" or controller is None:
            return
        self._cancel_requested = True
        if self._job_cancel_event is not None:
            self._job_cancel_event.set()
        if self._job_started_at is not None:
            self.elapsed = max(0.0, time.monotonic() - self._job_started_at)
        self.status = "cancelling"
        self.eta = None
        self._log("Cancelling — stopping worker, cleaning temp files…", "warn")
        controller.cancel()
        self._sync_ui()

    def _poll_worker(self) -> None:
        controller = self._job_controller
        if controller is None:
            return
        changed = False
        finished: FinishedEvent | None = None
        while True:
            event = controller.poll()
            if event is None:
                break
            if isinstance(event, ProgressEvent):
                changed = True
                self._handle_progress(event)
            elif isinstance(event, LogEvent):
                self._handle_log(event)
            elif isinstance(event, FinishedEvent):
                finished = event
                break
        if finished is not None:
            self._stop_poll_timer()
            self._finish_job(controller, finished)
            return
        if changed or self.status == "running":
            if self._job_started_at is not None:
                self.elapsed = max(0.0, time.monotonic() - self._job_started_at)
            if self.status == "running":
                self.eta = estimate_eta(self.elapsed, self.progress)
            self._sync_ui()

    def _stop_poll_timer(self) -> None:
        timer = self._poll_timer
        self._poll_timer = None
        if timer is not None:
            try:
                timer.stop()
            except Exception:
                pass

    def _handle_progress(self, event: ProgressEvent) -> None:
        self.progress = max(0, min(100, int(event.percent)))
        self.stage = event.message or self.stage
        if self._job_started_at is not None:
            self.elapsed = max(0.0, time.monotonic() - self._job_started_at)
        self.eta = estimate_eta(self.elapsed, self.progress)
        if self.progress - self._last_logged_percent >= 5 or self.progress >= 100:
            self._last_logged_percent = self.progress
            self._log(f"[{self.progress:3d}%] {self.stage}", "progress")

    def _handle_log(self, event: LogEvent) -> None:
        line = ANSI_RE.sub("", event.line).strip()
        if not line:
            return
        if parse_progress_line(line) is not None:
            return
        # Keep the Pro log readable: hide raw JSON report lines and tqdm bars.
        if line in ("{", "}", "[", "]", "},", "],", "},") or line.startswith('"') or line.startswith(("},", "],")):
            return
        if "%|" in line or "it/s]" in line or "s/it]" in line:
            return
        if event.stream == "stderr":
            self._log(f"stderr: {line[:160]}", "stderr")
        else:
            self._log(line[:160], "info")

    def _finish_job(self, controller: ProcessController, event: FinishedEvent) -> None:
        self._job_controller = None
        workspace = self._job_workspace
        self._job_workspace = None
        cancel_event = self._job_cancel_event
        self._job_cancel_event = None
        cancel_requested = self._cancel_requested
        if self._job_started_at is not None:
            elapsed = max(0.0, time.monotonic() - self._job_started_at)
        else:
            elapsed = self.elapsed
        self._job_started_at = None
        self.elapsed = elapsed

        if cancel_requested or event.cancelled:
            if workspace is not None:
                workspace.cleanup()
            self._become_cancelled()
            return

        if event.returncode != 0:
            message = self._extract_error(event)
            if workspace is not None:
                workspace.cleanup()
            self.status = "error"
            self.stage = ""
            self.error = message
            self.outputs = []
            self.eta = None
            self._log(f"ERROR: {message}", "error")
            self._notify(message, "error", timeout=8.0)
            self._sync_ui()
            return

        report = parse_report(event.stdout) or parse_report(event.stderr)
        output_dir = self._job_output_dir or self._output_dir()
        copied: list[dict[str, str]] = []
        try:
            copied = copy_report_outputs(
                report,
                output_dir,
                render_dir=workspace.render if workspace is not None else None,
                cancel_event=cancel_event,
            )
            if cancel_requested or (cancel_event is not None and cancel_event.is_set()):
                raise JobCancelled()
            if not copied:
                raise RuntimeError("Worker finished but produced no output stems.")
        except JobCancelled:
            for item in copied:
                try:
                    Path(item["path"]).unlink()
                except OSError:
                    pass
            if workspace is not None:
                workspace.cleanup()
            self._become_cancelled()
            return
        except Exception as exc:
            for item in copied:
                try:
                    Path(item["path"]).unlink()
                except OSError:
                    pass
            if workspace is not None:
                workspace.cleanup()
            self.status = "error"
            self.stage = ""
            self.error = str(exc)
            self.outputs = []
            self.eta = None
            self._log(f"ERROR: {exc}", "error")
            self._notify(str(exc), "error", timeout=8.0)
            self._sync_ui()
            return

        self.outputs = copied
        self.status = "done"
        self.progress = 100
        self.stage = "Finished"
        self.eta = 0.0
        self.error = ""
        if workspace is not None:
            if self._job_auto_clean:
                workspace.cleanup()
                self._log("Temporary files cleaned.", "info")
            else:
                self._log(f"Temp kept (auto-clean OFF): {short_path(workspace.root, 24)}", "warn")
        for item in copied:
            self._log(f"✓ Saved {item['name']}", "success")

        models_used: list[str] = []
        if isinstance(report, dict) and isinstance(report.get("models_used"), list):
            models_used = [str(m) for m in report["models_used"] if isinstance(m, str)]
        entry = new_history_entry(
            input_path=self._job_input or "",
            mode=self._job_mode,
            elapsed_sec=elapsed,
            output_dir=output_dir,
            outputs=[item["path"] for item in copied],
            models_used=models_used,
        )
        self.history = add_history_entry(self.history, entry)
        self._save_history()
        if not self._models_override:
            try:
                self.models_status = path_helpers.inspect_models()
            except Exception:
                pass
        self._log(
            f"Done in {format_duration(elapsed)} — {len(copied)} stem(s) saved",
            "success",
        )
        self._sync_ui()

    def _become_cancelled(self) -> None:
        self.status = "cancelled"
        self.stage = ""
        self.outputs = []
        self.error = ""
        self.eta = None
        self._log("Cancelled — worker stopped and temp files removed.", "warn")
        self._sync_ui()

    def _extract_error(self, event: FinishedEvent) -> str:
        stderr_lines = [line.strip() for line in event.stderr.splitlines() if line.strip()]
        for line in reversed(stderr_lines):
            lowered = line.lower()
            if any(token in lowered for token in ("error", "exception", "not found", "failed", "no such file")):
                return line[:240]
        if stderr_lines:
            return stderr_lines[-1][:240]
        stdout_lines = [line.strip() for line in event.stdout.splitlines() if line.strip()]
        for line in reversed(stdout_lines):
            if parse_progress_line(line) is not None:
                continue
            if line in ("{", "}") or line.startswith('"'):
                continue
            return line[:240]
        return f"Worker exited with code {event.returncode}."

    # ------------------------------------------------------------------ quit

    def action_quit_app(self) -> None:
        if self._modal_open():
            return
        controller = self._job_controller
        if controller is not None and controller.running:
            if self._job_cancel_event is not None:
                self._job_cancel_event.set()
            controller.cancel()
            controller.wait_terminated(timeout=6.0)
        self._job_controller = None
        if self._job_workspace is not None:
            self._job_workspace.cleanup()
            self._job_workspace = None
        self._stop_poll_timer()
        self.exit(0)
