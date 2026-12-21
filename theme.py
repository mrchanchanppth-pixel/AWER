"""Centralized Deep Crimson theme tokens and version loader for StemStudio AI."""

from __future__ import annotations

import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Deep Crimson / Dark Blood-Red Studio Palette
# ---------------------------------------------------------------------------
BG = "#1C090C"              # Window background (deep blood-red matte)
SURFACE = "#2A0D12"         # Secondary surface / header / sidebar
CARD = "#3B1218"            # Card / input / row surface
SURFACE_ALT = "#47171E"     # Subtle elevated control surface
SURFACE_HOVER = "#521A23"   # Hover state for crimson controls
BORDER = "#5C1C26"          # Subtle border / hairline divider
BORDER_HOVER = "#8C2938"    # Emphasized border on hover / focus

ACCENT = "#991B2D"          # Primary accent button / highlight
ACCENT_HOVER = "#B91C34"    # Primary accent hover
ACCENT_TEXT = "#FFFFFF"     # Text on primary accent buttons

# Compatibility aliases used across UI components
ACCENT_WHITE = ACCENT
ACCENT_WHITE_HOVER = ACCENT_HOVER

TEXT_PRIMARY = "#FFFFFF"    # High-contrast primary text
TEXT_SECONDARY = "#F5E9EC"  # Soft warm light text
TEXT_MUTED = "#D8BCC2"      # Readable muted rose-gray secondary text

# CRITICAL Toggle Switch Colors (Blue ON / Green OFF)
SWITCH_ON = "#2563EB"       # Blue when ON
SWITCH_OFF = "#16A34A"      # Green when OFF
SWITCH_THUMB = "#FFFFFF"    # Crisp white thumb
SWITCH_THUMB_HOVER = "#F3F4F6"

# Status / Feedback Colors
DOT_OK = "#22C55E"
DOT_GPU = "#22C55E"
DOT_CPU = "#4ADE80"
DOT_WARN = "#F59E0B"
DOT_PENDING = "#7F3B47"
DOT_OFF = "#7F3B47"
DOT_ERR = "#F87171"
DANGER = "#FCA5A5"
DANGER_BG = "#4C1018"
DANGER_BORDER = "#B91C34"

PROGRESS_FILL = "#E11D48"
LOG_BG = "#120507"
LOG_TEXT = "#F5E9EC"

# Windows DWM COLORREF (0x00BBGGRR)
DWM_CAPTION_COLOR = 0x000C091C  # #1C090C
DWM_BORDER_COLOR = 0x00261C5C   # #5C1C26


def resource_root() -> Path:
    """Return directory containing bundled data files (PyInstaller-safe)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def read_app_version(default: str = "1.0.0") -> str:
    """Read application semantic version from VERSION file."""
    for base in (resource_root(), Path(__file__).resolve().parent):
        vf = base / "VERSION"
        if vf.is_file():
            text = vf.read_text(encoding="utf-8").strip()
            if text:
                return text
    return default


def make_switch_kwargs() -> dict:
    """Consistent CTkSwitch color tokens: ON = Blue (#2563EB), OFF = Green (#16A34A)."""
    return {
        "switch_width": 42,
        "switch_height": 22,
        "progress_color": SWITCH_ON,
        "fg_color": SWITCH_OFF,
        "button_color": SWITCH_THUMB,
        "button_hover_color": SWITCH_THUMB_HOVER,
    }
