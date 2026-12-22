# Changelog

All notable changes to StemStudio AI are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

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

[2.1.0]: https://github.com/mrchanchanppth-pixel/AWER/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/mrchanchanppth-pixel/AWER/compare/v1.0.0...v2.0.0
[1.0.0]: https://github.com/mrchanchanppth-pixel/AWER/tree/v1.0.0
