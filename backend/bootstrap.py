"""Portable first-run bootstrapper for StemStudio AI (%LOCALAPPDATA%\\StemStudioAI\\)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from hardware import HardwareInfo, detect_hardware


def resource_root() -> Path:
    """Return directory containing bundled backend data files."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


APP_DIR = resource_root()
MODELS_MANIFEST_PATH = APP_DIR / "models.json"
REQUIREMENTS_PATH = APP_DIR / "requirements.txt"
SETUP_SCHEMA_VERSION = 1

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_USER_AGENT = "StemStudioAI/1.0"
_CHUNK_SIZE = 256 * 1024  # 256 KiB

ProgressCallback = Callable[[str, str, float, str], None]
# Signature: (step_id, state ["pending"|"running"|"done"|"error"], overall_pct [0..100], detail_text)


class SetupCancelled(RuntimeError):
    """Raised when the user cancels setup or model download."""


@dataclass(frozen=True)
class RuntimePaths:
    """Isolated portable runtime directory layout."""

    root: Path

    @property
    def python_dir(self) -> Path:
        return self.root / "python"

    @property
    def python_exe(self) -> Path:
        return self.python_dir / "python.exe"

    @property
    def bin_dir(self) -> Path:
        return self.root / "bin"

    @property
    def ffmpeg_exe(self) -> Path:
        return self.bin_dir / "ffmpeg.exe"

    @property
    def ffprobe_exe(self) -> Path:
        return self.bin_dir / "ffprobe.exe"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    @property
    def setup_marker(self) -> Path:
        return self.root / "setup_complete.json"


@dataclass(frozen=True)
class ResolvedRuntime:
    """Active binaries selected for execution (portable preferred, dev fallback)."""

    python_exe: str
    bin_dir: Optional[Path]
    ffmpeg_exe: Optional[str]
    ffprobe_exe: Optional[str]
    models_dir: Path
    source: str  # "portable" | "venv" | "system"


def default_runtime_paths() -> RuntimePaths:
    """Return default %LOCALAPPDATA%\\StemStudioAI\\ paths."""
    local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return RuntimePaths(root=(Path(local_app_data) / "StemStudioAI").resolve())


def load_models_manifest(path: Path = MODELS_MANIFEST_PATH) -> dict:
    """Load and lightly validate models.json single source of truth."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or "tiers" not in data:
        raise ValueError(f"Invalid models manifest: {path}")
    for tier in ("low", "high"):
        if tier not in data["tiers"] or not isinstance(data["tiers"][tier].get("models"), list):
            raise ValueError(f"models.json missing valid tier '{tier}'")
    return data


def get_tier_info(tier: str, manifest: Optional[dict] = None) -> dict:
    m = manifest if manifest is not None else load_models_manifest()
    key = "high" if str(tier).lower() == "high" else "low"
    return m["tiers"][key]


def get_tier_required_files(tier: str, manifest: Optional[dict] = None) -> list[dict]:
    """Flatten all required model + yaml config files for a tier."""
    m = manifest if manifest is not None else load_models_manifest()
    mirrors = list(m.get("mirrors") or [])
    info = get_tier_info(tier, m)
    items: list[dict] = []
    for entry in info.get("models", []):
        req_files = entry.get("required_files") or [entry["filename"]]
        label = entry.get("label") or entry["filename"]
        approx_mb = float(entry.get("approx_mb") or 0.0)
        for fname in req_files:
            is_primary = fname == entry["filename"]
            items.append(
                {
                    "filename": fname,
                    "label": label if is_primary else f"{label} config",
                    "approx_bytes": int((approx_mb * 1024 * 1024) if is_primary else 2048),
                    "urls": [f"{base.rstrip('/')}/{fname}" for base in mirrors],
                }
            )
    return items


def get_missing_models(
    tier: str,
    models_dir: Path,
    manifest: Optional[dict] = None,
) -> list[dict]:
    """Return required files for `tier` that are missing or empty in `models_dir`."""
    missing: list[dict] = []
    for item in get_tier_required_files(tier, manifest):
        fp = models_dir / item["filename"]
        if not fp.exists() or fp.stat().st_size <= 0:
            missing.append(item)
    return missing


def has_dev_venv(app_dir: Path = APP_DIR) -> bool:
    return (app_dir / ".venv" / "Scripts" / "python.exe").exists()


def resolve_runtime_binaries(
    app_dir: Path = APP_DIR,
    paths: Optional[RuntimePaths] = None,
    models_dir_override: Optional[Path] = None,
) -> ResolvedRuntime:
    """Prefer portable %LOCALAPPDATA%\\StemStudioAI\\ binaries; fall back to .venv/PATH."""
    rp = paths or default_runtime_paths()
    models_dir = models_dir_override or rp.models_dir

    # Python selection
    venv_py = app_dir / ".venv" / "Scripts" / "python.exe"
    if rp.python_exe.exists():
        py_exe = str(rp.python_exe)
        source = "portable"
    elif venv_py.exists():
        py_exe = str(venv_py)
        source = "venv"
    else:
        py_exe = sys.executable
        source = "system"

    # FFmpeg / FFprobe selection (portable bin preferred)
    if rp.ffmpeg_exe.exists() and rp.ffprobe_exe.exists():
        bin_dir: Optional[Path] = rp.bin_dir
        ffmpeg_exe: Optional[str] = str(rp.ffmpeg_exe)
        ffprobe_exe: Optional[str] = str(rp.ffprobe_exe)
    else:
        bin_dir = rp.bin_dir if rp.bin_dir.exists() else None
        ffmpeg_exe = shutil.which("ffmpeg")
        ffprobe_exe = shutil.which("ffprobe")

    return ResolvedRuntime(
        python_exe=py_exe,
        bin_dir=bin_dir,
        ffmpeg_exe=ffmpeg_exe,
        ffprobe_exe=ffprobe_exe,
        models_dir=models_dir,
        source=source,
    )


def inject_bin_into_env(env: dict[str, str], bin_dir: Optional[Path]) -> dict[str, str]:
    """Prepend portable bin directory to PATH without modifying system PATH."""
    if bin_dir is None:
        return env
    updated = dict(env)
    current_path = updated.get("PATH", "")
    bin_str = str(bin_dir)
    parts = [p for p in current_path.split(os.pathsep) if p]
    if not parts or os.path.normcase(parts[0]) != os.path.normcase(bin_str):
        updated["PATH"] = os.pathsep.join([bin_str] + parts)
    return updated


def is_setup_complete(
    paths: Optional[RuntimePaths] = None,
    manifest: Optional[dict] = None,
) -> bool:
    """Return True only when marker JSON, portable binaries, and low models are all valid."""
    rp = paths or default_runtime_paths()
    if not rp.setup_marker.exists():
        return False
    try:
        marker = json.loads(rp.setup_marker.read_text(encoding="utf-8"))
        if not isinstance(marker, dict) or marker.get("schema_version") != SETUP_SCHEMA_VERSION:
            return False
    except Exception:
        return False

    if not rp.python_exe.exists():
        return False
    if not rp.ffmpeg_exe.exists() or not rp.ffprobe_exe.exists():
        return False

    try:
        if get_missing_models("low", rp.models_dir, manifest):
            return False
    except Exception:
        return False

    return True


def patch_python_pth(pth_path: Path) -> str:
    """Enable `import site` and ensure Lib/site-packages is present in python312._pth."""
    raw = pth_path.read_text(encoding="utf-8")
    lines = raw.splitlines()
    out_lines: list[str] = []
    saw_import_site = False
    saw_site_packages = False
    saw_dot = False

    for line in lines:
        stripped = line.strip()
        if stripped == ".":
            saw_dot = True
            out_lines.append(".")
        elif stripped.lower() in ("lib\\site-packages", "lib/site-packages"):
            saw_site_packages = True
            out_lines.append("Lib\\site-packages")
        elif re.match(r"^#?\s*import\s+site\s*$", stripped):
            if not saw_import_site:
                out_lines.append("import site")
                saw_import_site = True
        else:
            out_lines.append(line)

    if not saw_dot:
        out_lines.insert(0, ".")
    if not saw_site_packages:
        # Place before `import site` if present
        if "import site" in out_lines:
            idx = out_lines.index("import site")
            out_lines.insert(idx, "Lib\\site-packages")
        else:
            out_lines.append("Lib\\site-packages")
    if not saw_import_site:
        out_lines.append("import site")

    result = "\n".join(out_lines) + "\n"
    if result != raw:
        pth_path.write_text(result, encoding="utf-8")
    return result


def build_pip_install_list(
    requirements_path: Path = REQUIREMENTS_PATH,
    has_nvidia_cuda: bool = False,
) -> list[str]:
    """Read requirements.txt, switching audio-separator[cpu]/[gpu] based on CUDA."""
    specs: list[str] = []
    if requirements_path.exists():
        for raw_line in requirements_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("audio-separator"):
                target_extra = "gpu" if has_nvidia_cuda else "cpu"
                if "==" in line:
                    ver = line.split("==", 1)[1].strip()
                    specs.append(f"audio-separator[{target_extra}]=={ver}")
                else:
                    specs.append(f"audio-separator[{target_extra}]")
            else:
                specs.append(line)

    # Guarantee required core modules are always explicitly present
    existing_names = {
        re.split(r"[<>=!\[]", s, maxsplit=1)[0].strip().lower() for s in specs
    }
    if "audio-separator" not in existing_names:
        specs.insert(0, f"audio-separator[{'gpu' if has_nvidia_cuda else 'cpu'}]")
    for mandatory_spec in ("audioread==3.1.0", "soundfile==0.14.0", "numpy==2.5.5"):
        pkg_name = mandatory_spec.split("==", 1)[0].lower()
        if pkg_name not in existing_names:
            specs.append(mandatory_spec)
    return specs


def _format_mb(num_bytes: int) -> str:
    return f"{num_bytes / (1024 * 1024):.1f} MB"


def download_file_resumable(
    urls: list[str] | str,
    dest: Path,
    *,
    expected_bytes: int = 0,
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
) -> Path:
    """Download a file using `.part` resume and atomic rename across mirror URLs."""
    url_list = [urls] if isinstance(urls, str) else list(urls)
    if not url_list:
        raise ValueError("No download URLs provided")

    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        sz = dest.stat().st_size
        if on_progress:
            on_progress(sz, max(sz, expected_bytes))
        return dest

    part_path = dest.with_name(dest.name + ".part")
    last_err: Optional[Exception] = None

    for url in url_list:
        for attempt in range(2):
            if cancel_event and cancel_event.is_set():
                raise SetupCancelled("Download cancelled.")
            existing = part_path.stat().st_size if part_path.exists() else 0
            headers = {"User-Agent": _USER_AGENT}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"

            req = urllib.request.Request(url, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = getattr(resp, "status", 200)
                    if existing > 0 and status == 206:
                        mode = "ab"
                        content_range = resp.headers.get("Content-Range", "")
                        m = re.search(r"/(\d+)$", content_range)
                        total = int(m.group(1)) if m else existing + int(resp.headers.get("Content-Length") or 0)
                        downloaded = existing
                    else:
                        # Server ignored Range or fresh download
                        mode = "wb"
                        downloaded = 0
                        cl = resp.headers.get("Content-Length")
                        total = int(cl) if cl and cl.isdigit() else expected_bytes

                    with open(part_path, mode) as fh:
                        while True:
                            if cancel_event and cancel_event.is_set():
                                raise SetupCancelled("Download cancelled.")
                            chunk = resp.read(_CHUNK_SIZE)
                            if not chunk:
                                break
                            fh.write(chunk)
                            downloaded += len(chunk)
                            if on_progress:
                                on_progress(downloaded, max(total, downloaded, expected_bytes))

                if part_path.stat().st_size <= 0:
                    raise RuntimeError(f"Downloaded empty file from {url}")
                os.replace(part_path, dest)
                return dest

            except SetupCancelled:
                raise
            except urllib.error.HTTPError as exc:
                if exc.code == 416 and existing > 0:
                    # Existing .part already reached or exceeded server length; verify or restart
                    content_range = exc.headers.get("Content-Range", "")
                    m = re.search(r"/(\d+)$", content_range)
                    if m and int(m.group(1)) == existing:
                        os.replace(part_path, dest)
                        return dest
                    part_path.unlink(missing_ok=True)
                    last_err = exc
                    continue
                last_err = exc
                break
            except Exception as exc:
                last_err = exc
                if attempt == 0:
                    time.sleep(0.6)
                    continue
                break

    raise RuntimeError(f"Failed to download {dest.name}: {last_err}")


def _run_subprocess(
    cmd: list[str],
    *,
    env: Optional[dict[str, str]] = None,
    cancel_event: Optional[threading.Event] = None,
    on_line: Optional[Callable[[str], None]] = None,
) -> int:
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )
    assert proc.stdout is not None
    try:
        for raw in proc.stdout:
            if cancel_event and cancel_event.is_set():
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
                raise SetupCancelled("Setup cancelled.")
            line = raw.strip()
            if line and on_line:
                on_line(line)
        return proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()


def _install_portable_python(
    paths: RuntimePaths,
    runtime_cfg: dict,
    on_progress: ProgressCallback,
    cancel_event: Optional[threading.Event],
) -> None:
    on_progress("python", "running", 4.0, "Downloading Python 3.12 embeddable...")
    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    paths.python_dir.mkdir(parents=True, exist_ok=True)

    embed_zip = paths.cache_dir / f"python-{runtime_cfg['python_version']}-embed-amd64.zip"
    approx_bytes = int(float(runtime_cfg.get("python_embed_size_mb", 11)) * 1024 * 1024)

    if not paths.python_exe.exists():
        download_file_resumable(
            runtime_cfg["python_embed_url"],
            embed_zip,
            expected_bytes=approx_bytes,
            cancel_event=cancel_event,
            on_progress=lambda d, t: on_progress(
                "python",
                "running",
                4.0 + 9.0 * (d / max(1, t)),
                f"Downloading Python 3.12 ({_format_mb(d)} / {_format_mb(t)})",
            ),
        )
        on_progress("python", "running", 14.0, "Extracting Python 3.12...")
        with zipfile.ZipFile(embed_zip, "r") as zf:
            zf.extractall(paths.python_dir)

    # Always ensure python312._pth enables import site
    pth_files = sorted(paths.python_dir.glob("python*._pth"))
    for pth in pth_files:
        patch_python_pth(pth)

    # Bootstrap pip if missing
    rc = _run_subprocess(
        [str(paths.python_exe), "-m", "pip", "--version"],
        cancel_event=cancel_event,
    )
    if rc != 0:
        get_pip = paths.cache_dir / "get-pip.py"
        download_file_resumable(
            runtime_cfg["get_pip_url"],
            get_pip,
            expected_bytes=int(float(runtime_cfg.get("get_pip_size_mb", 2.3)) * 1024 * 1024),
            cancel_event=cancel_event,
            on_progress=lambda d, t: on_progress(
                "python",
                "running",
                15.0 + 3.0 * (d / max(1, t)),
                f"Downloading pip ({_format_mb(d)} / {_format_mb(t)})",
            ),
        )
        on_progress("python", "running", 18.5, "Bootstrapping pip...")
        pip_rc = _run_subprocess(
            [str(paths.python_exe), str(get_pip), "--no-warn-script-location"],
            cancel_event=cancel_event,
        )
        if pip_rc != 0:
            raise RuntimeError("Failed to bootstrap pip into embedded Python.")

    # Clean cached python zip only after success
    embed_zip.unlink(missing_ok=True)
    on_progress("python", "done", 20.0, "Python 3.12 ready.")


def _install_portable_ffmpeg(
    paths: RuntimePaths,
    runtime_cfg: dict,
    on_progress: ProgressCallback,
    cancel_event: Optional[threading.Event],
) -> None:
    paths.bin_dir.mkdir(parents=True, exist_ok=True)
    if paths.ffmpeg_exe.exists() and paths.ffprobe_exe.exists():
        on_progress("ffmpeg", "done", 38.0, "FFmpeg ready.")
        return

    paths.cache_dir.mkdir(parents=True, exist_ok=True)
    ff_zip = paths.cache_dir / "ffmpeg-release-essentials.zip"
    approx_bytes = int(float(runtime_cfg.get("ffmpeg_zip_size_mb", 114)) * 1024 * 1024)

    download_file_resumable(
        runtime_cfg["ffmpeg_zip_url"],
        ff_zip,
        expected_bytes=approx_bytes,
        cancel_event=cancel_event,
        on_progress=lambda d, t: on_progress(
            "ffmpeg",
            "running",
            20.0 + 15.0 * (d / max(1, t)),
            f"Downloading FFmpeg ({_format_mb(d)} / {_format_mb(t)})",
        ),
    )

    on_progress("ffmpeg", "running", 36.0, "Extracting ffmpeg.exe & ffprobe.exe...")
    found = {"ffmpeg.exe": False, "ffprobe.exe": False}
    with zipfile.ZipFile(ff_zip, "r") as zf:
        for member in zf.infolist():
            base = Path(member.filename).name.lower()
            if base in found and not member.is_dir():
                target = paths.bin_dir / base
                tmp = target.with_name(target.name + ".tmp")
                with zf.open(member, "r") as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                os.replace(tmp, target)
                found[base] = True

    if not all(found.values()):
        raise RuntimeError("Downloaded FFmpeg archive did not contain ffmpeg.exe and ffprobe.exe.")

    ff_zip.unlink(missing_ok=True)
    on_progress("ffmpeg", "done", 38.0, "FFmpeg ready.")


def _install_runtime_packages(
    paths: RuntimePaths,
    hw: HardwareInfo,
    on_progress: ProgressCallback,
    cancel_event: Optional[threading.Event],
) -> list[str]:
    specs = build_pip_install_list(REQUIREMENTS_PATH, has_nvidia_cuda=hw.has_nvidia_cuda)
    engine_label = "GPU (CUDA)" if hw.has_nvidia_cuda else "CPU"
    on_progress("engine", "running", 40.0, f"Installing audio engine ({engine_label})...")

    cmd = [
        str(paths.python_exe),
        "-m",
        "pip",
        "install",
        "--no-warn-script-location",
        "--prefer-binary",
        *specs,
    ]
    pkg_counter = [0]

    def _on_line(line: str) -> None:
        low = line.lower()
        if low.startswith(("collecting ", "downloading ", "installing collected")):
            pkg_counter[0] = min(100, pkg_counter[0] + 1)
            pct = 40.0 + min(23.0, pkg_counter[0] * 0.45)
            short = line[:62] + ("…" if len(line) > 62 else "")
            on_progress("engine", "running", pct, short)

    rc = _run_subprocess(cmd, cancel_event=cancel_event, on_line=_on_line)
    if rc != 0:
        raise RuntimeError("pip install failed for runtime packages.")

    on_progress("engine", "done", 64.0, "Audio engine installed.")
    return specs


def download_tier_models(
    tier: str,
    models_dir: Path,
    *,
    manifest: Optional[dict] = None,
    step_id: str = "models",
    pct_start: float = 65.0,
    pct_end: float = 92.0,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> list[str]:
    """Download any missing models for `tier` (`low` or `high`) with `.part` resume."""
    models_dir.mkdir(parents=True, exist_ok=True)
    missing = get_missing_models(tier, models_dir, manifest)
    if not missing:
        if on_progress:
            on_progress(step_id, "done", pct_end, f"All {tier} models ready.")
        return []

    total_expected = sum(max(1, item["approx_bytes"]) for item in missing)
    completed_bytes = 0
    downloaded_names: list[str] = []

    for item in missing:
        dest = models_dir / item["filename"]
        est = max(1, item["approx_bytes"])

        def _file_prog(done: int, total: int, _est=est, _done_before=completed_bytes, _lbl=item["label"]) -> None:
            if not on_progress:
                return
            frac = min(1.0, done / max(1, total))
            overall_bytes = _done_before + int(frac * _est)
            overall_frac = min(1.0, overall_bytes / max(1, total_expected))
            pct = pct_start + (pct_end - pct_start) * overall_frac
            on_progress(
                step_id,
                "running",
                pct,
                f"Downloading {_lbl} ({_format_mb(done)} / {_format_mb(total)})",
            )

        download_file_resumable(
            item["urls"],
            dest,
            expected_bytes=est,
            on_progress=_file_prog,
            cancel_event=cancel_event,
        )
        completed_bytes += est
        downloaded_names.append(item["filename"])

    if on_progress:
        on_progress(step_id, "done", pct_end, f"{tier.capitalize()} AI models ready.")
    return downloaded_names


def verify_environment(
    paths: RuntimePaths,
    on_progress: ProgressCallback,
    cancel_event: Optional[threading.Event],
) -> None:
    """Verify embedded Python imports and portable ffmpeg exit cleanly."""
    on_progress("verify", "running", 94.0, "Verifying Python audio imports...")
    import_rc = _run_subprocess(
        [
            str(paths.python_exe),
            "-c",
            "import audio_separator, audioread, soundfile, numpy; print('IMPORTS_OK')",
        ],
        cancel_event=cancel_event,
    )
    if import_rc != 0:
        raise RuntimeError(
            "Verification failed: embedded Python could not import audio_separator, audioread, soundfile, or numpy."
        )

    on_progress("verify", "running", 97.0, "Verifying portable FFmpeg...")
    ff_rc = _run_subprocess(
        [str(paths.ffmpeg_exe), "-version"],
        cancel_event=cancel_event,
    )
    if ff_rc != 0:
        raise RuntimeError("Verification failed: portable ffmpeg.exe returned non-zero exit code.")

    on_progress("verify", "done", 100.0, "Setup verified and ready!")


def write_setup_marker(paths: RuntimePaths, hw: HardwareInfo, packages: list[str]) -> None:
    """Atomically write setup_complete.json after verification succeeds."""
    paths.root.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": SETUP_SCHEMA_VERSION,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "compute_mode": "gpu" if hw.has_nvidia_cuda else "cpu",
        "hardware": hw.pill_text,
        "python_exe": str(paths.python_exe),
        "ffmpeg_exe": str(paths.ffmpeg_exe),
        "models_dir": str(paths.models_dir),
        "packages": packages,
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".setup_", suffix=".tmp", dir=str(paths.root))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, paths.setup_marker)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def run_bootstrap(
    *,
    paths: Optional[RuntimePaths] = None,
    hw: Optional[HardwareInfo] = None,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> RuntimePaths:
    """Execute full idempotent portable runtime setup / repair pipeline."""
    rp = paths or default_runtime_paths()
    hw_info = hw or detect_hardware()
    manifest = load_models_manifest()
    runtime_cfg = manifest["runtime"]

    emit: ProgressCallback = on_progress or (lambda _s, _st, _p, _d: None)
    current_step = "python"

    try:
        rp.root.mkdir(parents=True, exist_ok=True)
        rp.models_dir.mkdir(parents=True, exist_ok=True)

        current_step = "python"
        _install_portable_python(rp, runtime_cfg, emit, cancel_event)

        current_step = "ffmpeg"
        _install_portable_ffmpeg(rp, runtime_cfg, emit, cancel_event)

        current_step = "engine"
        installed_specs = _install_runtime_packages(rp, hw_info, emit, cancel_event)

        current_step = "models"
        download_tier_models(
            "low",
            rp.models_dir,
            manifest=manifest,
            step_id="models",
            pct_start=65.0,
            pct_end=92.0,
            on_progress=emit,
            cancel_event=cancel_event,
        )

        current_step = "verify"
        verify_environment(rp, emit, cancel_event)
        write_setup_marker(rp, hw_info, installed_specs)
        return rp

    except SetupCancelled:
        emit(current_step, "error", 0.0, "Setup cancelled. Completed downloads were kept.")
        raise
    except Exception as exc:
        emit(current_step, "error", 0.0, str(exc))
        raise


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="StemStudio AI Portable Runtime Bootstrapper")
    parser.add_argument("--dry-run", action="store_true", help="Print plan without downloading")
    parser.add_argument("--repair", action="store_true", help="Run verification/repair now")
    args = parser.parse_args()

    rp = default_runtime_paths()
    hw = detect_hardware()
    manifest = load_models_manifest()

    if args.dry_run:
        info = {
            "runtime_root": str(rp.root),
            "setup_complete": is_setup_complete(rp, manifest),
            "hardware": hw.pill_text,
            "missing_low_models": [m["filename"] for m in get_missing_models("low", rp.models_dir, manifest)],
            "missing_high_models": [m["filename"] for m in get_missing_models("high", rp.models_dir, manifest)],
            "pip_packages": build_pip_install_list(REQUIREMENTS_PATH, hw.has_nvidia_cuda),
        }
        print(json.dumps(info, indent=2))
        return 0

    if not args.repair and is_setup_complete(rp, manifest):
        print("StemStudio AI portable environment is already verified.")
        return 0

    def _cli_progress(step: str, state: str, pct: float, detail: str) -> None:
        print(f"[{step:>6}] {state:<7} {pct:5.1f}%  {detail}", flush=True)

    run_bootstrap(paths=rp, hw=hw, on_progress=_cli_progress)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
