"""Interactive terminal file browser for supported audio and video files."""

from __future__ import annotations

import os
from pathlib import Path

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from . import paths as path_helpers
from .util import format_size

BROWSER_HINT = "↑↓ Move · Enter Open · Backspace Up · Path + Enter"


class FileBrowser(Vertical):
    """A folder navigator limited to app-supported media files."""

    DEFAULT_CSS = """
    FileBrowser {
        height: 1fr;
        width: 1fr;
        layout: vertical;
    }
    FileBrowser > #browser-path {
        height: 1;
        border: none;
        padding: 0 1;
        margin-bottom: 0;
    }
    FileBrowser > #browser-hint {
        height: 1;
        color: #7d8896;
        padding: 0 1;
    }
    FileBrowser > #browser-hint.-error {
        color: #f87171;
    }
    FileBrowser > OptionList {
        height: 1fr;
        border: none;
        padding: 0;
        margin: 0;
    }
    """

    BINDINGS = [
        Binding("backspace", "go_parent", "Parent folder", show=False),
        Binding("r", "refresh", "Refresh folder", show=False),
    ]

    class FileSelected(Message):
        """Posted when the user activates a supported media file."""

        def __init__(self, path: Path) -> None:
            self.path = path
            super().__init__()

    class DirectoryChanged(Message):
        """Posted after navigating to another directory."""

        def __init__(self, path: Path) -> None:
            self.path = path
            super().__init__()

    def __init__(
        self,
        start_dir: str | os.PathLike[str] | None = None,
        *,
        focus_on_mount: bool = False,
        id: str | None = None,
        classes: str | None = None,
    ) -> None:
        super().__init__(id=id, classes=classes)
        self._start_dir = Path(start_dir).expanduser() if start_dir else Path.home()
        self._current_dir = self._start_dir
        self._entries: list[tuple[str, Path, int]] = []
        self._focus_on_mount = focus_on_mount

    def compose(self) -> ComposeResult:
        yield Input(
            value=str(self._start_dir),
            placeholder="Type a folder path and press Enter",
            id="browser-path",
            compact=True,
        )
        yield Static(BROWSER_HINT, id="browser-hint")
        yield OptionList(id="browser-list")

    def on_mount(self) -> None:
        start = self._start_dir
        if start.is_file():
            start = start.parent
        if not self.load_directory(start):
            self.load_directory(Path.home())
        if self._focus_on_mount:
            self.query_one("#browser-list", OptionList).focus()

    @property
    def current_dir(self) -> Path:
        return self._current_dir

    @property
    def entries(self) -> list[tuple[str, Path, int]]:
        """Visible rows as (kind, path, size_bytes)."""
        return list(self._entries)

    def _set_hint(self, message: str, error: bool = False) -> None:
        hint = self.query_one("#browser-hint", Static)
        hint.update(message)
        hint.set_class(error, "-error")

    def _row_width(self) -> int:
        try:
            width = int(self.size.width)
        except Exception:
            width = 0
        if width <= 0:
            width = 54
        # Leave room for OptionList padding and the vertical scrollbar.
        return max(24, width - 4)

    def _prompt_for(self, kind: str, path: Path, size: int, width: int) -> Text:
        if kind == "parent":
            return Text("↑  ..", style="#8b98aa")
        if kind == "dir":
            name = path.name + (os.sep if os.sep != "/" else "/")
            if len(name) > width - 4:
                name = name[: width - 5] + "…"
            return Text.assemble(("▸ ", "bold #f0b429"), (name, "bold #e6edf3"))
        size_text = format_size(size)
        icon = "♪" if path.suffix.lower() in (".wav", ".mp3", ".flac", ".m4a") else "▶"
        max_name = max(8, width - len(size_text) - 5)
        name = path.name
        if len(name) > max_name:
            name = name[: max_name - 1] + "…"
        pad = max(1, width - 2 - len(name) - len(size_text))
        color = "#2dd4bf" if icon == "♪" else "#f59e0b"
        return Text.assemble(
            (f"{icon} ", f"bold {color}"),
            (name, "#dbe3ec"),
            (" " * pad, ""),
            (size_text, "#7d8896"),
        )

    def load_directory(
        self,
        directory: str | os.PathLike[str],
        *,
        select: Path | None = None,
    ) -> bool:
        """Populate the list for a folder; returns False and shows an error on failure."""
        raw = Path(os.path.expandvars(str(directory))).expanduser()
        try:
            target = raw.resolve()
            if not target.exists() or not target.is_dir():
                raise ValueError(f"Not a folder: {raw}")
            with os.scandir(target) as iterator:
                raw_entries = list(iterator)
        except (OSError, ValueError) as exc:
            self._set_hint(str(exc), error=True)
            try:
                self.query_one("#browser-path", Input).value = str(self._current_dir)
            except Exception:
                pass
            return False

        dirs: list[Path] = []
        files: list[tuple[Path, int]] = []
        for item in raw_entries:
            name = item.name
            if name.startswith("."):
                continue
            try:
                if item.is_dir(follow_symlinks=True):
                    dirs.append(Path(item.path))
                elif item.is_file(follow_symlinks=True) and path_helpers.is_supported_media(name):
                    try:
                        size = item.stat().st_size
                    except OSError:
                        size = 0
                    files.append((Path(item.path), size))
            except OSError:
                continue
        dirs.sort(key=lambda p: p.name.casefold())
        files.sort(key=lambda pair: pair[0].name.casefold())

        entries: list[tuple[str, Path, int]] = []
        if target.parent != target:
            entries.append(("parent", target.parent, 0))
        entries.extend(("dir", folder, 0) for folder in dirs)
        entries.extend(("file", file_path, size) for file_path, size in files)
        self._entries = entries
        self._current_dir = target

        width = self._row_width()
        options: list[Option] = [
            Option(self._prompt_for(kind, path, size, width), disabled=False)
            for kind, path, size in entries
        ]
        if not any(kind == "file" for kind, _p, _s in entries):
            options.append(
                Option(
                    Text("  No supported audio or video files here", style="#7d8896"),
                    disabled=True,
                )
            )
        option_list = self.query_one("#browser-list", OptionList)
        option_list.clear_options()
        option_list.add_options(options)

        selected_index = 0 if entries else None
        if select is not None:
            try:
                wanted = Path(select).resolve()
                for index, (kind, path, _size) in enumerate(entries):
                    if kind == "file" and path.resolve() == wanted:
                        selected_index = index
                        break
            except OSError:
                pass
        if selected_index is not None and entries:
            option_list.highlighted = selected_index
            option_list.scroll_to_highlight()
        else:
            option_list.highlighted = None
        path_input = self.query_one("#browser-path", Input)
        path_input.value = str(target)
        self._set_hint(BROWSER_HINT, error=False)
        self.post_message(FileBrowser.DirectoryChanged(target))
        return True

    def _activate_index(self, index: int | None) -> None:
        if index is None or index < 0 or index >= len(self._entries):
            return
        kind, path, _size = self._entries[index]
        if kind == "dir":
            self.load_directory(path)
            self.query_one("#browser-list", OptionList).focus()
        elif kind == "parent":
            self.load_directory(path)
            self.query_one("#browser-list", OptionList).focus()
        elif kind == "file":
            self.post_message(FileBrowser.FileSelected(path))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self._activate_index(event.option_index)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        value = event.value.strip()
        if not value:
            self._set_hint(BROWSER_HINT, error=False)
            return
        if self.load_directory(value):
            self.query_one("#browser-list", OptionList).focus()

    def on_resize(self, event: events.Resize) -> None:
        # Re-render rows with right-aligned sizes for the new width.
        if self._entries and self.is_mounted:
            index = self.query_one("#browser-list", OptionList).highlighted
            self.load_directory(self._current_dir)
            if index is not None:
                option_list = self.query_one("#browser-list", OptionList)
                option_list.highlighted = min(index, max(0, len(self._entries) - 1))

    def action_go_parent(self) -> None:
        if self._current_dir.parent != self._current_dir:
            self.load_directory(self._current_dir.parent)

    def action_refresh(self) -> None:
        self.load_directory(self._current_dir)


class FileBrowserScreen(ModalScreen[Path | None]):
    """Modal file picker used by the Simple Wizard."""

    DEFAULT_CSS = """
    FileBrowserScreen {
        align: center middle;
    }
    FileBrowserScreen > .browser-dialog {
        width: 92;
        max-width: 96%;
        height: 80%;
        max-height: 90%;
        background: #0e1115;
        border: round #5b6472;
        padding: 1 2;
    }
    FileBrowserScreen .browser-title {
        height: 1;
        color: #f3f6fa;
        text-style: bold;
        margin-bottom: 1;
    }
    FileBrowserScreen .browser-footer {
        height: 1;
        color: #7d8896;
        margin-top: 1;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self,
        start_dir: str | os.PathLike[str] | None = None,
        selected: Path | None = None,
    ) -> None:
        super().__init__()
        self._start_dir = Path(start_dir).expanduser() if start_dir else Path.home()
        self._selected = selected

    def compose(self) -> ComposeResult:
        with Vertical(classes="browser-dialog"):
            yield Static("Select an audio or video file", classes="browser-title")
            start = self._start_dir
            browser = FileBrowser(start_dir=start, focus_on_mount=True, id="modal-browser")
            yield browser
            yield Static(
                "Supported: WAV · MP3 · FLAC · M4A · MP4 · MKV · MOV   ·   Esc cancel",
                classes="browser-footer",
            )

    def on_mount(self) -> None:
        if self._selected is not None and self._selected.exists():
            browser = self.query_one("#modal-browser", FileBrowser)
            browser.load_directory(self._selected.parent, select=self._selected)

    def on_file_browser_file_selected(self, event: FileBrowser.FileSelected) -> None:
        event.stop()
        self.dismiss(Path(event.path))

    def action_cancel(self) -> None:
        self.dismiss(None)
