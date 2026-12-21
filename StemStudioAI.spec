# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller --onedir spec for StemStudio AI (lightweight GUI launcher).

Heavy AI/torch/onnx packages are intentionally excluded so the installer stays
well under 100 MB. First-run setup downloads the isolated runtime & AI models
into %LOCALAPPDATA%\\StemStudioAI\\ via bootstrap.py.
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_dir = Path(SPECPATH)

datas = [
    (str(project_dir / "VERSION"), "."),
    (str(project_dir / "models.json"), "."),
    (str(project_dir / "requirements.txt"), "."),
    (str(project_dir / "separate_stems.py"), "."),
]
datas += collect_data_files("customtkinter")
datas += collect_data_files("tkinterdnd2")

hiddenimports = [
    "theme",
    "hardware",
    "settings_manager",
    "bootstrap",
    "setup_ui",
    "updater",
    "customtkinter",
    "tkinterdnd2",
    "PIL._tkinter_finder",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
]
hiddenimports += collect_submodules("tkinterdnd2")

excludes = [
    "torch",
    "torchvision",
    "torchaudio",
    "onnxruntime",
    "onnx",
    "audio_separator",
    "librosa",
    "numba",
    "llvmlite",
    "scipy",
    "sklearn",
    "scikit-learn",
    "resampy",
    "soxr",
    "samplerate",
    "rotary_embedding_torch",
    "diffq",
    "einops",
    "julius",
    "sympy",
    "networkx",
    "matplotlib",
    "pandas",
    "IPython",
    "pytest",
]

a = Analysis(
    ["app.py"],
    pathex=[str(project_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StemStudioAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="StemStudioAI",
)
