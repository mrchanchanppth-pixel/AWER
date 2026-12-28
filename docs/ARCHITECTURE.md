# Architecture

This document explains how StemStudio AI is put together, how a separation job moves through the system, and where the important safety checks live. It covers the **Windows desktop app (v2.2.1)** and the **cross-platform Terminal TUI (stemstudio-tui 1.0.0)**, which share the same `separate_stems.py` DSP pipeline and model files. For the short version, see the [README](../README.md#architecture--how-it-works).

## Stack at a glance

| Layer | Technology | Main files |
| :-- | :-- | :-- |
| Desktop UI | React 19, TypeScript, Vite, Tailwind CSS v4 | `src/App.tsx`, `src/player.tsx`, `src/components.tsx`, `src/styles.css` |
| Desktop shell | Tauri v2, Rust | `src-tauri/src/main.rs`, `process.rs`, `settings.rs`, `updater.rs` |
| Terminal TUI | Python 3.10+, Textual 8, Rich, psutil | `stemstudio_tui/`, `pyproject.toml` |
| DSP | Python 3.12.10, audio-separator 0.49.2, FFmpeg | `backend/separate_stems.py` |
| Portable setup | Python bootstrapper | `backend/bootstrap.py`, `backend/runtime_bridge.py`, `backend/hardware.py`, `backend/models.json`, `backend/requirements.txt` |
| Installers | Inno Setup (desktop), PowerShell + Bash (TUI) | `scripts/installer.iss`, `scripts/build-windows.ps1`, `scripts/install.ps1`, `scripts/install.sh` |
| CI / releases | GitHub Actions | `.github/workflows/windows-build-check.yml`, `.github/workflows/build-windows.yml` |

## Runtime data flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant UI as React UI
    participant Rust as Tauri v2 Rust
    participant Python as Python DSP
    participant Disk as Local files
    participant GH as GitHub Releases

    User->>UI: Drop file, choose Low/High, Start Processing
    UI->>Rust: invoke start_separation(path, mode)
    Rust->>Rust: Validate path, mode and environment, then start one job
    Rust->>Python: separate_stems.py with model and output paths
    Python-->>Rust: [PROGRESS] lines and JSON report
    Rust-->>UI: job + log events over Channel
    Python->>Disk: 24-bit WAV stems in job render folder
    Rust->>Disk: collision-safe copy to output folder
    Rust-->>UI: finished(files)
    UI->>Rust: prepare_audio_preview(wav)
    Rust-->>UI: duration + waveform peaks + scoped asset URL
    UI->>User: Play, pause, scrub, open, save
    Rust->>GH: check_for_updates (optional)
    GH-->>Rust: latest release + latest.json + latest.json.sig
    Rust->>Rust: Ed25519 verify + SHA-256 verify
    Rust-->>User: launch verified installer
```

## Components

### React UI

- **`src/App.tsx`** owns the screen state (`setup` / `main`), tab state (`studio` / `history`), job state (`empty`, `ready`, `running`, `done`, `failed`), progress, logs, settings, media, and history.
- **`src/bridge.ts`** wraps every Tauri command and event type. It also formats file sizes, durations, clocks, and local asset URLs.
- **`src/player.tsx`** renders the Vocals and Guitar cards. It asks Rust for waveform peaks and a scoped asset URL, then handles play/pause, seeking, timestamps, Open Folder, and Save.
- **`src/history.ts`** validates and stores completed runs in `localStorage` under `stemstudio.history.v1`, capped at 50 entries.
- **`src/components.tsx`** contains the shared modal, segmented control, switch, logo, and error boundary.
- **`src/styles.css`** contains the Concept 1 split layout, dark/light themes, and responsive sizing.

The app enforces a zero-scroll 45/55 Studio split at the default window size. The window defaults to **1040 × 660** with a minimum of **920 × 580**.

### Tauri v2 Rust backend

**`src-tauri/src/main.rs`**

- Registers all Tauri commands.
- Validates media paths and the input allowlist (`mp4`, `mkv`, `mov`, `wav`, `mp3`, `flac`, `m4a`).
- Starts and cancels jobs through `start_job` and a shared active-job state.
- Creates per-job folders under `%LOCALAPPDATA%\StemStudioAI\work\<job-id>`.
- Runs the Python pipeline and copies results with collision-safe filenames.
- Resolves and launches Open Folder targets.
- Parses RIFF WAV files into duration and 56 waveform peaks for previews.
- Exposes updater commands.

**`src-tauri/src/process.rs`**

- Spawns Python without a console window.
- Attaches the child process to a Windows Job Object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`.
- Reads stdout/stderr, emits log lines, and parses `[PROGRESS]` and `[step] state percent` lines.
- Calculates a simple ETA from elapsed time and current progress.
- Terminates the whole process tree on cancel.

**`src-tauri/src/settings.rs`**

- Resolves the managed runtime root: `%LOCALAPPDATA%\StemStudioAI`.
- Resolves the default Downloads export folder: `%USERPROFILE%\Downloads\StemStudioAI`.
- Loads, validates, sanitizes, and atomically saves `settings.json`.
- Rejects output folders inside the app or managed runtime.
- Migrates legacy settings where needed.

**`src-tauri/src/updater.rs`**

- Queries the latest GitHub Release.
- Requires a newer semantic version.
- Downloads `latest.json` and `latest.json.sig`.
- Verifies the Ed25519 signature over the exact manifest bytes using the embedded public key.
- Reads the installer URL and SHA-256 from the verified manifest.
- Downloads the installer, verifies its SHA-256, and launches it silently.

The private signing key is stored only as the GitHub Actions secret `UPDATE_SIGNING_PRIVATE_KEY`. It is never part of the app, the repository, or a release asset.

### Python runtime and DSP

**`backend/bootstrap.py`** performs the first-run setup and repair flow:

1. Portable Python 3.12.10 embeddable package.
2. pip bootstrap.
3. Portable FFmpeg and FFprobe.
4. Pinned Python packages from `backend/requirements.txt`.
5. Low models from `backend/models.json`.
6. Import and FFmpeg verification.
7. `setup_complete.json` written only after verification succeeds.

Downloads are resumable using `.part` files and support mirror URLs from `backend/models.json`.

**`backend/runtime_bridge.py`** provides two small commands to Rust:

- `hardware` — returns detected CPU, GPU, CUDA availability, and RAM.
- `high-models` — downloads any missing High models with progress output.

**`backend/hardware.py`** detects an NVIDIA CUDA GPU via `nvidia-smi`, falls back to Windows display adapters, reads the CPU name, and reads physical RAM with `GlobalMemoryStatusEx`. It also decides whether `audio-separator[cpu]` or `audio-separator[gpu]` is installed.

**`backend/separate_stems.py`** is the DSP pipeline. In v2.2.1 it runs the Studio Max direct ensembles in High mode. Its CI-protected SHA-256 is:

```text
4191C20E6A266A5FB6FEB9517DA109F3DBB25890C291D1C98537F5AC8C86A2BA
```

The pipeline:

1. Extracts a 44.1 kHz stereo WAV with FFmpeg.
2. Applies shared pre-gain normalization to −1.0 dBFS.
3. Selects a safe inference batch size from available GPU VRAM (`batch_size=1` on CPU or under 8 GB, `2` for 8–16 GB, `4` above 16 GB), with a `--batch-size` override, a startup `Compute: GPU/CPU (batch_size=N)` log line, and automatic retry at `batch_size=1` after a GPU out-of-memory error.
4. Runs the selected engine:
   - **Low / MDX:** `UVR-MDX-NET-Inst_HQ_4.onnx` plus `UVR-MDX-NET-Voc_FT.onnx`; vocals are a 50/50 ensemble, guitar is the direct bleed-free instrumental.
   - **High / RoFormer (Studio Max):** vocals from `bs_roformer_vocals_revive_v2_unwa.ckpt` + `mel_band_roformer_kim_ft2_bleedless_unwa.ckpt` (min-FFT ensemble, primary-model fallback); instrumental from `mel_band_roformer_instrumental_fv7z_gabox.ckpt` + `bs_roformer_instrumental_resurrection_unwa.ckpt` (max-spec ensemble; `orig_pre - raw_vocals` only if both direct models fail).
5. Optionally applies DeReverb to vocals only.
6. Applies a gentle zero-phase 80 Hz high-pass to the final Vocals stem only (never the Guitar/Instrumental stem).
7. Applies a shared-gain safety ceiling at −0.5 dBFS.
8. Writes 24-bit PCM WAV files and prints a JSON report with metrics, models, warnings, elapsed time, and output paths.

### Terminal TUI (`stemstudio_tui/`)

The TUI is a standalone Python package (`stemstudio-tui`, console script `stemstudio`) that runs on Windows, macOS 12+, and Linux. It invokes the same `separate_stems.py` as a subprocess; it does not reimplement any DSP logic.

| Module | Responsibility |
| :-- | :-- |
| `cli.py` / `__main__.py` | Argument parsing (`input`, `--layout`, `--mode`, `--check`, `--version`) and environment diagnostics. |
| `app.py` | `StemStudioApp` Textual app: layout switching, file selection, job lifecycle, cancel/retry, meter/clock timers, history and settings updates. |
| `views.py` | `WizardView` (Simple Wizard) and `ProView` (Pro Dashboard), `UiSnapshot`, log rendering, and status helpers. |
| `screens.py` | Modal screens: first-launch layout picker, Settings, History, Help. |
| `browser.py` | Reusable `FileBrowser` widget and `FileBrowserScreen`, filtering the same seven media extensions as the desktop app. |
| `worker.py` | `ProcessController` (streams stdout/stderr, parses `[PROGRESS]`, kills the process tree on cancel), `JobWorkspace`, command builder, report parser, collision-safe output copying. |
| `paths.py` | Cross-platform config/models/work directories, desktop-install detection, shared-model inspection, worker Python/FFmpeg/DSP resolution, folder opening (`explorer` / `open` / `xdg-open`). |
| `config.py` | Atomic `config.json` and `history.json` persistence (history capped at 50 entries). |
| `theme.tcss` | Textual CSS for the top bar, both layouts, dialogs, browser, and scrollbars. |

**Layouts.** On first launch the app shows a layout picker: `[1] Simple Wizard` or `[2] Pro Dashboard`. The choice is saved to `config.json`; `V` (or Settings) toggles it later. Both views stay mounted in a `ContentSwitcher` and render from one `UiSnapshot`, so switching layouts preserves state.

**Worker resolution.** `resolve_worker_python()` checks, in order: `STEMSTUDIO_PYTHON`, the Windows Desktop app's portable runtime (`%LOCALAPPDATA%\StemStudioAI\python\python.exe`), then the current interpreter if it can import `audio_separator`, `numpy`, and `soundfile`. `find_ffmpeg()` checks `STEMSTUDIO_FFMPEG`, the Desktop app's bundled FFmpeg, then `PATH`. `resolve_dsp_script()` checks `STEMSTUDIO_DSP_SCRIPT`, the bundled copy in the wheel (`stemstudio_tui/_bundled/separate_stems.py`), the repository sibling, the Desktop app resources copy, then the current directory.

**Job lifecycle (TUI).**

1. `Ctrl+R` builds the command with the desktop Low/High flags (`--pre-gain-db -1.0 --stem-label guitar --dereverb --preserve-guitar`, plus `--keep-raw-vocals` when enabled) and starts `ProcessController`.
2. The worker renders into `work/job-<id>/render` (scratch in `work/job-<id>/scratch`); the app polls stdout/stderr/progress events and updates progress, stage, ETA, elapsed time, CPU/RAM meters, and the Pro log.
3. On success, the app parses the JSON report, copies outputs to the configured output folder with collision-safe names, records a History entry, and cleans the workspace when Auto-clean is on.
4. On **Cancel** (or quit), the app signals cancellation, terminates the worker process tree (`taskkill /PID <pid> /T /F` on Windows; `os.killpg`/`psutil` child termination on macOS/Linux), waits for the worker to finish, removes the workspace and any partially copied outputs, keeps the input selected, and resets the main action to **Start Processing** for retry.
5. On failure, the error is shown, outputs and workspace are cleaned, and the file stays selected for retry.

**Shared models.** `inspect_models()` resolves the per-OS models folder (`%LOCALAPPDATA%\StemStudioAI\models`, `~/Library/Application Support/StemStudioAI/models`, or `~/.local/share/StemStudioAI/models`), counts required Low (3) and High (10) model files, and labels the state `✓ Reusing installed models` when the Desktop app is installed, `✓ Reusing existing shared models` when matching files exist, `Custom models folder ...` when `STEMSTUDIO_MODELS_DIR` is set, or `Models download on first run` on a fresh machine. The TUI never copies or deletes model files itself.

## Job lifecycle

### Setup

1. The UI calls `get_environment`.
2. Rust checks the setup marker, portable `python.exe`, `ffmpeg.exe`/`ffprobe.exe`, and Low model files.
3. If not ready, the UI shows the setup screen and calls `setup_environment`.
4. Rust runs `backend/bootstrap.py` as a job and streams progress/log events.
5. The setup marker is written only after imports and FFmpeg verification pass.

**Repair Environment** runs the same idempotent flow. Existing valid files are kept; missing or empty files are downloaded again.

### Separation

1. The UI calls `probe_media(path)`. Rust checks the extension allowlist, reads file metadata, and uses `ffprobe` (with a WAV header fallback) for duration.
2. The UI calls `start_separation(path, mode)`.
3. Rust verifies that the path is absolute, the file is valid, the mode is `low` or `high`, and the environment is ready.
4. Only one active job is allowed. A new job is rejected while another is running.
5. For High, Rust first runs `backend/runtime_bridge.py high-models` to download missing models.
6. Rust creates `work/<job-id>/scratch` and `work/<job-id>/render`.
7. Rust launches `backend/separate_stems.py` with the model directory and the mode-specific arguments.
8. Python emits progress lines; Rust turns them into job/log events for the UI.
9. On success, Rust copies `vocals`, `guitar`, and optional `raw` outputs to the configured output folder using `create_new` collision-safe names.
10. The UI shows the two stem cards and adds a History entry.

### Cancellation

`cancel_job` sets the job's cancellation flag and terminates its process tree. The worker then:

- Removes any copied output files for that job.
- Removes `work/<job-id>`.
- Emits a `cancelled` outcome.
- Leaves the source file card in place.
- Resets the primary action to **Start Processing**.

`cleanup_work_dir` always cleans cancelled or failed jobs, and also cleans successful jobs when **Auto-clean Temp Folder** is enabled.

### Completion and cleanup

- **Success:** files are copied to the output folder. If Auto-clean is on, the job work folder is deleted. The UI shows **New File**.
- **Failure:** no output files are kept, the work folder is removed, the error is shown, and the UI allows a retry.
- **Cancel:** as above; the UI shows **Processing cancelled** and allows a retry.

## Preview and Open Folder

### Preview

`prepare_audio_preview` accepts only an absolute, existing `.wav`. It:

1. Parses the RIFF chunks.
2. Supports PCM 8/16/24/32-bit and IEEE float 32/64-bit, including WAVE_FORMAT_EXTENSIBLE.
3. Builds 56 normalized peak buckets for the waveform.
4. Reads the duration from the WAV header.
5. Grants the asset protocol scope for that exact file.

The UI converts the path to a local asset URL with `convertFileSrc`, shows the peaks, and controls an `<audio>` element. On unmount or file change, it pauses playback and removes the source so file handles are released before overwrite/delete.

### Open Folder

`resolve_open_target` handles three cases:

- An existing file → `OpenTarget::SelectFile`, launched with `explorer.exe /select,"<path>"`.
- An existing directory → `OpenTarget::OpenDir`, launched with `explorer.exe "<path>"`.
- A missing path → walk up to the nearest existing parent and open that directory.

The output-folder button and the Settings models-folder button use the same logic. The implementation never falls back to Documents.

## Persistence

| Data | Location | Notes |
| :-- | :-- | :-- |
| Settings | `%LOCALAPPDATA%\StemStudioAI\settings.json` | Atomic save via a temporary file and rename. |
| Setup marker | `%LOCALAPPDATA%\StemStudioAI\setup_complete.json` | Written only after verification. |
| Portable Python | `%LOCALAPPDATA%\StemStudioAI\python` | Python 3.12.10 embeddable. |
| FFmpeg | `%LOCALAPPDATA%\StemStudioAI\bin` | `ffmpeg.exe` and `ffprobe.exe`. |
| Models | `%LOCALAPPDATA%\StemStudioAI\models` | Low and High model files. |
| Job work folders | `%LOCALAPPDATA%\StemStudioAI\work\<job-id>` | Cleaned on success (if enabled), cancel, or failure. |
| Default outputs | `%USERPROFILE%\Downloads\StemStudioAI` | WAV stems and saved copies. |
| History | WebView `localStorage` key `stemstudio.history.v1` | Up to 50 completed runs; no file deletion. |
| TUI config / history | `%APPDATA%\StemStudioAI\tui\` (Windows), `~/Library/Application Support/StemStudioAI/tui/` (macOS), `${XDG_CONFIG_HOME:-~/.config}/StemStudioAI/tui/` (Linux) | `config.json` and `history.json` (up to 50 runs), separate from desktop `settings.json`. |
| TUI work folders | `%LOCALAPPDATA%\StemStudioAI\tui\work\` (Windows), `~/Library/Caches/StemStudioAI/tui/work/` (macOS), `${XDG_CACHE_HOME:-~/.cache}/StemStudioAI/tui/work/` (Linux) | `job-<id>/scratch` and `job-<id>/render`; cleaned on cancel/failure and after success when Auto-clean is on. |
| TUI shared models | `%LOCALAPPDATA%\StemStudioAI\models\` (Windows, same as desktop); `~/Library/Application Support/StemStudioAI/models/` (macOS); `~/.local/share/StemStudioAI/models/` (Linux) | Reused when present; never overwritten by the installers. |

## Security and integrity

- **Local processing:** audio is passed to a local Python process; no cloud upload path exists.
- **CSP:** the production policy allows only self-hosted UI assets plus local `asset:` media for previews.
- **Asset scope:** preview permission is granted per file, after validating that the file is an existing `.wav`.
- **Process isolation:** Python runs in a Windows Job Object so cancel and app exit can terminate the child tree.
- **TUI process safety:** the worker runs in its own process tree; cancel and quit kill the whole tree and remove temp/partial outputs. Worker commands are passed as argument lists (no shell), and filenames are never interpolated into shell strings.
- **Installer verification:** the updater checks an Ed25519 signature over `latest.json` and then checks the installer's SHA-256 from that signed manifest.
- **TUI installers:** install into an isolated virtual environment, check Python/FFmpeg, and never write to the Desktop models/runtime folders. The shell installer validates OS and architecture before installing.
- **Secret handling:** `*.pem` is ignored by Git; the release workflow reads the private key from a GitHub secret and never writes it to an artifact. See [`SECURITY.md`](../SECURITY.md) for the no-secrets policy and private reporting.
- **DSP integrity:** both CI workflows verify the `backend/separate_stems.py` SHA-256 before building, and the TUI wheel bundles that exact file.

## Build and release flow

### Pull requests and main branch

`.github/workflows/windows-build-check.yml` runs on pushes to `main` and on pull requests:

1. Install Node.js 20.19.0, Python 3.12, Rust, and Inno Setup.
2. `npm ci` and `npm test`.
3. Verify the DSP hash, compile `backend/runtime_bridge.py`, install the TUI test dependencies (`pip install -e ".[dev]"`), and run `python -m pytest tests -q`.
4. `cargo fmt --check`, `cargo check --locked`, `cargo test --locked`.
5. Build the Windows installer and upload it as a workflow artifact.

### Tagged release

`.github/workflows/build-windows.yml` runs for tags matching `v*`:

1. Resolve the version/tag.
2. Verify the DSP hash.
3. Run frontend and Rust tests.
4. Build the Tauri executable and Inno Setup installer.
5. Compute the installer SHA-256, write `latest.json`, sign it with Ed25519, and self-verify the signature.
6. Publish a GitHub Release with exactly three assets:
   - `StemStudioAI-Setup.exe`
   - `latest.json`
   - `latest.json.sig`

The v2.1.0 release assets were verified after publication:

- Installer SHA-256: `5a43ee9015b8e2fe4aa416a50eebe182c19e1560245774358b410b74ec99602c`
- Manifest version: `2.1.0`
- Manifest URL and SHA-256 match the installer
- Signature verifies against the embedded public key

## Design boundaries

- **One window, one job:** the desktop app is a focused single-window tool and the TUI runs one job at a time; neither is a batch queue.
- **Two primary stems:** vocals and guitar/instrumental; raw vocals are an optional extra.
- **Windows desktop, cross-platform TUI:** the desktop installer, Job Object isolation, and Explorer integration target Windows 10/11 x64. The Terminal TUI covers Windows, macOS 12+ (Apple Silicon M1–M4 and Intel), and Linux (x86_64 and arm64) with cross-platform process-tree cleanup and folder opening.
- **Shared DSP:** the desktop app and TUI both shell out to `separate_stems.py`; neither contains a second DSP implementation.
- **No GPU benchmark claim:** GPU acceleration is supported when detected, but only CPU-only timings are published because the test machine had no CUDA GPU. macOS MPS and Linux CUDA are supported through PyTorch when available but are not benchmarked here.
- **DSP is intentionally stable:** UI, TUI, and desktop-shell changes must not silently alter `separate_stems.py`.
