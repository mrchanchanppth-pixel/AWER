# StemStudio AI

**Local AI vocal + guitar separation for Windows.** Turn a song or video into clean, 24-bit WAV stems — **Vocals** and **Guitar** — without uploading your media.

![Version](https://img.shields.io/badge/version-2.1.0-e53935?style=flat-square)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4?style=flat-square&logo=windows11&logoColor=white)
![CI build](https://img.shields.io/github/actions/workflow/status/mrchanchanppth-pixel/AWER/windows-build-check.yml?branch=main&style=flat-square&label=CI%20build)
![Tauri](https://img.shields.io/badge/Tauri-v2-24C8DB?style=flat-square&logo=tauri&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?style=flat-square&logo=react&logoColor=black)
![Rust](https://img.shields.io/badge/Rust-stable-000000?style=flat-square&logo=rust&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)

> [!NOTE]
> StemStudio AI processes audio locally. Your songs are not uploaded. Internet access is needed only for the one-time setup, the first High-quality model download, and update checks.

## Table of Contents

- [Overview & Key Features](#overview--key-features)
- [Supported Input & Output Formats](#supported-input--output-formats)
- [System Requirements](#system-requirements)
- [Installation & Setup Guide](#installation--setup-guide)
- [Usage Guide & Quality Modes](#usage-guide--quality-modes)
- [Screenshots](#screenshots)
- [Settings Reference](#settings-reference)
- [Models Folder & Manual Model Updates](#models-folder--manual-model-updates)
- [Troubleshooting & FAQ](#troubleshooting--faq)
- [Architecture & How It Works](#architecture--how-it-works)
- [Build from Source & Contributing](#build-from-source--contributing)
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

StemStudio AI is a Windows desktop app for splitting a track into two usable stems: **vocals** and **guitar/instrumental**. It is built for acoustic covers, TikTok clips, karaoke tracks, Applio/RVC voice conversion, and CapCut editing. The interface is React + TypeScript, the desktop shell is Tauri v2 + Rust, and the separation engine is a local Python pipeline using MDX-Net and RoFormer models.

### Key features

- **Two clean outputs** — 24-bit, 44.1 kHz stereo WAV files: `*_vocals.wav` and `*_guitar.wav`.
- **Low and High modes** — a quick MDX ensemble for everyday work, or a heavier RoFormer ensemble for maximum quality.
- **Seven input formats** — MP4, MKV, MOV, WAV, MP3, FLAC, and M4A.
- **Drag-and-drop or browse** — load a file from Explorer or the native file picker.
- **Built-in audio preview** — real waveform, play/pause, scrubbing, and timestamps on both stem cards.
- **Safe cancel and retry** — cancel stops the Python process tree, cleans temporary files, keeps your file card, and lets you press **Start Processing** again.
- **Open Folder that works** — opens Explorer with the finished WAV selected, or the nearest existing folder if it moved.
- **History** — the last 50 completed runs with play, open, save, and remove actions.
- **Local settings** — output folder, compute device, temp cleanup, raw-vocal export, and update checks.
- **Signed updates** — releases include an Ed25519-signed manifest and SHA-256 checksum that the app verifies before launching an installer.
- **Three themes** — Dark, System (follows Windows), and Light.

> [!TIP]
> If you are on a CPU-only PC or have 8 GB of RAM, start with **Low**. It is much faster and still produces both stems. Use **High** when you have time or an NVIDIA GPU.

## Supported Input & Output Formats

### Input formats

StemStudio AI accepts these extensions (case-insensitive), exactly as enforced by `src-tauri/src/main.rs`:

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

- Default output folder: `%USERPROFILE%\Downloads\StemStudioAI`.
- Existing files are never overwritten. New files get a suffix such as ` (1)`, ` (2)`, and so on.
- The **Save** buttons copy a stem to `Downloads\StemStudioAI`; **Save All to Downloads** copies all finished files.
- Non-alphanumeric characters in the source name are replaced with `_` when the stem names are created.

> [!NOTE]
> The **Guitar** stem is the instrumental stem. It is not limited to acoustic guitar — it contains everything that is not vocals, with extra bleed suppression in High mode.

## System Requirements

| Component | Minimum | Recommended |
| :-- | :-- | :-- |
| OS | Windows 10 or 11, 64-bit | Windows 11, 64-bit |
| CPU | 2-core x64 | 4 or more cores |
| RAM | 8 GB | 16 GB |
| GPU | Not required — CPU-only works | NVIDIA GPU with CUDA for faster High runs |
| Free disk | ~2 GB for the app, portable runtime, and Low models | ~6 GB for both model tiers plus temporary/output space |
| Display | 920 × 580 window minimum | 1040 × 660 default or larger |
| WebView2 | Installed by the installer if missing | Same |

**Measured on the test PC:** Intel Xeon Platinum 8488C, 2 cores / 4 logical processors, 7.8 GB RAM, no CUDA GPU. A 6-second MP4 took **49.8 seconds** in Low mode and **271.7 seconds** in High mode. High is CPU-heavy and can take several minutes on a small machine; longer tracks take longer.

> [!IMPORTANT]
> High quality works best with at least 7.5 GB of RAM. The app shows a warning below that threshold. On an 8 GB PC, close other large apps before a High run, or use Low.

The installed runtime with both model tiers measured about **5.0 GB** on the test PC (portable Python, FFmpeg, Low models, and High models). Low-only setup uses about **1.8 GB** of that.

## Installation & Setup Guide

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

Models live outside the app installation:

```text
%LOCALAPPDATA%\StemStudioAI\models\
```

Open it from **Settings → Open Models Folder**.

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
    SETUP["bootstrap.py<br/>portable Python, FFmpeg, Low models"]
    DSP["separate_stems.py<br/>MDX or RoFormer DSP"]
    MODELS[("models folder")]
    OUT[("24-bit WAV stems")]
    PREVIEW["Waveform + local audio preview<br/>Tauri asset protocol"]
    OPEN["Explorer /select WAV"]
    UPD["Signed updater"]
    REL["GitHub Releases<br/>Setup.exe + latest.json + .sig"]

    UI -->|"invoke / Channel events"| IPC
    IPC --> SETUP
    IPC --> DSP
    DSP --> MODELS
    DSP --> OUT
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

Key implementation details:

- **Local only:** the CSP allows local assets; the asset protocol scope is granted per previewed WAV.
- **Process safety:** Python runs in a Windows Job Object so cancellation also terminates child processes.
- **Cancel cleanup:** cancelled jobs remove copied outputs and the per-job work folder, then reset the UI to **Start Processing**.
- **Open Folder:** a file is selected with `explorer /select,"<path>"`; missing files fall back to the nearest existing parent.
- **History:** stored locally in WebView `localStorage` under `stemstudio.history.v1`, limited to 50 entries.
- **DSP integrity:** CI enforces the SHA-256 of `separate_stems.py` as `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`.

For a deeper component and sequence walkthrough, see [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Build from Source & Contributing

### Prerequisites

- Windows 10 or 11, 64-bit
- Node.js **20.19.0 or newer**
- Rust stable with the MSVC C++ build tools
- Microsoft Edge WebView2 runtime
- Python **3.12** for the adapter/DSP checks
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
src/                    React + TypeScript UI
src-tauri/src/          Tauri v2 Rust commands and updater
separate_stems.py       Python DSP pipeline (CI-protected)
bootstrap.py            Portable runtime and model setup
runtime_bridge.py       Hardware and High-model download adapter
models.json             Model manifest and download sources
docs/                   Architecture, troubleshooting, screenshots
.github/workflows/      Windows build check and signed release
```

### Contributing

- Run all checks before opening a pull request.
- Keep changes focused and describe the user-facing effect.
- Do not change `separate_stems.py` unless the DSP change is intentional and reviewed; CI will fail if the hash changes.
- Never commit private signing keys, tokens, passwords, or personal data. `*.pem` files are ignored.
- Do not commit local test logs; `build/*.txt` and `build/*.csv` are ignored.
- For UI changes, include a screenshot or short recording in the pull request.

> [!NOTE]
> No `LICENSE` file is currently included in this repository. If you plan to reuse the code, contact the repository owner first; all rights remain with the author until a license is added.

## Documentation & Changelog

- [Architecture](docs/ARCHITECTURE.md) — components, job lifecycle, cancellation, previews, updater, and release flow.
- [Troubleshooting](docs/TROUBLESHOOTING.md) — detailed recovery steps and FAQ.
- [Changelog](CHANGELOG.md) — v1.0.0 → v2.0.0 → v2.1.0.
- [Screenshots](docs/screenshots/) — the five captures used in this README.
- [Releases](https://github.com/mrchanchanppth-pixel/AWER/releases) — installers, checksums, and signed update manifests.

**Current release:** [StemStudio AI v2.1.0](https://github.com/mrchanchanppth-pixel/AWER/releases/tag/v2.1.0)

**DSP integrity:** `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`
