"""Cross-platform path, model-sharing, and OS helper tests (no real OS calls needed)."""

from __future__ import annotations

from pathlib import Path

import pytest

from stemstudio_tui import paths
from stemstudio_tui.paths import (
    HIGH_MODEL_FILES,
    LOW_MODEL_FILES,
    ModelStatus,
)


# ------------------------------------------------------------------ directories


def test_normalize_platform():
    assert paths.normalize_platform("Windows") == "windows"
    assert paths.normalize_platform("win32") == "windows"
    assert paths.normalize_platform("NT") == "windows"
    assert paths.normalize_platform("Darwin") == "macos"
    assert paths.normalize_platform("macOS") == "macos"
    assert paths.normalize_platform("Linux") == "linux"
    assert paths.normalize_platform("FreeBSD") == "freebsd"


def test_models_dir_per_os(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "LocalAppData"
    assert paths.models_dir("windows", {"LOCALAPPDATA": str(local)}, home) == local / "StemStudioAI" / "models"
    assert (
        paths.models_dir("windows", {}, home)
        == home / "AppData" / "Local" / "StemStudioAI" / "models"
    )
    assert (
        paths.models_dir("macos", {}, home)
        == home / "Library" / "Application Support" / "StemStudioAI" / "models"
    )
    assert paths.models_dir("linux", {}, home) == home / ".local" / "share" / "StemStudioAI" / "models"
    custom = tmp_path / "custom-models"
    assert paths.models_dir("linux", {"STEMSTUDIO_MODELS_DIR": str(custom)}, home) == custom


def test_config_dir_per_os(tmp_path):
    home = tmp_path / "home"
    roaming = tmp_path / "Roaming"
    xdg = tmp_path / "xdg-config"
    assert paths.config_dir("windows", {"APPDATA": str(roaming)}, home) == roaming / "StemStudioAI" / "tui"
    assert (
        paths.config_dir("windows", {}, home)
        == home / "AppData" / "Roaming" / "StemStudioAI" / "tui"
    )
    assert (
        paths.config_dir("macos", {}, home)
        == home / "Library" / "Application Support" / "StemStudioAI" / "tui"
    )
    assert paths.config_dir("linux", {"XDG_CONFIG_HOME": str(xdg)}, home) == xdg / "StemStudioAI" / "tui"
    assert paths.config_dir("linux", {}, home) == home / ".config" / "StemStudioAI" / "tui"
    assert paths.config_file("linux", {}, home).name == "config.json"
    assert paths.history_file("linux", {}, home).name == "history.json"
    override = tmp_path / "override-config"
    dirs = {"STEMSTUDIO_CONFIG_DIR": str(override), "XDG_CONFIG_HOME": str(xdg)}
    assert paths.config_dir("linux", dirs, home) == override


def test_work_root_per_os(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "LocalAppData"
    cache = tmp_path / "xdg-cache"
    assert paths.work_root("windows", {"LOCALAPPDATA": str(local)}, home) == local / "StemStudioAI" / "tui" / "work"
    assert (
        paths.work_root("macos", {}, home)
        == home / "Library" / "Caches" / "StemStudioAI" / "tui" / "work"
    )
    assert paths.work_root("linux", {"XDG_CACHE_HOME": str(cache)}, home) == cache / "StemStudioAI" / "tui" / "work"
    assert paths.work_root("linux", {}, home) == home / ".cache" / "StemStudioAI" / "tui" / "work"
    override = tmp_path / "work-override"
    assert paths.work_root("linux", {"STEMSTUDIO_WORK_DIR": str(override)}, home) == override


def test_default_output_dir(tmp_path):
    assert paths.default_output_dir(tmp_path) == tmp_path / "Downloads" / "StemStudioAI"


def test_supported_media_matches_desktop_app():
    assert set(paths.SUPPORTED_EXTENSIONS) == {
        ".mp4", ".mkv", ".mov", ".wav", ".mp3", ".flac", ".m4a",
    }
    for name in ("a.wav", "a.MP3", "clip.FLAC", "x.m4a", "v.mp4", "v.mkv", "v.mov"):
        assert paths.is_supported_media(name), name
    for name in ("notes.txt", "cover.jpg", "song.ogg", "noext"):
        assert not paths.is_supported_media(name), name


# ------------------------------------------------------------------ desktop detection / models


def test_desktop_install_candidates_per_os(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    win = paths.desktop_install_candidates("windows", {"LOCALAPPDATA": str(local)}, home)
    assert local / "Programs" / "StemStudioAI" / "StemStudioAI.exe" in win
    mac = paths.desktop_install_candidates("macos", {}, home)
    assert Path("/Applications/StemStudioAI.app") in mac
    assert home / "Applications" / "StemStudioAI.app" in mac
    linux = paths.desktop_install_candidates("linux", {}, home)
    assert home / ".local" / "share" / "Applications" / "StemStudioAI.AppImage" in linux


def test_desktop_installed_detection(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    exe = local / "Programs" / "StemStudioAI" / "StemStudioAI.exe"
    assert not paths.is_desktop_installed("windows", {"LOCALAPPDATA": str(local)}, home, exists=lambda p: False)
    assert paths.is_desktop_installed("windows", {"LOCALAPPDATA": str(local)}, home, exists=lambda p: p == exe)
    # macOS/Linux ignore Windows env overrides.
    assert not paths.is_desktop_installed("macos", {"LOCALAPPDATA": str(local)}, home, exists=lambda p: p == exe)


def _write_models(folder: Path, names: tuple[str, ...], count: int | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    chosen = names if count is None else names[:count]
    for name in chosen:
        (folder / name).write_bytes(b"model-data")


def test_inspect_models_reuses_desktop_models_on_windows(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    exe = local / "Programs" / "StemStudioAI" / "StemStudioAI.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    models = local / "StemStudioAI" / "models"
    _write_models(models, LOW_MODEL_FILES)
    _write_models(models, HIGH_MODEL_FILES)

    status = paths.inspect_models("windows", {"LOCALAPPDATA": str(local)}, home)
    assert status.path == models
    assert status.desktop_installed is True
    assert status.path_exists is True
    assert status.low_present == 3 and status.low_total == 3 and status.low_ready
    assert status.high_present == 10 and status.high_total == 10 and status.high_ready
    assert status.label == "✓ Reusing installed models"
    assert "Low 3/3" in status.detail and "High 10/10" in status.detail


def test_inspect_models_desktop_installed_even_before_first_download(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    exe = local / "Programs" / "StemStudioAI" / "StemStudioAI.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    status = paths.inspect_models("windows", {"LOCALAPPDATA": str(local)}, home)
    assert status.desktop_installed is True
    assert status.low_ready is False and status.high_ready is False
    assert status.label == "✓ Reusing installed models"


def test_inspect_models_existing_shared_models_without_desktop(tmp_path):
    home = tmp_path / "home"
    models = home / ".local" / "share" / "StemStudioAI" / "models"
    _write_models(models, LOW_MODEL_FILES, 2)
    _write_models(models, HIGH_MODEL_FILES, 5)
    status = paths.inspect_models("linux", {}, home, exists=lambda p: False)
    assert status.desktop_installed is False
    assert status.low_present == 2 and status.high_present == 5
    assert status.label == "✓ Reusing existing shared models"


def test_inspect_models_fresh_machine_and_custom_folder(tmp_path):
    home = tmp_path / "home"
    status = paths.inspect_models("linux", {}, home, exists=lambda p: False)
    assert status.path_exists is False
    assert status.label == "Models download on first run"

    custom = tmp_path / "custom"
    status = paths.inspect_models("linux", {}, home, models_dir_override=custom, exists=lambda p: False)
    assert status.path == custom
    assert status.label == "Custom models folder (created on first run)"
    custom.mkdir()
    status = paths.inspect_models("linux", {}, home, models_dir_override=custom, exists=lambda p: False)
    assert status.label == "✓ Using custom models folder"


def test_model_status_detail_and_ready_flags(tmp_path):
    status = ModelStatus(
        path=tmp_path,
        desktop_installed=False,
        path_exists=True,
        low_present=3,
        low_total=3,
        high_present=4,
        high_total=10,
        label="x",
    )
    assert status.low_ready and not status.high_ready
    assert status.detail == "Low 3/3 files · High 4/10 files"


# ------------------------------------------------------------------ worker / ffmpeg / dsp resolution


def test_desktop_runtime_helpers_only_windows(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    env = {"LOCALAPPDATA": str(local)}
    assert paths.desktop_runtime_python("windows", env, home) == local / "StemStudioAI" / "python" / "python.exe"
    assert paths.desktop_runtime_python("linux", env, home) is None
    assert paths.desktop_runtime_python("macos", env, home) is None
    assert paths.desktop_ffmpeg_candidate("windows", env, home) == local / "StemStudioAI" / "bin" / "ffmpeg.exe"
    assert paths.desktop_ffmpeg_candidate("linux", env, home) is None
    assert (
        paths.desktop_dsp_candidate("windows", env, home)
        == local / "Programs" / "StemStudioAI" / "resources" / "python" / "separate_stems.py"
    )


def test_resolve_worker_python_order(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    env = {"LOCALAPPDATA": str(local)}
    portable = local / "StemStudioAI" / "python" / "python.exe"
    override = tmp_path / "override-python.exe"
    current = tmp_path / "current-python.exe"
    files = {portable, override, current}
    exists = lambda p: p in files

    assert paths.resolve_worker_python(
        "windows", {**env, "STEMSTUDIO_PYTHON": str(override)}, home,
        exists=exists, current_executable=current, current_has_deps=True,
    ) == override
    assert paths.resolve_worker_python(
        "windows", {**env, "STEMSTUDIO_PYTHON": str(tmp_path / "missing.exe")}, home,
        exists=exists, current_executable=current, current_has_deps=True,
    ) is None
    # Desktop portable runtime wins over the current interpreter.
    assert paths.resolve_worker_python(
        "windows", env, home, exists=exists, current_executable=current, current_has_deps=True,
    ) == portable
    # On non-Windows only the current interpreter (when it has the worker dependencies).
    assert paths.resolve_worker_python(
        "linux", {}, home, exists=exists, current_executable=current, current_has_deps=True,
    ) == current
    assert paths.resolve_worker_python(
        "linux", {}, home, exists=exists, current_executable=current, current_has_deps=False,
    ) is None


def test_find_ffmpeg_order(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    env = {"LOCALAPPDATA": str(local)}
    desktop = local / "StemStudioAI" / "bin" / "ffmpeg.exe"
    override = tmp_path / "my-ffmpeg.exe"
    files = {desktop, override}
    exists = lambda p: p in files
    path_ffmpeg = tmp_path / "usr-bin" / "ffmpeg"

    assert paths.find_ffmpeg("windows", {**env, "STEMSTUDIO_FFMPEG": str(override)}, home, exists=exists) == override
    assert paths.find_ffmpeg(
        "windows", {**env, "STEMSTUDIO_FFMPEG": str(tmp_path / "nope")}, home, exists=exists
    ) is None
    assert paths.find_ffmpeg("windows", env, home, exists=exists, which=lambda _n: None) == desktop
    assert paths.find_ffmpeg(
        "linux", {}, home, exists=lambda p: False, which=lambda name: str(path_ffmpeg) if name == "ffmpeg" else None
    ) == path_ffmpeg
    assert paths.find_ffmpeg("linux", {}, home, exists=lambda p: False, which=lambda _n: None) is None


def test_resolve_dsp_script_order(tmp_path):
    home = tmp_path / "home"
    local = tmp_path / "Local"
    env = {"LOCALAPPDATA": str(local)}
    pkg_dir = tmp_path / "pkg" / "stemstudio_tui"
    package_file = pkg_dir / "paths.py"
    bundled = pkg_dir / "_bundled" / "separate_stems.py"
    sibling = pkg_dir.parent / "backend" / "separate_stems.py"
    desktop = paths.desktop_dsp_candidate("windows", env, home)
    cwd_dsp = tmp_path / "cwd" / "backend" / "separate_stems.py"
    override = tmp_path / "override_dsp.py"

    def resolve(files, **kwargs):
        return paths.resolve_dsp_script(
            env=kwargs.get("env", {}),
            platform_name=kwargs.get("platform_name", "linux"),
            home=home,
            package_file=package_file,
            cwd=tmp_path / "cwd",
            exists=lambda p: Path(p) in files,
        )

    assert resolve({override}, env={"STEMSTUDIO_DSP_SCRIPT": str(override)}) == override.resolve()
    with pytest.raises(FileNotFoundError):
        resolve(set(), env={"STEMSTUDIO_DSP_SCRIPT": str(override)})
    assert resolve({bundled, sibling}) == bundled.resolve()
    assert resolve({sibling}) == sibling.resolve()
    assert resolve({desktop, cwd_dsp}, env=env, platform_name="windows") == desktop.resolve()
    assert resolve({cwd_dsp}) == cwd_dsp.resolve()
    with pytest.raises(FileNotFoundError):
        resolve(set())


def test_worker_environment_prepends_ffmpeg(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg = bin_dir / "ffmpeg.exe"
    ffmpeg.write_bytes(b"x")
    base = {"PATH": "C:/Windows/System32;C:/Other", "KEEP": "1"}
    env = paths.worker_environment(ffmpeg, extra={"FOO": "bar"}, base=base)
    parts = env["PATH"].split(paths.os.pathsep)
    assert Path(parts[0]) == bin_dir.resolve()
    assert "C:/Windows/System32" in parts
    assert env["PYTHONUTF8"] == "1" and env["PYTHONUNBUFFERED"] == "1"
    assert env["FOO"] == "bar" and env["KEEP"] == "1"


# ------------------------------------------------------------------ open folder


def test_open_folder_command_per_os(tmp_path):
    target = tmp_path / "out"
    win = paths.open_folder_command(target, "windows")
    assert win == ["explorer", paths.os.path.normpath(str(target))]
    assert paths.open_folder_command(target, "macos") == ["open", str(target)]
    assert paths.open_folder_command(target, "linux") == ["xdg-open", str(target)]


def test_open_folder_creates_directory_and_calls_launcher(tmp_path):
    target = tmp_path / "nested" / "output"
    calls = []

    def fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return object()

    cmd = paths.open_folder(target, "linux", popen=fake_popen)
    assert target.is_dir()
    assert cmd == ["xdg-open", str(target)]
    assert calls and calls[0][0] == cmd
    assert calls[0][1]["start_new_session"] is True
