"""Small formatting and estimation helpers."""

from __future__ import annotations


def format_size(num_bytes: float) -> str:
    """Format a byte count as B / KB / MB / GB."""
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def format_duration(seconds: float | None) -> str:
    """Format seconds as MM:SS or H:MM:SS."""
    if seconds is None:
        return "--:--"
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def estimate_eta(elapsed_sec: float, progress: int) -> float | None:
    """Estimate remaining seconds from elapsed time and percent complete."""
    pct = max(0, min(100, int(progress)))
    if pct >= 100:
        return 0.0
    if pct <= 0 or elapsed_sec <= 0:
        return None
    return max(0.0, elapsed_sec * (100 - pct) / pct)
