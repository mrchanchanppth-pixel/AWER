"""Cross-platform paths, shared-model detection, and OS helpers.

The Desktop app (Windows) stores models in %LOCALAPPDATA%\\StemStudioAI\\models.
The TUI reuses that folder on Windows and uses matching per-user locations on
macOS and Linux so models are never downloaded twice.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

APP_NAME = "StemStudioAI"

# Must match EXTENSIONS in src-tauri/src/main.rs and app.py.
SUPPORTED_EXTENSIONS: tuple[str, ...] = (
    ".mp4",
    ".mkv",
    ".mov",
    ".wav",
    ".mp3",
    ".flac",
    ".m4a",
)

# Required files from models.json. Low = MDX + VR DeReverb; High = Studio Max ensembles.
LOW_MODEL_FILES: tuple[str, ...] = (
    "UVR-MDX-NET-Inst_HQ_4.onnx",
    "UVR-MDX-NET-Voc_FT.onnx",
    "UVR-DeEcho-DeReverb.pth",
)
HIGH_MODEL_FILES: tuple[str, ...] = (
    "bs_roformer_vocals_revive_v2_unwa.ckpt",
    "config_bs_roformer_vocals_revive_unwa.yaml",
    "mel_band_roformer_kim_ft2_bleedless_unwa.ckpt",
    "config_mel_band_roformer_kim_ft_unwa.yaml",
    "mel_band_roformer_instrumental_fv7z_gabox.ckpt",
    "config_mel_band_roformer_instrumental_gabox.yaml",
    "bs_roformer_instrumental_resurrection_unwa.ckpt",
    "config_bs_roformer_instrumental_resurrection_unwa.yaml",
    "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt",
    "dereverb_mel_band_roformer_anvuew.yaml",
)


def normalize_platform(system: str | None = None) -> str:
    """Normalize a platform.system() value to windows / macos / linux."""
    name = (system if system is not None else platform.system()).strip().lower()
    if name.startswith("win") or name == "nt":
        return "windows"
    if name in ("darwin", "macos", "mac"):
        return "macos"
    if name == "linux":
        return "linux"
    return name


def current_platform() -> str:
    return normalize_platform(platform.system())


def _home(home: str | os.PathLike[str] | None) -> Path:
    if home is not None:
        return Path(home)
    return Path.home()


def _env_get(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    return default if value is None else value


def models_dir(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the shared models folder for the current OS.

    Windows: %LOCALAPPDATA%\\StemStudioAI\\models
    macOS:   ~/Library/Application Support/StemStudioAI/models
    Linux:   ~/.local/share/StemStudioAI/models
    """
    env = os.environ if env is None else env
    override = _env_get(env, "STEMSTUDIO_MODELS_DIR").strip()
    if override:
        return Path(os.path.expandvars(override)).expanduser()
    plat = normalize_platform(platform_name)
    h = _home(home)
    if plat == "windows":
        local = _env_get(env, "LOCALAPPDATA").strip()
        base = Path(os.path.expandvars(local)).expanduser() if local else h / "AppData" / "Local"
        return base / APP_NAME / "models"
    if plat == "macos":
        return h / "Library" / "Application Support" / APP_NAME / "models"
    return h / ".local" / "share" / APP_NAME / "models"


def config_dir(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the per-user TUI config folder (never the desktop settings.json)."""
    env = os.environ if env is None else env
    override = _env_get(env, "STEMSTUDIO_CONFIG_DIR").strip()
    if override:
        return Path(os.path.expandvars(override)).expanduser()
    plat = normalize_platform(platform_name)
    h = _home(home)
    if plat == "windows":
        roaming = _env_get(env, "APPDATA").strip()
        base = Path(os.path.expandvars(roaming)).expanduser() if roaming else h / "AppData" / "Roaming"
        return base / APP_NAME / "tui"
    if plat == "macos":
        return h / "Library" / "Application Support" / APP_NAME / "tui"
    xdg = _env_get(env, "XDG_CONFIG_HOME").strip()
    base = Path(os.path.expandvars(xdg)).expanduser() if xdg else h / ".config"
    return base / APP_NAME / "tui"


def config_file(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    return config_dir(platform_name, env, home) / "config.json"


def history_file(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    return config_dir(platform_name, env, home) / "history.json"


def work_root(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path:
    """Return the folder used for per-job temporary scratch/render directories."""
    env = os.environ if env is None else env
    override = _env_get(env, "STEMSTUDIO_WORK_DIR").strip()
    if override:
        return Path(os.path.expandvars(override)).expanduser()
    plat = normalize_platform(platform_name)
    h = _home(home)
    if plat == "windows":
        local = _env_get(env, "LOCALAPPDATA").strip()
        base = Path(os.path.expandvars(local)).expanduser() if local else h / "AppData" / "Local"
        return base / APP_NAME / "tui" / "work"
    if plat == "macos":
        return h / "Library" / "Caches" / APP_NAME / "tui" / "work"
    xdg = _env_get(env, "XDG_CACHE_HOME").strip()
    base = Path(os.path.expandvars(xdg)).expanduser() if xdg else h / ".cache"
    return base / APP_NAME / "tui" / "work"


def default_output_dir(home: str | os.PathLike[str] | None = None) -> Path:
    """Default output folder on every OS: ~/Downloads/StemStudioAI."""
    return _home(home) / "Downloads" / "StemStudioAI"


def is_supported_media(path: str | os.PathLike[str]) -> bool:
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def desktop_install_candidates(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> list[Path]:
    """Known Desktop app install locations (used to detect shared models)."""
    env = os.environ if env is None else env
    plat = normalize_platform(platform_name)
    h = _home(home)
    candidates: list[Path] = []
    if plat == "windows":
        local = _env_get(env, "LOCALAPPDATA").strip()
        local_base = Path(os.path.expandvars(local)).expanduser() if local else h / "AppData" / "Local"
        candidates.append(local_base / "Programs" / APP_NAME / "StemStudioAI.exe")
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
            raw = _env_get(env, var).strip()
            if raw:
                candidates.append(Path(os.path.expandvars(raw)) / APP_NAME / "StemStudioAI.exe")
    elif plat == "macos":
        candidates.extend([Path("/Applications/StemStudioAI.app"), h / "Applications" / "StemStudioAI.app"])
    else:
        candidates.append(h / ".local" / "share" / "Applications" / "StemStudioAI.AppImage")
    return candidates


def is_desktop_installed(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    exists: Callable[[Path], bool] | None = None,
) -> bool:
    check = exists or (lambda p: Path(p).exists())
    return any(check(p) for p in desktop_install_candidates(platform_name, env, home))


def desktop_runtime_python(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Portable desktop runtime Python on Windows (None on macOS/Linux)."""
    env = os.environ if env is None else env
    if normalize_platform(platform_name) != "windows":
        return None
    local = _env_get(env, "LOCALAPPDATA").strip()
    base = Path(os.path.expandvars(local)).expanduser() if local else _home(home) / "AppData" / "Local"
    return base / APP_NAME / "python" / "python.exe"


def desktop_ffmpeg_candidate(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path | None:
    env = os.environ if env is None else env
    if normalize_platform(platform_name) != "windows":
        return None
    local = _env_get(env, "LOCALAPPDATA").strip()
    base = Path(os.path.expandvars(local)).expanduser() if local else _home(home) / "AppData" / "Local"
    return base / APP_NAME / "bin" / "ffmpeg.exe"


def desktop_dsp_candidate(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
) -> Path | None:
    """separate_stems.py bundled inside the installed Windows Desktop app."""
    env = os.environ if env is None else env
    if normalize_platform(platform_name) != "windows":
        return None
    local = _env_get(env, "LOCALAPPDATA").strip()
    base = Path(os.path.expandvars(local)).expanduser() if local else _home(home) / "AppData" / "Local"
    return base / "Programs" / APP_NAME / "resources" / "python" / "separate_stems.py"


def has_worker_dependencies() -> bool:
    """True when the current interpreter can run separate_stems.py."""
    return all(
        importlib.util.find_spec(name) is not None
        for name in ("audio_separator", "numpy", "soundfile")
    )


def resolve_worker_python(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    exists: Callable[[Path], bool] | None = None,
    current_executable: str | os.PathLike[str] | None = None,
    current_has_deps: bool | None = None,
) -> Path | None:
    """Pick the Python interpreter that runs separate_stems.py.

    Order: STEMSTUDIO_PYTHON override -> Windows portable desktop runtime ->
    current interpreter when it has audio-separator/numpy/soundfile.
    """
    env = os.environ if env is None else env
    check = exists or (lambda p: Path(p).exists())
    override = _env_get(env, "STEMSTUDIO_PYTHON").strip()
    if override:
        candidate = Path(os.path.expandvars(override)).expanduser()
        return candidate if check(candidate) else None
    portable = desktop_runtime_python(platform_name, env, home)
    if portable is not None and check(portable):
        return portable
    current = Path(current_executable) if current_executable else Path(sys.executable)
    deps = has_worker_dependencies() if current_has_deps is None else current_has_deps
    if deps and check(current):
        return current
    return None


def find_ffmpeg(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    exists: Callable[[Path], bool] | None = None,
    which: Callable[[str], str | None] | None = None,
) -> Path | None:
    """Find FFmpeg: STEMSTUDIO_FFMPEG -> desktop runtime -> PATH."""
    env = os.environ if env is None else env
    check = exists or (lambda p: Path(p).exists())
    override = _env_get(env, "STEMSTUDIO_FFMPEG").strip()
    if override:
        candidate = Path(os.path.expandvars(override)).expanduser()
        if check(candidate):
            return candidate
        return None
    desktop = desktop_ffmpeg_candidate(platform_name, env, home)
    if desktop is not None and check(desktop):
        return desktop
    lookup = which or shutil.which
    found = lookup("ffmpeg")
    return Path(found) if found else None


def resolve_dsp_script(
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
    home: str | os.PathLike[str] | None = None,
    package_file: str | os.PathLike[str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    exists: Callable[[Path], bool] | None = None,
) -> Path:
    """Locate separate_stems.py without modifying or duplicating it.

    Order: STEMSTUDIO_DSP_SCRIPT -> bundled wheel copy -> repository sibling ->
    Desktop app resources -> current directory.
    """
    env = os.environ if env is None else env
    check = exists or (lambda p: Path(p).exists())
    override = _env_get(env, "STEMSTUDIO_DSP_SCRIPT").strip()
    if override:
        candidate = Path(os.path.expandvars(override)).expanduser().resolve()
        if not check(candidate):
            raise FileNotFoundError(f"STEMSTUDIO_DSP_SCRIPT does not exist: {candidate}")
        return candidate
    pkg_file = Path(package_file) if package_file else Path(__file__).resolve()
    pkg_dir = pkg_file.parent
    candidates: list[Path] = [
        pkg_dir / "_bundled" / "separate_stems.py",
        pkg_dir.parent / "backend" / "separate_stems.py",
    ]
    desktop = desktop_dsp_candidate(platform_name, env, home)
    if desktop is not None:
        candidates.append(desktop)
    candidates.append((Path(cwd) if cwd is not None else Path.cwd()) / "backend" / "separate_stems.py")
    for candidate in candidates:
        if check(candidate):
            return candidate.resolve()
    raise FileNotFoundError(
        "Could not find separate_stems.py. Re-run the installer or set STEMSTUDIO_DSP_SCRIPT."
    )


def worker_environment(
    ffmpeg: Path | None = None,
    extra: Mapping[str, str] | None = None,
    base: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build the environment for the worker process (FFmpeg on PATH, UTF-8)."""
    env = dict(os.environ if base is None else base)
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    if ffmpeg is not None:
        bin_dir = str(Path(ffmpeg).expanduser().resolve().parent)
        existing = env.get("PATH") or env.get("Path") or ""
        parts = existing.split(os.pathsep) if existing else []
        norm_bin = os.path.normcase(os.path.normpath(bin_dir))
        if not any(os.path.normcase(os.path.normpath(p)) == norm_bin for p in parts if p):
            parts.insert(0, bin_dir)
        env["PATH"] = os.pathsep.join(p for p in parts if p)
    if extra:
        for key, value in extra.items():
            env[str(key)] = str(value)
    return env


@dataclass(frozen=True)
class ModelStatus:
    """Shared models folder state shown in the TUI."""

    path: Path
    desktop_installed: bool
    path_exists: bool
    low_present: int
    low_total: int
    high_present: int
    high_total: int
    label: str

    @property
    def low_ready(self) -> bool:
        return self.low_present >= self.low_total

    @property
    def high_ready(self) -> bool:
        return self.high_present >= self.high_total

    @property
    def detail(self) -> str:
        return (
            f"Low {self.low_present}/{self.low_total} files · "
            f"High {self.high_present}/{self.high_total} files"
        )


def _nonempty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def inspect_models(
    platform_name: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    models_dir_override: str | os.PathLike[str] | None = None,
    exists: Callable[[Path], bool] | None = None,
) -> ModelStatus:
    """Inspect the shared models folder and report whether the Desktop app shares it."""
    env = os.environ if env is None else env
    check = exists or (lambda p: Path(p).exists())
    path = Path(models_dir_override) if models_dir_override else models_dir(platform_name, env, home)
    desktop = is_desktop_installed(platform_name, env, home, exists=exists)
    try:
        path_exists = path.is_dir()
    except OSError:
        path_exists = False
    low_present = sum(1 for name in LOW_MODEL_FILES if _nonempty_file(path / name))
    high_present = sum(1 for name in HIGH_MODEL_FILES if _nonempty_file(path / name))

    custom_path = bool(models_dir_override) or bool(_env_get(env, "STEMSTUDIO_MODELS_DIR").strip())
    if desktop:
        label = "✓ Reusing installed models"
    elif custom_path:
        label = "✓ Using custom models folder" if path_exists else "Custom models folder (created on first run)"
    elif path_exists and (low_present or high_present):
        label = "✓ Reusing existing shared models"
    else:
        label = "Models download on first run"
    return ModelStatus(
        path=path,
        desktop_installed=desktop,
        path_exists=path_exists,
        low_present=low_present,
        low_total=len(LOW_MODEL_FILES),
        high_present=high_present,
        high_total=len(HIGH_MODEL_FILES),
        label=label,
    )


def open_folder_command(
    path: str | os.PathLike[str],
    platform_name: str | None = None,
) -> list[str]:
    """OS-specific folder open command: explorer / open / xdg-open."""
    plat = normalize_platform(platform_name)
    target = str(path)
    if plat == "windows":
        return ["explorer", os.path.normpath(target)]
    if plat == "macos":
        return ["open", target]
    return ["xdg-open", target]


def open_folder(
    path: str | os.PathLike[str],
    platform_name: str | None = None,
    mkdir: bool = True,
    popen: Callable[..., object] | None = None,
) -> list[str]:
    """Open a folder in the OS file manager and return the command used."""
    target = Path(path).expanduser()
    if mkdir:
        target.mkdir(parents=True, exist_ok=True)
    cmd = open_folder_command(target, platform_name)
    launcher = popen or subprocess.Popen
    kwargs: dict[str, object] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    if normalize_platform(platform_name) == "windows":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    launcher(cmd, **kwargs)
    return cmd
