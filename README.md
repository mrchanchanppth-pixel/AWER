# StemStudio AI

**Local AI vocal + guitar separation for Windows, macOS, and Linux.** Turn a song or video into clean, 24-bit WAV stems — **Vocals** and **Guitar** — without uploading your media. Use the **Windows desktop app** or the cross-platform **Terminal TUI (`stemstudio`)** on Windows, macOS 12+, and Linux.

![Version](https://img.shields.io/badge/desktop-v2.1.0-e53935?style=flat-square)
![TUI](https://img.shields.io/badge/TUI-v1.0.0-0fb9b1?style=flat-square)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows11&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-12%2B%20M1--M4%20%7C%20Intel-000000?style=flat-square&logo=apple&logoColor=white)
![Linux](https://img.shields.io/badge/Linux-x86__64%20%7C%20arm64-FCC624?style=flat-square&logo=linux&logoColor=black)
![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue?style=flat-square)
![CI build](https://img.shields.io/github/actions/workflow/status/mrchanchanppth-pixel/AWER/windows-build-check.yml?branch=main&style=flat-square&label=CI%20build)
![Tauri](https://img.shields.io/badge/Tauri-v2-24C8DB?style=flat-square&logo=tauri&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)
![Rust](https://img.shields.io/badge/Rust-stable-000000?style=flat-square&logo=rust&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)

> [!NOTE]
> StemStudio AI processes audio locally. Your songs are not uploaded. Internet access is needed only for the one-time setup, model downloads, and update checks.

## Table of Contents

- [Overview & Key Features](#overview--key-features)
- [Supported Input & Output Formats](#supported-input--output-formats)
- [OS Compatibility & Hardware Requirements](#os-compatibility--hardware-requirements)
- [Installation & Setup Guide (Windows Desktop App)](#installation--setup-guide-windows-desktop-app)
- [Terminal TUI (Windows, macOS, Linux)](#terminal-tui-windows-macos-linux)
- [Usage Guide & Quality Modes](#usage-guide--quality-modes)
- [Screenshots](#screenshots)
- [Settings Reference](#settings-reference)
- [Models Folder & Manual Model Updates](#models-folder--manual-model-updates)
- [Troubleshooting & FAQ](#troubleshooting--faq)
- [Architecture & How It Works](#architecture--how-it-works)
- [Build from Source & Contributing](#build-from-source--contributing)
- [License & Security](#license--security)
- [Documentation & Changelog](#documentation--changelog)

## Overview & Key Features

**Studio at a glance** — the numbered boxes on the screenshot below match this list:

1. **Load a file** — click the drop area or drag in a supported audio/video file. The `×` clears it only while idle.
2. **Pick a quality mode** — **Low** is fast and CPU-friendly; **High** uses the larger RoFormer pipeline. The toggle is locked only while a job is running.
3. **Main action** — starts as **Start Processing**, becomes **Cancel** while a job runs, and shows **New File** only after 100% completion (shown in the screenshot).
4. **Preview a stem** — play/pause, view the real waveform, scrub to any point, and read the timestamp for both Vocals and Guitar.
5. **Open or save one stem** — the folder icon opens Explorer with that WAV selected; the download icon copies it to Downloads.
6. **Save both stems** — copies every finished stem to `Downloads\StemStudioAI`.
7. **Switch views** — **Studio** for processing, **History** for completed runs stored on this PC.
8. **Settings** — theme, output folder, compute device, updates, model folder, and environment repair.

![Annotated Studio tab in dark theme after a completed Low run](docs/screenshots/studio-dark.png)

*Captured from the installed v2.1.0 build after a real Low run on a 6-second MP4.*

StemStudio AI is a local app for splitting a track into two usable stems: **vocals** and **guitar/instrumental**. It is built for acoustic covers, TikTok clips, karaoke tracks, Applio/RVC voice conversion, and CapCut editing. The separation engine is a local Python pipeline (`separate_stems.py`) using MDX-Net and RoFormer models, shared by two front ends:

- **Desktop app (Windows 10/11, v2.1.0)** — React + TypeScript UI, Tauri v2 + Rust shell, waveform preview player, themes, and signed updates.
- **Terminal TUI (Windows, macOS 12+, Linux, `stemstudio` v1.0.0)** — a Python **Textual** terminal app with a first-launch **Simple Wizard** or **Pro Dashboard** layout, live CPU/RAM meters, History, Settings, and the same shared model folder. See [Terminal TUI](#terminal-tui-windows-macos-linux).

### Key features

- **Two clean outputs** — 24-bit, 44.1 kHz stereo WAV files: `*_vocals.wav` and `*_guitar.wav`.
- **Low and High modes** — a quick MDX ensemble for everyday work, or a heavier RoFormer ensemble for maximum quality.
- **Seven input formats** — MP4, MKV, MOV, WAV, MP3, FLAC, and M4A.
- **Drag-and-drop or browse** — load a file from Explorer or the native file picker in the desktop app, or use the terminal file browser in the TUI.
- **Built-in audio preview** — real waveform, play/pause, scrubbing, and timestamps on both stem cards (desktop app).
- **Safe cancel and retry** — cancel stops the Python process tree, cleans temporary files, keeps your file card, and lets you press **Start Processing** again (both the desktop app and the TUI).
- **Open Folder that works** — opens Explorer with the finished WAV selected, or the nearest existing folder if it moved (desktop app). The TUI uses `explorer`, `open`, or `xdg-open` for the output and models folders.
- **History** — the last 50 completed runs, stored locally. Removing an entry never deletes files.
- **Local settings** — output folder, temp cleanup, raw-vocal export, default TUI layout, and update checks.
- **Signed updates** — releases include an Ed25519-signed manifest and SHA-256 checksum that the app verifies before launching an installer.
- **Three themes** — Dark, System (follows Windows), and Light (desktop app).
- **Open source** — GNU GPL v3.0 or later. See [License & Security](#license--security).

> [!TIP]
> If you are on a CPU-only PC or have 8 GB of RAM, start with **Low**. It is much faster and still produces both stems. Use **High** when you have time or an NVIDIA GPU.

## Supported Input & Output Formats

### Input formats

Both the desktop app and the Terminal TUI accept these extensions (case-insensitive), matching the desktop allowlist in `src-tauri/src/main.rs` and the TUI allowlist in `stemstudio_tui/paths.py`:

| Type | Formats | Notes |
| :-- | :-- | :-- |
| Audio | `.wav`, `.mp3`, `.flac`, `.m4a` | The audio track is extracted and converted to 44.1 kHz stereo before separation. |
| Video | `.mp4`, `.mkv`, `.mov` | Only the audio track is used; video is not modified or re-encoded. |

Other extensions are rejected with **“Choose a supported audio or video file.”** even if FFmpeg could technically decode them. This keeps the input path predictable.

### Output files

| Output | Default filename | Format |
| :-- | :-- | :-- |
| Vocals | `<source>_vocals.wav` | 24-bit PCM WAV, 44.1 kHz, stereo |
| Guitar | `<source>_guitar.wav` | 24-bit PCM WAV, 44.1 kHz, stereo |
| Raw Vocals (optional) | `<source>_vocals_raw.wav` | 24-bit PCM WAV, 44.1 kHz, stereo; created only when **Keep Raw Vocals** is on and DeReverb was applied |

- Default output folder on every OS: `~/Downloads/StemStudioAI` — Windows `%USERPROFILE%\Downloads\StemStudioAI`, macOS `/Users/<name>/Downloads/StemStudioAI`, Linux `/home/<name>/Downloads/StemStudioAI`.
- Existing files are never overwritten. New files get a suffix such as ` (1)`, ` (2)`, and so on (desktop and TUI).
- The desktop **Save** buttons copy a stem to `Downloads\StemStudioAI`; **Save All to Downloads** copies all finished files. The TUI copies finished stems straight to the configured output folder.
- Non-alphanumeric characters in the source name are replaced with `_` when the stem names are created.

> [!NOTE]
> The **Guitar** stem is the instrumental stem. It is not limited to acoustic guitar — it contains everything that is not vocals, with extra bleed suppression in High mode.

## OS Compatibility & Hardware Requirements

StemStudio AI runs on **Windows 10/11**, **macOS 12+**, and **Linux**. The **Windows desktop app** has a full graphical interface; **macOS and Linux** use the **Terminal TUI (`stemstudio`)**, and the TUI also runs on Windows. Both use the same `separate_stems.py` DSP pipeline and shared model files.

| Platform | Interface | CPU | RAM | GPU & acceleration | Disk space |
| :-- | :-- | :-- | :-- | :-- | :-- |
| **Windows 10/11 (64-bit)** | Desktop GUI (Tauri v2) | 2-core x64 minimum; 4+ cores recommended | **8 GB minimum / 16 GB recommended** | CPU-only works. NVIDIA CUDA GPU optional for faster High runs. WebView2 runtime required. | ~2 GB for Low-only app, runtime, and models; ~6 GB for both model tiers plus temporary/output space |
| **Windows 10/11 (64-bit)** | Terminal TUI (`stemstudio`) | 2-core x64 minimum; 4+ cores recommended | **8 GB minimum / 16 GB recommended** | CPU-only works. NVIDIA CUDA optional. Reuses the Desktop app's portable Python, FFmpeg, and models when installed. | Small TUI venv when the Desktop runtime is present; otherwise add worker packages. Shared models: ~0.34 GB Low, ~3.2 GB High, plus temp/output space |
| **macOS 12+ — Apple Silicon (M1–M4, arm64)** | Terminal TUI (`stemstudio`) | Apple Silicon arm64 | **8 GB minimum / 16 GB recommended** | CPU with PyTorch MPS acceleration when available (no CUDA). | Worker virtual environment plus shared models (~0.34 GB Low, ~3.2 GB High) and temp/output space |
| **macOS 12+ — Intel (x86_64)** | Terminal TUI (`stemstudio`) | Intel x86_64, 2+ cores; 4+ recommended | **8 GB minimum / 16 GB recommended** | CPU by default; MPS only where the installed PyTorch build supports it. No CUDA. Expect slower High runs. | Same as Apple Silicon: venv + ~0.34 GB Low / ~3.2 GB High models + temp/output space |
| **Linux (x86_64)** | Terminal TUI (`stemstudio`) | 2-core x64 minimum; 4+ cores recommended | **8 GB minimum / 16 GB recommended** | CPU-only works. NVIDIA CUDA GPU optional with a CUDA build of PyTorch. | Venv + ~0.34 GB Low / ~3.2 GB High models + temp/output space |
| **Linux (arm64)** | Terminal TUI (`stemstudio`) | arm64 CPU | **8 GB minimum / 16 GB recommended** | CPU by default (CUDA is not configured by the installer). | Venv + ~0.34 GB Low / ~3.2 GB High models + temp/output space |

**Notes**

- **Desktop GUI is Windows-only.** On macOS and Linux, use `stemstudio`. The TUI also runs on Windows and shares the Desktop app's models, Python runtime, and FFmpeg, so nothing is downloaded twice.
- **RAM:** 8 GB is the minimum and 16 GB is recommended. High quality works best with at least 7.5 GB of free RAM; on an 8 GB machine, close other large apps before a High run or use Low.
- **GPU:** No GPU is required. CPU-only works on every platform. NVIDIA CUDA speeds up supported runs when available; Apple Silicon can use PyTorch MPS when available. No GPU or macOS benchmark numbers are published yet.
- **Disk:** The Low models are **340.7 MB**, the High models are **3,222 MB**, and the installed Windows runtime with both tiers measured about **5.0 GB**. Leave extra space for temporary work files and exported WAVs (roughly 1–3 GB free is a comfortable buffer).
- **Terminal size (TUI):** use a modern terminal with at least **100 × 30** cells; screenshots here are captured at **120 × 36**. A 256-color or truecolor terminal is recommended.

**Measured on the Windows test PC:** Intel Xeon Platinum 8488C, 2 cores / 4 logical processors, 7.8 GB RAM, no CUDA GPU. A 6-second MP4 took **49.8 seconds** in Low mode and **271.7 seconds** in High mode in the desktop app; a 1.5-second WAV took about **40 seconds** in Low mode through the Terminal TUI. High is CPU-heavy and can take several minutes on a small machine; longer tracks take longer.

## Installation & Setup Guide (Windows Desktop App)

### 1. Download the installer

Download **`StemStudioAI-Setup.exe`** from the official Releases page:

**[Download StemStudio AI v2.1.0 on GitHub Releases](https://github.com/mrchanchanppth-pixel/AWER/releases/tag/v2.1.0)**

For v2.1.0, the installer SHA-256 is:

```text
5a43ee9015b8e2fe4aa416a50eebe182c19e1560245774358b410b74ec99602c
```

Check it in PowerShell before running:

```powershell
Get-FileHash .\StemStudioAI-Setup.exe -Algorithm SHA256
```

The result must match the checksum in the release notes. Download only from the official repository.

> [!WARNING]
> The installer is not signed with a commercial code-signing certificate, so Windows SmartScreen may show **“Windows protected your PC.”** Click **More info → Run anyway** only when the file came from the official Releases page and the SHA-256 matches. Never disable SmartScreen globally.

### 2. Run the installer

- The installer is per-user and installs to `%LOCALAPPDATA%\Programs\StemStudioAI`.
- It checks for Microsoft Edge WebView2 and installs it silently if it is missing.
- No administrator password is normally required.
- A desktop shortcut is optional.

### 3. First launch: automatic setup

On the first launch, StemStudio AI prepares a portable environment under `%LOCALAPPDATA%\StemStudioAI`:

1. Downloads portable Python 3.12.10.
2. Downloads FFmpeg and FFprobe.
3. Installs the pinned Python audio packages.
4. Downloads the Low models (about **340.7 MB**).
5. Verifies the Python imports and FFmpeg, then writes the setup marker.

Keep the app open while this runs. The setup screen shows progress, **Show Details**, and **Copy Log**.

> [!NOTE]
> High models are **not** downloaded during first setup. They are downloaded automatically on the first **High** run and cached in the same models folder. This keeps the initial setup smaller.

### 4. Process your first track

1. Drop a supported file into the **Source Track** area, or click it to browse.
2. Choose **Low** or **High**.
3. Click **Start Processing**.
4. Wait for 100%, then preview, open, or save the two WAV stems.

### 5. Upgrade in place

Run a newer `StemStudioAI-Setup.exe` over the installed version. The installer keeps:

- `%LOCALAPPDATA%\StemStudioAI\models\` — downloaded Low and High models
- `%LOCALAPPDATA%\StemStudioAI\` — settings, portable runtime, and cache
- `%USERPROFILE%\Downloads\StemStudioAI\` — exported WAV files

The app can also update itself: **Settings → Check for Updates**, or the startup check when enabled. The updater verifies the Ed25519 signature on `latest.json` and the SHA-256 of the installer before launching it.

> [!CAUTION]
> Do not delete `%LOCALAPPDATA%\StemStudioAI` to “clean up” unless you are prepared to download the models again. Use **Repair Environment** for missing runtime pieces. The uninstaller asks before removing this folder and always keeps your Downloads exports.

## Terminal TUI (Windows, macOS, Linux)

**StemStudio AI Terminal** (`stemstudio`, package `stemstudio-tui`) is a **Textual** terminal app that wraps the unchanged `separate_stems.py` DSP script. It works on **Windows 10/11**, **macOS 12+ (Apple Silicon M1–M4 and Intel)**, and **Linux (x86_64 and arm64)**. On Windows it reuses the Desktop app's Python runtime, FFmpeg, and models when they are installed, so there are no duplicate downloads.

**Simple Wizard** — three steps (`File` → `Quality` → `Output`) plus **Start Processing**:

![StemStudio AI Terminal Simple Wizard layout with a file selected and High quality active](docs/screenshots/tui-wizard.png)

**Pro Dashboard** — after a real Low run on Windows: four panels (`Files` browser, `Process & Progress`, live `CPU/RAM` meter via `psutil`, `Output & Log`) and shared desktop models `3/3` / `8/8`:

![StemStudio AI Terminal Pro Dashboard after a completed Low run with shared models and live CPU/RAM](docs/screenshots/tui-pro.png)

*Both captures are from Terminal v1.0.0 on Windows 11, 120 × 36 cells, with the real installed Desktop models reused.*

### What the TUI includes

- **First-launch layout picker** — choose **`[1] Simple Wizard`** or **`[2] Pro Dashboard`**. The choice is saved to your config, and you can press **`V`** (or change it in Settings) at any time.
- **Simple Wizard** — a clean 3-step form: File, Quality, Output, then Start Processing. A **Cancel → Start Processing** retry keeps the selected file ready to run again.
- **Pro Dashboard** — a 4-panel workspace: interactive Files browser, Process & Progress with real-time progress bar, stage, ETA and elapsed time, live CPU/RAM meter (`psutil`), and Output & Log.
- **Interactive terminal file browser** — lists folders and supported files (`.wav`, `.mp3`, `.mp4`, `.mkv`, `.mov`, `.flac`, `.m4a`), with `↑`/`↓`, `Enter`, `Backspace` to go up, or type a path and press `Enter`.
- **Low (MDX) | High (RoFormer) toggle** — same engines and arguments as the desktop app. The toggle is locked while a job is running.
- **Safe Cancel → Retry** — cancel kills the worker process tree (including child processes), removes temporary and partially copied files, keeps your selected file, and resets the button to **Start Processing**.
- **History** — the last 50 completed runs with mode, elapsed time, input, output folder, and saved stems. Removing an entry never deletes files.
- **Settings** — default layout, output folder, auto-clean temp folder, keep raw vocals (pre-DeReverb), and **Open Models Folder**.
- **Collision-safe outputs** — finished stems are copied to your output folder with ` (1)`, ` (2)` suffixes instead of overwriting existing files.

### Quick install

**Prerequisites (all systems):** Python **3.10+** (3.12 recommended; 3.13/3.14 work for the TUI, while the DSP worker is best supported on 3.10–3.12) and **FFmpeg**. The installers check both before changing anything and never overwrite the Desktop app's models folder.

#### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.ps1 -OutFile "$env:TEMP\install-stemstudio.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\install-stemstudio.ps1"
```

Or from a git clone:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1
```

- Checks **Python 3.10+** and **FFmpeg** (including the Desktop app's bundled `%LOCALAPPDATA%\StemStudioAI\bin\ffmpeg.exe`).
- Creates an isolated virtual environment at `%LOCALAPPDATA%\StemStudioAI\tui-venv` and adds its `Scripts` folder to your user **PATH** (open a new terminal afterwards).
- If the Windows Desktop app is installed, it **reuses the Desktop app's portable Python runtime and FFmpeg** and skips worker package downloads. Otherwise it installs `audio-separator[cpu]==0.49.1`, `numpy`, and `soundfile` into the TUI venv.
- **Never writes to or deletes** `%LOCALAPPDATA%\StemStudioAI\models`.
- If FFmpeg is missing: `winget install --id Gyan.FFmpeg -e` (then reopen the terminal).

#### macOS (Terminal)

```bash
curl -fsSL https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.sh | bash
```

Or from a git clone: `bash scripts/install.sh`

- Install prerequisites first if needed: `brew install python@3.12 ffmpeg` (or install Python from python.org and FFmpeg from Homebrew).
- Detects **macOS 12+** and the architecture: **Apple Silicon (arm64, M1–M4)** or **Intel (x86_64)**. Other architectures stop with a clear message.
- Creates an isolated venv at `~/Library/Application Support/StemStudioAI/tui-venv`, installs the TUI and worker packages, and links `~/.local/bin/stemstudio` to the launcher. If `~/.local/bin` is not on your `PATH`, the installer prints the one-line `export PATH=...` to add to `~/.zshrc` or `~/.bashrc`.
- **Apple Silicon** can use PyTorch **MPS** acceleration when available; **Intel Macs** run on CPU (or MPS where supported) and will be slower in High mode.

#### Linux (Terminal)

```bash
curl -fsSL https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.sh | bash
```

Or from a git clone: `bash scripts/install.sh`

- Install prerequisites first if needed: Debian/Ubuntu `sudo apt install python3 python3-venv ffmpeg`; Fedora `sudo dnf install python3 ffmpeg`; Arch `sudo pacman -S python ffmpeg`. If FFmpeg is missing, the installer prints the right hint for your distro.
- Detects **Linux x86_64** or **arm64**; unsupported architectures stop cleanly.
- Creates an isolated venv at `${XDG_DATA_HOME:-~/.local/share}/StemStudioAI/tui-venv`, installs the TUI and worker packages, and links `~/.local/bin/stemstudio` (prints the `PATH` line if needed).
- Runs on **CPU** by default. NVIDIA **CUDA** is optional: install a CUDA build of PyTorch in the TUI venv following the official PyTorch instructions for your driver/CUDA version.

> [!TIP]
> Both installers support `--dry-run` to print the plan without changing anything, `--skip-ffmpeg-check` if you plan to install FFmpeg later, and `--install-root DIR` / `--source-dir DIR` for custom or offline installs. The shell installer also accepts `--no-path-update` and `--ref REF`.

**Manual install in your own virtual environment** (from a clone of this repository):

```bash
python -m venv .venv-tui
source .venv-tui/bin/activate          # Windows PowerShell: .venv-tui\Scripts\Activate.ps1
python -m pip install ".[worker]"      # TUI + worker dependencies (audio-separator[cpu], numpy, soundfile)
stemstudio --check
```

`pipx install .` (then `pipx inject stemstudio-tui audio-separator[cpu]==0.49.1 numpy soundfile` for the worker packages) is also supported if you prefer pipx. On Windows with the Desktop app already installed, the worker packages are optional because the TUI reuses the Desktop runtime.

### Run and use

```bash
stemstudio                          # first launch: pick [1] Simple Wizard or [2] Pro Dashboard
stemstudio --check                  # diagnose worker Python, FFmpeg, DSP script, and shared models
stemstudio "my song.wav"            # preselect a file (optional)
stemstudio --layout pro             # start in Pro Dashboard (saved as your default layout)
stemstudio --mode high              # preselect High (RoFormer) quality
stemstudio --version                # print the TUI version
```

1. Run `stemstudio`. On first launch, choose **`[1] Simple Wizard`** or **`[2] Pro Dashboard`** (or use arrow keys and `Enter`). The choice is saved.
2. Press **`B`** (or use the Files panel in Pro) to browse for a `.wav`, `.mp3`, `.flac`, `.m4a`, `.mp4`, `.mkv`, or `.mov` file.
3. Pick **Low (MDX)** or **High (RoFormer)** with the buttons or press **`T`** while idle.
4. Press **`Ctrl+R`** or click **Start Processing**. Watch the progress bar, stage, ETA, and elapsed time. While a job runs, quality and file changes are locked.
5. To stop, press **`Ctrl+R`** again (or click **Cancel**). The worker process tree and temporary/partial files are cleaned up, and the file stays selected so you can press **Start Processing** again.
6. When done, stems are saved to `~/Downloads/StemStudioAI` (or your chosen output folder) and an entry is added to **History**.

**Keys**

| Key | Action |
| :-- | :-- |
| `V` | Switch between Simple Wizard and Pro Dashboard (saved as default) |
| `1` / `2` | Jump directly to Simple Wizard / Pro Dashboard |
| `B` | Open the interactive file browser |
| `T` | Toggle Low (MDX) / High (RoFormer) while idle |
| `Ctrl+R` | Start Processing, or Cancel while a job is running (Cancel → retry) |
| `O` | Open the output folder (`explorer` / `open` / `xdg-open`) |
| `H` | History of completed runs (up to 50) |
| `S` | Settings: default layout, output folder, auto-clean temp, keep raw vocals, open models folder |
| `?` or `F1` | Help and key reference; `Esc` closes dialogs |
| `Q` or `Ctrl+Q` | Quit (cancels a running job and cleans its temp files) |

### Shared models (zero duplicate downloads)

The TUI uses the **same shared models folder** as the Desktop app. If the models already exist (for example after installing the Windows Desktop app), the TUI shows **`✓ Reusing installed models`** and downloads nothing.

| OS | Shared models folder | Notes |
| :-- | :-- | :-- |
| **Windows** | `%LOCALAPPDATA%\StemStudioAI\models\` | Same folder as the Desktop app. If the Desktop app is installed, the TUI shows `✓ Reusing installed models` and also reuses its portable Python and FFmpeg. |
| **macOS** | `~/Library/Application Support/StemStudioAI/models/` | Created on first run. High models are downloaded on the first High run. |
| **Linux** | `~/.local/share/StemStudioAI/models/` | Respects `XDG_DATA_HOME` if set. High models are downloaded on the first High run. |

- **Default output folder (all OSes):** `~/Downloads/StemStudioAI`.
- **TUI config and history:** Windows `%APPDATA%\StemStudioAI\tui\`, macOS `~/Library/Application Support/StemStudioAI/tui/`, Linux `${XDG_CONFIG_HOME:-~/.config}/StemStudioAI/tui/` (`config.json` and `history.json`). They are separate from the Desktop app's `settings.json`.
- **Temporary work folders:** Windows `%LOCALAPPDATA%\StemStudioAI\tui\work\`, macOS `~/Library/Caches/StemStudioAI/tui/work/`, Linux `${XDG_CACHE_HOME:-~/.cache}/StemStudioAI/tui/work/`. Auto-clean removes each job's folder after success; cancel and failure always clean up.
- **Optional environment overrides:** `STEMSTUDIO_PYTHON`, `STEMSTUDIO_FFMPEG`, `STEMSTUDIO_DSP_SCRIPT`, `STEMSTUDIO_MODELS_DIR`, `STEMSTUDIO_CONFIG_DIR`, `STEMSTUDIO_WORK_DIR`. Use `stemstudio --check` to see which paths are active.

### TUI settings and history

Press **`S`** for Settings: choose the default layout, change the output folder, toggle **Auto-clean temp folder** and **Keep raw vocals (pre-DeReverb)**, or click **Open Models Folder**. Press **`Ctrl+S`** or click **Save** to apply; **Esc** cancels without saving.

Press **`H`** for History. Each completed run records the input file, mode, elapsed time, output folder, models used, and copied stems. Press **`O`** or **`Enter`** to open the output folder, **`X`** to remove the history entry (the WAV files stay on disk), or **`Esc`** to close.

> [!NOTE]
> For TUI troubleshooting (command not found, missing FFmpeg, shared models, macOS/Linux specifics), see [Troubleshooting → Terminal TUI](docs/TROUBLESHOOTING.md#11-terminal-tui-windows-macos-linux).

## Usage Guide & Quality Modes

### Load and process

- Click the drop area to open the native file picker, or drag a file from Explorer.
- The file card shows the format, duration, and size.
- The `×` button clears or replaces the file **only while idle**. It is disabled during processing.
- **Start Processing** is available once a file is loaded.
- While running, the quality toggle is disabled and the main button becomes **Cancel**.
- **New File** appears only after a run reaches 100%.

### Low vs High

| | Low (MDX) | High (RoFormer) |
| :-- | :-- | :-- |
| Engine | MDX-Net dual ONNX ensemble + VR DeReverb | BS-RoFormer + Mel-Band RoFormer + bleed suppressor + DeReverb RoFormer |
| Models | 3 files, about **340.7 MB**, downloaded during setup | 4 model pairs, about **3,222 MB**, downloaded on the first High run |
| Best for | Fast everyday runs, CPU-only PCs, 8 GB RAM | Maximum separation quality, cleaner guitar bleed removal, final exports |
| Measured time on test PC | **49.8 s** for a 6-second MP4 | **271.7 s** for the same 6-second MP4 (an earlier dev run took 310.1 s) |
| Memory observed | Python working set around **1.5 GB** during the run | Peak Python working set **1,603.2 MB**; app **39.4 MB**; free RAM **4.71 GB** after exit |
| Internet needed | Only for the first setup | First High run only, for the models |
| Recommended RAM | 8 GB | 16 GB (warning below 7.5 GB usable) |

Low uses:

```text
--engine mdx --mode ensemble --dereverb-engine vr --mdx-overlap 0.25
```

High uses:

```text
--engine roformer --mode bleedless --dereverb-engine roformer --overlap 4
```

The Python DSP file `separate_stems.py` is unchanged in v2.1.0 and is protected by a CI hash check.

### Cancel → Retry

**Cancel** is designed to be safe:

- Stops the Python process tree, including child processes.
- Removes the current job's temporary work folder.
- Removes any partially copied result files from the output folder.
- Keeps the loaded file card visible.
- Resets the main button to **Start Processing**.
- Shows **Processing cancelled**.

You can then change Low/High and start again immediately. **New File** is shown only after a completed run.

### Audio preview player

Every finished stem card includes:

- **Play/Pause**
- A real waveform generated from the WAV peaks
- A scrubber that seeks through the track
- A `current / total` timestamp
- **Open Folder** and **Save** buttons

The production app uses Tauri's local asset protocol. Preview file handles are released before a stem is overwritten or deleted.

> [!TIP]
> If a History entry no longer plays, the WAV may have been moved or deleted outside the app. Use **Open Folder** to check the path, or run the separation again.

### Open Folder, Save, and History

- **Open Folder** opens Explorer and selects the exact WAV. If the file is missing, it falls back to the nearest existing parent folder — never to Documents.
- **Save** copies one stem to `Downloads\StemStudioAI` with a collision-safe name.
- **Save All to Downloads** copies both stems (and Raw Vocals when present).
- **History** stores up to **50 completed runs** locally in the app's WebView storage.
- Each History entry has **Play** (expands the preview players), **Open Folder**, **Save**, and **Remove from history**.
- **Remove from history** does not delete the WAV files from disk.

## Screenshots

**Active processing** — progress, stage, ETA, the collapsible log, and Cancel.

![Active Low processing at 56 percent with Details log open](docs/screenshots/processing.png)

**History** — completed Low and High runs, stored locally with quick actions.

![History tab with four completed runs](docs/screenshots/history.png)

**Light theme** — the same finished run with the Light appearance.

![Studio tab in Light theme](docs/screenshots/studio-light.png)

**Terminal TUI** — the Simple Wizard and Pro Dashboard captures are in the [Terminal TUI section](#terminal-tui-windows-macos-linux) above.

## Settings Reference

**Settings at a glance** — the numbered boxes match this list:

1. **Appearance** — choose **Dark**, **System** (follows Windows), or **Light**.
2. **Output Folder** — where finished WAVs are written. Click **Browse...** to choose another absolute folder outside the app and runtime folders.
3. **Compute Device** — **Auto** lets the engine use the best available device; **CPU** forces CPU-only; **NVIDIA CUDA** is available only when an NVIDIA GPU is detected.
4. **Auto-clean Temp Folder** — removes the per-job scratch folder after a successful run. Cancelled and failed jobs always clean up.
5. **Keep Raw Vocals (pre-DeReverb)** — saves an extra `<source>_vocals_raw.wav` when DeReverb was applied.
6. **Check for Updates on Startup** — silently checks GitHub Releases when the app starts.
7. **Maintenance buttons** — **Repair Environment** re-runs setup and verification, **Open Models Folder** opens the model directory, and **Check for Updates** runs a manual check.

![Annotated Settings dialog showing all controls](docs/screenshots/settings.png)

| Control | Default | What it does |
| :-- | :-- | :-- |
| **Appearance** | Dark | Switches between Dark, System, and Light themes. System follows the Windows app theme. |
| **Output Folder** | `%USERPROFILE%\Downloads\StemStudioAI` | Destination for finished WAVs. Must be an absolute path and cannot be inside the app or managed runtime folders. |
| **Browse...** | — | Opens a folder picker for the output folder. |
| **Compute Device** | Auto | Auto lets the engine use the best available device. CPU forces CPU-only by setting `CUDA_VISIBLE_DEVICES=-1`. NVIDIA CUDA is disabled when no compatible GPU is detected. |
| **Auto-clean Temp Folder** | On | Deletes `%LOCALAPPDATA%\StemStudioAI\work\<job-id>` after a successful run. Cancelled/failed jobs are always cleaned. |
| **Keep Raw Vocals (pre-DeReverb)** | Off | Adds a raw vocal WAV before DeReverb. Only created when DeReverb was actually applied. |
| **Check for Updates on Startup** | On | Checks the signed release manifest in the background at launch. |
| **Repair Environment** | — | Re-runs the portable setup/verification flow for Python, FFmpeg, packages, and Low models. Existing valid files are kept. |
| **Open Models Folder** | — | Opens `%LOCALAPPDATA%\StemStudioAI\models` in Explorer. |
| **Check for Updates** | — | Runs a manual update check and shows “You are up to date” or the available version. |

> [!NOTE]
> Internal defaults that are not shown as Settings toggles: DeReverb is on for vocals, guitar preservation is on, and the overlap values are 0.25 for MDX and 4 for RoFormer.

## Models Folder & Manual Model Updates

Models live outside the app installation and are shared by the Desktop app and the Terminal TUI:

| OS | Models folder |
| :-- | :-- |
| Windows (Desktop + TUI) | `%LOCALAPPDATA%\StemStudioAI\models\` |
| macOS (TUI) | `~/Library/Application Support/StemStudioAI/models/` |
| Linux (TUI) | `~/.local/share/StemStudioAI/models/` |

Open it from **Settings → Open Models Folder** (desktop app) or press **`S` → Open Models Folder** (TUI). On Windows, installing the TUI never overwrites or deletes this folder.

### Low (MDX) required files

| File | Role | Approx. size |
| :-- | :-- | --: |
| `UVR-MDX-NET-Inst_HQ_3.onnx` | Primary bleed-free guitar and vocal split | 63.7 MB |
| `UVR-MDX-NET-Voc_FT.onnx` | Fine-tuned vocal pass for the 50/50 ensemble | 63.7 MB |
| `UVR-DeEcho-DeReverb.pth` | Vocal-only reverb removal; never touches guitar | 213.3 MB |

### High (RoFormer) required files

| File | Role | Approx. size |
| :-- | :-- | --: |
| `model_bs_roformer_ep_317_sdr_12.9755.ckpt` + `model_bs_roformer_ep_317_sdr_12.9755.yaml` | High-SDR vocal separation | 609.7 MB |
| `vocals_mel_band_roformer.ckpt` + `vocals_mel_band_roformer.yaml` | Ensemble vocal partner | 870.8 MB |
| `mel_band_roformer_bleed_suppressor_v1.ckpt` + `config_mel_band_roformer_bleed_suppressor_v1.yaml` | Residual bleed removal on the guitar stem | 870.8 MB |
| `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt` + `dereverb_mel_band_roformer_anvuew.yaml` | High-precision vocal DeReverb | 870.8 MB |

High totals about **3,222 MB**. The non-standard config name for the bleed suppressor is intentional: `config_mel_band_roformer_bleed_suppressor_v1.yaml`.

`download_checks.json`, `mdx_model_data.json`, and `vr_model_data.json` are helper metadata written by the audio engine. They are not part of the required model list and can stay in the folder.

### Safe manual update steps

1. Close StemStudio AI.
2. Open **Settings → Open Models Folder**, or paste `%LOCALAPPDATA%\StemStudioAI\models` into Explorer.
3. Copy the existing model file and its `.yaml` config (if it has one) to a backup folder outside `models`.
4. Download the replacement from a trusted source.
5. Keep the **exact filename and extension**. Do not rename `.ckpt`, `.onnx`, `.pth`, or `.yaml` files.
6. Replace only the intended file(s). Keep paired model/config files together.
7. Check that each replaced file is non-empty.
8. Reopen the app and run a short Low or High test. If it fails, restore the backup and use **Repair Environment**.

> [!CAUTION]
> A renamed model, a mismatched `.yaml` config, or an incompatible checkpoint will make separation fail. Keep a backup, use exact filenames, and download models only from trusted sources. Never copy model files or signing keys into the Git repository.

> [!TIP]
> **Repair Environment** checks that required files exist and are non-empty. It does not overwrite valid non-empty model files, so your manually updated model stays in place.

## Troubleshooting & FAQ

### Windows says “Windows protected your PC”

This is SmartScreen reacting to an installer without a commercial code-signing certificate.

1. Confirm the file came from the official Releases page.
2. Compare its SHA-256 with the release notes.
3. Click **More info → Run anyway** only if the checksum matches.
4. Never disable SmartScreen globally.

### High mode is slow

High uses RoFormer models and is CPU-intensive. On the 2-core test PC, a 6-second clip took 271.7 seconds in High versus 49.8 seconds in Low.

- Use **Low** for quick drafts and CPU-only machines.
- Use **High** for final quality when you can wait.
- On a laptop, plug in power and close CPU-heavy apps.
- An NVIDIA CUDA GPU can accelerate supported High runs; Auto detects it when available.
- Longer tracks take proportionally longer, but actual time depends on the machine and audio length.

### High memory use on an 8 GB PC

- Low is the safer choice on 8 GB systems.
- High shows a warning below 7.5 GB of usable RAM.
- On the test PC, High peaked at **1,603.2 MB** of Python working set for a 6-second clip. Longer songs need more memory.
- Close browsers, games, and virtual machines before a High run.
- If Windows starts paging heavily, cancel the run and use Low.

### Missing FFmpeg or models

- Run **Settings → Repair Environment**. It repairs the portable Python runtime, FFmpeg, packages, and Low models.
- Make sure you are online for the first setup or a repair.
- For High, start a High run: missing High models are downloaded automatically before separation.
- Partial downloads use `.part` files and resume when possible.
- Check that the drive containing `%LOCALAPPDATA%` has enough free space.

### A stem preview does not play

- Previews are available for existing WAV files only.
- If the WAV was moved or deleted, the History entry cannot play it. Use **Open Folder** to check.
- Run the separation again if the file is gone.
- Make sure Windows output volume is not muted.

### Copy a log for support

1. During a run, click **Details**.
2. Click **Copy Log**.
3. Paste the log into your issue or message.

Setup also has **Show Details** and **Copy Log**. Logs are kept in memory for the current run; they are not written to a permanent log file by the app. Local test logs in `build/*.txt` and `build/*.csv` are ignored by Git and are not part of a release.

### Where are my files?

| Item | Location |
| :-- | :-- |
| Finished WAVs | Your chosen output folder; default `%USERPROFILE%\Downloads\StemStudioAI` |
| Saved copies | `%USERPROFILE%\Downloads\StemStudioAI` |
| Runtime, models, settings | `%LOCALAPPDATA%\StemStudioAI` |
| Installed app | `%LOCALAPPDATA%\Programs\StemStudioAI` |

### Do I need internet?

Only for the first setup, the first High model download, and update checks. After the models are installed, separation runs locally without uploading audio.

### Why do filenames have `(1)` or `(2)`?

StemStudio AI never overwrites existing files. When a name is already taken, it adds a number before the extension.

### How do I uninstall but keep models?

Use Windows **Settings → Apps → StemStudio AI → Uninstall**. The uninstaller asks whether to delete `%LOCALAPPDATA%\StemStudioAI`. Choose **No** to keep the runtime and models. Your `Downloads\StemStudioAI` exports are always kept.

### The app opens with a blank window

- Install or repair Microsoft Edge WebView2.
- Re-run the installer; it can install WebView2 silently.
- If the app shows an **Unexpected UI Error** panel, click **Copy Error** and include it in a report.
- If setup is incomplete, use **Retry** or **Repair** on the setup screen.

> [!IMPORTANT]
> For a longer guide with more recovery steps, see [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).

## Architecture & How It Works

```mermaid
flowchart LR
    UI["React + TypeScript UI<br/>Studio, History, audio player"]
    IPC["Tauri v2 Rust IPC<br/>commands, jobs, events"]
    TUI["Textual TUI (stemstudio)<br/>Windows, macOS, Linux"]
    SETUP["bootstrap.py<br/>portable Python, FFmpeg, Low models"]
    DSP["separate_stems.py<br/>MDX or RoFormer DSP"]
    MODELS[("shared models folder")]
    OUT[("24-bit WAV stems")]
    PREVIEW["Waveform + local audio preview<br/>Tauri asset protocol"]
    OPEN["Explorer /select WAV"]
    UPD["Signed updater"]
    REL["GitHub Releases<br/>Setup.exe + latest.json + .sig"]

    UI -->|"invoke / Channel events"| IPC
    IPC --> SETUP
    IPC --> DSP
    TUI -->|"subprocess + [PROGRESS] / JSON"| DSP
    TUI --> MODELS
    DSP --> MODELS
    DSP --> OUT
    TUI --> OUT
    OUT --> PREVIEW
    OUT --> OPEN
    IPC --> UPD
    UPD -->|"Ed25519 signature + SHA-256"| REL
```

1. The React UI sends `invoke` commands to Rust through Tauri IPC and receives job/log events through a Tauri `Channel`.
2. Rust validates the file path and quality mode, then starts one background job. Only one job can run at a time.
3. Python uses FFmpeg to extract a 44.1 kHz stereo WAV, applies shared pre-gain normalization, runs the selected model pipeline, optionally applies DeReverb to vocals, and exports 24-bit WAVs.
4. Rust copies the finished stems to the output folder with collision-safe names and sends file metadata back to the UI.
5. The UI requests waveform peaks plus a local asset URL, then powers the play/pause and scrubber controls.
6. The updater checks GitHub Releases, verifies `latest.json` with Ed25519, verifies the installer SHA-256 from that signed manifest, and launches the installer.
7. The **Terminal TUI** (`stemstudio_tui/`) runs the same `separate_stems.py` with the same Low/High arguments, streams `[PROGRESS]` lines into a Textual progress bar, copies the reported stems with collision-safe names, and records history locally. It never modifies the desktop pipeline.

Key implementation details:

- **Local only:** the CSP allows local assets; the asset protocol scope is granted per previewed WAV.
- **Process safety:** Python runs in a Windows Job Object so cancellation also terminates child processes.
- **Cancel cleanup:** cancelled jobs remove copied outputs and the per-job work folder, then reset the UI to **Start Processing**.
- **Open Folder:** a file is selected with `explorer /select,"<path>"`; missing files fall back to the nearest existing parent.
- **History:** stored locally in WebView `localStorage` under `stemstudio.history.v1`, limited to 50 entries.
- **TUI process safety:** the Textual app manages one `ProcessController`; cancel and quit terminate the worker process tree (`taskkill /T /F` on Windows, process-group signals plus `psutil` fallback on macOS/Linux) and remove the job's temp folder and partial copies.
- **TUI shared models:** the Windows TUI reads `%LOCALAPPDATA%\StemStudioAI\models`; macOS uses `~/Library/Application Support/StemStudioAI/models`; Linux uses `~/.local/share/StemStudioAI/models`. Environment overrides exist for custom installs.
- **TUI persistence:** `config.json` (layout, mode, output folder, auto-clean, keep raw vocals, last folder) and `history.json` (up to 50 runs) live in the per-user config folder, separate from desktop `settings.json`.
- **DSP integrity:** CI enforces the SHA-256 of `separate_stems.py` as `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`, and the TUI wheel bundles that exact file.

For a deeper component and sequence walkthrough, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Build from Source & Contributing

### Prerequisites

- Windows 10 or 11, 64-bit (for the desktop app)
- Node.js **20.19.0 or newer**
- Rust stable with the MSVC C++ build tools
- Microsoft Edge WebView2 runtime
- Python **3.12** for the adapter/DSP checks and TUI tests (the TUI supports Python 3.10+)
- Inno Setup 6.5 or newer (only for building the installer)

### Install and run

```powershell
npm ci
npm run tauri dev
```

### Run the checks

```powershell
npm test
npm run build
cargo fmt --manifest-path src-tauri/Cargo.toml --check
cargo test --locked --manifest-path src-tauri/Cargo.toml
```

**Terminal TUI tests** (cross-platform path/OS detection, config/history, worker cancellation, and both Textual layouts using a fake DSP worker):

```powershell
python -m pip install -e ".[dev]"
python -m pytest tests -q
```

The TUI test suite is headless and does not download models or run the real DSP; it covers the shared-model labels, installer-independent path helpers, build/cancel/retry flows, and output collision handling.

### Build the Windows installer

```powershell
./scripts/build-windows.ps1
```

The script:

1. Verifies the required SHA-256 of `separate_stems.py`.
2. Builds the Tauri executable.
3. Downloads the WebView2 bootstrapper if needed.
4. Compiles the per-user Inno Setup installer to `dist_installer\StemStudioAI-Setup.exe`.

`ISCC.exe` must be on `PATH` or installed in the default Inno Setup folder. The installer must stay below the 100 MB release limit.

### Project layout

```text
src/                    React + TypeScript desktop UI
src-tauri/src/          Tauri v2 Rust commands and updater
separate_stems.py       Python DSP pipeline (CI-protected)
stemstudio_tui/         Cross-platform Textual terminal TUI (entry point: stemstudio)
tests/                  TUI pytest suite and fake DSP worker (tests/fake_dsp.py)
pyproject.toml          stemstudio-tui package metadata, worker/dev extras
bootstrap.py            Portable runtime and model setup
runtime_bridge.py       Hardware and High-model download adapter
models.json             Model manifest and download sources
scripts/install.ps1     Windows one-line TUI installer
scripts/install.sh      macOS/Linux one-line TUI installer
scripts/build-windows.ps1  Desktop installer build script
docs/                   Architecture, troubleshooting, screenshots (desktop + TUI)
LICENSE                 GNU GPL v3.0 (or later) license text and credit
SECURITY.md             Security policy, SHA-256 verification, no-secrets rules
.github/workflows/      Windows build check and signed release
```

### Contributing

- Run all checks before opening a pull request (frontend, Rust, and TUI pytest).
- Keep changes focused and describe the user-facing effect.
- Do not change `separate_stems.py` unless the DSP change is intentional and reviewed; CI will fail if the hash changes.
- Never commit private signing keys, tokens, passwords, or personal data. `*.pem` files are ignored.
- Do not commit local test logs; `build/*.txt` and `build/*.csv` are ignored.
- For UI changes, include a screenshot or short recording in the pull request.

> [!NOTE]
> StemStudio AI is free and open-source software under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`). See [`LICENSE`](LICENSE). Derivatives and redistributions must remain open source under the same license and keep credit to `mrchanchanppth-pixel` / StemStudio AI.

## License & Security

### License

StemStudio AI — including the desktop application, the `separate_stems.py` DSP pipeline, and the `stemstudio_tui/` Terminal TUI — is licensed under the **GNU General Public License v3.0 or later**. The full license text and copyright credit are in [`LICENSE`](LICENSE).

- **Credit:** `mrchanchanppth-pixel` / StemStudio AI.
- **Derivatives:** if you modify or redistribute StemStudio AI (or a work based on it), you must keep it open source under the same GPL-3.0-or-later license and keep the original credit.
- **No warranty:** the software is provided “as is”, without warranty of any kind. See the license text for details.

### Security

See [`SECURITY.md`](SECURITY.md) for the full security policy.

- **Private vulnerability reporting:** do not open a public issue for security problems. Use the repository's **Security → Report a vulnerability** tab: <https://github.com/mrchanchanppth-pixel/AWER/security>.
- **Verify downloads (SHA-256):** every release lists SHA-256 checksums. On Windows run `Get-FileHash .\StemStudioAI-Setup.exe -Algorithm SHA256`; on macOS `shasum -a 256 <file>`; on Linux `sha256sum <file>`. Only download from the official [Releases page](https://github.com/mrchanchanppth-pixel/AWER/releases), and do not run a file whose checksum does not match.
- **No-secrets policy:** never commit or paste private keys (`*.pem`), tokens, passwords, `.env` files, or personal `settings.json` / `config.json` / `history.json`. They are ignored by `.gitignore`.
- **TUI installers:** `scripts/install.ps1` and `scripts/install.sh` install into an isolated virtual environment and never overwrite the Desktop app's models or runtime. On Windows the TUI can reuse the Desktop app's portable Python, FFmpeg, and shared `%LOCALAPPDATA%\StemStudioAI\models` folder.

## Documentation & Changelog

- [Architecture](docs/ARCHITECTURE.md) — desktop components, job lifecycle, cancellation, previews, updater, and release flow.
- [Troubleshooting](docs/TROUBLESHOOTING.md) — detailed recovery steps and FAQ for the desktop app and the Terminal TUI.
- [Changelog](CHANGELOG.md) — v1.0.0 → v2.0.0 → v2.1.0, plus Terminal TUI 1.0.0.
- [Screenshots](docs/screenshots/) — desktop captures plus `tui-wizard.png` and `tui-pro.png`.
- [License](LICENSE) — GNU GPL v3.0 license text and credit.
- [Security Policy](SECURITY.md) — SHA-256 verification, private reporting, and no-secrets rules.
- [Releases](https://github.com/mrchanchanppth-pixel/AWER/releases) — installers, checksums, and signed update manifests.

**Current release:** [StemStudio AI v2.1.0](https://github.com/mrchanchanppth-pixel/AWER/releases/tag/v2.1.0)

**DSP integrity:** `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`
