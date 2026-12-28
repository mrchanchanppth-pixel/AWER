"""v2.2.0 Studio Max release contracts: manifest, DSP models, pins, and fallbacks."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
for _path in (ROOT, BACKEND):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import bootstrap  # noqa: E402
from stemstudio_tui.paths import HIGH_MODEL_FILES, LOW_MODEL_FILES  # noqa: E402


def _dsp_constants() -> dict[str, object]:
    tree = ast.parse((BACKEND / "separate_stems.py").read_text(encoding="utf-8"))
    constants: dict[str, object] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            try:
                constants[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                pass
    return constants


def test_models_manifest_matches_tui_and_dsp():
    manifest = json.loads((BACKEND / "models.json").read_text(encoding="utf-8"))
    low = manifest["tiers"]["low"]
    high = manifest["tiers"]["high"]

    low_files = [name for model in low["models"] for name in model["required_files"]]
    high_files = [name for model in high["models"] for name in model["required_files"]]
    assert low_files == list(LOW_MODEL_FILES)
    assert high_files == list(HIGH_MODEL_FILES)
    assert len(low_files) == 3 and len(high_files) == 10
    assert low["approx_total_mb"] == pytest.approx(333.3, abs=0.05)
    assert high["approx_total_mb"] == pytest.approx(3417.0, abs=0.05)

    # Each High model bundles its checkpoint plus the verified YAML config.
    for model in high["models"]:
        assert model["filename"] in model["required_files"]
        assert any(name.endswith(".ckpt") for name in model["required_files"])
        assert any(name.endswith(".yaml") for name in model["required_files"])

    constants = _dsp_constants()
    assert constants["MDX_INST_HQ4_MODEL"] == "UVR-MDX-NET-Inst_HQ_4.onnx"
    assert constants["MDX_VOC_FT_MODEL"] == "UVR-MDX-NET-Voc_FT.onnx"
    assert tuple(constants["ROFORMER_VOCAL_MODELS"]) == (
        "bs_roformer_vocals_revive_v2_unwa.ckpt",
        "mel_band_roformer_kim_ft2_bleedless_unwa.ckpt",
    )
    assert tuple(constants["ROFORMER_INSTRUMENTAL_MODELS"]) == (
        "mel_band_roformer_instrumental_fv7z_gabox.ckpt",
        "bs_roformer_instrumental_resurrection_unwa.ckpt",
    )
    assert constants["DEREVERB_VR_MODEL"] == "UVR-DeEcho-DeReverb.pth"
    assert (
        constants["DEREVERB_ROFORMER_MODEL"]
        == "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
    )
    dsp_source = (BACKEND / "separate_stems.py").read_text(encoding="utf-8")
    assert "UVR-MDX-NET-Inst_HQ_3.onnx" not in dsp_source
    assert "model_bs_roformer_ep_317" not in dsp_source
    assert "bleed_suppressor" not in dsp_source


def test_audio_separator_pins_and_legacy_deps():
    requirements = (BACKEND / "requirements.txt").read_text(encoding="utf-8").lower()
    assert "audio-separator[cpu]==0.49.2" in requirements
    assert "audioread==3.1.0" in requirements
    for legacy in ("customtkinter", "pillow", "tkinterdnd2", "sounddevice"):
        assert legacy not in requirements

    cpu_specs = bootstrap.build_pip_install_list(BACKEND / "requirements.txt", has_nvidia_cuda=False)
    gpu_specs = bootstrap.build_pip_install_list(BACKEND / "requirements.txt", has_nvidia_cuda=True)
    assert "audio-separator[cpu]==0.49.2" in cpu_specs
    assert "audio-separator[gpu]==0.49.2" in gpu_specs
    assert "audioread==3.1.0" in cpu_specs and "audioread==3.1.0" in gpu_specs

    for relative in ("scripts/install.sh", "scripts/install.ps1", "pyproject.toml"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "0.49.2" in text and "0.49.1" not in text
        assert "audioread==3.1.0" in text

    notebook = (ROOT / "colab/StemStudioAI_Colab.ipynb").read_text(encoding="utf-8")
    assert "audio-separator[gpu]==0.49.2" in notebook
    assert "audio-separator[cpu]==0.49.2" in notebook
    assert "audioread==3.1.0" in notebook
    assert "/content/drive" in notebook and "models/" in notebook and "settings.json" in notebook

    # Colab keeps uploads/stems ephemeral; Drive stores only models/ and settings.json.
    colab_app = (ROOT / "colab/colab_app.py").read_text(encoding="utf-8")
    assert 'SESSION_DIR = Path("/tmp/stemstudio_session")' in colab_app
    assert 'DRIVE_STORAGE_DIR = DRIVE_ROOT / "StemStudioAI"' in colab_app
    assert "ONLY models/ and settings.json" in colab_app


def test_bootstrap_downloads_only_missing_model_files(tmp_path):
    manifest = bootstrap.load_models_manifest(BACKEND / "models.json")
    assert [item["filename"] for item in bootstrap.get_missing_models("high", tmp_path, manifest)] == list(
        HIGH_MODEL_FILES
    )

    for name in LOW_MODEL_FILES:
        (tmp_path / name).write_bytes(b"cached")
    for name in HIGH_MODEL_FILES[:7]:
        (tmp_path / name).write_bytes(b"cached")

    assert bootstrap.get_missing_models("low", tmp_path, manifest) == []
    remaining = bootstrap.get_missing_models("high", tmp_path, manifest)
    assert [item["filename"] for item in remaining] == list(HIGH_MODEL_FILES[7:])

    # Existing non-empty files short-circuit without touching the network.
    dest = tmp_path / HIGH_MODEL_FILES[0]
    result = bootstrap.download_file_resumable(["http://127.0.0.1:9/never"], dest)
    assert result == dest
    assert dest.read_bytes() == b"cached"


def test_pick_stem_file_prefers_stem_marker_over_suffix():
    pytest.importorskip("numpy")
    pytest.importorskip("soundfile")
    import separate_stems as dsp

    files = [
        Path("song_(Vocals)_custom_ensemble_instrumental_instrumental.wav"),
        Path("song_(Instrumental)_custom_ensemble_instrumental_instrumental.wav"),
    ]
    assert dsp.pick_stem_file(files, ("instrumental",)).name.startswith("song_(Instrumental)")
    assert dsp.pick_stem_file(files, ("vocals",)).name.startswith("song_(Vocals)")

    dereverb = [
        Path("raw_(Vocals)_dereverb.wav"),
        Path("raw_(Dry)_dereverb.wav"),
    ]
    assert dsp.pick_stem_file(dereverb, ("no_reverb", "noreverb", "dry")).name.startswith(
        "raw_(Dry)"
    )
