"""Shared pytest fixtures for the StemStudio TUI test-suite."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FAKE_DSP = Path(__file__).resolve().parent / "fake_dsp.py"


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """Isolate every TUI path and point the worker at tests/fake_dsp.py."""
    config_dir = tmp_path / "config"
    work = tmp_path / "work"
    models = tmp_path / "models"
    models.mkdir()
    dummy_ffmpeg = tmp_path / "ffmpeg.exe"
    dummy_ffmpeg.write_bytes(b"fake-ffmpeg")
    monkeypatch.setenv("STEMSTUDIO_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("STEMSTUDIO_WORK_DIR", str(work))
    monkeypatch.setenv("STEMSTUDIO_MODELS_DIR", str(models))
    monkeypatch.setenv("STEMSTUDIO_PYTHON", sys.executable)
    monkeypatch.setenv("STEMSTUDIO_DSP_SCRIPT", str(FAKE_DSP))
    monkeypatch.setenv("STEMSTUDIO_FFMPEG", str(dummy_ffmpeg))
    monkeypatch.setenv("FAKE_DSP_BEHAVIOR", "fast")
    monkeypatch.setenv("FAKE_DSP_DELAY", "0.01")
    monkeypatch.delenv("FAKE_DSP_LOG", raising=False)
    return tmp_path
