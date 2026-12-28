"""Small desktop adapter for the existing bootstrap and hardware helpers."""

import argparse
import json
from dataclasses import asdict

from bootstrap import default_runtime_paths, download_tier_models
from hardware import detect_hardware, get_total_ram_gb


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("hardware", "high-models"))
    args = parser.parse_args()

    if args.action == "hardware":
        result = asdict(detect_hardware())
        result["ram_gb"] = get_total_ram_gb()
        print(json.dumps(result), flush=True)
        return

    def progress(step: str, state: str, pct: float, detail: str) -> None:
        print(f"[{step:>6}] {state:<7} {pct:5.1f}%  {detail}", flush=True)

    download_tier_models(
        "high",
        default_runtime_paths().models_dir,
        pct_start=0,
        pct_end=100,
        on_progress=progress,
    )


if __name__ == "__main__":
    main()
