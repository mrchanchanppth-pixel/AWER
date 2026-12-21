"""StemStudio AI — Responsive Deep Crimson desktop workstation (CustomTkinter)."""

from __future__ import annotations

import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

from bootstrap import (
    default_runtime_paths,
    get_missing_models,
    has_dev_venv,
    inject_bin_into_env,
    is_setup_complete,
    load_models_manifest,
    resolve_runtime_binaries,
)
from hardware import (
    HardwareInfo,
    MediaInfo,
    detect_hardware,
    get_total_ram_gb,
    is_low_ram,
    probe_media,
    resolve_compute_env,
)
from settings_manager import APP_DIR, AppSettings, load_settings, save_settings
from setup_ui import CollapsibleLogConsole, SetupFrame, SetupModal
from theme import (
    ACCENT,
    ACCENT_HOVER,
    ACCENT_TEXT,
    BG,
    BORDER,
    BORDER_HOVER,
    CARD,
    DANGER,
    DANGER_BG,
    DANGER_BORDER,
    DOT_GPU,
    DOT_OK,
    DOT_WARN,
    DWM_BORDER_COLOR,
    DWM_CAPTION_COLOR,
    PROGRESS_FILL,
    SURFACE,
    SURFACE_ALT,
    SURFACE_HOVER,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    make_switch_kwargs,
    read_app_version,
    resource_root,
)
from updater import (
    UpdateInfo,
    UpdateSecurityError,
    check_for_update,
    download_and_verify_installer,
    launch_silent_installer,
)

# Optional native drag-and-drop support
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _HAS_DND = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    _HAS_DND = False

# Optional non-blocking audio playback
try:
    import sounddevice as sd
    import soundfile as sf

    _HAS_SD = True
except Exception:
    sd = None
    sf = None
    _HAS_SD = False

if os.name == "nt":
    import winsound
else:
    winsound = None

SUPPORTED_EXTS = {".mp4", ".mkv", ".mov", ".mp3", ".wav", ".flac", ".m4a"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROGRESS_RE = re.compile(r"\[PROGRESS\]\s*(\d{1,3})%\s*(.*)", re.IGNORECASE)
_TQDM_RE = re.compile(r"(\d{1,3})%\|")

SEPARATE_SCRIPT = resource_root() / "separate_stems.py"
DEFAULT_WORK_DIR = Path(os.environ.get("LOCALAPPDATA") or str(APP_DIR)) / "StemStudioAI" / "work"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def sanitize_stem_name(path_str: str) -> str:
    stem = Path(path_str).stem
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", stem).strip("_")
    return cleaned or "audio"


def apply_windows_dark_titlebar(window: tk.Misc) -> None:
    """Tint the native Windows title bar Deep Crimson to match #1C090C."""
    if os.name != "nt":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        dark_mode = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode)
        )
        caption_color = ctypes.c_int(DWM_CAPTION_COLOR)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 35, ctypes.byref(caption_color), ctypes.sizeof(caption_color)
        )
        border_color = ctypes.c_int(DWM_BORDER_COLOR)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 34, ctypes.byref(border_color), ctypes.sizeof(border_color)
        )
    except Exception:
        pass


def build_separation_command(
    input_path: Path,
    settings: AppSettings,
    work_dir: Path = DEFAULT_WORK_DIR,
    python_exe: str = sys.executable,
    models_dir: Optional[Path] = None,
) -> list[str]:
    """Construct exact separate_stems.py CLI arguments for Low or High mode."""
    out_dir = settings.resolved_output_dir(APP_DIR)
    target_models_dir = models_dir or settings.resolved_models_dir()

    cmd = [
        python_exe,
        "-u",
        str(SEPARATE_SCRIPT),
        "--input",
        str(input_path),
        "--output-dir",
        str(out_dir),
        "--work-dir",
        str(work_dir),
        "--pre-gain-db",
        "-1.0",
        "--stem-label",
        "guitar",
        "--model-dir",
        str(target_models_dir),
    ]

    if settings.mode == "high":
        cmd.extend(
            [
                "--engine",
                "roformer",
                "--mode",
                "bleedless",
                "--dereverb-engine",
                "roformer",
                "--overlap",
                str(settings.roformer_overlap),
            ]
        )
    else:
        cmd.extend(
            [
                "--engine",
                "mdx",
                "--mode",
                "ensemble",
                "--mdx-overlap",
                str(settings.mdx_overlap),
                "--dereverb-engine",
                "vr",
            ]
        )

    cmd.append("--dereverb" if settings.dry_vocals else "--no-dereverb")
    cmd.append("--preserve-guitar" if settings.preserve_guitar else "--no-preserve-guitar")
    if settings.keep_raw_vocals:
        cmd.append("--keep-raw-vocals")

    return cmd


def parse_progress_line(line: str, current_pct: int) -> tuple[Optional[int], Optional[str]]:
    """Parse structured [PROGRESS] or tqdm progress lines safely."""
    text = line.strip()
    if not text:
        return None, None

    m = _PROGRESS_RE.match(text)
    if m:
        pct = max(0, min(100, int(m.group(1))))
        msg = m.group(2).strip() or f"Processing... {pct}%"
        return pct, msg

    tm = _TQDM_RE.search(text)
    if tm:
        sub_pct = max(0, min(100, int(tm.group(1))))
        if 20 <= current_pct < 50:
            mapped = 22 + int(sub_pct * 0.26)
            return max(current_pct, mapped), f"Separating stems... {mapped}%"
        if 50 <= current_pct < 80:
            mapped = 56 + int(sub_pct * 0.24)
            return max(current_pct, mapped), f"Separating vocals... {mapped}%"
        if 80 <= current_pct < 95:
            mapped = 82 + int(sub_pct * 0.12)
            return max(current_pct, mapped), f"Applying DeReverb... {mapped}%"

    low = text.lower()
    if "loading model" in low:
        return None, "Loading model..."
    if "downloading" in low:
        return None, "Downloading model..."
    return None, None


def reveal_in_explorer(
    file_path: str | Path,
    *,
    _popen=None,
    _startfile=None,
) -> tuple[str, list[str] | str]:
    """Reveal an exact file in Windows Explorer (or open its folder if missing).

    Always normalizes paths with os.path.normpath(os.path.abspath(...)) using
    Windows backslashes so Explorer never falls back to Documents.
    """
    abs_file = os.path.normpath(os.path.abspath(str(file_path)))
    abs_dir = abs_file if os.path.isdir(abs_file) else os.path.dirname(abs_file)
    popen_fn = _popen or subprocess.Popen
    startfile_fn = _startfile or getattr(os, "startfile", None)

    if os.path.isfile(abs_file):
        if os.name == "nt":
            cmd = ["explorer.exe", f"/select,{abs_file}"]
            popen_fn(cmd, creationflags=_NO_WINDOW)
            return ("select", cmd)
        popen_fn(["xdg-open", abs_dir])
        return ("dir", abs_dir)

    if os.path.isdir(abs_dir):
        if os.name == "nt" and startfile_fn is not None:
            startfile_fn(abs_dir)
            return ("dir", abs_dir)
        popen_fn(["xdg-open", abs_dir])
        return ("dir", abs_dir)

    return ("missing", abs_file)


def unique_download_path(target_dir: Path, filename: str) -> Path:
    """Return collision-safe path in target_dir: name.wav -> name (1).wav -> name (2).wav."""
    candidate = target_dir / filename
    if not candidate.exists():
        return candidate
    p = Path(filename)
    stem, suffix = p.stem, p.suffix
    idx = 1
    while True:
        alt = target_dir / f"{stem} ({idx}){suffix}"
        if not alt.exists():
            return alt
        idx += 1


def save_stem_to_downloads(src_path: str | Path, downloads_dir: Optional[Path] = None) -> Path:
    """Copy a completed stem WAV safely into %USERPROFILE%\\Downloads without overwriting."""
    src = Path(os.path.normpath(os.path.abspath(str(src_path))))
    if not src.is_file():
        raise FileNotFoundError(f"Stem file not found: {src}")
    dest_dir = downloads_dir or Path(os.path.normpath(os.path.join(os.path.expanduser("~"), "Downloads")))
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = unique_download_path(dest_dir, src.name)
    shutil.copy2(str(src), str(dest))
    return Path(os.path.normpath(os.path.abspath(str(dest))))


# ---------------------------------------------------------------------------
# Crisp Supersampled Vector-Style Icons
# ---------------------------------------------------------------------------
class IconFactory:
    """Generates clean anti-aliased icons as CTkImage using Pillow."""

    @staticmethod
    def _hex_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
        c = color.lstrip("#")
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)

    @classmethod
    def waveform(cls, size: int = 18, color: str = TEXT_PRIMARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rgba = cls._hex_rgba(color)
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

    @classmethod
    def file_doc(cls, size: int = 38, color: str = TEXT_SECONDARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rgba = cls._hex_rgba(color)
        stroke = max(2, int(s * 0.055))
        left, right = int(s * 0.22), int(s * 0.78)
        top, bot = int(s * 0.12), int(s * 0.88)
        fold = int(s * 0.22)
        pts = [
            (left, top),
            (right - fold, top),
            (right, top + fold),
            (right, bot),
            (left, bot),
        ]
        d.polygon(pts, outline=rgba, width=stroke)
        d.line([(right - fold, top), (right - fold, top + fold), (right, top + fold)], fill=rgba, width=stroke)
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))

    @classmethod
    def gear(cls, size: int = 18, color: str = TEXT_SECONDARY) -> ctk.CTkImage:
        import math

        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rgba = cls._hex_rgba(color)
        cx = cy = s / 2.0
        r_outer = s * 0.42
        r_inner = s * 0.30
        teeth = 8
        pts = []
        for i in range(teeth * 2):
            ang = (i * math.pi) / teeth
            a0 = ang - 0.18
            a1 = ang + 0.18
            r = r_outer if i % 2 == 0 else r_inner
            pts.append((cx + math.cos(a0) * r, cy + math.sin(a0) * r))
            pts.append((cx + math.cos(a1) * r, cy + math.sin(a1) * r))
        d.polygon(pts, outline=rgba, width=max(2, int(s * 0.065)))
        r_hole = s * 0.14
        d.ellipse([cx - r_hole, cy - r_hole, cx + r_hole, cy + r_hole], outline=rgba, width=max(2, int(s * 0.065)))
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))

    @classmethod
    def play(cls, size: int = 14, color: str = TEXT_PRIMARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pts = [(s * 0.24, s * 0.14), (s * 0.84, s * 0.50), (s * 0.24, s * 0.86)]
        d.polygon(pts, fill=cls._hex_rgba(color))
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))

    @classmethod
    def stop(cls, size: int = 14, color: str = TEXT_PRIMARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        m = s * 0.20
        d.rounded_rectangle([m, m, s - m, s - m], radius=s * 0.10, fill=cls._hex_rgba(color))
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))

    @classmethod
    def folder(cls, size: int = 15, color: str = TEXT_SECONDARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pts = [
            (s * 0.12, s * 0.26),
            (s * 0.42, s * 0.26),
            (s * 0.52, s * 0.36),
            (s * 0.88, s * 0.36),
            (s * 0.88, s * 0.80),
            (s * 0.12, s * 0.80),
        ]
        d.polygon(pts, outline=cls._hex_rgba(color), width=max(2, int(s * 0.085)))
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))

    @classmethod
    def download(cls, size: int = 15, color: str = TEXT_SECONDARY) -> ctk.CTkImage:
        scale = 4
        s = size * scale
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        rgba = cls._hex_rgba(color)
        stroke = max(2, int(s * 0.085))
        cx = s * 0.50
        d.line([(cx, s * 0.16), (cx, s * 0.62)], fill=rgba, width=stroke)
        d.line([(cx - s * 0.19, s * 0.45), (cx, s * 0.64), (cx + s * 0.19, s * 0.45)], fill=rgba, width=stroke)
        d.line(
            [(s * 0.18, s * 0.68), (s * 0.18, s * 0.82), (s * 0.82, s * 0.82), (s * 0.82, s * 0.68)],
            fill=rgba,
            width=stroke,
        )
        out = img.resize((size, size), Image.Resampling.LANCZOS)
        return ctk.CTkImage(light_image=out, dark_image=out, size=(size, size))


# ---------------------------------------------------------------------------
# Non-blocking Audio Preview Player
# ---------------------------------------------------------------------------
class AudioPreviewPlayer:
    """Plays generated WAV stems without blocking the Tkinter event loop."""

    def __init__(self, on_stopped: Callable[[], None]) -> None:
        self._on_stopped = on_stopped
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.playing_key: Optional[str] = None

    def toggle(self, key: str, wav_path: Path) -> bool:
        if self.playing_key == key:
            self.stop()
            return False
        self.stop()
        if not wav_path.exists():
            return False

        self._stop_event.clear()
        self.playing_key = key

        if _HAS_SD:
            self._thread = threading.Thread(target=self._play_sounddevice, args=(key, wav_path), daemon=True)
            self._thread.start()
            return True

        if winsound is not None:
            try:
                winsound.PlaySound(str(wav_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                return True
            except Exception:
                self.playing_key = None
                return False

        self.playing_key = None
        return False

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            self.playing_key = None
        if winsound is not None and not _HAS_SD:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass

    def _play_sounddevice(self, key: str, wav_path: Path) -> None:
        try:
            with sf.SoundFile(str(wav_path), mode="r") as f:
                block_size = 2048
                with sd.OutputStream(
                    samplerate=f.samplerate,
                    channels=min(2, max(1, f.channels)),
                    dtype="float32",
                ) as stream:
                    while not self._stop_event.is_set():
                        data = f.read(block_size, dtype="float32", always_2d=True)
                        if data.shape[0] == 0:
                            break
                        if data.shape[1] > 2:
                            data = data[:, :2]
                        stream.write(data)
        except Exception:
            pass
        finally:
            should_notify = False
            with self._lock:
                if self.playing_key == key:
                    self.playing_key = None
                    should_notify = True
            if should_notify:
                self._on_stopped()


# ---------------------------------------------------------------------------
# Background Separation Worker
# ---------------------------------------------------------------------------
class SeparationWorker:
    """Runs separate_stems.py in a background subprocess and streams events."""

    def __init__(self, event_queue: queue.Queue) -> None:
        self._queue = event_queue
        self._proc: Optional[subprocess.Popen] = None
        self._cancelled = False
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, cmd: list[str], env: dict[str, str], work_dir: Path, auto_clean: bool) -> None:
        self._cancelled = False
        self._thread = threading.Thread(
            target=self._run,
            args=(cmd, env, work_dir, auto_clean),
            daemon=True,
        )
        self._thread.start()

    def cancel(self) -> None:
        self._cancelled = True
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        capture_output=True,
                        creationflags=_NO_WINDOW,
                    )
                else:
                    proc.kill()
        except Exception:
            pass

    def _run(self, cmd: list[str], env: dict[str, str], work_dir: Path, auto_clean: bool) -> None:
        current_pct = 0
        output_lines: list[str] = []
        try:
            self._queue.put(("log", "$ " + " ".join(cmd)))
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=str(resource_root()),
                env=env,
                encoding="utf-8",
                errors="replace",
                creationflags=_NO_WINDOW,
            )
            with self._lock:
                self._proc = proc

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if self._cancelled:
                    break
                line = raw_line.rstrip("\r\n")
                output_lines.append(line)
                if line.strip():
                    self._queue.put(("log", line))
                pct, msg = parse_progress_line(line, current_pct)
                if pct is not None:
                    current_pct = pct
                if pct is not None or msg is not None:
                    self._queue.put(("progress", current_pct, msg or f"Processing... {current_pct}%"))

            rc = proc.wait()
            if self._cancelled:
                self._queue.put(("cancelled", None))
                return

            if rc != 0:
                tail = "\n".join(output_lines[-8:]).strip()
                self._queue.put(("error", f"Separation failed (exit {rc}).\n{tail}"))
                return

            report = self._extract_json_report("\n".join(output_lines))
            self._queue.put(("done", report))
        except Exception as exc:
            if self._cancelled:
                self._queue.put(("cancelled", None))
            else:
                self._queue.put(("error", str(exc)))
        finally:
            with self._lock:
                self._proc = None
            if auto_clean and work_dir.exists():
                try:
                    shutil.rmtree(work_dir, ignore_errors=True)
                except Exception:
                    pass

    @staticmethod
    def _extract_json_report(full_text: str) -> Optional[dict]:
        start = full_text.rfind('{\n  "status"')
        if start == -1:
            start = full_text.rfind("{")
        if start == -1:
            return None
        try:
            return json.loads(full_text[start:])
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Flicker-Free Modal Base Helper
# ---------------------------------------------------------------------------
class _CrimsonModal(ctk.CTkToplevel):
    """Base modal eliminating CustomTkinter 6.0.0 Windows RDP redraw flicker."""

    def _windows_set_titlebar_color(self, color_mode: str) -> None:
        pass

    def _present_centered(self, master: tk.Misc, width: int, height: int) -> None:
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w = min(width, max(340, sw - 40))
        h = min(height, max(240, sh - 60))
        mx = master.winfo_rootx() + (master.winfo_width() - w) // 2
        my = master.winfo_rooty() + (master.winfo_height() - h) // 2
        self.geometry(f"{w}x{h}+{max(20, mx)}+{max(20, my)}")
        apply_windows_dark_titlebar(self)
        self.deiconify()
        self.lift()
        self.focus_force()
        self.grab_set()

    def _close_modal(self) -> None:
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


# ---------------------------------------------------------------------------
# Settings Modal (Scrollable, Responsive, Hardware Info, Updates)
# ---------------------------------------------------------------------------
class SettingsModal(_CrimsonModal):
    """Deep Crimson Settings dialog with Blue ON / Green OFF switches."""

    def __init__(
        self,
        master: "StemStudioApp",
        settings: AppSettings,
        hw: HardwareInfo,
        on_save: Callable[[AppSettings], None],
        on_repair: Optional[Callable[[], None]] = None,
        on_open_models: Optional[Callable[[], None]] = None,
        on_check_updates: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(master)
        self.withdraw()
        self._settings = settings
        self._hw = hw
        self._on_save = on_save
        self._on_repair = on_repair
        self._on_open_models = on_open_models
        self._on_check_updates = on_check_updates

        self.title("Settings")
        self.configure(fg_color=BG)
        self.resizable(True, True)
        self.minsize(340, 380)
        self.transient(master)
        self.bind("<Escape>", lambda _e: self._close_modal())
        self.protocol("WM_DELETE_WINDOW", self._close_modal)

        self._build_ui()
        self._present_centered(master, 540, 560)

    def _build_ui(self) -> None:
        # Header
        hdr = ctk.CTkFrame(self, fg_color=SURFACE, height=52, corner_radius=0)
        hdr.pack(fill="x")
        hdr.pack_propagate(False)
        ctk.CTkLabel(
            hdr,
            text=f"Settings  ·  v{read_app_version()}",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left", padx=20)
        ctk.CTkButton(
            hdr,
            text="✕",
            width=30,
            height=30,
            corner_radius=6,
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(size=13),
            command=self._close_modal,
        ).pack(side="right", padx=14)
        ctk.CTkFrame(self, height=1, fg_color=BORDER).pack(fill="x")

        # Scrollable content
        scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=BG,
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
        )
        scroll.pack(fill="both", expand=True)
        scroll.grid_columnconfigure(0, weight=1)

        card = ctk.CTkFrame(scroll, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        card.grid(row=0, column=0, sticky="ew", padx=16, pady=16)
        card.grid_columnconfigure(0, weight=1)

        row_font = ctk.CTkFont(family="Segoe UI", size=12, weight="bold")
        val_font = ctk.CTkFont(family="Segoe UI", size=12)
        sw_kw = make_switch_kwargs()

        # Output Folder
        ctk.CTkLabel(card, text="Output Folder", font=row_font, text_color=TEXT_SECONDARY, anchor="w").grid(
            row=0, column=0, sticky="w", padx=18, pady=(16, 4)
        )
        out_wrap = ctk.CTkFrame(card, fg_color="transparent")
        out_wrap.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 12))
        out_wrap.grid_columnconfigure(0, weight=1)
        self._out_var = tk.StringVar(value=self._settings.output_dir)
        ctk.CTkEntry(
            out_wrap,
            textvariable=self._out_var,
            height=34,
            corner_radius=8,
            fg_color=SURFACE,
            border_color=BORDER,
            border_width=1,
            text_color=TEXT_PRIMARY,
            font=val_font,
        ).grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkButton(
            out_wrap,
            text="Browse",
            width=76,
            height=34,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=val_font,
            command=self._pick_output_dir,
        ).grid(row=0, column=1)

        # Compute Device (displays detected hardware info here instead of top bar)
        ctk.CTkLabel(card, text="Compute Device", font=row_font, text_color=TEXT_SECONDARY, anchor="w").grid(
            row=2, column=0, sticky="w", padx=18, pady=(0, 4)
        )
        self._auto_label = f"Auto (Detected: {self._hw.detected_mode_label})"
        self._device_choices = {
            self._auto_label: "auto",
            "Force CPU": "cpu",
            "Force NVIDIA GPU": "cuda",
        }
        inv_map = {v: k for k, v in self._device_choices.items()}
        self._device_var = tk.StringVar(value=inv_map.get(self._settings.compute_device, self._auto_label))
        ctk.CTkOptionMenu(
            card,
            values=list(self._device_choices.keys()),
            variable=self._device_var,
            height=34,
            corner_radius=8,
            fg_color=SURFACE,
            button_color=SURFACE_ALT,
            button_hover_color=SURFACE_HOVER,
            dropdown_fg_color=SURFACE,
            dropdown_hover_color=SURFACE_HOVER,
            dropdown_text_color=TEXT_PRIMARY,
            text_color=TEXT_PRIMARY,
            font=val_font,
        ).grid(row=3, column=0, sticky="ew", padx=18, pady=(0, 4))

        ram_gb = get_total_ram_gb()
        hw_detail = f"Hardware: {self._hw.pill_text}  ·  RAM: {ram_gb:.1f} GB" if ram_gb > 0 else f"Hardware: {self._hw.pill_text}"
        ctk.CTkLabel(
            card,
            text=hw_detail,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
            anchor="w",
        ).grid(row=4, column=0, sticky="w", padx=18, pady=(0, 12))

        # Toggle switches (ON = Blue #2563EB, OFF = Green #16A34A)
        toggles_box = ctk.CTkFrame(card, fg_color=SURFACE, corner_radius=10, border_width=1, border_color=BORDER)
        toggles_box.grid(row=5, column=0, sticky="ew", padx=18, pady=(0, 12))
        toggles_box.grid_columnconfigure(0, weight=1)

        self._clean_var = tk.BooleanVar(value=self._settings.auto_clean_work)
        ctk.CTkSwitch(
            toggles_box,
            text="Auto-clean Temp Folder",
            variable=self._clean_var,
            text_color=TEXT_PRIMARY,
            font=val_font,
            **sw_kw,
        ).grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 8))

        self._raw_var = tk.BooleanVar(value=self._settings.keep_raw_vocals)
        ctk.CTkSwitch(
            toggles_box,
            text="Keep Raw Vocals (pre-DeReverb)",
            variable=self._raw_var,
            text_color=TEXT_PRIMARY,
            font=val_font,
            **sw_kw,
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=8)

        self._auto_update_var = tk.BooleanVar(value=self._settings.auto_check_updates)
        ctk.CTkSwitch(
            toggles_box,
            text="Check for Updates on Startup",
            variable=self._auto_update_var,
            text_color=TEXT_PRIMARY,
            font=val_font,
            **sw_kw,
        ).grid(row=2, column=0, sticky="ew", padx=14, pady=(8, 12))

        # Advanced Overlap
        ov_row = ctk.CTkFrame(card, fg_color="transparent")
        ov_row.grid(row=6, column=0, sticky="ew", padx=18, pady=(0, 10))
        ctk.CTkLabel(ov_row, text="Advanced Overlap", font=row_font, text_color=TEXT_SECONDARY).pack(side="left")

        ov_inputs = ctk.CTkFrame(ov_row, fg_color="transparent")
        ov_inputs.pack(side="right")
        ctk.CTkLabel(ov_inputs, text="MDX", font=val_font, text_color=TEXT_MUTED).pack(side="left", padx=(0, 6))
        self._mdx_var = tk.StringVar(value=str(self._settings.mdx_overlap))
        ctk.CTkEntry(
            ov_inputs,
            textvariable=self._mdx_var,
            width=60,
            height=30,
            corner_radius=8,
            fg_color=SURFACE,
            border_color=BORDER,
            border_width=1,
            text_color=TEXT_PRIMARY,
            justify="center",
            font=val_font,
        ).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(ov_inputs, text="RoFormer", font=val_font, text_color=TEXT_MUTED).pack(side="left", padx=(0, 6))
        self._rof_var = tk.StringVar(value=str(self._settings.roformer_overlap))
        ctk.CTkEntry(
            ov_inputs,
            textvariable=self._rof_var,
            width=52,
            height=30,
            corner_radius=8,
            fg_color=SURFACE,
            border_color=BORDER,
            border_width=1,
            text_color=TEXT_PRIMARY,
            justify="center",
            font=val_font,
        ).pack(side="left")

        # Models Storage path
        ctk.CTkLabel(
            card,
            text=f"Models Storage: {self._settings.models_dir}",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
            anchor="w",
            wraplength=460,
            justify="left",
        ).grid(row=7, column=0, sticky="w", padx=18, pady=(0, 10))

        # Environment & Update action buttons
        env_actions = ctk.CTkFrame(card, fg_color="transparent")
        env_actions.grid(row=8, column=0, sticky="ew", padx=18, pady=(0, 8))

        self._repair_btn = ctk.CTkButton(
            env_actions,
            text="Repair Environment",
            height=32,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._handle_repair,
        )
        self._repair_btn.pack(side="left", padx=(0, 6), pady=2)

        self._open_models_btn = ctk.CTkButton(
            env_actions,
            text="Open Models Folder",
            height=32,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._handle_open_models,
        )
        self._open_models_btn.pack(side="left", padx=(0, 6), pady=2)

        self._check_update_btn = ctk.CTkButton(
            env_actions,
            text="Check for Updates",
            height=32,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._handle_check_updates,
        )
        self._check_update_btn.pack(side="left", pady=2)

        self._err_label = ctk.CTkLabel(
            card,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=DANGER,
            anchor="w",
        )
        self._err_label.grid(row=9, column=0, sticky="ew", padx=18, pady=(0, 12))

        # Fixed bottom footer
        ctk.CTkFrame(self, height=1, fg_color=BORDER).pack(fill="x")
        footer = ctk.CTkFrame(self, fg_color=SURFACE, height=56, corner_radius=0)
        footer.pack(fill="x")
        footer.pack_propagate(False)

        ctk.CTkButton(
            footer,
            text="Save",
            width=86,
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._save,
        ).pack(side="right", padx=(8, 18), pady=11)
        ctk.CTkButton(
            footer,
            text="Cancel",
            width=86,
            height=34,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._close_modal,
        ).pack(side="right", pady=11)

    def _pick_output_dir(self) -> None:
        initial = str(self._settings.resolved_output_dir(APP_DIR))
        chosen = filedialog.askdirectory(parent=self, initialdir=initial if os.path.isdir(initial) else str(APP_DIR))
        if chosen:
            self._out_var.set(os.path.normpath(os.path.abspath(chosen)))

    def _handle_repair(self) -> None:
        cb = self._on_repair
        self._close_modal()
        if cb is not None:
            cb()

    def _handle_open_models(self) -> None:
        if self._on_open_models is not None:
            self._on_open_models()

    def _handle_check_updates(self) -> None:
        cb = self._on_check_updates
        self._close_modal()
        if cb is not None:
            cb()

    def _save(self) -> None:
        try:
            mdx_val = float(self._mdx_var.get().strip())
            if not (0.0 < mdx_val < 1.0):
                raise ValueError
        except ValueError:
            self._err_label.configure(text="MDX Overlap must be a decimal between 0.01 and 0.99.")
            return

        try:
            rof_val = int(self._rof_var.get().strip())
            if not (1 <= rof_val <= 16):
                raise ValueError
        except ValueError:
            self._err_label.configure(text="RoFormer Overlap must be a whole number between 1 and 16.")
            return

        out_dir = self._out_var.get().strip()
        device_code = self._device_choices.get(self._device_var.get(), "auto")

        updated = AppSettings(
            output_dir=out_dir,
            compute_device=device_code,
            auto_clean_work=bool(self._clean_var.get()),
            keep_raw_vocals=bool(self._raw_var.get()),
            mdx_overlap=round(mdx_val, 3),
            roformer_overlap=rof_val,
            mode=self._settings.mode,
            dry_vocals=self._settings.dry_vocals,
            preserve_guitar=self._settings.preserve_guitar,
            auto_check_updates=bool(self._auto_update_var.get()),
            models_dir=self._settings.models_dir,
        )
        self._on_save(updated)
        self._close_modal()


# ---------------------------------------------------------------------------
# Low-RAM Warning Modal
# ---------------------------------------------------------------------------
class LowRamWarningModal(_CrimsonModal):
    """Deep Crimson confirmation modal warning when High mode is chosen on < 7.5 GB RAM."""

    def __init__(
        self,
        master: tk.Misc,
        ram_gb: float,
        on_use_low: Callable[[], None],
        on_continue: Callable[[], None],
    ) -> None:
        super().__init__(master)
        self.withdraw()
        self._on_use_low = on_use_low
        self._on_continue = on_continue

        self.title("Low Memory Warning")
        self.configure(fg_color=BG)
        self.resizable(False, False)
        self.transient(master)
        self.bind("<Escape>", lambda _e: self._choose_low())
        self.protocol("WM_DELETE_WINDOW", self._choose_low)

        card = ctk.CTkFrame(self, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card,
            text="Low Memory Detected",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(20, 8))

        body_text = (
            f"This PC has {ram_gb:.1f} GB RAM. High mode (RoFormer, ~3.15 GB models) "
            "typically uses 4–6+ GB of memory and may be very slow or run out of memory.\n\n"
            "Low mode (MDX-Net ensemble) is recommended for smooth, reliable separation."
        )
        ctk.CTkLabel(
            card,
            text=body_text,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_SECONDARY,
            wraplength=400,
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=20, pady=(0, 18))

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(0, 18))

        self._use_low_btn = ctk.CTkButton(
            btn_row,
            text="Use Low (Recommended)",
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._choose_low,
        )
        self._use_low_btn.pack(side="right")

        self._continue_btn = ctk.CTkButton(
            btn_row,
            text="Continue Anyway",
            height=34,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._choose_continue,
        )
        self._continue_btn.pack(side="right", padx=(0, 8))

        self._present_centered(master, 470, 232)

    def _choose_low(self) -> None:
        cb = self._on_use_low
        self._close_modal()
        cb()

    def _choose_continue(self) -> None:
        cb = self._on_continue
        self._close_modal()
        cb()


# ---------------------------------------------------------------------------
# Signed Update Available Modal
# ---------------------------------------------------------------------------
class UpdateAvailableModal(_CrimsonModal):
    """Prompts user to download & install a cryptographically verified release."""

    def __init__(self, master: tk.Misc, update: UpdateInfo) -> None:
        super().__init__(master)
        self.withdraw()
        self._update = update
        self._cancel_event = threading.Event()
        self._queue: queue.Queue = queue.Queue()
        self._downloading = False

        self.title("Update Available")
        self.configure(fg_color=BG)
        self.resizable(False, False)
        self.transient(master)
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

        card = ctk.CTkFrame(self, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card,
            text=f"StemStudio AI v{update.version} Available",
            font=ctk.CTkFont(family="Segoe UI", size=16, weight="bold"),
            text_color=TEXT_PRIMARY,
            anchor="w",
        ).pack(fill="x", padx=20, pady=(18, 6))

        ctk.CTkLabel(
            card,
            text="Ed25519 signature verified. Your models and exported WAV files will be preserved.",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=DOT_OK,
            anchor="w",
            wraplength=400,
            justify="left",
        ).pack(fill="x", padx=20, pady=(0, 12))

        self._status = ctk.CTkLabel(
            card,
            text=update.notes or f"Current version: v{read_app_version()}",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_SECONDARY,
            anchor="w",
            wraplength=400,
            justify="left",
        )
        self._status.pack(fill="x", padx=20, pady=(0, 10))

        self._progress = ctk.CTkProgressBar(
            card, height=5, corner_radius=3, fg_color=SURFACE, progress_color=PROGRESS_FILL
        )
        self._progress.set(0.0)
        self._progress.pack(fill="x", padx=20, pady=(0, 16))

        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.pack(fill="x", padx=20, pady=(0, 18))

        self._install_btn = ctk.CTkButton(
            btns,
            text="Update Now",
            height=34,
            corner_radius=8,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._start_download,
        )
        self._install_btn.pack(side="right")

        self._later_btn = ctk.CTkButton(
            btns,
            text="Later",
            height=34,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._on_cancel,
        )
        self._later_btn.pack(side="right", padx=(0, 8))

        self._present_centered(master, 460, 236)
        self.after(60, self._poll)

    def _start_download(self) -> None:
        if self._downloading:
            return
        self._downloading = True
        self._install_btn.configure(state="disabled", text="Downloading…")
        self._status.configure(text="Downloading verified installer...")

        def _worker() -> None:
            try:
                exe = download_and_verify_installer(
                    self._update,
                    on_progress=lambda d, t: self._queue.put(("prog", d, t)),
                    cancel_event=self._cancel_event,
                )
                self._queue.put(("ready", exe))
            except Exception as exc:
                self._queue.put(("err", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                ev = self._queue.get_nowait()
                if ev[0] == "prog":
                    _, d, t = ev
                    frac = min(1.0, d / max(1, t))
                    self._progress.set(frac)
                    self._status.configure(text=f"Downloading... {int(frac * 100)}%")
                elif ev[0] == "ready":
                    _, exe_path = ev
                    self._status.configure(text="SHA-256 verified! Launching installer...", text_color=DOT_OK)
                    launch_silent_installer(exe_path)
                    self._close_modal()
                    return
                elif ev[0] == "err":
                    _, err = ev
                    self._downloading = False
                    self._install_btn.configure(state="normal", text="Retry")
                    self._status.configure(text=f"Update failed: {err}", text_color=DANGER)
        except queue.Empty:
            pass
        if self.winfo_exists():
            self.after(60, self._poll)

    def _on_cancel(self) -> None:
        self._cancel_event.set()
        self._close_modal()


# ---------------------------------------------------------------------------
# Base Window Class with Optional TkinterDnD Support
# ---------------------------------------------------------------------------
if _HAS_DND:
    class _BaseWindow(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.TkdndVersion = TkinterDnD._require(self)
else:
    class _BaseWindow(ctk.CTk):
        pass


# ---------------------------------------------------------------------------
# Main Application Window (Responsive Deep Crimson Studio)
# ---------------------------------------------------------------------------
class StemStudioApp(_BaseWindow):
    """StemStudio AI — Responsive Deep Crimson stem separation workstation."""

    def __init__(self, force_setup: bool = False, ram_gb_override: Optional[float] = None) -> None:
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")
        super().__init__()

        self.title("StemStudio AI")
        self.configure(fg_color=BG)
        self.minsize(360, 560)
        self._center_window(920, 680)
        self.after(20, lambda: apply_windows_dark_titlebar(self))

        self.settings: AppSettings = load_settings()
        self.hw: HardwareInfo = detect_hardware()
        self._ram_gb_override = ram_gb_override
        self._high_ram_confirmed = False
        self.models_manifest: dict = load_models_manifest()
        self.runtime_paths = default_runtime_paths()
        self.runtime = resolve_runtime_binaries(
            APP_DIR, self.runtime_paths, self.settings.resolved_models_dir()
        )
        self._apply_process_bin_path()

        self.media: Optional[MediaInfo] = None
        self.vocals_path: Optional[Path] = None
        self.guitar_path: Optional[Path] = None
        self.ui_state: str = "idle"  # idle | ready | running | done | error | cancelled
        self._main_built = False
        self._setup_frame: Optional[SetupFrame] = None
        self._main_container: Optional[ctk.CTkFrame] = None
        self._resize_after: Optional[str] = None
        self._is_stacked_layout: Optional[bool] = None

        self._event_queue: queue.Queue = queue.Queue()
        self._worker = SeparationWorker(self._event_queue)
        self._player = AudioPreviewPlayer(on_stopped=lambda: self.after(0, self._refresh_output_rows))

        # Pre-rendered icons
        self._ic_wave = IconFactory.waveform(18, TEXT_PRIMARY)
        self._ic_wave_row = IconFactory.waveform(15, TEXT_MUTED)
        self._ic_file = IconFactory.file_doc(38, TEXT_SECONDARY)
        self._ic_gear = IconFactory.gear(18, TEXT_SECONDARY)
        self._ic_play = IconFactory.play(13, TEXT_PRIMARY)
        self._ic_play_dim = IconFactory.play(13, TEXT_MUTED)
        self._ic_stop = IconFactory.stop(12, TEXT_PRIMARY)
        self._ic_download = IconFactory.download(15, TEXT_SECONDARY)
        self._ic_download_dim = IconFactory.download(15, TEXT_MUTED)
        self._ic_folder = IconFactory.folder(15, TEXT_SECONDARY)
        self._ic_folder_dim = IconFactory.folder(15, TEXT_MUTED)

        needs_setup = force_setup or (
            not is_setup_complete(self.runtime_paths, self.models_manifest)
            and not has_dev_venv(APP_DIR)
        )
        if needs_setup:
            self._show_setup_screen()
        else:
            self._show_main_screen()
            if self.settings.auto_check_updates and not force_setup:
                self.after(2500, lambda: self._check_updates_async(silent_if_current=True))

        self.bind("<Configure>", self._schedule_responsive_layout)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, self._poll_events)

    def _apply_process_bin_path(self) -> None:
        if self.runtime.bin_dir is not None and self.runtime.bin_dir.exists():
            os.environ["PATH"] = inject_bin_into_env(os.environ, self.runtime.bin_dir)["PATH"]

    def _refresh_runtime(self) -> None:
        self.runtime = resolve_runtime_binaries(
            APP_DIR, self.runtime_paths, self.settings.resolved_models_dir()
        )
        self._apply_process_bin_path()

    def _show_setup_screen(self) -> None:
        if self._main_container is not None:
            self._main_container.pack_forget()
        self._setup_frame = SetupFrame(
            self,
            self.hw,
            on_complete=self._on_setup_completed,
            autostart=True,
        )
        self._setup_frame.pack(fill="both", expand=True)

    def _on_setup_completed(self) -> None:
        if self._setup_frame is not None:
            self._setup_frame.destroy()
            self._setup_frame = None
        self._refresh_runtime()
        self._show_main_screen()

    def _show_main_screen(self) -> None:
        if not self._main_built:
            self._main_container = ctk.CTkFrame(self, fg_color=BG)
            self._main_container.pack(fill="both", expand=True)
            self._build_layout(self._main_container)
            self._apply_mode_ui(self.settings.mode)
            self._apply_switch_ui()
            self._set_ui_state("idle")
            self._refresh_output_rows()
            self._register_dnd()
            self._main_built = True
            self.after(40, self._apply_responsive_layout)
        elif self._main_container is not None:
            self._main_container.pack(fill="both", expand=True)

    def _center_window(self, w: int, h: int) -> None:
        self.update_idletasks()
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        ww = min(w, max(360, sw - 40))
        hh = min(h, max(560, sh - 80))
        x = max(0, (sw - ww) // 2)
        y = max(0, (sh - hh) // 2)
        self.geometry(f"{ww}x{hh}+{x}+{y}")

    def _build_layout(self, root: tk.Misc) -> None:
        # Clean Top Bar: logo + title left, Settings gear right (NO CPU pill)
        topbar = ctk.CTkFrame(root, fg_color=SURFACE, height=58, corner_radius=0)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)

        brand = ctk.CTkFrame(topbar, fg_color="transparent")
        brand.pack(side="left", padx=20, pady=10)
        ctk.CTkLabel(brand, text="", image=self._ic_wave).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(
            brand,
            text="StemStudio AI",
            font=ctk.CTkFont(family="Segoe UI", size=17, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack(side="left")

        self._settings_btn = ctk.CTkButton(
            topbar,
            text="",
            image=self._ic_gear,
            width=36,
            height=36,
            corner_radius=8,
            fg_color="transparent",
            hover_color=SURFACE_HOVER,
            command=self._open_settings,
        )
        self._settings_btn.pack(side="right", padx=16, pady=11)

        ctk.CTkFrame(root, height=1, fg_color=BORDER).pack(fill="x")

        # Smooth scrollable container so NO button/row/toggle is ever clipped
        self._main_scroll = ctk.CTkScrollableFrame(
            root,
            fg_color=BG,
            scrollbar_button_color=BORDER,
            scrollbar_button_hover_color=SURFACE_HOVER,
        )
        self._main_scroll.pack(fill="both", expand=True)
        self._main_scroll.grid_columnconfigure(0, weight=1)

        content = ctk.CTkFrame(self._main_scroll, fg_color="transparent")
        content.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 22))
        content.grid_columnconfigure(0, weight=1)
        self._content_frame = content

        # Drop / Browse Card
        self._drop_card = ctk.CTkFrame(
            content,
            height=188,
            corner_radius=14,
            fg_color=CARD,
            border_width=1,
            border_color=BORDER,
        )
        self._drop_card.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        self._drop_card.pack_propagate(False)
        self._drop_card.grid_propagate(False)
        self._build_drop_empty()

        # Controls card (Mode slider + Blue ON / Green OFF CTkSwitches)
        controls_card = ctk.CTkFrame(
            content,
            corner_radius=14,
            fg_color=CARD,
            border_width=1,
            border_color=BORDER,
        )
        controls_card.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        controls_card.grid_columnconfigure(0, weight=1)

        # Mode Switch (ONLY Low & High — NO Fast mode)
        self._mode_track = ctk.CTkFrame(
            controls_card,
            width=260,
            height=40,
            corner_radius=20,
            fg_color=SURFACE,
            border_width=1,
            border_color=BORDER,
        )
        self._mode_track.grid(row=0, column=0, pady=(16, 12))
        self._mode_track.pack_propagate(False)

        self._btn_low = ctk.CTkButton(
            self._mode_track,
            text="Low",
            width=124,
            height=32,
            corner_radius=16,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=lambda: self._set_mode("low"),
        )
        self._btn_low.place(x=4, y=4)

        self._btn_high = ctk.CTkButton(
            self._mode_track,
            text="High",
            width=124,
            height=32,
            corner_radius=16,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=lambda: self._set_mode("high"),
        )
        self._btn_high.place(x=132, y=4)

        # Two crisp CTkSwitch toggles (ON = Blue #2563EB, OFF = Green #16A34A)
        self._switches_frame = ctk.CTkFrame(controls_card, fg_color="transparent")
        self._switches_frame.grid(row=1, column=0, pady=(0, 14))

        sw_kw = make_switch_kwargs()
        self._dry_var = tk.BooleanVar(value=self.settings.dry_vocals)
        self._switch_dry = ctk.CTkSwitch(
            self._switches_frame,
            text="Dry Vocals",
            variable=self._dry_var,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_toggle_dry_vocals,
            **sw_kw,
        )
        self._guitar_var = tk.BooleanVar(value=self.settings.preserve_guitar)
        self._switch_guitar = ctk.CTkSwitch(
            self._switches_frame,
            text="Preserve Guitar",
            variable=self._guitar_var,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            command=self._on_toggle_preserve_guitar,
            **sw_kw,
        )
        self._switch_dry.pack(side="left", padx=(0, 22))
        self._switch_guitar.pack(side="left")

        # Non-blocking Low-RAM warning banner (hidden unless RAM < 7.5 GB and High mode active)
        self._low_ram_banner = ctk.CTkFrame(
            controls_card,
            corner_radius=8,
            fg_color=DANGER_BG,
            border_width=1,
            border_color=DANGER_BORDER,
        )
        self._low_ram_banner_lbl = ctk.CTkLabel(
            self._low_ram_banner,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=DANGER,
            wraplength=420,
            justify="left",
            anchor="w",
        )
        self._low_ram_banner_lbl.pack(fill="x", padx=12, pady=8)

        # Action Row (responsive: side-by-side >= 520px, stacked < 520px)
        self._action_frame = ctk.CTkFrame(content, fg_color="transparent")
        self._action_frame.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self._action_frame.grid_columnconfigure(0, weight=1)

        self._start_btn = ctk.CTkButton(
            self._action_frame,
            text="Start",
            height=42,
            corner_radius=10,
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            text_color=ACCENT_TEXT,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            state="disabled",
            command=self._on_start_clicked,
        )
        self._secondary_action_btn = ctk.CTkButton(
            self._action_frame,
            text="Cancel",
            height=42,
            corner_radius=10,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            state="disabled",
            command=self._on_secondary_action,
        )

        # Progress bar + status
        self._progress = ctk.CTkProgressBar(
            content,
            height=6,
            corner_radius=3,
            fg_color=SURFACE,
            progress_color=PROGRESS_FILL,
        )
        self._progress.set(0.0)
        self._progress.grid(row=3, column=0, sticky="ew", pady=(0, 6))

        self._status_label = ctk.CTkLabel(
            content,
            text="Select an audio or video file to begin.",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color=TEXT_MUTED,
            wraplength=520,
            justify="center",
        )
        self._status_label.grid(row=4, column=0, sticky="ew", pady=(0, 8))

        # Collapsible live log console (collapsed by default)
        self.log_console = CollapsibleLogConsole(content, height=130)
        self.log_console.grid(row=5, column=0, sticky="ew", pady=(0, 14))

        # Outputs section header
        out_hdr = ctk.CTkFrame(content, fg_color="transparent")
        out_hdr.grid(row=6, column=0, sticky="ew", pady=(4, 8))
        ctk.CTkLabel(
            out_hdr,
            text="Output Stems",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=TEXT_SECONDARY,
        ).pack(side="left")

        self._save_all_btn = ctk.CTkButton(
            out_hdr,
            text="Save All to Downloads",
            height=28,
            corner_radius=7,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            state="disabled",
            command=self._save_all_to_downloads,
        )
        self._save_all_btn.pack(side="right")

        self._vocals_row = self._create_output_row(content, "vocals", "vocals.wav")
        self._vocals_row["frame"].grid(row=7, column=0, sticky="ew", pady=(0, 8))

        self._guitar_row = self._create_output_row(content, "guitar", "guitar.wav")
        self._guitar_row["frame"].grid(row=8, column=0, sticky="ew")

    def _create_output_row(self, parent: tk.Misc, key: str, placeholder: str) -> dict:
        row = ctk.CTkFrame(
            parent,
            corner_radius=10,
            fg_color=CARD,
            border_width=1,
            border_color=BORDER,
        )
        row.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(row, text="", image=self._ic_wave_row).grid(row=0, column=0, padx=(14, 8), pady=12)

        name_lbl = ctk.CTkLabel(
            row,
            text=placeholder,
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color=TEXT_MUTED,
            anchor="w",
            justify="left",
            wraplength=240,
        )
        name_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 6), pady=10)

        saved_lbl = ctk.CTkLabel(
            row,
            text="",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color=DOT_GPU,
        )
        saved_lbl.grid(row=0, column=2, padx=(0, 4))

        btn_bar = ctk.CTkFrame(row, fg_color="transparent")
        btn_bar.grid(row=0, column=3, padx=(0, 8), pady=6)

        play_btn = ctk.CTkButton(
            btn_bar,
            text="",
            image=self._ic_play_dim,
            width=32,
            height=32,
            corner_radius=7,
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            state="disabled",
            command=lambda k=key: self._toggle_play(k),
        )
        play_btn.pack(side="left", padx=(0, 4))

        download_btn = ctk.CTkButton(
            btn_bar,
            text="",
            image=self._ic_download_dim,
            width=32,
            height=32,
            corner_radius=7,
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            state="disabled",
            command=lambda k=key: self._save_to_downloads(k),
        )
        download_btn.pack(side="left", padx=(0, 4))

        folder_btn = ctk.CTkButton(
            btn_bar,
            text="",
            image=self._ic_folder_dim,
            width=32,
            height=32,
            corner_radius=7,
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            state="disabled",
            command=lambda k=key: self._open_output_folder(k),
        )
        folder_btn.pack(side="left")

        return {
            "frame": row,
            "name": name_lbl,
            "saved": saved_lbl,
            "play": play_btn,
            "download": download_btn,
            "folder": folder_btn,
            "btn_bar": btn_bar,
        }

    # ------------------------------------------------------------------
    # Debounced Responsive Layout Handler
    # ------------------------------------------------------------------
    def _schedule_responsive_layout(self, _event=None) -> None:
        if not self._main_built:
            return
        if self._resize_after is not None:
            try:
                self.after_cancel(self._resize_after)
            except Exception:
                pass
        self._resize_after = self.after(60, self._apply_responsive_layout)

    def _apply_responsive_layout(self) -> None:
        self._resize_after = None
        if not self._main_built or not self.winfo_exists():
            return
        width = max(340, self.winfo_width())
        stacked = width < 520

        # Reflow action buttons: stacked vertically < 520px, side-by-side >= 520px
        if stacked != self._is_stacked_layout:
            self._is_stacked_layout = stacked
            self._start_btn.grid_forget()
            self._secondary_action_btn.grid_forget()
            if stacked:
                self._action_frame.grid_columnconfigure(0, weight=1)
                self._action_frame.grid_columnconfigure(1, weight=0)
                self._start_btn.grid(row=0, column=0, sticky="ew", pady=(0, 8))
                self._secondary_action_btn.grid(row=1, column=0, sticky="ew")
                # Also stack switches cleanly on narrow screens
                self._switch_dry.pack_forget()
                self._switch_guitar.pack_forget()
                self._switch_dry.pack(side="top", anchor="w", pady=(0, 8))
                self._switch_guitar.pack(side="top", anchor="w")
            else:
                self._action_frame.grid_columnconfigure(0, weight=2)
                self._action_frame.grid_columnconfigure(1, weight=1)
                self._start_btn.grid(row=0, column=0, sticky="ew", padx=(0, 8))
                self._secondary_action_btn.grid(row=0, column=1, sticky="ew")
                self._switch_dry.pack_forget()
                self._switch_guitar.pack_forget()
                self._switch_dry.pack(side="left", padx=(0, 22))
                self._switch_guitar.pack(side="left")

        wrap = max(240, width - 92)
        self._status_label.configure(wraplength=wrap)
        self._low_ram_banner_lbl.configure(wraplength=max(220, width - 110))
        row_wrap = max(110, width - 220)
        self._vocals_row["name"].configure(wraplength=row_wrap)
        self._guitar_row["name"].configure(wraplength=row_wrap)

    # ------------------------------------------------------------------
    # Drop Card
    # ------------------------------------------------------------------
    def _clear_drop_card(self) -> None:
        for child in self._drop_card.winfo_children():
            child.destroy()

    def _build_drop_empty(self) -> None:
        self._clear_drop_card()
        inner = ctk.CTkFrame(self._drop_card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center")

        icon_lbl = ctk.CTkLabel(inner, text="", image=self._ic_file)
        icon_lbl.pack(pady=(0, 8))
        title_lbl = ctk.CTkLabel(
            inner,
            text="Drop audio or video file",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            text_color=TEXT_PRIMARY,
        )
        title_lbl.pack()
        hint_lbl = ctk.CTkLabel(
            inner,
            text=".mp4  .mkv  .mov  .mp3  .wav  .flac  .m4a",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_MUTED,
        )
        hint_lbl.pack(pady=(3, 12))

        ctk.CTkButton(
            inner,
            text="Browse File",
            width=118,
            height=32,
            corner_radius=8,
            fg_color=SURFACE_ALT,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER_HOVER,
            text_color=TEXT_PRIMARY,
            font=ctk.CTkFont(family="Segoe UI", size=12),
            command=self._browse_file,
        ).pack()

        for widget in (self._drop_card, inner, icon_lbl, title_lbl):
            widget.bind("<Button-1>", lambda _e: self._browse_file())

    def _build_drop_loaded(self, info: MediaInfo) -> None:
        self._clear_drop_card()
        inner = ctk.CTkFrame(self._drop_card, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(inner, text="", image=self._ic_file).pack(pady=(0, 6))
        display_name = info.filename if len(info.filename) <= 34 else info.filename[:31] + "…"
        ctk.CTkLabel(
            inner,
            text=display_name,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color=TEXT_PRIMARY,
        ).pack()
        ctk.CTkLabel(
            inner,
            text=f"({info.duration_text})  ·  {info.sample_rate_text}",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color=TEXT_SECONDARY,
        ).pack(pady=(2, 2))
        ctk.CTkLabel(
            inner,
            text="File loaded successfully",
            font=ctk.CTkFont(family="Segoe UI", size=10),
            text_color=TEXT_MUTED,
        ).pack(pady=(0, 8))

        self._remove_btn = ctk.CTkButton(
            inner,
            text="✕  Remove",
            width=90,
            height=26,
            corner_radius=6,
            fg_color=SURFACE,
            hover_color=SURFACE_HOVER,
            border_width=1,
            border_color=BORDER,
            text_color=TEXT_SECONDARY,
            font=ctk.CTkFont(family="Segoe UI", size=11),
            command=self._remove_file,
        )
        self._remove_btn.pack()

    def _register_dnd(self) -> None:
        if not _HAS_DND:
            return
        try:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", self._handle_dnd_drop)
            self.dnd_bind("<<DragEnter>>", lambda _e: self._drop_card.configure(border_color=ACCENT_HOVER))
            self.dnd_bind("<<DragLeave>>", lambda _e: self._drop_card.configure(border_color=BORDER))
        except Exception:
            pass

    def _handle_dnd_drop(self, event) -> None:
        self._drop_card.configure(border_color=BORDER)
        if self._worker.is_running:
            return
        raw = getattr(event, "data", "") or ""
        try:
            paths = list(self.tk.splitlist(raw))
        except Exception:
            paths = [raw.strip().strip("{}")]
        if paths:
            self._load_file(Path(paths[0]))

    def _browse_file(self) -> None:
        if self._worker.is_running:
            return
        ext_list = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTS))
        chosen = filedialog.askopenfilename(
            parent=self,
            title="Select Audio or Video File",
            filetypes=[("Media files", ext_list), ("All files", "*.*")],
        )
        if chosen:
            self._load_file(Path(chosen))

    def _load_file(self, path: Path) -> None:
        if not path.exists():
            messagebox.showerror("File not found", f"Could not find:\n{path}", parent=self)
            return
        if path.suffix.lower() not in SUPPORTED_EXTS:
            messagebox.showwarning(
                "Unsupported format",
                f"Supported formats: {', '.join(sorted(SUPPORTED_EXTS))}",
                parent=self,
            )
            return

        self._player.stop()
        info = probe_media(path)
        self.media = info
        self._build_drop_loaded(info)

        out_dir = self.settings.resolved_output_dir(APP_DIR)
        stem = sanitize_stem_name(str(path))
        v_candidate = out_dir / f"{stem}_vocals.wav"
        g_candidate = out_dir / f"{stem}_guitar.wav"
        self.vocals_path = v_candidate if v_candidate.exists() else None
        self.guitar_path = g_candidate if g_candidate.exists() else None

        self._progress.set(0.0)
        self._status_label.configure(text="Ready to separate.", text_color=TEXT_MUTED)
        self._set_ui_state("ready")
        self._refresh_output_rows()
        self.log_console.append(f"[file] Loaded: {path} ({info.duration_text}, {info.sample_rate_text})")

    def _remove_file(self) -> None:
        if self._worker.is_running:
            return
        self._player.stop()
        self.media = None
        self.vocals_path = None
        self.guitar_path = None
        self._build_drop_empty()
        self._progress.set(0.0)
        self._status_label.configure(text="Select an audio or video file to begin.", text_color=TEXT_MUTED)
        self._set_ui_state("idle")
        self._refresh_output_rows()
        for row in (self._vocals_row, self._guitar_row):
            row["saved"].configure(text="")

    # ------------------------------------------------------------------
    # Mode & Switch Controls
    # ------------------------------------------------------------------
    def _current_ram_gb(self) -> float:
        return get_total_ram_gb() if self._ram_gb_override is None else float(self._ram_gb_override)

    def _update_low_ram_banner(self) -> None:
        ram = self._current_ram_gb()
        if self.settings.mode == "high" and is_low_ram(7.5, ram_gb=ram):
            self._low_ram_banner_lbl.configure(
                text=f"⚠ Low RAM ({ram:.1f} GB): High (RoFormer) uses ~4–6+ GB RAM and may be very slow or run out of memory. Low mode is recommended."
            )
            self._low_ram_banner.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        else:
            self._low_ram_banner.grid_forget()

    def _set_mode(self, mode: str) -> None:
        if self._worker.is_running or self.ui_state == "running":
            return
        target = "high" if mode == "high" else "low"
        if target == "high" and not self._high_ram_confirmed and is_low_ram(7.5, ram_gb=self._current_ram_gb()):
            LowRamWarningModal(
                self,
                ram_gb=self._current_ram_gb(),
                on_use_low=lambda: self._commit_mode("low"),
                on_continue=self._confirm_high_ram_and_set,
            )
            return
        self._commit_mode(target)

    def _confirm_high_ram_and_set(self) -> None:
        self._high_ram_confirmed = True
        self._commit_mode("high")

    def _commit_mode(self, mode: str) -> None:
        self.settings.mode = "high" if mode == "high" else "low"
        save_settings(self.settings)
        self._apply_mode_ui(self.settings.mode)
        self._update_low_ram_banner()

    def _apply_mode_ui(self, mode: str) -> None:
        if mode == "high":
            self._btn_low.configure(fg_color="transparent", hover_color=SURFACE_HOVER, text_color=TEXT_SECONDARY)
            self._btn_high.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ACCENT_TEXT)
        else:
            self._btn_low.configure(fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ACCENT_TEXT)
            self._btn_high.configure(fg_color="transparent", hover_color=SURFACE_HOVER, text_color=TEXT_SECONDARY)
        self._update_low_ram_banner()

    def _on_toggle_dry_vocals(self) -> None:
        if self._worker.is_running or self.ui_state == "running":
            self._dry_var.set(self.settings.dry_vocals)
            return
        self.settings.dry_vocals = bool(self._dry_var.get())
        save_settings(self.settings)
        self._apply_switch_ui()

    def _on_toggle_preserve_guitar(self) -> None:
        if self._worker.is_running or self.ui_state == "running":
            self._guitar_var.set(self.settings.preserve_guitar)
            return
        self.settings.preserve_guitar = bool(self._guitar_var.get())
        save_settings(self.settings)
        self._apply_switch_ui()

    def _apply_switch_ui(self) -> None:
        self._dry_var.set(self.settings.dry_vocals)
        self._guitar_var.set(self.settings.preserve_guitar)

    # ------------------------------------------------------------------
    # Strict UI State Machine (Start -> Cancel -> New File)
    # ------------------------------------------------------------------
    def _set_ui_state(self, state: str) -> None:
        """Enforce strict lock: idle | ready | running | done | error | cancelled."""
        self.ui_state = state
        if not self._main_built:
            return

        running = state == "running"
        controls_state = "disabled" if running else "normal"
        self._btn_low.configure(state=controls_state)
        self._btn_high.configure(state=controls_state)
        self._switch_dry.configure(state=controls_state)
        self._switch_guitar.configure(state=controls_state)
        self._settings_btn.configure(state=controls_state)
        if hasattr(self, "_remove_btn") and self._remove_btn.winfo_exists():
            self._remove_btn.configure(state=controls_state)

        if state == "idle":
            self._start_btn.configure(text="Start", state="disabled", fg_color=ACCENT, hover_color=ACCENT_HOVER)
            self._secondary_action_btn.configure(
                text="Cancel",
                state="disabled",
                fg_color=SURFACE_ALT,
                hover_color=SURFACE_HOVER,
                border_color=BORDER,
            )
        elif state == "ready":
            self._start_btn.configure(
                text="Start",
                state="normal" if self.media is not None else "disabled",
                fg_color=ACCENT,
                hover_color=ACCENT_HOVER,
            )
            self._secondary_action_btn.configure(
                text="Cancel",
                state="disabled",
                fg_color=SURFACE_ALT,
                hover_color=SURFACE_HOVER,
                border_color=BORDER,
            )
        elif state == "running":
            # Lock Start immediately to prevent duplicate runs
            self._start_btn.configure(text="Processing…", state="disabled", fg_color=SURFACE_ALT, hover_color=SURFACE_ALT)
            self._secondary_action_btn.configure(
                text="Cancel",
                state="normal",
                fg_color=DANGER_BG,
                hover_color="#651621",
                border_color=DANGER_BORDER,
            )
        elif state in ("done", "error", "cancelled"):
            # Require clicking New File (or dropping a new file) to re-enable Start
            self._start_btn.configure(text="Start", state="disabled", fg_color=SURFACE_ALT, hover_color=SURFACE_ALT)
            self._secondary_action_btn.configure(
                text="New File",
                state="normal",
                fg_color=ACCENT,
                hover_color=ACCENT_HOVER,
                border_color=ACCENT_HOVER,
            )

    def _on_start_clicked(self) -> None:
        if self.ui_state != "ready" or self.media is None or self._worker.is_running:
            return
        if self.settings.mode == "high" and not self._high_ram_confirmed and is_low_ram(7.5, ram_gb=self._current_ram_gb()):
            LowRamWarningModal(
                self,
                ram_gb=self._current_ram_gb(),
                on_use_low=lambda: self._commit_mode("low"),
                on_continue=self._confirm_high_ram_and_start,
            )
            return
        self._check_models_and_launch()

    def _on_secondary_action(self) -> None:
        if self.ui_state == "running" or self._worker.is_running:
            self._status_label.configure(text="Cancelling...", text_color=TEXT_SECONDARY)
            self._secondary_action_btn.configure(state="disabled")
            self.log_console.append("[StemStudio] Cancelling job...")
            self._worker.cancel()
        elif self.ui_state in ("done", "error", "cancelled"):
            self._remove_file()

    def _confirm_high_ram_and_start(self) -> None:
        self._high_ram_confirmed = True
        self._check_models_and_launch()

    def _check_models_and_launch(self) -> None:
        if self.settings.mode == "high":
            missing_high = get_missing_models("high", self.runtime.models_dir, self.models_manifest)
            if missing_high:
                SetupModal(
                    self,
                    self.hw,
                    mode="high_models",
                    paths=self.runtime_paths,
                    models_dir=self.runtime.models_dir,
                    on_complete=self._launch_separation_job,
                )
                return
        self._launch_separation_job()

    def _launch_separation_job(self) -> None:
        if self.media is None:
            return

        self._player.stop()
        self.vocals_path = None
        self.guitar_path = None
        for row in (self._vocals_row, self._guitar_row):
            row["saved"].configure(text="")
        self._refresh_output_rows()

        self._refresh_runtime()
        cmd = build_separation_command(
            self.media.path,
            self.settings,
            DEFAULT_WORK_DIR,
            python_exe=self.runtime.python_exe,
            models_dir=self.runtime.models_dir,
        )
        env, eff_label = resolve_compute_env(self.settings.compute_device, self.hw)
        env = inject_bin_into_env(env, self.runtime.bin_dir)

        self._progress.set(0.02)
        self._status_label.configure(text=f"Starting ({eff_label})...", text_color=TEXT_SECONDARY)
        self.log_console.append(f"[StemStudio] Starting ({eff_label}, mode={self.settings.mode})")
        self._set_ui_state("running")
        self._worker.start(cmd, env, DEFAULT_WORK_DIR, self.settings.auto_clean_work)

    # ------------------------------------------------------------------
    # Event Polling & Outputs
    # ------------------------------------------------------------------
    def _poll_events(self) -> None:
        try:
            while True:
                ev = self._event_queue.get_nowait()
                kind = ev[0]
                if kind == "log":
                    self.log_console.append(ev[1])
                elif kind == "progress":
                    _, pct, msg = ev
                    self._progress.set(max(0.0, min(1.0, pct / 100.0)))
                    self._status_label.configure(text=msg, text_color=TEXT_SECONDARY)
                elif kind == "done":
                    report = ev[1]
                    self._set_ui_state("done")
                    self._progress.set(1.0)
                    self._apply_done_outputs(report)
                    elapsed = f" ({report['elapsed_sec']}s)" if report and "elapsed_sec" in report else ""
                    self._status_label.configure(text=f"Done!{elapsed}", text_color=DOT_OK)
                    self.log_console.append(f"[StemStudio] Done!{elapsed}")
                elif kind == "cancelled":
                    self._set_ui_state("cancelled")
                    self._progress.set(0.0)
                    self._status_label.configure(text="Cancelled. Click New File to start again.", text_color=TEXT_MUTED)
                    self.log_console.append("[StemStudio] Cancelled.")
                elif kind == "error":
                    err = ev[1]
                    self._set_ui_state("error")
                    self._status_label.configure(text="Error during separation. Click New File to retry.", text_color=DANGER)
                    self.log_console.append(f"[error] {err}")
                    messagebox.showerror("Separation Error", err, parent=self)
                elif kind == "update_found":
                    UpdateAvailableModal(self, ev[1])
                elif kind == "update_current":
                    _, msg = ev
                    self._status_label.configure(text=msg, text_color=DOT_OK)
                    messagebox.showinfo("Updates", msg, parent=self)
                elif kind == "update_error":
                    _, err = ev
                    self._status_label.configure(text="Update check failed.", text_color=DANGER)
                    messagebox.showerror("Update Check", err, parent=self)
        except queue.Empty:
            pass
        finally:
            if self.winfo_exists():
                self.after(60, self._poll_events)

    def _apply_done_outputs(self, report: Optional[dict]) -> None:
        out_dir = self.settings.resolved_output_dir(APP_DIR)
        base = sanitize_stem_name(str(self.media.path)) if self.media else "audio"
        v_path = Path(report["outputs"]["vocals"]) if report and report.get("outputs", {}).get("vocals") else out_dir / f"{base}_vocals.wav"
        g_path = Path(report["outputs"]["guitar"]) if report and report.get("outputs", {}).get("guitar") else out_dir / f"{base}_guitar.wav"
        self.vocals_path = v_path if v_path.exists() else None
        self.guitar_path = g_path if g_path.exists() else None
        self._refresh_output_rows()

    def _refresh_output_rows(self) -> None:
        if not self._main_built:
            return
        base = sanitize_stem_name(str(self.media.path)) if self.media else ""
        any_ready = False
        for key, row, path_obj in (
            ("vocals", self._vocals_row, self.vocals_path),
            ("guitar", self._guitar_row, self.guitar_path),
        ):
            ready = path_obj is not None and path_obj.exists()
            any_ready = any_ready or ready
            playing = self._player.playing_key == key
            label = path_obj.name if ready else (f"{base}_{key}.wav" if base else f"{key}.wav")

            row["name"].configure(text=label, text_color=TEXT_PRIMARY if ready else TEXT_MUTED)
            row["play"].configure(
                state="normal" if ready else "disabled",
                image=(self._ic_stop if playing else self._ic_play) if ready else self._ic_play_dim,
            )
            row["download"].configure(
                state="normal" if ready else "disabled",
                image=self._ic_download if ready else self._ic_download_dim,
            )
            row["folder"].configure(
                state="normal" if ready else "disabled",
                image=self._ic_folder if ready else self._ic_folder_dim,
            )
        self._save_all_btn.configure(state="normal" if any_ready else "disabled")

    def _toggle_play(self, key: str) -> None:
        target = self.vocals_path if key == "vocals" else self.guitar_path
        if target is None or not target.exists():
            return
        self._player.toggle(key, target)
        self._refresh_output_rows()

    def _save_to_downloads(self, key: str) -> None:
        target = self.vocals_path if key == "vocals" else self.guitar_path
        if target is None or not target.exists():
            return
        row = self._vocals_row if key == "vocals" else self._guitar_row
        try:
            saved_path = save_stem_to_downloads(target)
            row["saved"].configure(text="✓ Saved!")
            self._status_label.configure(text=f"Saved to Downloads: {saved_path.name}", text_color=DOT_OK)
            self.log_console.append(f"[StemStudio] Saved copy to: {saved_path}")
            self.after(2800, lambda r=row: r["saved"].winfo_exists() and r["saved"].configure(text=""))
        except Exception as exc:
            self._status_label.configure(text=f"Save failed: {exc}", text_color=DANGER)
            messagebox.showerror("Save to Downloads", str(exc), parent=self)

    def _save_all_to_downloads(self) -> None:
        saved_names: list[str] = []
        for key, path_obj in (("vocals", self.vocals_path), ("guitar", self.guitar_path)):
            if path_obj is not None and path_obj.exists():
                dest = save_stem_to_downloads(path_obj)
                saved_names.append(dest.name)
                row = self._vocals_row if key == "vocals" else self._guitar_row
                row["saved"].configure(text="✓ Saved!")
                self.after(2800, lambda r=row: r["saved"].winfo_exists() and r["saved"].configure(text=""))
        if saved_names:
            self._status_label.configure(text=f"Saved to Downloads: {', '.join(saved_names)}", text_color=DOT_OK)
            self.log_console.append(f"[StemStudio] Saved copies to Downloads: {', '.join(saved_names)}")

    def _open_output_folder(self, key: str) -> None:
        target = self.vocals_path if key == "vocals" else self.guitar_path
        if target is None or not target.exists():
            return
        try:
            reveal_in_explorer(target)
        except Exception as exc:
            messagebox.showerror("Open Folder", str(exc), parent=self)

    # ------------------------------------------------------------------
    # Settings, Repair & Auto-Update
    # ------------------------------------------------------------------
    def _open_settings(self) -> None:
        if self._worker.is_running:
            return
        SettingsModal(
            self,
            self.settings,
            self.hw,
            on_save=self._on_settings_saved,
            on_repair=self._open_repair_modal,
            on_open_models=self._open_models_folder,
            on_check_updates=lambda: self._check_updates_async(silent_if_current=False),
        )

    def _check_updates_async(self, silent_if_current: bool = False) -> None:
        if not silent_if_current:
            self._status_label.configure(text="Checking for updates...", text_color=TEXT_SECONDARY)

        def _worker() -> None:
            try:
                info = check_for_update()
                if info is not None:
                    self._event_queue.put(("update_found", info))
                elif not silent_if_current:
                    self._event_queue.put(("update_current", f"You are up to date (v{read_app_version()})."))
            except UpdateSecurityError as sec_err:
                if not silent_if_current:
                    self._event_queue.put(("update_error", str(sec_err)))
            except Exception as exc:
                if not silent_if_current:
                    self._event_queue.put(("update_error", f"Could not reach GitHub Releases:\n{exc}"))

        threading.Thread(target=_worker, daemon=True).start()

    def _open_repair_modal(self) -> None:
        if self._worker.is_running:
            return
        SetupModal(self, self.hw, mode="repair", paths=self.runtime_paths, on_complete=self._on_repair_completed)

    def _on_repair_completed(self) -> None:
        self._refresh_runtime()
        if self._main_built:
            self._status_label.configure(text="Environment verified and ready.", text_color=DOT_OK)

    def _open_models_folder(self) -> None:
        models_dir = self.settings.resolved_models_dir()
        models_dir.mkdir(parents=True, exist_ok=True)
        reveal_in_explorer(models_dir)

    def _on_settings_saved(self, updated: AppSettings) -> None:
        self.settings = updated
        save_settings(self.settings)
        self._refresh_runtime()
        if self.media is not None:
            out_dir = self.settings.resolved_output_dir(APP_DIR)
            base = sanitize_stem_name(str(self.media.path))
            v = out_dir / f"{base}_vocals.wav"
            g = out_dir / f"{base}_guitar.wav"
            self.vocals_path = v if v.exists() else None
            self.guitar_path = g if g.exists() else None
            self._refresh_output_rows()
        self._status_label.configure(text="Settings saved.", text_color=TEXT_SECONDARY)

    def _on_close(self) -> None:
        self._player.stop()
        if self._setup_frame is not None and self._setup_frame.winfo_exists():
            self._setup_frame._cancel_event.set()
        if self._worker.is_running:
            self._worker.cancel()
        self.destroy()


def main() -> None:
    force_setup = "--setup" in sys.argv[1:]
    app = StemStudioApp(force_setup=force_setup)
    app.mainloop()


if __name__ == "__main__":
    main()
