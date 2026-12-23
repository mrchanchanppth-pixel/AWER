"""Worker process command building, progress parsing, and safe cancellation."""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROGRESS_RE = re.compile(r"^\[PROGRESS\]\s+(\d{1,3})%\s*(.*)$")

# Quality flags match append_quality_args() in src-tauri/src/main.rs.
LOW_QUALITY_ARGS = [
    "--engine", "mdx",
    "--mode", "ensemble",
    "--dereverb-engine", "vr",
    "--mdx-overlap", "0.25",
]
HIGH_QUALITY_ARGS = [
    "--engine", "roformer",
    "--mode", "bleedless",
    "--dereverb-engine", "roformer",
    "--overlap", "4",
]


class JobCancelled(Exception):
    """Raised while copying outputs if the job was cancelled."""


def parse_progress_line(line: str) -> tuple[int, str] | None:
    """Parse '[PROGRESS] 56% Separating vocals (Voc_FT)...'."""
    match = PROGRESS_RE.match(line.strip())
    if not match:
        return None
    pct = max(0, min(100, int(match.group(1))))
    return pct, match.group(2).strip()


def quality_args(mode: str) -> list[str]:
    return list(HIGH_QUALITY_ARGS if mode == "high" else LOW_QUALITY_ARGS)


def build_separation_command(
    *,
    worker_python: str | os.PathLike[str],
    dsp_script: str | os.PathLike[str],
    input_path: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    work_dir: str | os.PathLike[str],
    model_dir: str | os.PathLike[str],
    mode: str = "low",
    keep_raw_vocals: bool = False,
    stem_label: str = "guitar",
) -> list[str]:
    """Build the same CLI invocation the Desktop app uses for separate_stems.py."""
    cmd = [
        str(worker_python),
        "-u",
        str(dsp_script),
        "--input", str(input_path),
        "--output-dir", str(output_dir),
        "--work-dir", str(work_dir),
        "--model-dir", str(model_dir),
        "--pre-gain-db", "-1.0",
        "--stem-label", stem_label,
        *quality_args(mode),
        "--dereverb",
        "--preserve-guitar",
    ]
    if keep_raw_vocals:
        cmd.append("--keep-raw-vocals")
    return cmd


def parse_report(stdout: str) -> dict[str, Any] | None:
    """Extract the final JSON report printed by separate_stems.py."""
    decoder = json.JSONDecoder()
    positions = []
    if stdout.lstrip().startswith("{"):
        positions.append(len(stdout) - len(stdout.lstrip()))
    start = 0
    while True:
        idx = stdout.find("\n{", start)
        if idx == -1:
            break
        positions.append(idx + 1)
        start = idx + 2
    for pos in reversed(positions):
        try:
            obj, _end = decoder.raw_decode(stdout[pos:])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


class JobWorkspace:
    """Temporary per-job folder: scratch/ for DSP work, render/ for raw stems."""

    def __init__(self, work_root: str | os.PathLike[str]):
        self.root = Path(work_root) / f"job-{int(time.time())}-{uuid.uuid4().hex[:8]}"
        self.scratch = self.root / "scratch"
        self.render = self.root / "render"

    def prepare(self) -> "JobWorkspace":
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.render.mkdir(parents=True, exist_ok=True)
        return self

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def unique_copy(
    source: str | os.PathLike[str],
    directory: str | os.PathLike[str],
    cancel_event: threading.Event | None = None,
) -> Path:
    """Copy a file without overwriting: name.ext, name (1).ext, name (2).ext..."""
    src = Path(source)
    dest_dir = Path(directory)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = src.stem
    suffix = src.suffix
    for index in range(0, 10000):
        name = src.name if index == 0 else f"{stem} ({index}){suffix}"
        dest = dest_dir / name
        try:
            with open(src, "rb") as reader, open(dest, "xb") as writer:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise JobCancelled()
                    chunk = reader.read(1024 * 1024)
                    if not chunk:
                        break
                    writer.write(chunk)
            return dest
        except FileExistsError:
            continue
        except BaseException:
            try:
                dest.unlink()
            except OSError:
                pass
            raise
    raise RuntimeError(f"Too many files named like {src.name} in {dest_dir}")


def copy_report_outputs(
    report: dict[str, Any] | None,
    output_dir: str | os.PathLike[str],
    render_dir: str | os.PathLike[str] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict[str, str]]:
    """Copy report outputs (vocals, guitar, optional raw) with collision-safe names."""
    sources: list[tuple[str, Path]] = []
    if isinstance(report, dict):
        outputs = report.get("outputs")
        if isinstance(outputs, dict):
            for kind in ("vocals", "guitar"):
                value = outputs.get(kind)
                if isinstance(value, str) and value:
                    sources.append((kind, Path(value)))
            extra = outputs.get("extra")
            if isinstance(extra, list):
                for item in extra:
                    if isinstance(item, str) and item:
                        sources.append(("raw", Path(item)))
    if not sources and render_dir is not None:
        render = Path(render_dir)
        for kind, pattern in (("vocals", "*_vocals.wav"), ("guitar", "*_guitar.wav"), ("raw", "*_vocals_raw.wav")):
            for file in sorted(render.glob(pattern)):
                if file.is_file():
                    sources.append((kind, file))
                    break
    copied: list[dict[str, str]] = []
    try:
        for kind, source in sources:
            if not source.is_file():
                continue
            dest = unique_copy(source, output_dir, cancel_event=cancel_event)
            try:
                size = str(dest.stat().st_size)
            except OSError:
                size = "0"
            copied.append({"kind": kind, "path": str(dest), "name": dest.name, "size": size})
    except BaseException:
        for item in copied:
            try:
                Path(item["path"]).unlink()
            except OSError:
                pass
        raise
    return copied


@dataclass(frozen=True)
class ProgressEvent:
    percent: int
    message: str


@dataclass(frozen=True)
class LogEvent:
    line: str
    stream: str


@dataclass(frozen=True)
class FinishedEvent:
    returncode: int
    cancelled: bool
    stdout: str
    stderr: str


Event = ProgressEvent | LogEvent | FinishedEvent


def kill_process_tree(process: subprocess.Popen[str]) -> None:
    """Terminate a worker and all of its children (Windows and POSIX)."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        return
    try:
        pgid = os.getpgid(process.pid)
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            process.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + 2.0
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if process.poll() is None:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                process.kill()
            except OSError:
                pass


class ProcessController:
    """Run separate_stems.py in a subprocess with progress events and cancellation."""

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
    ):
        self.command = list(command)
        self.env = env
        self.cwd = str(cwd) if cwd is not None else None
        self._queue: "queue.Queue[Event]" = queue.Queue()
        self._proc: subprocess.Popen[str] | None = None
        self._cancelled = threading.Event()
        self._finished = threading.Event()
        self._readers: list[threading.Thread] = []
        self._cancel_thread: threading.Thread | None = None
        self._stdout_parts: list[str] = []
        self._stderr_parts: list[str] = []
        self._lock = threading.Lock()

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    @property
    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    @property
    def running(self) -> bool:
        return self._proc is not None and not self._finished.is_set()

    def start(self) -> None:
        if self._proc is not None:
            raise RuntimeError("Process already started")
        kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": self.env,
            "cwd": self.cwd,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            kwargs["start_new_session"] = True
        self._proc = subprocess.Popen(self.command, **kwargs)
        assert self._proc.stdout is not None and self._proc.stderr is not None
        for stream, name, bucket in (
            (self._proc.stdout, "stdout", self._stdout_parts),
            (self._proc.stderr, "stderr", self._stderr_parts),
        ):
            thread = threading.Thread(
                target=self._read_stream,
                args=(stream, name, bucket),
                daemon=True,
                name=f"stemstudio-{name}",
            )
            thread.start()
            self._readers.append(thread)
        monitor = threading.Thread(target=self._monitor, daemon=True, name="stemstudio-monitor")
        monitor.start()

    def _read_stream(self, stream: Any, name: str, bucket: list[str]) -> None:
        try:
            while True:
                line = stream.readline()
                if not line:
                    break
                for part in line.rstrip("\r\n").split("\r"):
                    if not part:
                        continue
                    with self._lock:
                        bucket.append(part)
                    if name == "stdout":
                        progress = parse_progress_line(part)
                        if progress is not None:
                            self._queue.put(ProgressEvent(progress[0], progress[1]))
                            continue
                    self._queue.put(LogEvent(part, name))
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def _monitor(self) -> None:
        for thread in self._readers:
            thread.join()
        proc = self._proc
        assert proc is not None
        returncode = proc.wait()
        with self._lock:
            stdout = "\n".join(self._stdout_parts)
            stderr = "\n".join(self._stderr_parts)
        cancelled = self._cancelled.is_set() and returncode != 0
        self._queue.put(FinishedEvent(returncode, cancelled, stdout, stderr))
        self._finished.set()

    def cancel(self) -> None:
        """Request cancellation; kills the full process tree asynchronously."""
        self._cancelled.set()
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        if self._cancel_thread is not None and self._cancel_thread.is_alive():
            return
        self._cancel_thread = threading.Thread(
            target=kill_process_tree, args=(proc,), daemon=True, name="stemstudio-cancel"
        )
        self._cancel_thread.start()

    def poll(self) -> Event | None:
        try:
            return self._queue.get_nowait()
        except queue.Empty:
            return None

    def wait_finished(self, timeout: float | None = None) -> bool:
        return self._finished.wait(timeout)

    def wait_terminated(self, timeout: float = 8.0) -> None:
        """Wait for cancel to terminate the process (used by tests and shutdown)."""
        if self._proc is not None:
            try:
                self._proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_process_tree(self._proc)
        if self._cancel_thread is not None:
            self._cancel_thread.join(timeout=timeout)
        self._finished.wait(timeout=timeout)
