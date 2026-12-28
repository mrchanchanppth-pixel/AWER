# Changelog

All notable changes to StemStudio AI are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/). The Windows desktop app is **v2.2.1**; the cross-platform Terminal TUI is versioned separately as **stemstudio-tui 1.0.0**.

## [2.2.1] - 2026-12-28

### Added

- **Auto batch size by GPU VRAM** — `backend/separate_stems.py` selects `batch_size=1` on CPU or under 8 GB VRAM, `2` for 8–16 GB VRAM, and `4` above 16 GB VRAM, and passes it to `mdx_params` / `mdxc_params`. `--batch-size` overrides the automatic choice, and a GPU out-of-memory error with `batch_size > 1` retries automatically at `batch_size=1`. One `Compute: GPU (batch_size=N)` or `Compute: CPU (batch_size=1)` line is printed at startup.
- **Vocal-only 80 Hz high-pass** — a gentle zero-phase 2nd-order Butterworth high-pass at 80 Hz cleans sub-80 Hz mic/desk rumble from the final Vocals stem only for Applio/RVC pitch detection. The Guitar/Instrumental stem is never filtered.

### Changed

- **Cleaner filenames** — `sanitize_stem_name()` uses a readable `stem_<8-char-hash>` fallback when the source name is empty, repetitive/collapsed, or non-ASCII instead of producing fragments like `mmmmmmmmmm_vocals.wav`; normal English filenames are unchanged.
- **Quieter logs** — the repeated harmless `Using soundfile for writing.` warning from audio-separator is suppressed for this pipeline while real warnings and errors stay visible.
- Bumped the app version to **2.2.1** and refreshed the CI-protected `separate_stems.py` SHA-256.

### Unchanged

- Low/High models, `--overlap 8`, `min_fft`, `uvr_max_spec`, full-precision (fp32) audio math, and the `audio-separator==0.49.2` / `audioread==3.1.0` pins are unchanged. Low and High remain the only quality modes.

## [2.2.0] - 2026-12-28

### Changed

- **Studio Max High mode** — direct RoFormer ensembles replace phase subtraction: vocals from `bs_roformer_vocals_revive_v2_unwa.ckpt` + `mel_band_roformer_kim_ft2_bleedless_unwa.ckpt` (min-FFT, graceful fallback to the primary), guitar/instrumental from `mel_band_roformer_instrumental_fv7z_gabox.ckpt` + `bs_roformer_instrumental_resurrection_unwa.ckpt` (max-spec; `orig_pre - raw_vocals` only if both direct models fail), and vocals-only DeReverb via `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt`.
- **Low mode** — replaced `UVR-MDX-NET-Inst_HQ_3.onnx` with `UVR-MDX-NET-Inst_HQ_4.onnx`; kept the `UVR-MDX-NET-Voc_FT.onnx` 50/50 vocal ensemble and vocals-only `UVR-DeEcho-DeReverb.pth`.
- **High overlap 8** — raised `--overlap` from 4 to 8 across the DSP CLI, Tauri desktop app, Terminal TUI, and Colab/Codespaces worker flags.
- **audio-separator 0.49.2** — pinned in `requirements.txt`, `pyproject.toml`, `scripts/install.sh`, `scripts/install.ps1`, and `colab/StemStudioAI_Colab.ipynb`; `audioread==3.1.0` stays pinned and unused legacy packages (`customtkinter`, `pillow`, `tkinterdnd2`, `sounddevice`) were removed from `requirements.txt`.
- **Models manifest** — `models.json` and TUI model checks now list the 3 Low files (about 333.3 MB) and 10 High files (5 checkpoints + 5 YAML configs, about 3417.0 MB); cached files are reused and only missing files download.
- Bumped the app version to **2.2.0** and refreshed the CI-protected `separate_stems.py` SHA-256.

## [Terminal TUI 1.0.0] - 2026-12-23

### Added

- **Cross-platform Terminal TUI (`stemstudio_tui/`, package `stemstudio-tui`, entry point `stemstudio`)** built with Python **Textual** on Windows, macOS 12+, and Linux. It wraps the unchanged `separate_stems.py` DSP script through a background `ProcessController`.
- **First-launch layout picker** — `[1] Simple Wizard` (3-step File / Quality / Output + Start Processing) or `[2] Pro Dashboard` (4-panel Files browser, Process & Progress, live CPU/RAM via `psutil`, Output & Log). The choice is saved, and `V` (or Settings) switches layouts at any time.
- **Shared models with zero duplicate downloads** — Windows reuses `%LOCALAPPDATA%\StemStudioAI\models\` and shows `✓ Reusing installed models` when the Desktop app is installed; macOS uses `~/Library/Application Support/StemStudioAI/models/`; Linux uses `~/.local/share/StemStudioAI/models/`. Default output is `~/Downloads/StemStudioAI`.
- **TUI features** — interactive terminal file browser for `.wav`, `.mp3`, `.mp4`, `.mkv`, `.mov`, `.flac`, `.m4a`; Low (MDX) | High (RoFormer) toggle locked while running; real-time progress bar, stage, ETA, and elapsed time; **Cancel → Start Processing** retry that kills the worker process tree and cleans temp/partial files; **History** (up to 50 runs); and **Settings** (default layout, output folder, auto-clean temp, keep raw vocals, open models folder).
- **One-line installers** — `scripts/install.ps1` for Windows PowerShell/CMD (checks Python 3.10+ and FFmpeg, isolated venv, reuses the Desktop portable runtime/FFmpeg/models without overwriting them, adds `stemstudio` to PATH) and `scripts/install.sh` for macOS/Linux (detects Apple Silicon arm64 vs Intel x86_64 and Linux x86_64/arm64, checks Python 3.10+ and FFmpeg, installs in an isolated venv, links `~/.local/bin/stemstudio`).
- **TUI pytest suite (`tests/`)** — cross-platform path/OS detection and model-sharing helpers, config/history persistence, worker command flags and progress/report parsing, collision-safe output copying, process-tree cancellation, both TUI layouts, shared-model labels, and Cancel → Retry using `tests/fake_dsp.py`.
- **`LICENSE`** — GNU GPL v3.0 (or later) with credit to `mrchanchanppth-pixel` / StemStudio AI; derivatives must remain open source under the same license and keep credit.
- **`SECURITY.md`** — SHA-256 verification steps (Windows/macOS/Linux), private vulnerability reporting through GitHub Security Advisories, and a no-secrets policy.

### Changed

- Rewrote the README with an **OS Compatibility & Hardware Requirements** table (Windows desktop + TUI, macOS 12+ M1–M4 and Intel CPU/MPS, Linux x86_64/arm64 CPU/CUDA, RAM 8 GB minimum / 16 GB recommended, GPU, disk space), a **Terminal TUI** install/usage section with real screenshots (`docs/screenshots/tui-wizard.png`, `docs/screenshots/tui-pro.png`), and License & Security links.
- Extended `docs/ARCHITECTURE.md` and `docs/TROUBLESHOOTING.md` with the TUI architecture, persistence, cancel behavior, and a TUI troubleshooting section.
- Added the TUI pytest run to `.github/workflows/windows-build-check.yml`, which keeps the existing desktop build checks unchanged.
- `separate_stems.py` is unchanged (SHA-256 `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`) and is bundled into the TUI wheel from that exact file.

## [2.1.0] - 2026-12-22

### Added

- **Concept 1 split Studio layout** — a two-column workspace (source on the left, output stems on the right) with a zero-scroll default window of 1040 × 660 and a minimum of 920 × 580.
- **Inline audio preview player** on the Vocals and Guitar cards: real waveform from WAV peaks, play/pause, scrubber, and `current / total` timestamps.
- **History tab** — the last 50 completed runs stored locally in this WebView (`localStorage` key `stemstudio.history.v1`), with Play, Open Folder, Save, and Remove actions. Removing an entry never deletes files.
- **Save All to Downloads** button, plus per-stem **Save** and **Open Folder** buttons.
- **Appearance setting** — Dark, System (follows Windows), and Light themes.
- **Settings panel** — Output Folder (with Browse...), Compute Device (Auto / CPU / NVIDIA CUDA), Auto-clean Temp Folder, Keep Raw Vocals (pre-DeReverb), Check for Updates on Startup, Repair Environment, Open Models Folder, and Check for Updates.
- **Raw vocals export** — optional `<source>_vocals_raw.wav` saved before DeReverb when DeReverb was applied.

### Changed

- Raised the Tauri app version to 2.1.0 and refreshed app icons.
- Tightened the Content Security Policy and asset protocol scope so preview files are granted per exact `.wav` path.
- Settings are stored atomically in `%LOCALAPPDATA%\StemStudioAI\settings.json`.
- Reorganized `src/App.tsx` and `src/styles.css` for the new split layout, with new `src/player.tsx` and `src/history.ts` modules.
- Expanded frontend tests for History, player, Cancel, and Settings behavior.

### Fixed

- **Open Folder** now opens Explorer with the exact WAV selected (`explorer.exe /select,"<path>"`). If the file is missing, it opens the nearest existing parent folder instead of Documents.
- **Cancel** now stops the whole Python process tree, removes partially copied outputs and the job work folder, keeps the loaded file card, and resets the main button to Start Processing so you can retry immediately.
- **Audio preview** releases the `<audio>` source and file handles before a stem is overwritten or deleted, and rejects previews for anything that is not an existing RIFF WAV file.
- The WAV preview parser supports PCM 8/16/24/32-bit and IEEE float 32/64-bit, including `WAVE_FORMAT_EXTENSIBLE`.
- **New File** is shown only after a run reaches 100%.

### Documentation

- Rewrote `README.md` with real v2.1.0 screenshots, numbered callout legends, Low vs High data, settings reference, model file reference, troubleshooting, and a Mermaid architecture diagram.
- Added `docs/ARCHITECTURE.md`, `docs/TROUBLESHOOTING.md`, and five captures in `docs/screenshots/`.

## [2.0.0] - 2026-12-21

### Added

- **Tauri v2 desktop shell** — the desktop app was rebuilt with a React 19 + TypeScript + Vite UI and a Rust backend, replacing the Python CustomTkinter interface.
- **Rust backend modules**: `main.rs` (commands, job state, media probing, WAV preview parsing, Explorer integration), `process.rs` (child process management), `settings.rs` (validation and atomic save), and `updater.rs` (signed updates).
- **Windows Job Object isolation** — the Python DSP child process is attached to a Job Object with kill-on-close so Cancel and app exit terminate the full process tree.
- **Signed auto-updater** — downloads `latest.json` and `latest.json.sig`, verifies the Ed25519 signature with an embedded public key, checks the installer SHA-256 from the signed manifest, and then launches the installer.
- **Per-user Inno Setup installer** with a silent WebView2 bootstrap, legacy settings migration, and an uninstall prompt that can keep models and runtime.
- **Windows build check workflow** (`.github/workflows/windows-build-check.yml`) for pull requests and `main`.
- **Runtime adapter** (`runtime_bridge.py`) for hardware detection and High-model downloads with progress.
- **First-run setup screen** inside the desktop app, reusing `bootstrap.py` for the portable runtime and Low models.

### Changed

- Portable runtime, models, and settings now live under `%LOCALAPPDATA%\StemStudioAI`; install files live under `%LOCALAPPDATA%\Programs\StemStudioAI`.
- Release workflow publishes exactly three assets: `StemStudioAI-Setup.exe`, `latest.json`, and `latest.json.sig`.
- The release installer is built from the Tauri executable via `scripts/build-windows.ps1`; the installer must stay under 100 MB.
- DSP file `separate_stems.py` remains unchanged and is verified by SHA-256 in CI.

### Fixed

- Fixed the blank-screen crash when Windows paths or arguments were not valid UTF-8 (`OsStr` handling).
- Applied the audit fixes that shipped with the Tauri migration.
- Startup update checks and manual update checks now verify signatures and hashes before running anything.

## [1.0.0] - 2026-12-21

### Added

- Initial public release of StemStudio AI for Windows.
- Python 3.12 + CustomTkinter desktop app with a deep crimson theme.
- Two-stem vocal and acoustic guitar separation with two quality modes:
  - **Low** — CPU-friendly MDX-Net ensemble (dual ONNX models) plus VR DeReverb.
  - **High** — bleedless RoFormer pipeline (BS-RoFormer, Mel-Band RoFormer, bleed suppressor, DeReverb RoFormer).
- First-run portable runtime bootstrapper (`bootstrap.py`) that downloads Python 3.12.10, FFmpeg/FFprobe, pinned Python packages, and Low models into `%LOCALAPPDATA%\StemStudioAI`.
- Ed25519-signed auto-update support and `generate_signing_keys.py` for key generation.
- PyInstaller `--onedir` packaging, per-user Inno Setup installer, and a tag-driven GitHub Actions release workflow that publishes the installer, `latest.json`, and `latest.json.sig`.

[Terminal TUI 1.0.0]: https://github.com/mrchanchanppth-pixel/AWER/tree/main/stemstudio_tui
[2.2.1]: https://github.com/mrchanchanppth-pixel/AWER/compare/v2.2.0...v2.2.1
[2.2.0]: https://github.com/mrchanchanppth-pixel/AWER/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/mrchanchanppth-pixel/AWER/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/mrchanchanppth-pixel/AWER/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/mrchanchanppth-pixel/AWER/tree/v1.0.0
