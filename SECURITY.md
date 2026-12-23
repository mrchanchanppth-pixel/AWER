# Security Policy

StemStudio AI runs locally on your computer. Audio and video files are **not uploaded** to any server; the only network traffic comes from dependency/model downloads during setup, the one-time model download, and release update checks.

## Supported versions

| Component | Version | Supported |
| :-- | :-- | :-- |
| StemStudio AI Desktop (Windows) | `v2.1.0` | Yes |
| StemStudio AI Terminal (TUI, `stemstudio-tui`) | `1.0.0` | Yes |
| Older releases | `< v2.1.0` | No — please update |

## Reporting a vulnerability (privately)

**Do not open a public GitHub issue for security problems.** Public issues can expose users before a fix is ready.

1. Go to the repository's **Security** tab: <https://github.com/mrchanchanppth-pixel/AWER/security>
2. Click **Report a vulnerability** (GitHub Private Vulnerability Reporting) and describe:
   - the affected version (Desktop or TUI) and your operating system,
   - clear steps to reproduce or proof-of-concept details,
   - the impact you believe it has,
   - any suggested fix (optional).
3. If private reporting is unavailable on your account, open a minimal public issue that only asks the maintainer for a private contact channel. Do **not** include exploit details in it.

You can expect an acknowledgement within a few days. Please allow time for a fix and a coordinated release before any public disclosure.

### In scope

- The desktop application (`src-tauri/`, `app.py`, `separate_stems.py`, updater and installer code)
- The terminal TUI (`stemstudio_tui/`, `pyproject.toml`, `scripts/install.ps1`, `scripts/install.sh`)
- Release / update signature verification and checksum handling
- Command or path injection through file names, paths, or model folder locations

### Out of scope

- Issues that require an already compromised machine or local administrator access
- Vulnerabilities in third-party dependencies that are already fixed upstream (report them upstream, or tell us if our pinned version is affected)
- Audio quality or model accuracy complaints (use normal issues for those)

## Verifying downloads (SHA-256)

Every release lists a **SHA-256** checksum for its installer / package assets in the release notes. Verify the file before you run it.

### Windows (PowerShell)

```powershell
Get-FileHash .\StemStudioAI-Setup.exe -Algorithm SHA256 | Format-List
```

The `Hash` value must match the SHA-256 published on the release page (letter case does not matter).

### macOS (Terminal)

```bash
shasum -a 256 ./StemStudioAI-Setup-*.pkg
```

### Linux (Terminal)

```bash
sha256sum ./StemStudioAI-Setup-*.AppImage
```

### What to check

- Only download from the official Releases page: <https://github.com/mrchanchanppth-pixel/AWER/releases>
- If the checksum does not match, **do not run the file**. Delete it and download again from the official page.
- Desktop updates are signed (Ed25519 manifest) and the app checks the SHA-256 before launching an installer. For manual downloads, always compare the hash yourself.
- For the TUI, the Python package is installed from source or a wheel you built yourself. You can inspect the bundled DSP hash with the command below; the value must stay `9BA519C7A598AE8A9F47831087C138D1F266CE591D6DFD388C9D6BB67D5E9D1E`:

```powershell
Get-FileHash .\separate_stems.py -Algorithm SHA256
```

```bash
sha256sum separate_stems.py
```

## No-secrets policy

This repository is public and must never contain credentials. Please follow these rules when contributing or pasting logs into issues:

- **Never commit** private keys (`*.pem`), signing keys, API tokens, passwords, `.env` files, `settings.json`, or personal `config.json` / `history.json` files. They are ignored by `.gitignore` — keep it that way.
- **Never paste** tokens, keys, or passwords into issues, pull requests, screenshots, or chat logs. Redact local paths and user names if you prefer, but always redact secrets.
- The TUI stores only UI preferences (`config.json`) and the last 50 runs (`history.json`) in the per-user config folder. It does not store credentials.
- The TUI passes `STEMSTUDIO_PYTHON`, `STEMSTUDIO_FFMPEG`, `STEMSTUDIO_DSP_SCRIPT`, `STEMSTUDIO_MODELS_DIR`, `STEMSTUDIO_CONFIG_DIR`, and `STEMSTUDIO_WORK_DIR` as optional environment overrides. Treat environment variables as local configuration, never as a place to store secrets.
- Installers only install Python packages and check for Python/FFmpeg; they never print, copy, or transmit keys or tokens.
- **If you accidentally expose a secret**, revoke/rotate it immediately, then tell the maintainer privately so the history can be cleaned up. Consider the exposed value compromised even if the commit is later deleted.

## Safe installation

- `scripts/install.ps1` and `scripts/install.sh` install the TUI into an isolated virtual environment and never touch the Desktop app's models folder (`%LOCALAPPDATA%\StemStudioAI\models` on Windows, `~/Library/Application Support/StemStudioAI/models` on macOS, `~/.local/share/StemStudioAI/models` on Linux).
- Review the scripts before running them, and only run copies from this repository.
- On Windows, the TUI reuses the Desktop app's portable Python runtime and FFmpeg when they are installed, so no duplicate downloads are needed.
