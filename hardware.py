"""Hardware auto-detection and media probing helpers for StemStudio AI."""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True)
class HardwareInfo:
    """Detected compute hardware summary for status display and execution."""

    has_nvidia_cuda: bool
    gpu_name: str
    cpu_name: str
    pill_text: str
    pill_tooltip: str
    detected_mode_label: str
    is_gpu_mode: bool


@dataclass(frozen=True)
class MediaInfo:
    """Basic audio/video stream metadata displayed in the loaded file card."""

    path: Path
    filename: str
    duration_sec: float
    duration_text: str
    sample_rate: int
    sample_rate_text: str
    channels: int


def _run_hidden(cmd: list[str], timeout: float = 4.0) -> Tuple[int, str]:
    """Run a quick subprocess without flashing a console window on Windows."""
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
            encoding="utf-8",
            errors="replace",
        )
        return res.returncode, (res.stdout or "").strip()
    except Exception:
        return 1, ""


def _shorten_name(name: str, max_len: int = 24) -> str:
    """Clean and shorten verbose GPU/CPU names for the compact header pill."""
    cleaned = re.sub(r"\(R\)|\(TM\)|\bCPU\b|\bGraphics\b", "", name, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"^Intel\s+", "Intel ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^NVIDIA\s+GeForce\s+", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^NVIDIA\s+", "", cleaned, flags=re.IGNORECASE)
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def _detect_nvidia_gpu() -> Optional[str]:
    """Return NVIDIA GPU model name if CUDA driver responds via nvidia-smi."""
    rc, out = _run_hidden(
        ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
        timeout=3.5,
    )
    if rc == 0 and out:
        first_line = out.splitlines()[0].strip()
        if first_line and "failed" not in first_line.lower() and "error" not in first_line.lower():
            return first_line
    return None


def _detect_video_controllers() -> list[str]:
    """Query Windows display adapters via PowerShell CIM."""
    if os.name != "nt":
        return []
    rc, out = _run_hidden(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name",
        ],
        timeout=5.0,
    )
    if rc != 0 or not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _detect_cpu_name() -> str:
    """Return human-readable CPU name."""
    if os.name == "nt":
        rc, out = _run_hidden(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "(Get-CimInstance Win32_Processor | Select-Object -First 1 -ExpandProperty Name)",
            ],
            timeout=5.0,
        )
        if rc == 0 and out:
            return out.splitlines()[0].strip()
    return platform.processor() or f"CPU ({os.cpu_count() or 1} cores)"


def _is_generic_virtual_adapter(name: str) -> bool:
    low = name.lower()
    return any(
        token in low
        for token in (
            "microsoft basic display",
            "microsoft remote display",
            "indirect display",
            "virtual display",
            "rdpidd",
            "citrix",
        )
    )


def get_total_ram_gb() -> float:
    """Return total physical system RAM in GiB using Windows GlobalMemoryStatusEx."""
    if os.name == "nt":
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        try:
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(float(stat.ullTotalPhys) / (1024.0 ** 3), 2)
        except Exception:
            return 0.0
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round((pages * page_size) / (1024.0 ** 3), 2)
    except Exception:
        return 0.0


def is_low_ram(threshold_gb: float = 7.5, ram_gb: Optional[float] = None) -> bool:
    """Return True when detected system RAM is positive and below threshold_gb."""
    total = get_total_ram_gb() if ram_gb is None else float(ram_gb)
    return 0.0 < total < threshold_gb


def detect_hardware() -> HardwareInfo:
    """Auto-detect NVIDIA CUDA GPU vs integrated GPU / CPU-only execution."""
    nvidia_gpu = _detect_nvidia_gpu()
    cpu_name = _detect_cpu_name()

    if nvidia_gpu:
        short_gpu = _shorten_name(nvidia_gpu, max_len=24)
        return HardwareInfo(
            has_nvidia_cuda=True,
            gpu_name=nvidia_gpu,
            cpu_name=cpu_name,
            pill_text=f"GPU Mode: {short_gpu}",
            pill_tooltip=f"NVIDIA CUDA detected: {nvidia_gpu}",
            detected_mode_label=f"GPU Mode ({short_gpu})",
            is_gpu_mode=True,
        )

    adapters = _detect_video_controllers()
    real_adapters = [a for a in adapters if not _is_generic_virtual_adapter(a)]
    chosen_adapter = real_adapters[0] if real_adapters else (adapters[0] if adapters else "")

    if real_adapters:
        label_source = real_adapters[0]
    else:
        label_source = cpu_name

    short_label = _shorten_name(label_source, max_len=20)
    return HardwareInfo(
        has_nvidia_cuda=False,
        gpu_name=chosen_adapter or "None",
        cpu_name=cpu_name,
        pill_text=f"{short_label} → CPU Mode",
        pill_tooltip=f"Detected: {label_source} (CPU Mode)",
        detected_mode_label="CPU Mode",
        is_gpu_mode=False,
    )


def resolve_compute_env(compute_device: str, hw: HardwareInfo) -> Tuple[Dict[str, str], str]:
    """Return environment overrides and effective display label for a compute setting.

    compute_device: "auto" | "cpu" | "cuda"
    """
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    setting = (compute_device or "auto").strip().lower()
    if setting == "cpu":
        env["CUDA_VISIBLE_DEVICES"] = "-1"
        return env, "CPU Mode (Forced)"
    if setting == "cuda":
        if hw.has_nvidia_cuda:
            return env, f"GPU Mode ({_shorten_name(hw.gpu_name, 20)})"
        return env, "NVIDIA GPU Requested (fallback CPU)"
    # auto
    if hw.has_nvidia_cuda:
        return env, f"GPU Mode ({_shorten_name(hw.gpu_name, 20)})"
    env["CUDA_VISIBLE_DEVICES"] = "-1"
    return env, "CPU Mode"


def format_duration(seconds: float) -> str:
    """Format duration as MM:SS or HH:MM:SS."""
    total = max(0, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_sample_rate(sample_rate: int) -> str:
    """Format sample rate like 44.1 kHz or 48 kHz."""
    if sample_rate <= 0:
        return "Unknown SR"
    khz = sample_rate / 1000.0
    if abs(khz - round(khz)) < 0.01:
        return f"{int(round(khz))} kHz"
    return f"{khz:.1f} kHz"


def probe_media(path: str | Path) -> MediaInfo:
    """Read duration, sample rate, and channels using ffprobe (with soundfile fallback)."""
    p = Path(path)
    duration = 0.0
    sample_rate = 0
    channels = 0

    rc, out = _run_hidden(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=sample_rate,channels,duration",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(p),
        ],
        timeout=8.0,
    )
    if rc == 0 and out:
        try:
            data = json.loads(out)
            streams = data.get("streams") or []
            if streams:
                s0 = streams[0]
                if s0.get("sample_rate"):
                    sample_rate = int(s0["sample_rate"])
                if s0.get("channels"):
                    channels = int(s0["channels"])
                if s0.get("duration"):
                    duration = float(s0["duration"])
            fmt = data.get("format") or {}
            if duration <= 0 and fmt.get("duration"):
                duration = float(fmt["duration"])
        except Exception:
            pass

    if (duration <= 0 or sample_rate <= 0) and p.suffix.lower() in {".wav", ".flac", ".ogg"}:
        try:
            import soundfile as sf

            info = sf.info(str(p))
            duration = info.duration or duration
            sample_rate = info.samplerate or sample_rate
            channels = info.channels or channels
        except Exception:
            pass

    return MediaInfo(
        path=p,
        filename=p.name,
        duration_sec=duration,
        duration_text=format_duration(duration) if duration > 0 else "--:--",
        sample_rate=sample_rate,
        sample_rate_text=format_sample_rate(sample_rate),
        channels=channels,
    )
