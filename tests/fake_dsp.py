"""Fake separate_stems.py worker used by the TUI tests.

It accepts the same CLI flags as the real DSP script, prints [PROGRESS] lines,
writes small placeholder WAV files, and prints a JSON report. Behaviour is
selected with FAKE_DSP_BEHAVIOR = fast | slow | fail.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def progress(percent: int, message: str) -> None:
    print(f"[PROGRESS] {percent}% {message}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--work-dir", required=True)
    parser.add_argument("--model-dir")
    parser.add_argument("--pre-gain-db")
    parser.add_argument("--stem-label", default="guitar")
    parser.add_argument("--engine")
    parser.add_argument("--mode")
    parser.add_argument("--dereverb-engine")
    parser.add_argument("--mdx-overlap")
    parser.add_argument("--overlap")
    parser.add_argument("--dereverb", action="store_true")
    parser.add_argument("--preserve-guitar", action="store_true")
    parser.add_argument("--keep-raw-vocals", action="store_true")
    args = parser.parse_args()

    behavior = os.environ.get("FAKE_DSP_BEHAVIOR", "fast")
    delay = float(os.environ.get("FAKE_DSP_DELAY", "0.02"))
    log_path = os.environ.get("FAKE_DSP_LOG")
    if log_path:
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"argv": sys.argv[1:], "pid": os.getpid()}) + "\n")

    base = Path(args.input).stem
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "scratch.tmp").write_text("temporary", encoding="utf-8")
    progress(1, "Loading models...")

    if behavior == "fail":
        print("RuntimeError: simulated failure in fake DSP", file=sys.stderr, flush=True)
        return 3

    if behavior == "slow":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (work_dir / "child.pid").write_text(str(child.pid), encoding="utf-8")
        (out_dir / "partial.wav").write_bytes(b"partial")
        progress(15, "Separating vocals (simulated slow job)...")
        for _ in range(1200):
            time.sleep(0.1)
        return 0

    steps = [
        (25, "Separating vocals (Voc_FT)..."),
        (55, "Separating instrumental..."),
        (80, "DeReverb vocals..."),
        (95, "Writing 24-bit WAVs..."),
    ]
    for percent, message in steps:
        time.sleep(delay)
        progress(percent, message)
        print(f"[dsp] {message}", flush=True)

    vocals = out_dir / f"{base}_vocals.wav"
    guitar = out_dir / f"{base}_{args.stem_label}.wav"
    vocals.write_bytes(b"RIFF-fake-vocals:" + base.encode("utf-8"))
    guitar.write_bytes(b"RIFF-fake-guitar:" + base.encode("utf-8"))
    extra: list[str] = []
    if args.keep_raw_vocals:
        raw = out_dir / f"{base}_vocals_raw.wav"
        raw.write_bytes(b"RIFF-fake-raw:" + base.encode("utf-8"))
        extra.append(str(raw))

    report = {
        "status": "ok",
        "elapsed_sec": 0.1,
        "engine": args.engine,
        "mode": args.mode,
        "models_used": ["fake-model-low" if args.engine == "mdx" else "fake-model-high"],
        "outputs": {
            "vocals": str(vocals),
            args.stem_label: str(guitar),
            "extra": extra,
        },
    }
    progress(100, "Done!")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
