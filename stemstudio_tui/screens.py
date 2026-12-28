"""Modal screens: first-launch layout picker, Settings, History, Help."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Callable

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, OptionList, Static
from textual.widgets.option_list import Option

from .config import (
    HistoryEntry,
    TuiConfig,
    VALID_LAYOUTS,
    VALID_MODES,
)
from .paths import ModelStatus, default_output_dir
from .util import format_duration, format_size
from .views import ACCENT, AMBER, GREEN, MUTED, SOFT, TEAL, TEXT, mode_title, models_checked, quality_desc

LAYOUT_DETAILS = {
    "wizard": (
        "Simple Wizard — a clean 3-step flow: File → Quality → Output → Start. "
        "Best for everyday runs. Switch layouts anytime with V or in Settings."
    ),
    "pro": (
        "Pro Dashboard — a 4-panel workspace: Files browser, Process & Progress, "
        "live CPU/RAM system meter, and Output & Log. Switch layouts anytime with V."
    ),
}


class FirstLaunchScreen(ModalScreen[str]):
    """Shown once on first launch to pick the starting layout."""

    BINDINGS = [
        Binding("1", "choose('wizard')", "Simple Wizard", show=False),
        Binding("2", "choose('pro')", "Pro Dashboard", show=False),
    ]

    def __init__(self, models_label: str = "", models_detail: str = "") -> None:
        super().__init__()
        self._models_label = models_label
        self._models_detail = models_detail
        self._selected_layout = "wizard"

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog layout-dialog"):
            with Horizontal(classes="dialog-head"):
                yield Static("Choose your layout", classes="dialog-title")
                yield Static("[ TUI v1.0.0 ]", classes="dialog-version")
            yield Static(
                "Welcome to StemStudio AI Terminal. Pick a starting layout — you can switch anytime with V or in Settings.",
                classes="dialog-subtitle",
            )
            yield OptionList(
                Option(
                    Text.assemble(
                        ("[1] ", f"bold {TEAL}"),
                        ("Simple Wizard", f"bold {TEXT}"),
                        ("   3-step File · Quality · Output · Start", MUTED),
                    ),
                    id="wizard",
                ),
                Option(
                    Text.assemble(
                        ("[2] ", f"bold {TEAL}"),
                        ("Pro Dashboard", f"bold {TEXT}"),
                        ("   4 panels: Files · Process · CPU/RAM · Log", MUTED),
                    ),
                    id="pro",
                ),
                id="layout-options",
            )
            yield Static("", id="layout-detail", classes="layout-detail")
            model_color = GREEN if models_checked(self._models_label) else AMBER
            model_text = Text()
            if self._models_label:
                model_text.append(self._models_label, style=f"bold {model_color}")
                if self._models_detail:
                    model_text.append(f"  ·  {self._models_detail}", style=MUTED)
            yield Static(model_text, id="layout-models", classes="layout-models")
            yield Static("Press 1 or 2, or ↑/↓ then Enter", classes="dialog-hints")

    def on_mount(self) -> None:
        option_list = self.query_one("#layout-options", OptionList)
        option_list.highlighted = 0
        self._show_detail("wizard")
        self.call_after_refresh(option_list.focus)

    def _show_detail(self, layout: str) -> None:
        self._selected_layout = layout if layout in VALID_LAYOUTS else "wizard"
        detail = LAYOUT_DETAILS[self._selected_layout]
        self.query_one("#layout-detail", Static).update(Text(detail, style=SOFT))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option is not None and event.option.id:
            self._show_detail(event.option.id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        choice = event.option.id if event.option.id in VALID_LAYOUTS else self._selected_layout
        self.dismiss(choice)

    def action_choose(self, layout: str) -> None:
        if layout in VALID_LAYOUTS:
            self.dismiss(layout)


class SettingsScreen(ModalScreen[TuiConfig | None]):
    """Settings: default layout, output folder, temp cleanup, raw vocals, models folder."""

    BINDINGS = [
        Binding("escape", "cancel", "Close", show=False),
        Binding("ctrl+s", "save", "Save", show=False),
    ]

    def __init__(
        self,
        config: TuiConfig,
        models_status: ModelStatus,
        on_open_models: Callable[[], None],
    ) -> None:
        super().__init__()
        self.draft = TuiConfig(
            layout=config.layout,
            mode=config.mode,
            output_dir=config.output_dir,
            auto_clean_temp=config.auto_clean_temp,
            keep_raw_vocals=config.keep_raw_vocals,
            last_dir=config.last_dir,
        )
        self.models_status = models_status
        self._on_open_models = on_open_models

    def compose(self) -> ComposeResult:
        layout = self.draft.layout if self.draft.layout in VALID_LAYOUTS else "wizard"
        clean_label = f"[ {'ON' if self.draft.auto_clean_temp else 'OFF'} ]"
        raw_label = f"[ {'ON' if self.draft.keep_raw_vocals else 'OFF'} ]"
        with VerticalScroll(classes="dialog settings-dialog"):
            with Horizontal(classes="dialog-head"):
                yield Static("Settings", classes="dialog-title")
                yield Static(Text("[ TUI ]"), classes="dialog-version")
            yield Static("DEFAULT LAYOUT", classes="field-label")
            with Horizontal(classes="settings-row"):
                yield Button(
                    Text(f"[ {'●' if layout == 'wizard' else '○'} Simple Wizard ]"),
                    id="set-layout-wizard",
                    classes="inline-btn option-pill",
                )
                yield Button(
                    Text(f"[ {'●' if layout == 'pro' else '○'} Pro Dashboard ]"),
                    id="set-layout-pro",
                    classes="inline-btn option-pill",
                )
            yield Static("OUTPUT FOLDER", classes="field-label")
            yield Input(value=self.draft.output_dir, placeholder="~/Downloads/StemStudioAI", id="set-output", compact=True)
            yield Static("Finished 24-bit WAV stems are copied here with collision-safe names.", classes="field-hint")
            yield Static("BEHAVIOUR", classes="field-label")
            with Horizontal(classes="settings-row"):
                yield Static("Auto-clean temp folder", classes="setting-name")
                yield Button(Text(clean_label), id="set-clean", classes="inline-btn toggle-btn")
            with Horizontal(classes="settings-row"):
                yield Static("Keep raw vocals (pre-DeReverb)", classes="setting-name")
                yield Button(Text(raw_label), id="set-raw", classes="inline-btn toggle-btn")
            yield Static("SHARED MODELS", classes="field-label")
            yield Static("", id="set-models", classes="settings-models")
            with Horizontal(classes="settings-row"):
                yield Button(Text("[ Open Models Folder ]"), id="set-open-models", classes="inline-btn")
                yield Static("", id="set-models-path", classes="settings-path")
            yield Static("", id="set-error", classes="dialog-error")
            with Horizontal(classes="dialog-actions"):
                yield Button("Save", id="set-save", variant="primary", classes="dialog-save")
                yield Button("Cancel", id="set-cancel", classes="dialog-cancel")
            yield Static("Tab move focus · Enter activate · Ctrl+S save · Esc close", classes="dialog-hints")

    def on_mount(self) -> None:
        self._refresh_controls()
        self.call_after_refresh(self._focus_default)

    def _focus_default(self) -> None:
        try:
            self.query_one("#set-output", Input).focus()
        except Exception:
            pass

    def _refresh_controls(self) -> None:
        wizard = self.query_one("#set-layout-wizard", Button)
        pro = self.query_one("#set-layout-pro", Button)
        layout = self.draft.layout if self.draft.layout in VALID_LAYOUTS else "wizard"
        wizard.label = Text(f"[ {'●' if layout == 'wizard' else '○'} Simple Wizard ]")
        pro.label = Text(f"[ {'●' if layout == 'pro' else '○'} Pro Dashboard ]")
        wizard.set_class(layout == "wizard", "mode-active")
        pro.set_class(layout == "pro", "mode-active")

        clean = self.query_one("#set-clean", Button)
        clean.label = Text(f"[ {'ON' if self.draft.auto_clean_temp else 'OFF'} ]")
        clean.set_class(self.draft.auto_clean_temp, "toggle-on")
        raw = self.query_one("#set-raw", Button)
        raw.label = Text(f"[ {'ON' if self.draft.keep_raw_vocals else 'OFF'} ]")
        raw.set_class(self.draft.keep_raw_vocals, "toggle-on")

        label = self.models_status.label
        color = GREEN if models_checked(label) else AMBER
        model_text = Text()
        model_text.append(label, style=f"bold {color}")
        model_text.append(f"  ·  {self.models_status.detail}", style=MUTED)
        self.query_one("#set-models", Static).update(model_text)
        path_widget = self.query_one("#set-models-path", Static)
        path_widget.update(Text(str(self.models_status.path), style=SOFT))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "set-layout-wizard":
            self.draft.layout = "wizard"
            self._refresh_controls()
        elif button_id == "set-layout-pro":
            self.draft.layout = "pro"
            self._refresh_controls()
        elif button_id == "set-clean":
            self.draft.auto_clean_temp = not self.draft.auto_clean_temp
            self._refresh_controls()
        elif button_id == "set-raw":
            self.draft.keep_raw_vocals = not self.draft.keep_raw_vocals
            self._refresh_controls()
        elif button_id == "set-open-models":
            self._on_open_models()
        elif button_id == "set-save":
            self.action_save()
        elif button_id == "set-cancel":
            self.action_cancel()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "set-output":
            event.stop()
            self.action_save()

    def _show_error(self, message: str) -> None:
        self.query_one("#set-error", Static).update(Text(message, style="#f87171"))

    def action_save(self) -> None:
        try:
            raw = self.query_one("#set-output", Input).value.strip()
        except Exception:
            raw = self.draft.output_dir
        if not raw:
            output = default_output_dir()
        else:
            try:
                output = Path(os.path.expandvars(raw)).expanduser().resolve()
            except (OSError, RuntimeError, ValueError) as exc:
                self._show_error(f"Invalid output folder: {exc}")
                return
        try:
            if output.exists() and not output.is_dir():
                self._show_error("Output folder path points to a file.")
                return
            output.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._show_error(f"Cannot create output folder: {exc}")
            return
        self.draft.output_dir = str(output)
        self.draft.layout = self.draft.layout if self.draft.layout in VALID_LAYOUTS else "wizard"
        self.draft.mode = self.draft.mode if self.draft.mode in VALID_MODES else "low"
        self.dismiss(self.draft.normalized())

    def action_cancel(self) -> None:
        self.dismiss(None)


def _format_history_time(timestamp: str) -> str:
    try:
        parsed = datetime.fromisoformat(timestamp)
        return parsed.astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return timestamp


def _nearest_existing(path: Path) -> Path:
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


class HistoryScreen(ModalScreen[None]):
    """Completed runs stored in the TUI history.json (up to 50 entries)."""

    BINDINGS = [
        Binding("escape", "close", "Close", show=False),
        Binding("o", "open_folder", "Open folder", show=False),
        Binding("x", "remove", "Remove", show=False),
    ]

    def __init__(
        self,
        entries: list[HistoryEntry],
        on_remove: Callable[[str], None],
        on_open_folder: Callable[[Path], None],
    ) -> None:
        super().__init__()
        self._entries = list(entries)
        self._on_remove = on_remove
        self._on_open_folder = on_open_folder
        self._selected_id: str | None = self._entries[0].id if self._entries else None

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog history-dialog"):
            with Horizontal(classes="dialog-head"):
                yield Static("History", classes="dialog-title")
                yield Static("", id="hist-count", classes="hist-count")
                yield Static(Text("[ TUI ]"), classes="dialog-version")
            with Horizontal(id="hist-body"):
                yield OptionList(id="hist-list")
                with VerticalScroll(id="hist-detail-wrap"):
                    yield Static("", id="hist-detail", classes="hist-detail")
            with Horizontal(classes="dialog-actions"):
                yield Button(Text("[ Open Output Folder ]"), id="hist-open", classes="inline-btn")
                yield Button(Text("[ Remove from History ]"), id="hist-remove", classes="inline-btn")
                yield Button(Text("[ Close ]"), id="hist-close", classes="inline-btn")
            yield Static(
                "↑/↓ select · Enter open output folder · X remove from history · Esc close",
                classes="dialog-hints",
            )

    def on_mount(self) -> None:
        self._refresh()

    def _selected_entry(self) -> HistoryEntry | None:
        for entry in self._entries:
            if entry.id == self._selected_id:
                return entry
        return self._entries[0] if self._entries else None

    def _refresh(self) -> None:
        option_list = self.query_one("#hist-list", OptionList)
        count = len(self._entries)
        self.query_one("#hist-count", Static).update(
            Text(f"{count} {'run' if count == 1 else 'runs'}", style=MUTED)
        )
        options: list[Option] = []
        highlight = None
        for index, entry in enumerate(self._entries):
            mode_color = GREEN if entry.mode == "high" else TEAL
            label = Text.assemble(
                (entry.mode.upper().ljust(4), f"bold {mode_color}"),
                ("  ", MUTED),
                (entry.input_name, TEXT),
                ("  ", MUTED),
                (_format_history_time(entry.timestamp)[5:], MUTED),
            )
            options.append(Option(label, id=entry.id))
            if entry.id == self._selected_id:
                highlight = index
        if not options:
            options.append(
                Option(Text("  No completed runs yet", style=MUTED), id="__empty__", disabled=True)
            )
        option_list.clear_options()
        option_list.add_options(options)
        option_list.highlighted = highlight
        option_list.scroll_to_highlight()
        self._update_detail()

    def _update_detail(self) -> None:
        detail = self.query_one("#hist-detail", Static)
        entry = self._selected_entry()
        open_btn = self.query_one("#hist-open", Button)
        remove_btn = self.query_one("#hist-remove", Button)
        if entry is None:
            self._selected_id = None
            open_btn.disabled = True
            remove_btn.disabled = True
            detail.update(
                Text("No completed runs yet.\n\nFinish a Low or High separation and it will appear here.", style=MUTED)
            )
            return
        self._selected_id = entry.id
        open_btn.disabled = False
        remove_btn.disabled = False
        text = Text()
        text.append(entry.input_name, style=f"bold {TEXT}")
        text.append("\n")
        text.append("Mode: ", style=MUTED)
        text.append(mode_title(entry.mode), style=TEAL)
        text.append("\n")
        text.append("Finished: ", style=MUTED)
        text.append(_format_history_time(entry.timestamp), style=TEXT)
        text.append("\n")
        text.append("Elapsed: ", style=MUTED)
        text.append(f"{format_duration(entry.elapsed_sec)} ({entry.elapsed_sec:.1f} s)", style=TEXT)
        text.append("\n")
        text.append("Input: ", style=MUTED)
        text.append(entry.input_path, style=SOFT)
        text.append("\n")
        text.append("Output folder: ", style=MUTED)
        text.append(entry.output_dir, style=SOFT)
        text.append("\n\n")
        text.append("Stems", style=f"bold {SOFT}")
        if entry.outputs:
            for output in entry.outputs:
                path = Path(output)
                try:
                    size = f"  ·  {format_size(path.stat().st_size)}" if path.is_file() else "  ·  missing"
                except OSError:
                    size = "  ·  missing"
                text.append("\n")
                text.append("✓ " if size != "  ·  missing" else "! ", style=GREEN if size != "  ·  missing" else AMBER)
                text.append(path.name, style=TEXT)
                text.append(size, style=MUTED)
        else:
            text.append("\n(no output files recorded)", style=MUTED)
        if entry.models_used:
            text.append("\n\nModels", style=f"bold {SOFT}")
            for model in entry.models_used:
                text.append("\n· ", style=MUTED)
                text.append(model, style=SOFT)
        text.append("\n\nRemoving from history does not delete WAV files from disk.", style=MUTED)
        detail.update(text)

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option is not None and event.option.id and event.option.id != "__empty__":
            self._selected_id = event.option.id
            self._update_detail()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option.id and event.option.id != "__empty__":
            self._selected_id = event.option.id
            self.action_open_folder()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "hist-open":
            self.action_open_folder()
        elif button_id == "hist-remove":
            self.action_remove()
        elif button_id == "hist-close":
            self.action_close()

    def action_open_folder(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        target = Path(entry.output_dir).expanduser()
        self._on_open_folder(_nearest_existing(target) if not target.exists() else target)

    def action_remove(self) -> None:
        entry = self._selected_entry()
        if entry is None:
            return
        self._on_remove(entry.id)
        self._entries = [e for e in self._entries if e.id != entry.id]
        self._selected_id = self._entries[0].id if self._entries else None
        self._refresh()

    def action_close(self) -> None:
        self.dismiss(None)


class HelpScreen(ModalScreen[None]):
    """Keyboard shortcuts and tips."""

    BINDINGS = [
        Binding("escape", "close", "Close", show=False),
        Binding("q", "close", "Close", show=False),
        Binding("question_mark", "close", "Close", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog help-dialog"):
            with Horizontal(classes="dialog-head"):
                yield Static("Help & keys", classes="dialog-title")
                yield Static("[ TUI v1.0.0 ]", classes="dialog-version")
            body = Text()
            rows = [
                ("V", "Switch between Simple Wizard and Pro Dashboard (saved)"),
                ("1 / 2", "Jump to Simple Wizard / Pro Dashboard"),
                ("B", "Open the file browser (Wizard; Pro has the Files panel)"),
                ("T", "Toggle Low (MDX) / High (RoFormer) while idle"),
                ("Ctrl+R", "Start Processing, or Cancel while running"),
                ("O", "Open the output folder in Explorer / Finder / xdg-open"),
                ("H", "History of completed runs (up to 50)"),
                ("S", "Settings: layout, output folder, temp cleanup, raw vocals, models"),
                ("? / Esc", "This help / close dialogs"),
                ("Q", "Quit (cancels a running job and cleans its temp files)"),
            ]
            for key, description in rows:
                body.append(f"{key:<9}", style=f"bold {TEAL}")
                body.append(description + "\n", style=SOFT)
            body.append("\nLow vs High\n", style=f"bold {TEXT}")
            body.append("Low  · fast MDX-Net dual ensemble + VR DeReverb (CPU-friendly)\n", style=MUTED)
            body.append("High · Studio Max RoFormer ensembles: Revive V2 + Kim FT2 vocals, Fv7z + Resurrection instrumental (best quality)\n", style=MUTED)
            body.append("\nCancel → Start Processing\n", style=f"bold {TEXT}")
            body.append("Cancel kills the worker process tree, removes temporary files, and keeps your file selected so you can retry.\n", style=MUTED)
            yield Static(body, id="help-body", classes="help-body")
            with Horizontal(classes="dialog-actions"):
                yield Button(Text("[ Close ]"), id="help-close", classes="inline-btn")
            yield Static("Esc or ? to close", classes="dialog-hints")

    def on_mount(self) -> None:
        self.call_after_refresh(lambda: self._focus_first())

    def _focus_first(self) -> None:
        try:
            self.query_one("#help-close", Button).focus()
        except Exception:
            pass

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "help-close":
            self.action_close()

    def action_close(self) -> None:
        self.dismiss(None)
