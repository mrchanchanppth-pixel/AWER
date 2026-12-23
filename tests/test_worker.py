"""Worker command, progress parsing, output copying, and cancellation tests."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

from stemstudio_tui.worker import (
    FinishedEvent,
    HIGH_QUALITY_ARGS,
    JobCancelled,
    JobWorkspace,
    LOW_QUALITY_ARGS,
    LogEvent,
    ProcessController,
    ProgressEvent,
    build_separation_command,
    copy_report_outputs,
    parse_progress_line,
    parse_report,
    quality_args,
    unique_copy,
)

FAKE_DSP = Path(__file__).resolve().parent / "fake_dsp.py"


def test_parse_progress_line():
    assert parse_progress_line("[PROGRESS] 0% Loading models...") == (0, "Loading models...")
    assert parse_progress_line("[PROGRESS] 56% Separating vocals (Voc_FT)...") == (56, "Separating vocals (Voc_FT)...")
    assert parse_progress_line("  [PROGRESS] 100% Done!  ") == (100, "Done!")
    assert parse_progress_line("[PROGRESS] 150% over") == (100, "over")
    assert parse_progress_line("[PROGRESS] -5% under") is None
    assert parse_progress_line("normal log line") is None
    assert parse_progress_line("") is None


def test_quality_args_match_desktop_app():
    assert LOW_QUALITY_ARGS == [
        "--engine", "mdx", "--mode", "ensemble", "--dereverb-engine", "vr", "--mdx-overlap", "0.25",
    ]
    assert HIGH_QUALITY_ARGS == [
        "--engine", "roformer", "--mode", "bleedless", "--dereverb-engine", "roformer", "--overlap", "4",
    ]
    assert quality_args("low") == LOW_QUALITY_ARGS
    assert quality_args("high") == HIGH_QUALITY_ARGS
    assert quality_args("anything-else") == LOW_QUALITY_ARGS
    # Returned lists are copies.
    quality_args("low").append("--x")
    assert LOW_QUALITY_ARGS[-1] != "--x"


def test_build_separation_command_low_and_high(tmp_path):
    common = dict(
        worker_python=sys.executable,
        dsp_script=tmp_path / "separate_stems.py",
        input_path=tmp_path / "song.wav",
        output_dir=tmp_path / "out",
        work_dir=tmp_path / "work",
        model_dir=tmp_path / "models",
    )
    low = build_separation_command(**common, mode="low")
    assert low[:3] == [sys.executable, "-u", str(tmp_path / "separate_stems.py")]
    for flag, value in (
        ("--input", str(tmp_path / "song.wav")),
        ("--output-dir", str(tmp_path / "out")),
        ("--work-dir", str(tmp_path / "work")),
        ("--model-dir", str(tmp_path / "models")),
        ("--pre-gain-db", "-1.0"),
        ("--stem-label", "guitar"),
    ):
        idx = low.index(flag)
        assert low[idx + 1] == value
    assert low[low.index("--engine") + 1] == "mdx"
    assert low[low.index("--mode") + 1] == "ensemble"
    assert low[low.index("--dereverb-engine") + 1] == "vr"
    assert low[low.index("--mdx-overlap") + 1] == "0.25"
    assert "--dereverb" in low and "--preserve-guitar" in low
    assert "--keep-raw-vocals" not in low
    assert "--overlap" not in low

    high = build_separation_command(**common, mode="high", keep_raw_vocals=True)
    assert high[high.index("--engine") + 1] == "roformer"
    assert high[high.index("--mode") + 1] == "bleedless"
    assert high[high.index("--dereverb-engine") + 1] == "roformer"
    assert high[high.index("--overlap") + 1] == "4"
    assert "--keep-raw-vocals" in high
    assert "--mdx-overlap" not in high


def test_parse_report_finds_json_after_logs():
    report = {
        "status": "ok",
        "elapsed_sec": 1.2,
        "engine": "mdx",
        "mode": "ensemble",
        "models_used": ["m1"],
        "outputs": {"vocals": "a.wav", "guitar": "b.wav", "extra": []},
    }
    stdout = "[PROGRESS] 100% Done!\nsome log line\n{\n  \"note\": \"not the report\"\n}\n" + json.dumps(report, indent=2)
    parsed = parse_report(stdout)
    # The last valid JSON object wins.
    assert parsed is not None
    assert parsed["outputs"]["vocals"] == "a.wav"
    assert parse_report("no json here") is None
    assert parse_report("") is None


def test_unique_copy_collision_safe(tmp_path):
    src = tmp_path / "song_vocals.wav"
    src.write_bytes(b"first")
    out = tmp_path / "out"
    first = unique_copy(src, out)
    assert first.name == "song_vocals.wav"
    assert first.read_bytes() == b"first"
    src.write_bytes(b"second")
    second = unique_copy(src, out)
    assert second.name == "song_vocals (1).wav"
    assert second.read_bytes() == b"second"
    third = unique_copy(src, out)
    assert third.name == "song_vocals (2).wav"
    assert first.read_bytes() == b"first"  # never overwritten


def test_unique_copy_cancel_cleans_partial_file(tmp_path):
    src = tmp_path / "big.wav"
    src.write_bytes(b"x" * 1024)
    out = tmp_path / "out"
    event = threading.Event()
    event.set()
    with pytest.raises(JobCancelled):
        unique_copy(src, out, cancel_event=event)
    assert list(out.iterdir()) == []


def test_copy_report_outputs_with_raw_and_collisions(tmp_path):
    render = tmp_path / "render"
    render.mkdir()
    vocals = render / "song_vocals.wav"
    guitar = render / "song_guitar.wav"
    raw = render / "song_vocals_raw.wav"
    vocals.write_bytes(b"v")
    guitar.write_bytes(b"g")
    raw.write_bytes(b"r")
    report = {
        "outputs": {
            "vocals": str(vocals),
            "guitar": str(guitar),
            "extra": [str(raw), str(render / "missing.wav")],
        }
    }
    out = tmp_path / "out"
    copied = copy_report_outputs(report, out)
    assert [(c["kind"], c["name"]) for c in copied] == [
        ("vocals", "song_vocals.wav"),
        ("guitar", "song_guitar.wav"),
        ("raw", "song_vocals_raw.wav"),
    ]
    assert [c["size"] for c in copied] == ["1", "1", "1"]
    assert (out / "song_vocals.wav").read_bytes() == b"v"
    again = copy_report_outputs(report, out)
    assert [c["name"] for c in again] == [
        "song_vocals (1).wav",
        "song_guitar (1).wav",
        "song_vocals_raw (1).wav",
    ]


def test_copy_report_outputs_falls_back_to_render_dir(tmp_path):
    render = tmp_path / "render"
    render.mkdir()
    (render / "clip_vocals.wav").write_bytes(b"v")
    (render / "clip_guitar.wav").write_bytes(b"g")
    out = tmp_path / "out"
    copied = copy_report_outputs(None, out, render_dir=render)
    assert [c["name"] for c in copied] == ["clip_vocals.wav", "clip_guitar.wav"]


def test_copy_report_outputs_cancel_removes_already_copied(tmp_path):
    render = tmp_path / "render"
    render.mkdir()
    (render / "a_vocals.wav").write_bytes(b"v")
    (render / "a_guitar.wav").write_bytes(b"g")
    out = tmp_path / "out"
    event = threading.Event()
    event.set()
    with pytest.raises(JobCancelled):
        copy_report_outputs(None, out, render_dir=render, cancel_event=event)
    assert list(out.iterdir()) == []


def test_job_workspace_prepare_and_cleanup(tmp_path):
    ws = JobWorkspace(tmp_path).prepare()
    assert ws.scratch.is_dir() and ws.render.is_dir()
    (ws.scratch / "file.tmp").write_text("x", encoding="utf-8")
    ws.cleanup()
    assert not ws.root.exists()


def _run_controller(controller: ProcessController, timeout: float = 20.0):
    progress: list[tuple[int, str]] = []
    logs: list[tuple[str, str]] = []
    finished: FinishedEvent | None = None
    controller.start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and finished is None:
        event = controller.poll()
        if event is None:
            time.sleep(0.01)
            continue
        if isinstance(event, ProgressEvent):
            progress.append((event.percent, event.message))
        elif isinstance(event, LogEvent):
            logs.append((event.stream, event.line))
        elif isinstance(event, FinishedEvent):
            finished = event
    return progress, logs, finished


def _fake_command(tmp_path: Path, behavior: str, *,
                  dsp_script: Path | None = None,
                  model_dir: Path | None = None,
                  extra_args: list[str] | None = None) -> tuple[list[str], dict[str, str]]:
    script = dsp_script or FAKE_DSP
    out_dir = tmp_path / "render"
    work_dir = tmp_path / "scratch"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    models = model_dir or tmp_path / "models"
    models.mkdir(parents=True, exist_ok=True)
    src = tmp_path / "song.wav"
    src.write_bytes(b"RIFF" + b"\0" * 512)
    cmd = build_separation_command(
        worker_python=sys.executable,
        dsp_script=script,
        input_path=src,
        output_dir=out_dir,
        work_dir=work_dir,
        model_dir=models,
        mode="low",
        keep_raw_vocals=False,
    )
    cmd = [cmd[0], cmd[1], *cmd[2:]] + list(extra_args or [])
    env = dict(os.environ, FAKE_DSP_BEHAVIOR=behavior, FAKE_DSP_DELAY="0.01", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    return cmd, env


def test_process_controller_fast_success(tmp_path):
    cmd, env = _fake_command(tmp_path, "fast")
    progress, logs, finished = _run_controller(ProcessController(cmd, env=env, cwd=tmp_path))
    assert finished is not None
    assert finished.returncode == 0 and finished.cancelled is False
    assert [p for p, _ in progress] == [1, 25, 55, 80, 95, 100]
    assert any("Separating vocals" in msg for _p, msg in progress)
    report = parse_report(finished.stdout)
    assert report is not None and report["status"] == "ok"
    assert report["outputs"]["guitar"].endswith("song_guitar.wav")


def test_process_controller_failure(tmp_path):
    cmd, env = _fake_command(tmp_path, "fail")
    _progress, _logs, finished = _run_controller(ProcessController(cmd, env=env, cwd=tmp_path))
    assert finished is not None
    assert finished.returncode == 3
    assert finished.cancelled is False
    assert "simulated failure in fake DSP" in finished.stderr


def test_process_controller_cancel_kills_tree_and_marks_cancelled(tmp_path):
    cmd, env = _fake_command(tmp_path, "slow")
    controller = ProcessController(cmd, env=env, cwd=tmp_path)
    controller.start()
    pid_file = tmp_path / "scratch" / "child.pid"
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline and not pid_file.exists():
        time.sleep(0.02)
    assert pid_file.exists(), "fake worker did not start its child process"
    child_pid = int(pid_file.read_text(encoding="utf-8"))
    assert psutil.pid_exists(child_pid)
    # Wait until the fake reports progress 15 so we know it is fully running.
    seen_progress = False
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline and not seen_progress:
        event = controller.poll()
        if isinstance(event, ProgressEvent) and event.percent == 15:
            seen_progress = True
        time.sleep(0.01)
    assert seen_progress
    assert controller.running
    started = time.monotonic()
    controller.cancel()
    controller.wait_terminated(timeout=10.0)
    assert time.monotonic() - started < 10.0
    assert controller.cancelled
    # Drain events until the FinishedEvent arrives.
    finished = None
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and finished is None:
        event = controller.poll()
        if isinstance(event, FinishedEvent):
            finished = event
        else:
            time.sleep(0.01)
    assert finished is not None
    assert finished.returncode != 0
    # The grandchild spawned by the fake worker must be gone too.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and psutil.pid_exists(child_pid):
        time.sleep(0.05)
    alive = psutil.pid_exists(child_pid) and psutil.Process(child_pid).status() != psutil.STATUS_ZOMBIE
    if alive:
        try:
            psutil.Process(child_pid).kill()
        except Exception:
            pass
    assert not alive
