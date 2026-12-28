"""v2.2.1 release contracts: auto batch size, vocal-only high-pass, clean names."""

from __future__ import annotations

import json
import logging
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
for _path in (ROOT, BACKEND):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))


def _dsp():
    pytest.importorskip("numpy")
    pytest.importorskip("soundfile")
    import separate_stems as dsp

    return dsp


def test_version_sync_v221():
    assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() == "2.2.1"
    assert '"version": "2.2.1"' in (ROOT / "package.json").read_text(encoding="utf-8")

    lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["version"] == "2.2.1"
    assert lock["packages"][""]["version"] == "2.2.1"

    assert '"version": "2.2.1"' in (ROOT / "src-tauri" / "tauri.conf.json").read_text(
        encoding="utf-8"
    )
    cargo_toml = (ROOT / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    assert re.search(r'^name = "stemstudio-ai"\r?\nversion = "2\.2\.1"', cargo_toml, re.M)
    cargo_lock = (ROOT / "src-tauri" / "Cargo.lock").read_text(encoding="utf-8")
    assert re.search(
        r'^name = "stemstudio-ai"\r?\nversion = "2\.2\.1"', cargo_lock, re.M
    )
    assert '#define AppVersion "2.2.1"' in (ROOT / "scripts" / "installer.iss").read_text(
        encoding="utf-8"
    )
    assert 'APP_VERSION = "2.2.1"' in (ROOT / "src" / "bridge.ts").read_text(encoding="utf-8")

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [2.2.1]" in changelog
    assert "[2.2.1]: https://github.com/mrchanchanppth-pixel/AWER/compare/" in changelog

    # Only Low and High remain, and the pinned audio stack is untouched.
    requirements = (BACKEND / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "audio-separator[cpu]==0.49.2" in requirements
    assert "audioread==3.1.0" in requirements
    for relative in ("scripts/install.sh", "scripts/install.ps1", "pyproject.toml"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "audioread==3.1.0" in text


def test_sanitize_stem_name_keeps_normal_english_names():
    dsp = _dsp()
    assert dsp.sanitize_stem_name("My Song (Live).mp3") == "My_Song_Live"
    assert dsp.sanitize_stem_name("acoustic_guitar_01.wav") == "acoustic_guitar_01"
    assert dsp.sanitize_stem_name("demo-track_2.flac") == "demo-track_2"


@pytest.mark.parametrize(
    "source",
    [
        "សំឡេងហ្គីតា.mp4",
        "ខ្មែរ.mp3",
        "café_session.wav",
        "mmm_mmm.mp3",
        "mmmmmmmmmm.wav",
        "ababababab.wav",
        "!!!.wav",
    ],
)
def test_sanitize_stem_name_uses_hash_fallback_for_non_ascii_or_repetitive(source):
    dsp = _dsp()
    result = dsp.sanitize_stem_name(source)
    assert re.fullmatch(r"stem_[0-9a-f]{8}", result)
    assert result == dsp.sanitize_stem_name(source)


def test_sanitize_stem_name_hash_fallback_is_stable_and_distinct():
    dsp = _dsp()
    first = dsp.sanitize_stem_name("/tmp/សំឡេងហ្គីតា.mp3")
    second = dsp.sanitize_stem_name("D:\\Music\\ខ្មែរ.mp3")
    assert first.startswith("stem_") and second.startswith("stem_")
    assert first != second
    assert "mmmmmmmmmm" not in f"{dsp.sanitize_stem_name('មមមមមមមមមម.wav')}_vocals.wav"


def test_batch_size_for_vram_boundaries():
    dsp = _dsp()
    assert dsp.batch_size_for_vram(None) == 1
    assert dsp.batch_size_for_vram(0.0) == 1
    assert dsp.batch_size_for_vram(7.99) == 1
    assert dsp.batch_size_for_vram(8.0) == 2
    assert dsp.batch_size_for_vram(12.0) == 2
    assert dsp.batch_size_for_vram(16.0) == 2
    assert dsp.batch_size_for_vram(16.01) == 4
    assert dsp.batch_size_for_vram(24.0) == 4


def test_resolve_batch_size_auto_and_cli_override(monkeypatch):
    dsp = _dsp()
    monkeypatch.setattr(dsp, "detect_cuda_vram_gb", lambda: None)
    assert dsp.resolve_batch_size() == (False, 1)
    assert dsp.resolve_batch_size(3) == (False, 3)

    monkeypatch.setattr(dsp, "detect_cuda_vram_gb", lambda: 12.0)
    assert dsp.resolve_batch_size() == (True, 2)

    monkeypatch.setattr(dsp, "detect_cuda_vram_gb", lambda: 24.0)
    assert dsp.resolve_batch_size() == (True, 4)
    assert dsp.resolve_batch_size(2) == (True, 2)


def test_is_cuda_oom_error():
    dsp = _dsp()
    assert dsp.is_cuda_oom_error(RuntimeError("CUDA out of memory. Tried to allocate 1 GiB"))
    assert dsp.is_cuda_oom_error(RuntimeError("HIP out of memory"))
    assert not dsp.is_cuda_oom_error(RuntimeError("model file not found"))
    assert not dsp.is_cuda_oom_error(ValueError("bad argument"))


def _install_fake_separator(monkeypatch, separator_cls):
    fake_pkg = types.ModuleType("audio_separator")
    fake_pkg.__path__ = []
    fake_sep = types.ModuleType("audio_separator.separator")
    fake_sep.Separator = separator_cls
    fake_pkg.separator = fake_sep
    monkeypatch.setitem(sys.modules, "audio_separator", fake_pkg)
    monkeypatch.setitem(sys.modules, "audio_separator.separator", fake_sep)


def test_run_separator_single_applies_batch_size_and_retries_on_oom(tmp_path, monkeypatch):
    dsp = _dsp()
    calls = []

    class FakeSeparator:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            calls.append(kwargs)

        def load_model(self, model_filename=None):
            self.model_filename = model_filename

        def separate(self, audio_path):
            if self.kwargs["mdxc_params"]["batch_size"] > 1:
                raise RuntimeError("CUDA out of memory. Tried to allocate 512.00 MiB")
            return ["out_(Vocals).wav"]

    _install_fake_separator(monkeypatch, FakeSeparator)
    monkeypatch.setattr(dsp, "release_gpu_memory", lambda: None)

    result = dsp.run_separator_single(
        tmp_path / "in.wav",
        "model.ckpt",
        tmp_path / "out",
        mdxc_overlap=8,
        single_stem="Vocals",
        batch_size=2,
    )

    assert result == [tmp_path / "out" / "out_(Vocals).wav"]
    assert len(calls) == 2
    assert calls[0]["mdxc_params"]["batch_size"] == 2
    assert calls[0]["mdx_params"]["batch_size"] == 2
    assert calls[1]["mdxc_params"]["batch_size"] == 1
    assert calls[1]["mdx_params"]["batch_size"] == 1
    assert calls[0]["mdxc_params"]["overlap"] == 8
    assert calls[0]["vr_params"]["batch_size"] == 1


def test_run_separator_single_reraises_non_oom_errors(tmp_path, monkeypatch):
    dsp = _dsp()
    calls = []

    class FakeSeparator:
        def __init__(self, **kwargs):
            calls.append(kwargs)

        def load_model(self, model_filename=None):
            raise RuntimeError("corrupt checkpoint")

        def separate(self, audio_path):
            return []

    _install_fake_separator(monkeypatch, FakeSeparator)
    with pytest.raises(RuntimeError, match="corrupt checkpoint"):
        dsp.run_separator_single(
            tmp_path / "in.wav",
            "model.ckpt",
            tmp_path / "out",
            batch_size=4,
        )
    assert len(calls) == 1
    assert calls[0]["mdxc_params"]["batch_size"] == 4


def test_apply_vocal_highpass_is_zero_phase_and_keeps_voice_band():
    dsp = _dsp()
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")

    sr = 44100
    t = np.arange(sr, dtype=np.float64) / sr
    rumble = 0.6 * np.sin(2 * np.pi * 40 * t)
    voice = 0.4 * np.sin(2 * np.pi * 440 * t)
    audio = np.stack([rumble + voice, rumble + voice], axis=1)

    filtered = dsp.apply_vocal_highpass(audio, sr)
    assert filtered.shape == audio.shape

    def tone_rms(signal: np.ndarray, freq: float) -> float:
        spectrum = np.abs(np.fft.rfft(signal * np.hanning(len(signal))))
        freqs = np.fft.rfftfreq(len(signal), 1 / sr)
        return float(np.sqrt(np.mean(spectrum[np.abs(freqs - freq) < 3] ** 2)))

    attenuation_db = 20 * np.log10(tone_rms(filtered[:, 0], 40) / tone_rms(audio[:, 0], 40) + 1e-12)
    assert attenuation_db < -12.0
    keep_db = 20 * np.log10(tone_rms(filtered[:, 0], 440) / tone_rms(audio[:, 0], 440) + 1e-12)
    assert abs(keep_db) < 1.0

    # Zero phase means no delay: a voice-only tone lines up with the input.
    voice_only = np.stack([voice, voice], axis=1)
    filtered_voice = dsp.apply_vocal_highpass(voice_only, sr)
    ref = np.sin(2 * np.pi * 440 * t[4000:8000])
    out = filtered_voice[4000:8000, 0] / 0.4
    assert float(np.max(np.abs(out - ref))) < 0.02


def test_main_highpasses_final_vocals_but_never_guitar(tmp_path, monkeypatch):
    dsp = _dsp()
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("scipy")

    sr = 44100
    t = np.arange(sr, dtype=np.float64) / sr
    low = np.sin(2 * np.pi * 40 * t)
    high = np.sin(2 * np.pi * 600 * t)
    fake_guitar = np.stack([0.5 * (low + high), 0.5 * (low + high)], axis=1)
    fake_vocals = np.stack([0.6 * low + 0.25 * high, 0.6 * low + 0.25 * high], axis=1)

    input_path = tmp_path / "song.wav"
    input_path.write_bytes(b"placeholder")

    def fake_extract(_input_path, out_wav, sr=44100):
        sf.write(str(out_wav), fake_guitar + fake_vocals, sr, subtype="FLOAT")

    def fake_run(input_wav, model_name, out_dir, **kwargs):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        guitar_file = out_dir / "song_(Instrumental)_custom.wav"
        vocal_file = out_dir / "song_(Vocals)_custom.wav"
        sf.write(str(guitar_file), fake_guitar, sr, subtype="FLOAT")
        sf.write(str(vocal_file), fake_vocals, sr, subtype="FLOAT")
        return [guitar_file, vocal_file]

    monkeypatch.setattr(dsp, "extract_wav", fake_extract)
    monkeypatch.setattr(dsp, "run_separator_single", fake_run)
    monkeypatch.setattr(dsp, "resolve_batch_size", lambda *_args, **_kwargs: (False, 1))

    out_dir = tmp_path / "out"
    work_dir = tmp_path / "work"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "separate_stems.py",
            "--input",
            str(input_path),
            "--output-dir",
            str(out_dir),
            "--work-dir",
            str(work_dir),
            "--mode",
            "fast",
            "--no-dereverb",
        ],
    )
    dsp.main()

    guitar_out, _ = sf.read(str(out_dir / "song_guitar.wav"), dtype="float64", always_2d=True)
    vocals_out, _ = sf.read(str(out_dir / "song_vocals.wav"), dtype="float64", always_2d=True)

    def tone_rms(signal: np.ndarray, freq: float) -> float:
        spectrum = np.abs(np.fft.rfft(signal[:, 0] * np.hanning(len(signal))))
        freqs = np.fft.rfftfreq(len(signal), 1 / sr)
        return float(np.sqrt(np.mean(spectrum[np.abs(freqs - freq) < 5] ** 2)))

    input_guitar_ratio = tone_rms(fake_guitar, 40) / tone_rms(fake_guitar, 600)
    guitar_ratio = tone_rms(guitar_out, 40) / tone_rms(guitar_out, 600)
    assert guitar_ratio == pytest.approx(input_guitar_ratio, rel=0.05)

    input_vocals_ratio = tone_rms(fake_vocals, 40) / tone_rms(fake_vocals, 600)
    vocals_ratio = tone_rms(vocals_out, 40) / tone_rms(vocals_out, 600)
    assert vocals_ratio < input_vocals_ratio * 0.1
    assert tone_rms(vocals_out, 600) > 0.5 * tone_rms(fake_vocals, 600)


def test_soundfile_warning_filter_hides_only_noise_and_installs_once():
    dsp = _dsp()

    def make_record(level: int, message: str) -> logging.LogRecord:
        return logging.LogRecord(
            "audio_separator.separator.separator", level, __file__, 1, message, (), None
        )

    flt = dsp.SoundfileWriteWarningFilter()
    assert flt.filter(make_record(logging.WARNING, "Using soundfile for writing.")) is False
    assert flt.filter(make_record(logging.WARNING, "Real separation warning")) is True
    assert flt.filter(make_record(logging.ERROR, "Using soundfile for writing.")) is True

    logger = logging.getLogger("audio_separator.separator.separator")
    dsp.install_soundfile_warning_filter()
    dsp.install_soundfile_warning_filter()
    assert sum(isinstance(f, dsp.SoundfileWriteWarningFilter) for f in logger.filters) == 1
