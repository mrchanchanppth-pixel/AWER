<div align="center">

<img src="assets/logo.svg" alt="StemStudio AI logo" width="72" />

# StemStudio AI

Local AI vocal & guitar stem separator for Windows, macOS, and Linux.

![Release](https://img.shields.io/badge/Release-v2.1.0-e53935?style=flat-square)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows11&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-12%2B-000000?style=flat-square&logo=apple&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-x86__64%20%7C%20arm64-FCC624?style=flat-square&logo=linux&logoColor=black)
![License](https://img.shields.io/badge/License-GPL--3.0--or--later-blue?style=flat-square)

[![Download](https://img.shields.io/badge/Download-DC2626?style=for-the-badge&labelColor=B91C1C&logo=data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTExIDNoMnYxMC4ybDMuNi0zLjYgMS40IDEuNC02IDYtNi02IDEuNC0xLjRMMTEgMTMuMlYzek01IDE5aDE0djJINXoiLz48L3N2Zz4%3D&logoColor=white)](https://github.com/mrchanchanppth-pixel/AWER/releases/latest) [![Open in Colab](https://img.shields.io/badge/Open%20in%20Colab-F9AB00?style=for-the-badge&logo=googlecolab&logoColor=white)](https://colab.research.google.com/github/mrchanchanppth-pixel/AWER/blob/main/colab/StemStudioAI_Colab.ipynb) [![Open in GitHub Codespaces](https://img.shields.io/badge/Open%20in%20GitHub%20Codespaces-24292F?style=for-the-badge&logo=github&logoColor=white)](https://codespaces.new/mrchanchanppth-pixel/AWER?quickstart=1)

</div>

<p align="center">
  <img src="docs/screenshots/studio-dark.png" alt="StemStudio AI desktop app after a completed Low run" width="860" />
  <br />
  <sub>Windows desktop app — Studio</sub>
</p>

<p align="center">
  <img src="docs/screenshots/tui-pro.png" alt="StemStudio AI Terminal Pro Dashboard after a completed run" width="860" />
  <br />
  <sub>Terminal TUI — Pro Dashboard (Windows, macOS, Linux)</sub>
</p>

## Install

### Windows (Desktop App)

[**Download**](https://github.com/mrchanchanppth-pixel/AWER/releases/latest) **`StemStudioAI-Setup.exe`** — auto-installs dependencies on first launch.

### macOS / Linux (Terminal TUI)

```bash
curl -fsSL https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.sh | bash
stemstudio
```

### Windows PowerShell (Terminal TUI)

```powershell
irm https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.ps1 | iex
stemstudio
```

*Terminal TUI requires Python 3.10+ and FFmpeg.*

- **Google Colab (free GPU/CPU):** [Open the notebook](https://colab.research.google.com/github/mrchanchanppth-pixel/AWER/blob/main/colab/StemStudioAI_Colab.ipynb) — Cell 1 installs everything, Cell 2 prints the public `gradio.live` link.
- **GitHub Codespaces (cloud CPU Web UI + Terminal):** [Open in Codespaces](https://codespaces.new/mrchanchanppth-pixel/AWER?quickstart=1) — Web UI auto-opens on port `7860`; `stemstudio` TUI is ready in Terminal.

## Key Features

- **Local & private** — zero audio uploads.
- **Two modes** — `Low` (fast CPU) and `High` (RoFormer quality).
- **Built-in waveform preview**, history, and safe cancel.
- **Clean themes** — `Dark | System | Light`.
- **Signed auto-updates** preserving models & downloads.

## Requirements & Modes

| Mode | RAM | Best For |
| :-- | :-- | :-- |
| **Low (MDX)** | 8 GB | Fast CPU runs |
| **High (RoFormer)** | 16 GB | Best quality |

*NVIDIA GPU (CUDA) supported; CPU works everywhere.*

<details>
<summary><b>Verify Download (SHA-256 &amp; SmartScreen)</b></summary>

<br />

**v2.1.0 installer SHA-256** (`StemStudioAI-Setup.exe`)

```text
5a43ee9015b8e2fe4aa416a50eebe182c19e1560245774358b410b74ec99602c
```

```powershell
Get-FileHash .\StemStudioAI-Setup.exe -Algorithm SHA256
```

```bash
shasum -a 256 StemStudioAI-Setup.exe   # macOS
sha256sum StemStudioAI-Setup.exe       # Linux
```

- Download only from the official [Releases page](https://github.com/mrchanchanppth-pixel/AWER/releases).
- SmartScreen may warn because the installer has no commercial certificate. Click **More info → Run anyway** only after the SHA-256 matches. Never disable SmartScreen globally.
- Full policy: [SECURITY.md](SECURITY.md).

</details>

<details>
<summary><b>Terminal Keybindings &amp; CLI Flags</b></summary>

<br />

| Key | Action |
| :-- | :-- |
| `V` | Switch Simple Wizard / Pro Dashboard |
| `1` / `2` | Jump to Simple Wizard / Pro Dashboard |
| `B` | Browse files |
| `T` | Toggle Low / High while idle |
| `Ctrl+R` | Start Processing / Cancel |
| `O` | Open output folder |
| `H` | History |
| `S` | Settings |
| `?` / `F1` | Help |
| `Q` / `Ctrl+Q` | Quit and clean up |

```bash
stemstudio                    # first launch: choose layout
stemstudio --check            # diagnose models, Python, FFmpeg, DSP
stemstudio "my song.wav"      # preselect a file
stemstudio --layout pro       # start in Pro Dashboard
stemstudio --mode high        # preselect High (RoFormer)
stemstudio --version
```

</details>

<details>
<summary><b>Shared Models &amp; Folder Paths</b></summary>

<br />

The TUI reuses the Desktop app's models on Windows — no duplicate downloads. Existing models show `✓ Reusing installed models`.

| OS | Shared models folder |
| :-- | :-- |
| **Windows** | `%LOCALAPPDATA%\StemStudioAI\models\` |
| **macOS** | `~/Library/Application Support/StemStudioAI/models/` |
| **Linux** | `~/.local/share/StemStudioAI/models/` |

- **Output:** `~/Downloads/StemStudioAI` (all OSes; open with `explorer` / `open` / `xdg-open`).
- **TUI config & history:** `%APPDATA%\StemStudioAI\tui\` · `~/Library/Application Support/StemStudioAI/tui/` · `${XDG_CONFIG_HOME:-~/.config}/StemStudioAI/tui/`
- **TUI temp work:** `%LOCALAPPDATA%\StemStudioAI\tui\work\` · `~/Library/Caches/StemStudioAI/tui/work/` · `${XDG_CACHE_HOME:-~/.cache}/StemStudioAI/tui/work/`
- **Overrides:** `STEMSTUDIO_PYTHON`, `STEMSTUDIO_FFMPEG`, `STEMSTUDIO_DSP_SCRIPT`, `STEMSTUDIO_MODELS_DIR`, `STEMSTUDIO_CONFIG_DIR`, `STEMSTUDIO_WORK_DIR`.

</details>

<details>
<summary><b>Supported Formats</b></summary>

<br />

**Input:** `.wav`, `.mp3`, `.flac`, `.m4a`, `.mp4`, `.mkv`, `.mov`

**Output:** 24-bit, 44.1 kHz stereo WAV — `<source>_vocals.wav`, `<source>_guitar.wav`, and optional `<source>_vocals_raw.wav` (Keep Raw Vocals).

Existing files are never overwritten — new names get ` (1)`, ` (2)`, and so on. Default output folder: `~/Downloads/StemStudioAI`.

</details>

[Troubleshooting](docs/TROUBLESHOOTING.md) · [Architecture](docs/ARCHITECTURE.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [License](LICENSE)
