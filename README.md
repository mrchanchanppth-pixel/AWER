# StemStudio AI

Windows desktop application for separating vocals and guitar from audio and video. Version 2 uses Tauri v2, Rust, React, TypeScript, and Tailwind CSS.

## Desktop behavior

- Choose or drop an MP4, MKV, MOV, WAV, MP3, FLAC, or M4A file.
- Low uses the existing MDX ensemble. High uses the existing RoFormer pipeline and downloads its models when first requested.
- Setup installs the portable Python 3.12 runtime, FFmpeg, Python packages, and Low models under `%LOCALAPPDATA%\StemStudioAI`.
- Finished WAVs default to `%USERPROFILE%\Downloads\StemStudioAI`. Existing files are kept when names collide.
- Settings include appearance, output folder, compute preference, temporary file cleanup, and raw vocals.

The Python DSP and bootstrap scripts remain the source of the separation and setup behavior. The desktop adapter is in `runtime_bridge.py`. The original CustomTkinter files remain available for historical reference.

## Windows development

Install Node.js 20.19 or newer, Rust stable with the Windows C++ build tools, WebView2, Python 3.12, and Inno Setup 6.5 or newer.

```powershell
npm ci
npm test
npm run build
cargo check --locked --manifest-path src-tauri/Cargo.toml
cargo test --locked --manifest-path src-tauri/Cargo.toml
npm run tauri dev
```

Regenerate the checked-in icon assets after editing `assets/logo.svg` with `npm run icons`.

## Windows installer

```powershell
./scripts/build-windows.ps1
```

The script builds the Tauri executable and compiles the per-user Inno Setup installer into `dist_installer\StemStudioAI-Setup.exe`. It includes a small WebView2 bootstrapper for machines without the runtime. Audio models and Python packages are downloaded during setup and are excluded from the installer.

The Windows desktop build check runs on pull requests and pushes to `main`. The existing release workflow is for the legacy application and is outside the desktop build check. Signed updating and release publication remain unimplemented for v2.
