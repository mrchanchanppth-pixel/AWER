# Troubleshooting & Recovery Guide

This guide covers the problems people hit most often with **StemStudio AI v2.2.1 (Windows desktop app)** and **StemStudio AI Terminal 1.0.0 (`stemstudio` TUI on Windows, macOS, and Linux)** and how to recover safely. For a shorter FAQ, see the [README](../README.md#troubleshooting--faq). TUI-specific steps are in [section 11](#11-terminal-tui-windows-macos-linux).

> [!TIP]
> Most desktop problems are fixed by **Settings → Repair Environment**. It re-checks the portable Python runtime, FFmpeg, packages, and Low models, and re-downloads only what is missing or empty. For the TUI, run `stemstudio --check` and re-run the installer.

## Quick checks

| Symptom | First thing to try |
| :-- | :-- |
| "Windows protected your PC" | Confirm the installer came from Releases and its SHA-256 matches; then **More info → Run anyway**. |
| App window is blank or will not open | Install or repair Microsoft Edge WebView2, then restart the app or re-run the installer. |
| Setup stops or loops | Check your internet connection and free disk space, then use **Retry** or **Repair Environment**. |
| "Choose a supported audio or video file." | Convert the file to MP4, MKV, MOV, WAV, MP3, FLAC, or M4A. |
| High mode is very slow | Use Low for drafts. High runs RoFormer models and is CPU-heavy. |
| Process fails after High starts | Download of High models may have been interrupted; check disk space and run High again, or use Repair Environment. |
| Stem preview will not play | The WAV may have been moved or deleted; use Open Folder to locate it or run separation again. |
| Update check fails | Check internet access and try again later, or install the latest `StemStudioAI-Setup.exe` from Releases. |
| `stemstudio: command not found` (TUI) | Open a new terminal after install, or run the installer's launcher path (`~/.local/bin/stemstudio` on macOS/Linux, `%LOCALAPPDATA%\StemStudioAI\tui-venv\Scripts\stemstudio.exe` on Windows). |
| TUI says `NOT READY` | Run `stemstudio --check`; install FFmpeg or re-run `scripts/install.ps1` / `scripts/install.sh`. |

## 1. Install and launch

### Windows SmartScreen says "Windows protected your PC"

StemStudio AI's installer is not signed with a paid commercial code-signing certificate. Windows SmartScreen therefore warns about a new, unsigned installer. This is expected.

1. Download `StemStudioAI-Setup.exe` only from the official Releases page: <https://github.com/mrchanchanppth-pixel/AWER/releases>.
2. Compare the file hash with the SHA-256 in the release notes:

   ```powershell
   Get-FileHash .\StemStudioAI-Setup.exe -Algorithm SHA256
   ```

3. Only if the hash matches, click **More info → Run anyway**.
4. Never disable SmartScreen globally.

If the hash does not match, delete the file and download it again. Do not run it.

### The installer asks for an administrator password

It should not. The installer is per-user (`PrivilegesRequired=lowest`) and installs to:

```text
%LOCALAPPDATA%\Programs\StemStudioAI
```

If Windows asks for admin rights, you may be running an older or modified installer. Download `StemStudioAI-Setup.exe` again from the official Releases page.

### The app opens with a blank window

The window is rendered with Microsoft Edge WebView2.

- The installer tries to install WebView2 silently if it is missing.
- If you still get a blank window, install the **Evergreen WebView2 Runtime** from Microsoft, then restart StemStudio AI.
- Re-running the latest `StemStudioAI-Setup.exe` over your install also repairs WebView2.

If the app shows an **Unexpected UI Error** panel instead of a blank window, click **Copy Error** and include that text when you report the problem.

### A window appears on the wrong screen or looks cut off

The default window size is 1040 × 660 and the minimum is 920 × 580. If your display or scaling is smaller, maximize the window. On a 4K screen with high scaling, set Windows display scaling to 100–125% for this app in **Settings → System → Display**.

## 2. First-run setup

On first launch, the app prepares a portable environment in `%LOCALAPPDATA%\StemStudioAI`:

1. Portable Python 3.12.10.
2. FFmpeg and FFprobe.
3. Pinned Python packages from `backend/requirements.txt`.
4. Low models (about 333.3 MB).
5. A verification step (Python imports and FFmpeg) that writes `setup_complete.json` only when it passes.

### Setup is stuck or slow

- Keep the window open during setup; the first start downloads several files.
- Click **Show Details** to see the current step and percentage.
- Downloads use `.part` files and resume from where they stopped, so a small interruption does not start from zero.
- If a download stalls, close the app and open it again, or click **Retry**.
- Check that the drive containing `%LOCALAPPDATA%` has enough free space (at least 2 GB free for Low-only setup).

If setup keeps failing, use **Repair Environment** from Settings once the app is open, or check the log details first:

1. On the setup screen, click **Show Details**.
2. Click **Copy Log**.
3. Share the copied text in a bug report.

### Antivirus or corporate firewall blocks downloads

Some security tools block executables or model files downloaded from GitHub. If downloads fail:

- Allow `StemStudioAI.exe` and `python.exe` in your security tool.
- Add an exception for `%LOCALAPPDATA%\StemStudioAI`.
- On managed corporate networks, a proxy may be required; configure it at the Windows level.

### Setup fails at "pip install failed for runtime packages"

- Check your internet connection and retry.
- Make sure no other security tool is deleting files under `%LOCALAPPDATA%\StemStudioAI`.
- Run **Repair Environment**; it re-runs the package step.

### Setup fails at "Verifying Python audio imports"

This means the portable Python packages are incomplete. Run **Repair Environment** again. If it still fails:

1. Close the app.
2. Back up your models folder if you have custom models.
3. Delete the `%LOCALAPPDATA%\StemStudioAI\python` folder only, then reopen the app or run **Repair Environment** so the Python runtime is downloaded again.

## 3. Loading files

### "Choose a supported audio or video file."

StemStudio AI accepts exactly these extensions (case-insensitive):

```text
mp4  mkv  mov  wav  mp3  flac  m4a
```

Convert any other format to one of these first. The audio track is extracted and converted to 44.1 kHz stereo WAV before separation.

### Drag-and-drop does nothing

- Make sure you are dragging a file, not a folder or a shortcut.
- Drop the file onto the **Source Track** card on the Studio tab.
- If dragging still fails, click the card and pick the file in the file dialog.

### The `×` button does not clear the file

The `×` button is disabled while a job is preparing or running. Wait for the run to finish or click **Cancel** first.

### File shows 0:00 duration

Some files have no duration metadata, or FFprobe could not read them. The app still tries to process the file. If separation fails, re-encode the file to WAV or MP4 and try again.

## 4. Separation and performance

### High mode is slow

High quality uses RoFormer models and is much heavier than Low. On the 2-core test PC:

- A 6-second MP4 took **49.8 seconds** in Low mode.
- The same clip took **271.7 seconds** in High mode (an earlier dev run took 310.1 seconds).

Tips:

- Use **Low** for drafts and quick tests.
- Use **High** for final exports when you can wait.
- On a laptop, plug in the power adapter and close CPU-heavy apps.
- Auto detects an NVIDIA CUDA GPU when available; **CPU** forces CPU-only mode; **NVIDIA CUDA** is disabled when no NVIDIA GPU is detected.
- Longer tracks take longer. Time scales roughly with audio length.
- On a GPU, batch size is chosen automatically from available VRAM (`1` for under 8 GB, `2` for 8–16 GB, `4` above 16 GB) and the startup log shows `Compute: GPU (batch_size=N)` or `Compute: CPU (batch_size=1)`. If a GPU runs out of memory, the run retries automatically at `batch_size=1`. Advanced users can override it with `--batch-size`.

### High mode uses too much memory on an 8 GB PC

- High quality works best with at least 7.5 GB of usable RAM; the app shows a warning below that.
- On the test PC, High peaked at **1,603.2 MB** Python working set for a 6-second clip. Longer songs can use more.
- Close browsers, games, and virtual machines before a High run.
- If Windows starts paging heavily, click **Cancel** and use **Low**.

### Is the Guitar stem filtered?

No. A gentle zero-phase 80 Hz high-pass is applied only to the final **Vocals** stem to remove mic/desk rumble for cleaner Applio/RVC pitch detection. The **Guitar** stem keeps its full low-end body resonance, knocks, fret squeaks, and slides.

### A run failed — can I retry?

Yes. Failed runs keep the loaded file card and leave **Start Processing** ready. Cancelled runs show **Processing cancelled** and also let you retry immediately.

### What exactly does Cancel clean up?

**Cancel** terminates the Python process tree through a Windows Job Object and then:

- Deletes any partially copied output files from this job.
- Deletes the job's `work\<job-id>` folder.
- Keeps the loaded source card.
- Resets the main button to **Start Processing**.

### I need to keep temporary files after a run

Turn off **Auto-clean Temp Folder** in Settings. With it on, the per-job folder under `%LOCALAPPDATA%\StemStudioAI\work\<job-id>` is removed after success. Cancelled and failed jobs are always cleaned up.

### Output folder errors

**"Choose an absolute output folder."** — use a full path such as `C:\Music\Stems`, not a relative path.

**"Choose a folder outside the application and managed runtime folders."** — the output folder cannot be inside:

- `%LOCALAPPDATA%\Programs\StemStudioAI` (the installed app), or
- `%LOCALAPPDATA%\StemStudioAI` (the managed runtime, models, and work folders).

Pick a separate folder such as `%USERPROFILE%\Downloads\StemStudioAI` or a folder on another drive.

### Why does my output have ` (1)` or ` (2)` in the name?

StemStudio AI never overwrites existing files. If `<source>_vocals.wav` already exists, the new file becomes `<source>_vocals (1).wav`, then ` (2)`, and so on.

### Where did the raw vocals file go?

`<source>_vocals_raw.wav` is created only when **Keep Raw Vocals (pre-DeReverb)** is on in Settings **and** DeReverb was actually applied during the run. It is the vocal stem before reverb removal.

## 5. Preview player, Save, and Open Folder

### A stem preview will not play

- Previews work only for existing `.wav` files.
- If you moved or deleted the WAV outside the app, the preview cannot load it. Click **Open Folder** to see where the file is expected.
- If the file is gone, run the separation again.

### Open Folder opened a parent folder instead of selecting the file

When the exact WAV exists, Explorer opens with the file selected. When the file is missing, the app opens the nearest existing parent folder on purpose. Re-create the file or run separation again to get a new output.

### Save vs Save All to Downloads

- **Save** (download icon on a stem card) copies that one stem to `%USERPROFILE%\Downloads\StemStudioAI` with a collision-safe name.
- **Save All to Downloads** copies every finished stem for the current run, including raw vocals when present.
- The **Open Folder** icon (folder icon) jumps to the stem's actual location; it does not copy anything.

### History entries or buttons

- History keeps the last **50 completed runs** in local WebView storage on this PC. It is not synced anywhere.
- **Remove from history** removes the entry only. The WAV files stay on disk.
- The **Play** button in History expands the preview players for that run.
- Clearing browser/WebView app data or reinstalling Windows can reset History; it does not delete your exported WAV files.

## 6. Models

### Where are the models?

```text
%LOCALAPPDATA%\StemStudioAI\models\
```

Open it from **Settings → Open Models Folder**.

### Low models are missing or corrupt

Use **Settings → Repair Environment**. It checks that each required file exists and is non-empty and downloads missing Low models again.

### High models do not download

High models (about 3.4 GB total, 3,417 MB) are not part of first-run setup. They download automatically on the first **High** run.

- Make sure you have at least 4 GB free on the drive holding `%LOCALAPPDATA%`.
- Keep the app open while High models download; the progress bar shows the current step.
- If the download is interrupted, start High again. Partial downloads use `.part` files and resume when possible.
- A firewall or proxy blocking GitHub or the mirror URLs in `backend/models.json` can prevent the download; allow the app or try another network.

### Safe manual model replacement

1. Close StemStudio AI.
2. Open `%LOCALAPPDATA%\StemStudioAI\models\`.
3. Copy the existing model file **and its `.yaml` config if it has one** to a backup folder outside `models`.
4. Download the replacement from a trusted source.
5. Keep the **exact filename and extension**; do not rename `.ckpt`, `.onnx`, `.pth`, or `.yaml` files.
6. Replace only the intended file(s) and keep paired model/config files together.
7. Check that the replaced file is non-empty.
8. Reopen the app and run a short Low or High test. If it fails, restore the backup.

> [!CAUTION]
> A renamed model, a mismatched `.yaml` config, or an incompatible checkpoint will make separation fail. **Repair Environment** does not overwrite valid non-empty files, so a broken manual replacement must be removed or restored from backup before repair can help.

The helper files `download_checks.json`, `mdx_model_data.json`, and `vr_model_data.json` are written by the audio engine. They can stay in the folder and are not part of the required list.

See the README's [Models Folder & Manual Model Updates](../README.md#models-folder--manual-model-updates) section for the exact filenames in each mode.

## 7. Updates

### "Check for Updates" does nothing or fails

- The check needs internet access to GitHub Releases.
- If it says **"You are up to date (v2.2.1)."**, no newer release is published.
- If the check errors, try again later or download the latest installer manually from Releases and run it over the current install.

### The updater rejects a release

The updater returns errors such as:

- **"Update rejected: Ed25519 signature verification failed."** — the manifest signature does not match the app's embedded public key.
- **"Update rejected: SHA-256 mismatch"** — the downloaded installer does not match the hash in the signed manifest.
- **"Release is missing update assets."** — the release does not include `latest.json` and `latest.json.sig`.

Do not install a file that fails these checks. Report the issue instead, and never disable signature checks.

### Manual update (in-place upgrade)

Download the newest `StemStudioAI-Setup.exe` from <https://github.com/mrchanchanppth-pixel/AWER/releases> and run it. The installer keeps:

- `%LOCALAPPDATA%\StemStudioAI\models\`
- `%LOCALAPPDATA%\StemStudioAI\` (settings, runtime, cache)
- `%USERPROFILE%\Downloads\StemStudioAI\` (exported WAV files)

Your settings in `%LOCALAPPDATA%\StemStudioAI\settings.json` are preserved, and the installer can migrate legacy settings if needed.

## 8. Settings, data locations, and uninstall

### Where is everything stored?

| Item | Location |
| :-- | :-- |
| Installed app | `%LOCALAPPDATA%\Programs\StemStudioAI` |
| Settings | `%LOCALAPPDATA%\StemStudioAI\settings.json` |
| Setup marker | `%LOCALAPPDATA%\StemStudioAI\setup_complete.json` |
| Portable Python | `%LOCALAPPDATA%\StemStudioAI\python` |
| FFmpeg / FFprobe | `%LOCALAPPDATA%\StemStudioAI\bin` |
| Models (Low and High) | `%LOCALAPPDATA%\StemStudioAI\models` |
| Active job temp files | `%LOCALAPPDATA%\StemStudioAI\work\<job-id>` |
| Default output / saved copies | `%USERPROFILE%\Downloads\StemStudioAI` |
| History | WebView local storage on this PC |

### Reset settings to defaults

Close the app, rename or delete `%LOCALAPPDATA%\StemStudioAI\settings.json`, then reopen the app. Defaults are restored: Dark theme, Auto compute device, Auto-clean on, Keep Raw Vocals off, and startup update checks on. Your models and runtime are not touched.

### Uninstall but keep models

Use **Windows Settings → Apps → StemStudio AI → Uninstall**. During uninstall the app asks:

> Delete the downloaded AI models and portable runtime?

Choose **No** to keep `%LOCALAPPDATA%\StemStudioAI` (models, runtime, settings). Your `Downloads\StemStudioAI` exports are always kept.

### Full clean removal

1. Uninstall StemStudio AI and answer **Yes** to also remove models and runtime, **or** manually delete `%LOCALAPPDATA%\StemStudioAI` after uninstalling.
2. Delete `%LOCALAPPDATA%\Programs\StemStudioAI` if it still exists.
3. Delete `%USERPROFILE%\Downloads\StemStudioAI` only if you do not need the exported WAV files.

> [!CAUTION]
> Deleting `%LOCALAPPDATA%\StemStudioAI` removes your models and runtime. The next install will have to download them again.

## 9. Reporting a problem

Good bug reports get fixed faster. Include:

1. **App version** — shown at the bottom of Settings (for example `StemStudio AI · v2.2.1`).
2. **Windows version** and your CPU/GPU/RAM (the Compute Device row in Settings shows a short summary).
3. **Mode** used: Low or High.
4. **What you did** — format of the input file, roughly how long it is, and the steps you took.
5. **The log** — click **Details** (or **Show Details** on setup), then **Copy Log**, and paste the text.
6. **The exact error message** shown in the app.

For the **Terminal TUI**, include the TUI version (`stemstudio --version`), your OS/architecture (for example macOS 14 Apple Silicon or Ubuntu 24.04 x86_64), the mode, and the full output of `stemstudio --check` plus any error shown in the Output & Log panel. Remove personal paths before posting.

> [!WARNING]
> Logs can contain full file paths and your Windows user name. Remove anything personal before posting publicly. Never post model files, `settings.json` containing private paths, or any signing keys or tokens.

Open an issue here: <https://github.com/mrchanchanppth-pixel/AWER/issues>

## 10. Beginner FAQ

### Do I need a GPU?
No. CPU-only works. An NVIDIA CUDA GPU speeds up High runs when detected and selected.

### Do I need internet to separate songs?
No, once the runtime and the models you use are installed. Internet is needed for first setup, the first High run (model download), and update checks.

### Are my songs uploaded anywhere?
No. Audio is processed by a local Python process on your PC. There is no cloud upload path.

### Which mode should I pick?
Start with **Low**. It is much faster. Choose **High** for final exports and when you want cleaner guitar bleed removal and can wait.

### Why is High called "bleedless"?
High uses direct Studio Max RoFormer ensembles: Revive V2 + Kim FT2 Bleedless for vocals and Fv7z Gabox + Instrumental Resurrection for guitar, with vocal-only DeReverb. Phase subtraction is only an emergency fallback if both direct instrumental models fail to load.

### Can I batch-process a folder?
No. StemStudio AI processes one file at a time. This keeps memory use predictable and Cancel simple.

### Where do I find the output files?
By default in `%USERPROFILE%\Downloads\StemStudioAI`, unless you changed **Output Folder** in Settings. Use the folder icon on a stem card or **History → Open Folder** to jump to the exact file.

### Does the app sign me in or collect telemetry?
No. There is no account and no telemetry.

### Can I use the code in my own project?
Yes — StemStudio AI is free and open-source software under the **GNU General Public License v3.0 or later** (`GPL-3.0-or-later`). See [`LICENSE`](../LICENSE). You may reuse, modify, and redistribute it, but derivative works and redistributions must stay open source under the same license and keep credit to `mrchanchanppth-pixel` / StemStudio AI. The software comes with no warranty.

## 11. Terminal TUI (Windows, macOS, Linux)

### `stemstudio` is not recognized / command not found

- **Windows:** the installer adds `%LOCALAPPDATA%\StemStudioAI\tui-venv\Scripts` to your user `PATH`. Open a **new** PowerShell or CMD window, then run `stemstudio`. If you used `-NoPathUpdate` (or PATH was locked down), run the launcher directly:
  ```powershell
  & "$env:LOCALAPPDATA\StemStudioAI\tui-venv\Scripts\stemstudio.exe"
  ```
- **macOS / Linux:** the shell installer links `~/.local/bin/stemstudio`. If that folder is not on your `PATH`, add the line printed by the installer to `~/.zshrc` (macOS) or `~/.bashrc` (Linux):
  ```bash
  export PATH="$HOME/.local/bin:$PATH"
  ```
  Then open a new terminal or `source` the profile file. You can always run the launcher directly: `~/Library/Application Support/StemStudioAI/tui-venv/bin/stemstudio` (macOS) or `~/.local/share/StemStudioAI/tui-venv/bin/stemstudio` (Linux).

### The installer stops on Python or FFmpeg

- **Python 3.10+** is required (3.12 recommended). On Debian/Ubuntu also install `python3-venv`:
  ```bash
  sudo apt install python3 python3-venv ffmpeg
  ```
- **FFmpeg:** Windows `winget install --id Gyan.FFmpeg -e`; macOS `brew install ffmpeg`; Fedora `sudo dnf install ffmpeg`; Arch `sudo pacman -S ffmpeg`.
- You can inspect what the installer would do without making changes: `scripts\install.ps1 -DryRun` (Windows) or `bash scripts/install.sh --dry-run` (macOS/Linux).
- If you want to install Python/FFmpeg later, pass `-SkipFFmpegCheck` (Windows) or `--skip-ffmpeg-check` (macOS/Linux) — the TUI will start, but separation needs FFmpeg.

### `stemstudio --check` says NOT FOUND / NOT READY

Run `stemstudio --check`. It prints the active platform, config folder, models folder, models status, worker Python, FFmpeg, and DSP script. A worker is required to run a separation; if it says `NOT FOUND`:

- On **Windows**, re-run `scripts/install.ps1` from the repository (or the one-line install) so the Desktop runtime or worker packages are installed.
- On **macOS / Linux**, make sure worker dependencies are installed in the TUI venv:
  ```bash
  "<tui-venv>/bin/python" -m pip install "audio-separator[cpu]==0.49.2" "audioread==3.1.0" "numpy>=2.0" "soundfile>=0.12"
  ```
  where `<tui-venv>` is `~/Library/Application Support/StemStudioAI/tui-venv` (macOS) or `~/.local/share/StemStudioAI/tui-venv` (Linux).
- If you set environment overrides (`STEMSTUDIO_PYTHON`, `STEMSTUDIO_FFMPEG`, `STEMSTUDIO_DSP_SCRIPT`, `STEMSTUDIO_MODELS_DIR`, `STEMSTUDIO_CONFIG_DIR`, `STEMSTUDIO_WORK_DIR`), unset the broken one or point it at a valid path.

### Where does the TUI keep models, config, history, and outputs?

| Item | Windows | macOS | Linux |
| :-- | :-- | :-- | :-- |
| Shared models | `%LOCALAPPDATA%\StemStudioAI\models\` | `~/Library/Application Support/StemStudioAI/models/` | `~/.local/share/StemStudioAI/models/` |
| TUI config + history | `%APPDATA%\StemStudioAI\tui\` | `~/Library/Application Support/StemStudioAI/tui/` | `${XDG_CONFIG_HOME:-~/.config}/StemStudioAI/tui/` |
| TUI temp work | `%LOCALAPPDATA%\StemStudioAI\tui\work\` | `~/Library/Caches/StemStudioAI/tui/work/` | `${XDG_CACHE_HOME:-~/.cache}/StemStudioAI/tui/work/` |
| Default outputs | `%USERPROFILE%\Downloads\StemStudioAI` | `~/Downloads/StemStudioAI` | `~/Downloads/StemStudioAI` |

- `Models download on first run` is normal on a fresh machine. The Low models download first (~333.3 MB); the High models (~3.4 GB) download on the first High run.
- If the Windows Desktop app is installed, the TUI shows `✓ Reusing installed models`, reads the same models folder, and reuses the Desktop runtime. Installing or updating the TUI never deletes those models.
- To reset TUI settings, close the TUI and delete `config.json` in the TUI config folder. Your models, history, and outputs are separate.

### Cancel and retry in the TUI

Press **`Ctrl+R`** (or click **Cancel**) while a job is running. The TUI kills the worker process tree, removes the job's temp folder and any partially copied outputs, keeps your file selected, and shows **Processing cancelled**. The main button returns to **Start Processing** so you can retry right away, or switch Low/High first.

If you quit while a job is running (`Q` or `Ctrl+Q`), the TUI also cancels the worker and cleans its temporary files.

### TUI looks cramped, has no colors, or keys do not respond

- Resize the terminal to at least **100 × 30** cells (120 × 36 is recommended). Very small terminals hide part of the panels.
- Use a modern terminal with 256-color or truecolor support (Windows Terminal, iTerm2, macOS Terminal, GNOME Terminal, Konsole, Kitty, Alacritty, VS Code terminal).
- If colors are missing, check whether `NO_COLOR=1` is set in your shell environment; the TUI respects it.
- In the Pro Dashboard's Files panel, use `↑`/`↓` and `Enter` to open folders/files, `Backspace` to go up, or type a path in the path box and press `Enter`. Press `B` from either layout to open the full file browser. `Esc` closes dialogs.

### macOS and Linux notes

- **Apple Silicon (M1–M4, arm64):** installs use native arm64 wheels. PyTorch MPS acceleration is used when available; CPU always works.
- **Intel Macs (x86_64):** supported from macOS 12+, but High runs are much slower on CPU.
- **Linux CUDA:** the default installer uses a CPU-friendly setup. To try an NVIDIA GPU, install a CUDA-enabled PyTorch wheel inside the TUI virtual environment using the official PyTorch selector for your driver version, then restart `stemstudio`. CUDA is optional; CPU always works.
- If launching the TUI fails with a missing terminal/raw-mode error, run it directly in an interactive terminal (not in a non-interactive script or CI log).

### TUI reports a missing or broken DSP script

The wheel bundles `separate_stems.py` at `stemstudio_tui/_bundled/separate_stems.py`. Its SHA-256 should always be `4191C20E6A266A5FB6FEB9517DA109F3DBB25890C291D1C98537F5AC8C86A2BA`:

```powershell
Get-FileHash .\backend\separate_stems.py -Algorithm SHA256   # Windows
```

```bash
sha256sum backend/separate_stems.py                          # macOS / Linux
```

If the file is missing from a source install, reinstall from a fresh clone. Do not edit the DSP file to work around environment problems; run `stemstudio --check` instead.
