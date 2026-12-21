# StemStudio AI

Clean, responsive Windows desktop application for 2-stem vocal & acoustic guitar separation (Python 3.12 + CustomTkinter), featuring an isolated first-run portable runtime bootstrapper, Ed25519-signed auto-updates, and automated GitHub Actions builds.

- **Quality Modes**: `Low` (default CPU-friendly MDX-Net ensemble + VR DeReverb) and `High` (Studio Max RoFormer pipeline).
- **Theme**: Deep Crimson matte palette (`#1C090C` / `#2A0D12` / `#3B1218` / `#5C1C26` / `#991B2D`) with **Blue ON (`#2563EB`) / Green OFF (`#16A34A`)** toggle switches.
- **Storage Separation**:
  - Runtime, Python 3.12.10, FFmpeg, and AI models: `%LOCALAPPDATA%\StemStudioAI\`
  - Default exported `.wav` stems: `%USERPROFILE%\Downloads\StemStudioAI\`

## Local Development

```powershell
# Run desktop app (uses .venv fallback in dev; portable runtime preferred when installed)
.\.venv\Scripts\python.exe app.py

# Preview First-Run Setup screen
.\.venv\Scripts\python.exe app.py --setup

# Inspect bootstrapper plan without downloading
.\.venv\Scripts\python.exe bootstrap.py --dry-run
```

## Release & Auto-Update Setup (One-Time)

1. **Generate Ed25519 signing keys** (run once locally):
   ```powershell
   .\.venv\Scripts\python.exe generate_signing_keys.py
   ```
   - This creates `update_signing_private.pem` (**NEVER commit it**; `*.pem` is in `.gitignore`).
   - Verify `ED25519_PUBLIC_KEY_B64` in `updater.py` matches the printed Base64 public key.

2. **Add the private key to GitHub Secrets**:
   - Copy the key contents to clipboard:
     ```powershell
     Get-Content update_signing_private.pem -Raw | Set-Clipboard
     ```
   - In GitHub (`https://github.com/mrchanchanppth-pixel/AWER`):
     **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `UPDATE_SIGNING_PRIVATE_KEY`
   - Value: paste the full contents of `update_signing_private.pem`.

3. **Push code to `main`**:
   ```powershell
   git init
   git remote add origin https://github.com/mrchanchanppth-pixel/AWER.git
   git add .
   git commit -m "Initial StemStudio AI v1.0.0"
   git push -u origin main
   ```

4. **Publish a release via tag**:
   ```powershell
   git tag v1.0.0
   git push origin v1.0.0
   ```
   GitHub Actions (`.github/workflows/build-windows.yml`) automatically:
   - Builds the lightweight PyInstaller `--onedir` bundle (`dist\StemStudioAI\`).
   - Compiles the Inno Setup installer (`dist_installer\StemStudioAI-Setup.exe`).
   - Computes SHA-256, writes `latest.json`, signs it into `latest.json.sig` with `UPDATE_SIGNING_PRIVATE_KEY`.
   - Publishes all three assets to the GitHub Release for `v1.0.0`.
