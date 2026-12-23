"""Allow running the TUI with `python -m stemstudio_tui`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
