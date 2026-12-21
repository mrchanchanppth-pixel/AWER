"""Deep Crimson responsive Setup & On-Demand Model Download UI for StemStudio AI."""

from __future__ import annotations

import ctypes
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from bootstrap import (
    RuntimePaths,
    SetupCancelled,
    default_runtime_paths,
    download_tier_models,
    get_tier_info,
    load_models_manifest,
    run_bootstrap,
)
from hardware import HardwareInfo
from theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_TEXT,
    BG,
    BORDER,
    CARD,
    DOT_CPU,
    DOT_ERR,
    DOT_OK,
    DOT_PENDING,
    DWM_BORDER_COLOR,
    DWM_CAPTION_COLOR,
    LOG_BG,
    LOG_TEXT,
    PROGRESS_FILL,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)

SETUP_STEPS: list[tuple[str, str]] = [
    ("python", "Python 3.12"),
    ("ffmpeg", "FFmpeg"),
    ("engine", "Audio Engine"),
    ("models", "Default AI Models"),
    ("verify", "Verify"),
]


def _apply_crimson_titlebar(window: tk.Misc) -> None:
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ctypes.c_int(DWM_CAPTION_COLOR)), 4)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(ctypes.c_int(DWM_BORDER_COLOR)), 4)
    except Exception:
        pass


def _make_wave_icon(size: int = 18, color: str = TEXT_PRIMARY) -> ctk.CTkImage:
    scale = 4
    s = size * scale
    c = color.lstrip("#")
    rgba = (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), 255)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bars = [0.24, 0.56, 0.90, 0.44, 0.72, 0.30]
    w = max(2, int(s * 0.085))
    gap = (s - len(bars) * w) / (len(bars) + 1)
    for i, h_frac in enumerate(bars):
        x0 = int(gap + i * (w + gap))
        bh = max(w, int(s * h_frac))
        y0 = (s - bh) // 2
        d.rounded_rectangle([x0, y0, x0 + w, y0 + bh], radius=w // 2, fill=rgba)
    out = img.resize((size, size), Image.Resampling.LANCZOS)
    return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))


class CollapsibleLogConsole(ctk.CTkFrame):
    """Subtle collapsible monospace live log console with Copy Log action."""

    def __init__(
        self,
        master: tk.Misc,
        *,
        height: int = 120,
        max_lines: int = 2000,
        on_toggle: Optional[Callable[[bool], None]] = None,
    ) -> None:
        super().__init__(master, fg_color="transparent")
        self._console_height = height
        self._max_lines = max_lines
        self._on_toggle = on_toggle
        self._expanded = False
        self._lines: list[str] = []

        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x")

        self._toggle_btn = ctk.CTkButton(
            header,
            text="▸  Show Details",
            width=112,
            height=26,
            corner_radius=6,
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=TEXT_MUTED,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            anchor="w",
            command=self.toggle,
        )
        self._toggle_btn.pack(side="left")

        self._copy_btn = ctk.CTkButton(
            header,
            text="Copy Log",
            width=76,
            height=26,
            corner_radius=6,
            fg_color=CARD,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family="Segoe UI", size=10),
            command=self.copy_log,
        )

        self._textbox = ctk.CTkTextbox(
            self,
            height=self._console_height,
            corner_radius=8,
            fg_color=LOG_BG,
            border_width=1,
            border_color=BORDER,
            text_color=LOG_TEXT,
            font=ctk.CTkFont(family="Consolas", size=10),
            wrap="word",
            activate_scrollbars=True,
        )
        self._textbox.configure(state="disabled")

    @property
    def is_expanded(self) -> bool:
        return self._expanded

    def get_text(self) -> str:
        return "\n".join(self._lines)

    def toggle(self) -> None:
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        if expanded == self._expanded:
            return
        self._expanded = expanded
        if expanded:
            self._toggle_btn.configure(text="▾  Hide Details", text_color=TEXT_PRIMARY)
            self._copy_btn.pack(side="right")
            self._textbox.pack(fill="both", expand=True, pady=(6, 0))
            self._textbox.see("end")
        else:
            self._toggle_btn.configure(text="▸  Show Details", text_color=TEXT_MUTED)
            self._copy_btn.pack_forget()
            self._textbox.pack_forget()
        if self._on_toggle is not None:
            self._on_toggle(expanded)

    def append(self, line: str) -> None:
        clean = (line or "").rstrip("\r\n")
        if not clean:
            return
        self._lines.append(clean)
        trimmed = False
        if len(self._lines) > self._max_lines:
            self._lines = self._lines[-self._max_lines :]
            trimmed = True

        self._textbox.configure(state="normal")
        if trimmed:
            self._textbox.delete("1.0", "end")
            self._textbox.insert("end", "\n".join(self._lines) + "\n")
        else:
            self._textbox.insert("end", clean + "\n")
        self._textbox.see("end")
        self._textbox.configure(state="disabled")

    def clear(self) -> None:
        self._lines.clear()
        self._textbox.configure(state="normal")
        self._textbox.delete("1.0", "end")
        self._textbox.configure(state="disabled")

    def copy_log(self) -> None:
        text = self.get_text()
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._copy_btn.configure(text="Copied!", text_color=DOT_OK)
            self.after(
                1500,
                lambda: self._copy_btn.winfo_exists()
                and self._copy_btn.configure(text="Copy Log", text_color=TEXT_SECONDARY),
            )
        except Exception:
            pass


class SetupFrame(ctk.CTkFrame):
    """Responsive Deep Crimson checklist + progress view for setup or model downloads."""

    def __init__(
        self,
        master: tk.Misc,
        hw: HardwareInfo,
        *,
        title: str = "Setting up StemStudio AI",
        subtitle: str = "Installing an isolated local runtime — no system PATH changes.",
        steps: Optional[list[tuple[str, str]]] = None,
        worker_fn: Optional[Callable[[Callable[[str, str, float, str], None], threading.Event], None]] = None,
        on_complete: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        on_log_toggle: Optional[Callable[[bool], None]] = None,
        autostart: bool = True,
    ) -> None:
        super().__init__(master, fg_color=BG)
        self._hw = hw
        self._title = title
        self._subtitle = subtitle
        self._steps = list(steps or SETUP_STEPS)
        self._worker_fn = worker_fn
        self._on_complete = on_complete
        self._on_cancel = on_cancel
        self._on_log_toggle = on_log_toggle

        self._queue: queue.Queue = queue.Queue()
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._step_rows: dict[str, dict] = {}
        self._ic_wave = _make_wave_icon(18, TEXT_PRIMARY)
        self._resize_after: Optional[str] = None

        self._build_ui()
        self.bind("<Configure>", self._schedule_resize)
        self.after(60, self._poll_queue)
        if autostart:
            self.after(150, self.start)

    def _build_ui(self) -> None:
        # Top header bar (shows hardware info inside setup/repair screens)
        topbar = ctk.CTkFrame(self, fg_color=SURFACE, height=54, corner_radius=0)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)

        brand = ctk.CTkFrame(topbar, fg_color="transparent")
        brand.pack(side="left", padx=20, pady=8)
        ctk.CTkLabel(brand, text="", image=self._ic_wave).pack(side="left", padx=(0, 9))
        ctk.CTkLabel(
            brand,
            text="StemStudio AI",
            font=ctk.CTkFont(family="Segoe UI", size=15, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        pill = ctk.CTkFrame(
            topbar,
            fg_color=CARD,
            corner_radius=999,
            border_width=1,
            border_color=BORDER,
            height=28,
        )
        pill.pack(side="right", padx=20, pady=8)
        dot_col = DOT_OK if self._hw.is_gpu_mode else DOT_CPU
        ctk.CTkFrame(pill, width=7, height=7, corner_radius=4, fg_color=dot_col).pack(
            side="left", padx=(10, 6), pady=9
        )
        self._hw_pill_label = ctk.CTkLabel(
            pill,
            text=self._hw.pill_text,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_SECONDARY,
        )
        self._hw_pill_label.pack(side="left", padx=(0, 11), pady=4)

        ctk.CTkFrame(self, height=1, fg_color=BORDER).pack(fill="x")

        # Scrollable responsive body
        self._scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=BG,
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
        )
        self._scroll.pack(fill="both", expand=True)
        self._scroll.grid_columnconfigure(0, weight=1)

        card = ctk.CTkFrame(
            self._scroll,
            fg_color=CARD,
            corner_radius=14,
            border_width=1,
            border_color=BORDER,
        )
        card.grid(row=0, column=0, sticky="ew", padx=18, pady=18)
        card.grid_columnconfigure(0, weight=1)

        self._title_lbl = ctk.CTkLabel(
            card,
            text=self._title,
            font=ctk.CTkFont(family="Segoe UI", size=18, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
            justify="left",
            wraplength=420,
        )
        self._title_lbl.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 4))

        self._subtitle_lbl = ctk.CTkLabel(
            card,
            text=self._subtitle,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_SECONDARY,
            anchor="w",
            wraplength=420,
            justify="left",
        )
        self._subtitle_lbl.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 14))

        # Checklist rows
        list_wrap = ctk.CTkFrame(card, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        list_wrap.grid(row=2, column=0, sticky="ew", padx=20, pady=(0, 16))
        list_wrap.grid_columnconfigure(1, weight=1)

        for idx, (step_id, label) in enumerate(self._steps):
            row = ctk.CTkFrame(list_wrap, fg_color="transparent", height=36)
            row.grid(
                row=idx,
                column=0,
                columnspan=3,
                sticky="ew",
                padx=14,
                pady=(8 if idx == 0 else 2, 8 if idx == len(self._steps) - 1 else 2),
            )
            row.pack_propagate(False)

            dot = ctk.CTkFrame(row, width=9, height=9, corner_radius=5, fg_color=DOT_PENDING)
            dot.pack(side="left", padx=(0, 10))

            name_lbl = ctk.CTkLabel(
                row,
                text=label,
                font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
                text_color=TEXT_SECONDARY,
                anchor="w",
            )
            name_lbl.pack(side="left")

            state_lbl = ctk.CTkLabel(
                row,
                text="Pending",
                font=ctk.CTkFont(family="Segoe UI", size=11),
                text_color=TEXT_MUTED,
                anchor="e",
            )
            state_lbl.pack(side="right")

            self._step_rows[step_id] = {
                "dot": dot,
                "name": name_lbl,
                "state": state_lbl,
            }

        # Progress bar + status
        prog_row = ctk.CTkFrame(card, fg_color="transparent")
        prog_row.grid(row=3, column=0, sticky="ew", padx=20, pady=(0, 6))
        self._detail_label = ctk.CTkLabel(
            prog_row,
            text="Preparing...",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_SECONDARY,
            anchor="w",
            justify="left",
            wraplength=360,
        )
        self._detail_label.pack(side="left", fill="x", expand=True)
        self._pct_label = ctk.CTkLabel(
            prog_row,
            text="0%",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="e",
        )
        self._pct_label.pack(side="right", padx=(8, 0))

        self._progress = ctk.CTkProgressBar(
            card,
            height=6,
            corner_radius=3,
            fg_color=SURFACE,
            progress_color=PROGRESS_FILL,
        )
        self._progress.set(0.0)
        self._progress.grid(row=4, column=0, sticky="ew", padx=20, pady=(0, 10))

        # Collapsible live log console (collapsed by default)
        self.log_console = CollapsibleLogConsole(
            card,
            height=115,
            on_toggle=self._on_log_toggle,
        )
        self.log_console.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 14))

        # Buttons
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.grid(row=6, column=0, sticky="ew", padx=20, pady=(0, 20))

        self._cancel_btn = ctk.CTkButton(
            btn_row,
            text="Cancel",
            width=92,
            height=34,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._handle_cancel,
        )
        self._cancel_btn.pack(side="left")

        self._retry_btn = ctk.CTkButton(
            btn_row,
            text="Retry",
            width=96,
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self.start,
        )

    def _schedule_resize(self, _event=None) -> None:
        if self._resize_after is not None:
            try:
                self.after_cancel(self._resize_after)
            except Exception:
                pass
        self._resize_after = self.after(60, self._apply_responsive_widths)

    def _apply_responsive_widths(self) -> None:
        self._resize_after = None
        if not self.winfo_exists():
            return
        w = max(280, self.winfo_width() - 96)
        self._title_lbl.configure(wraplength=w)
        self._subtitle_lbl.configure(wraplength=w)
        self._detail_label.configure(wraplength=max(180, w - 56))

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._cancel_event.clear()
        self._retry_btn.pack_forget()
        self._cancel_btn.configure(state="normal", text="Cancel")
        self._progress.set(0.0)
        self._pct_label.configure(text="0%")
        self._detail_label.configure(text="Starting...", text_color=TEXT_SECONDARY)

        for step_id, _ in self._steps:
            self.set_step_state(step_id, "pending")
        self.log_console.append(f"[setup] Starting ({self._hw.pill_text})")

        def _emit(step_id: str, state: str, pct: float, detail: str) -> None:
            self._queue.put(("progress", step_id, state, pct, detail))

        def _run() -> None:
            try:
                if self._worker_fn is not None:
                    self._worker_fn(_emit, self._cancel_event)
                else:
                    run_bootstrap(hw=self._hw, on_progress=_emit, cancel_event=self._cancel_event)
                self._queue.put(("done",))
            except SetupCancelled:
                self._queue.put(("cancelled",))
            except Exception as exc:
                self._queue.put(("error", str(exc)))

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()

    def set_step_state(self, step_id: str, state: str) -> None:
        row = self._step_rows.get(step_id)
        if not row:
            return
        if state == "done":
            row["dot"].configure(fg_color=DOT_OK)
            row["name"].configure(text_color=TEXT_PRIMARY)
            row["state"].configure(text="Done", text_color=DOT_OK)
        elif state == "running":
            row["dot"].configure(fg_color=PROGRESS_FILL)
            row["name"].configure(text_color=TEXT_PRIMARY)
            row["state"].configure(text="Working…", text_color=TEXT_SECONDARY)
        elif state == "error":
            row["dot"].configure(fg_color=DOT_ERR)
            row["name"].configure(text_color=TEXT_PRIMARY)
            row["state"].configure(text="Failed", text_color=DOT_ERR)
        else:
            row["dot"].configure(fg_color=DOT_PENDING)
            row["name"].configure(text_color=TEXT_SECONDARY)
            row["state"].configure(text="Pending", text_color=TEXT_MUTED)

    def _handle_cancel(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._cancel_event.set()
            self._cancel_btn.configure(state="disabled", text="Cancelling…")
            self._detail_label.configure(text="Stopping cleanly (keeping finished downloads)...")
        elif self._on_cancel is not None:
            self._on_cancel()

    def _poll_queue(self) -> None:
        try:
            while True:
                ev = self._queue.get_nowait()
                kind = ev[0]
                if kind == "progress":
                    _, step_id, state, pct, detail = ev
                    self.set_step_state(step_id, state)
                    clamped = max(0.0, min(100.0, float(pct)))
                    self._progress.set(clamped / 100.0)
                    self._pct_label.configure(text=f"{int(round(clamped))}%")
                    self._detail_label.configure(
                        text=detail,
                        text_color=DOT_ERR if state == "error" else TEXT_SECONDARY,
                    )
                    self.log_console.append(f"[{step_id}] ({int(round(clamped))}%) {detail}")
                elif kind == "done":
                    self._progress.set(1.0)
                    self._pct_label.configure(text="100%")
                    self._detail_label.configure(text="All ready!", text_color=DOT_OK)
                    self.log_console.append("[setup] Completed successfully.")
                    self._cancel_btn.configure(state="disabled")
                    if self._on_complete is not None:
                        self.after(350, self._on_complete)
                elif kind == "cancelled":
                    self._cancel_btn.configure(state="normal", text="Close" if self._on_cancel else "Cancel")
                    self._detail_label.configure(
                        text="Cancelled. Already downloaded files were preserved.",
                        text_color=TEXT_MUTED,
                    )
                    self.log_console.append("[setup] Cancelled by user. Completed downloads kept.")
                    self._retry_btn.pack(side="right")
                elif kind == "error":
                    _, err = ev
                    self._cancel_btn.configure(state="normal", text="Close" if self._on_cancel else "Cancel")
                    self._detail_label.configure(text=err, text_color=DOT_ERR)
                    self.log_console.append(f"[error] {err}")
                    self._retry_btn.pack(side="right")
        except queue.Empty:
            pass
        finally:
            if self.winfo_exists():
                self.after(60, self._poll_queue)


class SetupModal(ctk.CTkToplevel):
    """Flicker-free modal wrapper for Repair Environment or on-demand High model downloads."""

    def _windows_set_titlebar_color(self, color_mode: str) -> None:
        # Handled explicitly while withdrawn in __init__ to prevent CTk RDP redraw flicker.
        pass

    def __init__(
        self,
        master: tk.Misc,
        hw: HardwareInfo,
        *,
        mode: str = "repair",  # "repair" | "high_models"
        paths: Optional[RuntimePaths] = None,
        models_dir: Optional[Path] = None,
        on_complete: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master)
        self.withdraw()
        self._on_complete = on_complete
        self._paths = paths or default_runtime_paths()

        self.configure(fg_color=BG)
        self.resizable(True, True)
        self.minsize(360, 340)
        self.transient(master)

        if mode == "high_models":
            manifest = load_models_manifest()
            high_info = get_tier_info("high", manifest)
            approx_gb = high_info.get("approx_total_mb", 3222.0) / 1024.0
            self.title("Download High Quality Models")
            title = "Downloading Studio Max Models"
            subtitle = f"High mode uses 4 RoFormer models (~{approx_gb:.1f} GB). Downloaded once and cached locally."
            steps = [("high_models", "RoFormer Studio Max Models")]
            target_dir = models_dir or self._paths.models_dir

            def _dl_worker(emit, cancel_ev):
                download_tier_models(
                    "high",
                    target_dir,
                    manifest=manifest,
                    step_id="high_models",
                    pct_start=0.0,
                    pct_end=100.0,
                    on_progress=emit,
                    cancel_event=cancel_ev,
                )

            worker_fn = _dl_worker
            w, h = 540, 405
        else:
            self.title("Repair Environment")
            title = "Repair StemStudio Environment"
            subtitle = (
                "Verifies & restores portable Python, FFmpeg, packages, and default models. "
                "Your output WAV files are never touched."
            )
            steps = SETUP_STEPS
            worker_fn = lambda emit, cancel_ev: run_bootstrap(
                paths=self._paths, hw=hw, on_progress=emit, cancel_event=cancel_ev
            )
            w, h = 560, 540

        self._base_w = w
        self._base_h = h
        self._frame = SetupFrame(
            self,
            hw,
            title=title,
            subtitle=subtitle,
            steps=steps,
            worker_fn=worker_fn,
            on_complete=self._finish_ok,
            on_cancel=self._close_clean,
            on_log_toggle=self._on_log_toggle,
            autostart=True,
        )
        self._frame.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.update_idletasks()
        mx = master.winfo_rootx() + (master.winfo_width() - w) // 2
        my = master.winfo_rooty() + (master.winfo_height() - h) // 2
        self.geometry(f"{w}x{h}+{max(40, mx)}+{max(40, my)}")
        _apply_crimson_titlebar(self)
        self.deiconify()
        self.lift()
        self.focus_force()
        self.grab_set()

    def _on_log_toggle(self, expanded: bool) -> None:
        cur_w = max(self.winfo_width(), 360)
        new_h = self._base_h + (135 if expanded else 0)
        self.geometry(f"{cur_w}x{new_h}")

    def _close_clean(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def _finish_ok(self) -> None:
        cb = self._on_complete
        self._close_clean()
        if cb is not None:
            cb()

    def _on_close(self) -> None:
        self._frame._handle_cancel()
        if not (self._frame._thread and self._frame._thread.is_alive()):
            self._close_clean()
