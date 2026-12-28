"""Interactive TUI tests using Textual's headless Pilot and tests/fake_dsp.py."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import psutil
from textual.widgets import Button, ContentSwitcher, Input, OptionList, Static

from stemstudio_tui.app import StemStudioApp
from stemstudio_tui.browser import FileBrowser, FileBrowserScreen
from stemstudio_tui.config import load_config, load_history
from stemstudio_tui.paths import HIGH_MODEL_FILES, LOW_MODEL_FILES, ModelStatus, inspect_models, SUPPORTED_EXTENSIONS
from stemstudio_tui.screens import FirstLaunchScreen, HelpScreen, HistoryScreen, SettingsScreen
from stemstudio_tui.views import ProView, WizardView


def write_config(tmp_path: Path, **overrides) -> Path:
    cfg = {
        "layout": "wizard",
        "mode": "low",
        "output_dir": str(tmp_path / "out"),
        "auto_clean_temp": True,
        "keep_raw_vocals": False,
        "last_dir": "",
    }
    cfg.update(overrides)
    path = tmp_path / "config" / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def make_wav(tmp_path: Path, name: str = "song.wav", size: int = 4096) -> Path:
    path = tmp_path / name
    path.write_bytes(b"RIFF" + b"\0" * size)
    return path


def make_app(tmp_path: Path, **kwargs) -> StemStudioApp:
    return StemStudioApp(
        config_path=kwargs.pop("config_path", tmp_path / "config" / "config.json"),
        history_path=kwargs.pop("history_path", tmp_path / "config" / "history.json"),
        work_root=kwargs.pop("work_root", tmp_path / "work"),
        **kwargs,
    )


async def wait_until(pilot, predicate, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await pilot.pause(0.05)
    return bool(predicate())


def _work_jobs(tmp_path: Path) -> list[Path]:
    work = tmp_path / "work"
    if not work.exists():
        return []
    return [p for p in work.iterdir() if p.name.startswith("job-")]


# ------------------------------------------------------------------ first launch & layouts


def test_first_launch_picker_choose_wizard_and_toggle_layout(app_env):
    tmp_path = app_env
    cfg_path = tmp_path / "config" / "config.json"
    hist_path = tmp_path / "config" / "history.json"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path, history_path=hist_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert isinstance(app.screen, FirstLaunchScreen)
            assert not cfg_path.exists()
            await pilot.press("1")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, FirstLaunchScreen))
            await pilot.pause()
            assert app.layout == "wizard"
            assert load_config(cfg_path).layout == "wizard"
            switcher = app.query_one("#layout-switcher", ContentSwitcher)
            assert switcher.current == "wizard-view"
            assert app.query_one("#tab-wizard", Button).has_class("-active")

            await pilot.press("v")
            await pilot.pause()
            await pilot.pause()
            assert app.layout == "pro"
            assert switcher.current == "pro-view"
            assert load_config(cfg_path).layout == "pro"
            assert app.query_one("#tab-pro", Button).has_class("-active")
            assert not app.query_one("#tab-wizard", Button).has_class("-active")

            await pilot.press("v")
            await pilot.pause()
            await pilot.pause()
            assert app.layout == "wizard"
            assert switcher.current == "wizard-view"
            assert load_config(cfg_path).layout == "wizard"

            # Switching layout does not re-open the first-launch picker.
            app2 = make_app(tmp_path, config_path=cfg_path, history_path=hist_path)
            async with app2.run_test(size=(120, 36)) as pilot2:
                await pilot2.pause()
                await pilot2.pause()
                assert not isinstance(app2.screen, FirstLaunchScreen)
                assert app2.layout == "wizard"

    asyncio.run(scenario())


def test_first_launch_picker_choose_pro_with_key_2(app_env):
    tmp_path = app_env
    cfg_path = tmp_path / "config" / "config.json"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, FirstLaunchScreen)
            await pilot.press("2")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, FirstLaunchScreen))
            await pilot.pause()
            assert app.layout == "pro"
            assert load_config(cfg_path).layout == "pro"
            assert app.query_one("#layout-switcher", ContentSwitcher).current == "pro-view"

    asyncio.run(scenario())


def test_first_launch_picker_arrow_and_enter(app_env):
    tmp_path = app_env
    cfg_path = tmp_path / "config" / "config.json"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, FirstLaunchScreen)
            options = screen.query_one("#layout-options", OptionList)
            assert options.highlighted == 0
            await pilot.press("down")
            await pilot.pause()
            assert options.highlighted == 1
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, FirstLaunchScreen))
            await pilot.pause()
            assert app.layout == "pro"
            assert load_config(cfg_path).layout == "pro"

    asyncio.run(scenario())


# ------------------------------------------------------------------ file browser


def test_browser_filters_supported_media_and_selects_file(app_env):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard")
    media = tmp_path / "media"
    media.mkdir()
    (media / "alpha.wav").write_bytes(b"a" * 100)
    (media / "beta.MP3").write_bytes(b"b" * 50)
    (media / "gamma.mp4").write_bytes(b"c" * 10)
    (media / "notes.txt").write_text("ignore me", encoding="utf-8")
    (media / "cover.jpg").write_bytes(b"jpg")
    (media / ".hidden.wav").write_bytes(b"h")
    sub = media / "session"
    sub.mkdir()
    (sub / "take.flac").write_bytes(b"d" * 10)
    (sub / "readme.md").write_text("ignore", encoding="utf-8")

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert app.file_path is None
            assert app.query_one("#wiz-run", Button).disabled
            await pilot.press("b")
            assert await wait_until(pilot, lambda: isinstance(app.screen, FileBrowserScreen))
            await pilot.pause()
            browser = app.screen.query_one("#modal-browser", FileBrowser)
            assert browser.load_directory(media)
            await pilot.pause()
            entries = [(kind, path.name) for kind, path, _size in browser.entries]
            assert entries == [
                ("parent", media.resolve().parent.name),
                ("dir", "session"),
                ("file", "alpha.wav"),
                ("file", "beta.MP3"),
                ("file", "gamma.mp4"),
            ]
            # Hidden files, non-media files and nested files are filtered out.
            listed = {name for kind, name in entries if kind == "file"}
            assert listed.isdisjoint({"notes.txt", "cover.jpg", ".hidden.wav", "readme.md", "take.flac"})
            for _kind, path, _size in browser.entries:
                if _kind == "file":
                    assert path.suffix.lower() in SUPPORTED_EXTENSIONS
            # Sizes are rendered in the option rows.
            option_list = browser.query_one("#browser-list", OptionList)
            row_text = str(option_list.get_option_at_index(2).prompt)
            assert "alpha.wav" in row_text and "100" in row_text

            # Enter on a directory navigates into it; Backspace returns to parent.
            dir_index = next(i for i, (kind, _p, _s) in enumerate(browser.entries) if kind == "dir")
            option_list.highlighted = dir_index
            await pilot.press("enter")
            await pilot.pause()
            assert browser.current_dir == sub.resolve()
            assert [(k, p.name) for k, p, _s in browser.entries if k == "file"] == [("file", "take.flac")]
            await pilot.press("backspace")
            await pilot.pause()
            assert browser.current_dir == media.resolve()

            # Typing a folder path in the Input navigates there.
            path_input = browser.query_one("#browser-path", Input)
            path_input.focus()
            path_input.value = str(sub)
            await pilot.press("enter")
            await pilot.pause()
            assert browser.current_dir == sub.resolve()
            await pilot.press("backspace")
            await pilot.pause()
            assert browser.current_dir == media.resolve()

            # Invalid folder shows an error hint and keeps the current folder.
            assert browser.load_directory(media / "missing") is False
            await pilot.pause()
            hint = browser.query_one("#browser-hint", Static)
            assert hint.has_class("-error")
            assert browser.current_dir == media.resolve()

            # Selecting a file dismisses the modal and fills Step 1.
            browser.load_directory(media)
            await pilot.pause()
            option_list = browser.query_one("#browser-list", OptionList)
            beta_index = next(
                i for i, (kind, path, _s) in enumerate(browser.entries) if kind == "file" and path.name == "beta.MP3"
            )
            option_list.highlighted = beta_index
            option_list.focus()
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, FileBrowserScreen))
            await pilot.pause()
            assert app.file_path == (media / "beta.MP3").resolve()
            assert app.status == "idle"
            wiz = app.query_one(WizardView)
            assert "beta.MP3" in str(wiz.query_one("#wiz-file-name", Static).render())
            assert wiz.query_one("#wiz-run", Button).disabled is False
            assert "Change" in wiz.query_one("#wiz-browse", Button).label.plain

    asyncio.run(scenario())


# ------------------------------------------------------------------ quality toggle + locked run + cancel/retry


def test_quality_toggle_locked_while_running_cancel_retry_and_collisions(app_env, monkeypatch):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard", mode="low")
    source = make_wav(tmp_path, "take_one.wav")
    out_dir = tmp_path / "out"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            wiz = app.query_one(WizardView)
            # Idle quality toggle persists to config.
            await pilot.press("t")
            await pilot.pause()
            assert app.config.mode == "high"
            assert load_config(cfg_path).mode == "high"
            await pilot.press("t")
            await pilot.pause()
            assert app.config.mode == "low"
            assert load_config(cfg_path).mode == "low"

            app.select_file(source)
            await pilot.pause()

            # ---- slow job: verify lock + cancel
            monkeypatch.setenv("FAKE_DSP_BEHAVIOR", "slow")
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "running")
            assert await wait_until(pilot, lambda: app.progress >= 15, timeout=10.0)
            assert app.progress == 15
            assert "Separating vocals" in app.stage
            w_run = wiz.query_one("#wiz-run", Button)
            assert "CANCEL" in w_run.label.plain
            assert not w_run.disabled
            assert w_run.has_class("-cancel")
            assert wiz.query_one("#wiz-low", Button).disabled
            assert wiz.query_one("#wiz-high", Button).disabled
            assert wiz.query_one("#wiz-browse", Button).disabled
            assert "locked" in str(wiz.query_one("#wiz-lock-hint", Static).render())
            # Quality keys and file changes are refused while running.
            await pilot.press("t")
            await pilot.pause()
            assert app.config.mode == "low"
            app.select_file(make_wav(tmp_path, "other.wav"))
            assert app.file_path == source.resolve()
            assert _work_jobs(tmp_path), "job workspace should exist while running"
            assert app._job_workspace is not None
            child_pid_file = app._job_workspace.scratch / "child.pid"
            assert await wait_until(pilot, lambda: child_pid_file.exists(), timeout=10.0)
            child_pid = int(child_pid_file.read_text(encoding="utf-8"))
            assert psutil.pid_exists(child_pid)
            # Fake worker wrote a partial file only inside the temp workspace.
            assert (app._job_workspace.render / "partial.wav").exists()
            assert not out_dir.exists() or list(out_dir.iterdir()) == []

            # ---- Cancel kills the worker tree, removes temp files, keeps the file for retry
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "cancelled", timeout=12.0)
            await pilot.pause()
            assert app.error == ""
            assert app.outputs == []
            assert not _work_jobs(tmp_path), "cancel must clean the job workspace"
            assert not (out_dir.exists() and list(out_dir.iterdir()))
            assert app.file_path == source.resolve()
            assert not w_run.disabled
            assert "START PROCESSING" in w_run.label.plain
            assert not w_run.has_class("-cancel")
            assert not wiz.query_one("#wiz-high", Button).disabled
            assert "Cancelled" in str(wiz.query_one("#wiz-result", Static).render())
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and psutil.pid_exists(child_pid):
                await asyncio.sleep(0.05)
            alive = psutil.pid_exists(child_pid) and psutil.Process(child_pid).status() != psutil.STATUS_ZOMBIE
            if alive:
                try:
                    psutil.Process(child_pid).kill()
                except Exception:
                    pass
            assert not alive, "child process of the cancelled worker must be killed"
            assert load_history(tmp_path / "config" / "history.json") == []

            # ---- Retry with the fast fake worker succeeds
            monkeypatch.setenv("FAKE_DSP_BEHAVIOR", "fast")
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            assert app.progress == 100
            assert [o["name"] for o in app.outputs] == ["take_one_vocals.wav", "take_one_guitar.wav"]
            assert sorted(p.name for p in out_dir.iterdir()) == ["take_one_guitar.wav", "take_one_vocals.wav"]
            assert (out_dir / "take_one_vocals.wav").read_bytes().startswith(b"RIFF-fake-vocals")
            assert not _work_jobs(tmp_path)
            assert "START PROCESSING" in w_run.label.plain
            assert "take_one_vocals.wav" in str(wiz.query_one("#wiz-result", Static).render())
            history = load_history(tmp_path / "config" / "history.json")
            assert len(history) == 1
            assert history[0].input_name == "take_one.wav"
            assert history[0].mode == "low"
            assert len(history[0].outputs) == 2

            # ---- Second run does not overwrite: collision-safe " (1)" names
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            assert [o["name"] for o in app.outputs] == ["take_one_vocals (1).wav", "take_one_guitar (1).wav"]
            assert sorted(p.name for p in out_dir.iterdir()) == [
                "take_one_guitar (1).wav",
                "take_one_guitar.wav",
                "take_one_vocals (1).wav",
                "take_one_vocals.wav",
            ]
            assert len(load_history(tmp_path / "config" / "history.json")) == 2

    asyncio.run(scenario())


def test_high_mode_keep_raw_vocals_uses_desktop_flags(app_env, monkeypatch):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard", mode="high", keep_raw_vocals=True)
    source = make_wav(tmp_path, "raw_take.wav")
    log_path = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_DSP_LOG", str(log_path))
    out_dir = tmp_path / "out"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.select_file(source)
            await pilot.pause()
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            assert [o["kind"] for o in app.outputs] == ["vocals", "guitar", "raw"]
            assert sorted(p.name for p in out_dir.iterdir()) == [
                "raw_take_guitar.wav",
                "raw_take_vocals.wav",
                "raw_take_vocals_raw.wav",
            ]
            lines = log_path.read_text(encoding="utf-8").strip().splitlines()
            assert len(lines) == 1
            argv = json.loads(lines[0])["argv"]

            def value(flag: str) -> str:
                return argv[argv.index(flag) + 1]

            assert value("--engine") == "roformer"
            assert value("--mode") == "bleedless"
            assert value("--dereverb-engine") == "roformer"
            assert value("--overlap") == "8"
            assert value("--pre-gain-db") == "-1.0"
            assert value("--stem-label") == "guitar"
            assert "--mdx-overlap" not in argv
            assert "--dereverb" in argv and "--preserve-guitar" in argv
            assert "--keep-raw-vocals" in argv
            assert value("--model-dir") == str(tmp_path / "models")
            history = load_history(tmp_path / "config" / "history.json")
            assert history[0].mode == "high"
            assert history[0].models_used == ["fake-model-high"]
            assert len(history[0].outputs) == 3

    asyncio.run(scenario())


def test_low_mode_flags_and_auto_clean_off_keeps_temp(app_env, monkeypatch):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard", mode="low", auto_clean_temp=False)
    source = make_wav(tmp_path, "low_take.wav")
    log_path = tmp_path / "argv.log"
    monkeypatch.setenv("FAKE_DSP_LOG", str(log_path))

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.select_file(source)
            await pilot.pause()
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            argv = json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])["argv"]

            def value(flag: str) -> str:
                return argv[argv.index(flag) + 1]

            assert value("--engine") == "mdx"
            assert value("--mode") == "ensemble"
            assert value("--dereverb-engine") == "vr"
            assert value("--mdx-overlap") == "0.25"
            assert "--overlap" not in argv
            assert "--keep-raw-vocals" not in argv
            # auto-clean OFF keeps the workspace with the original render files.
            jobs = _work_jobs(tmp_path)
            assert len(jobs) == 1
            assert (jobs[0] / "render" / "low_take_vocals.wav").exists()
            # Real output copies still happened.
            assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [
                "low_take_guitar.wav",
                "low_take_vocals.wav",
            ]
            # Clean up the intentionally kept workspace after assertions.
            app._job_workspace = None
            for job in jobs:
                import shutil

                shutil.rmtree(job, ignore_errors=True)

    asyncio.run(scenario())


def test_worker_failure_reports_error_and_cleans_up(app_env, monkeypatch):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard")
    source = make_wav(tmp_path, "broken.wav")

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.select_file(source)
            await pilot.pause()
            monkeypatch.setenv("FAKE_DSP_BEHAVIOR", "fail")
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "error", timeout=15.0)
            await pilot.pause()
            assert "simulated failure" in app.error
            assert app.outputs == []
            assert not _work_jobs(tmp_path)
            assert not (tmp_path / "out").exists() or list((tmp_path / "out").iterdir()) == []
            assert load_history(tmp_path / "config" / "history.json") == []
            wiz = app.query_one(WizardView)
            assert "Error:" in str(wiz.query_one("#wiz-result", Static).render())
            run = wiz.query_one("#wiz-run", Button)
            assert not run.disabled and "START PROCESSING" in run.label.plain
            # Retrying with a working worker succeeds after an error.
            monkeypatch.setenv("FAKE_DSP_BEHAVIOR", "fast")
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            assert len(app.outputs) == 2

    asyncio.run(scenario())


# ------------------------------------------------------------------ Pro Dashboard end-to-end


def test_pro_dashboard_run_and_panels(app_env, monkeypatch):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="pro")
    source = make_wav(tmp_path, "pro_song.wav", size=8192)
    models = ModelStatus(
        path=tmp_path / "models",
        desktop_installed=True,
        path_exists=True,
        low_present=3,
        low_total=3,
        high_present=10,
        high_total=10,
        label="✓ Reusing installed models",
    )

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path, models_status=models)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert app.layout == "pro"
            assert app.query_one("#layout-switcher", ContentSwitcher).current == "pro-view"
            pro = app.query_one(ProView)
            # Shared models label in both Pro's system panel and the Wizard card.
            assert "✓ Reusing installed models" in str(pro.query_one("#pro-models-line", Static).render())
            detail = str(pro.query_one("#pro-models-detail", Static).render())
            assert "Low 3/3" in detail and "High 10/10" in detail
            assert "✓ Reusing installed models" in str(
                app.query_one(WizardView).query_one("#wiz-models-line", Static).render()
            )
            # System resource meters render with psutil metrics.
            assert "CPU" in str(pro.query_one("#pro-cpu-line", Static).render())
            assert "RAM" in str(pro.query_one("#pro-ram-line", Static).render())
            # CPU/RAM/clock in the top bar.
            top_right = str(app.query_one("#topbar-right", Static).render())
            assert "CPU" in top_right and "RAM" in top_right
            # Pro's embedded browser lists the selected folder's media.
            browser = app.query_one("#pro-browser", FileBrowser)
            media_dir = tmp_path / "pro_media"
            media_dir.mkdir()
            (media_dir / "a.wav").write_bytes(b"a")
            (media_dir / "skip.txt").write_text("x", encoding="utf-8")
            assert browser.load_directory(media_dir)
            await pilot.pause()
            assert [(k, p.name) for k, p, _s in browser.entries if k == "file"] == [("file", "a.wav")]
            browser.load_directory(tmp_path)
            await pilot.pause()

            # Select + switch quality via click, then start via click.
            app.select_file(source)
            await pilot.pause()
            strip = str(pro.query_one("#pro-selected-strip", Static).render())
            assert "pro_song.wav" in strip
            await pilot.click("#pro-high")
            await pilot.pause()
            assert app.config.mode == "high"
            high_btn = pro.query_one("#pro-high", Button)
            assert "●" in high_btn.label.plain and high_btn.has_class("mode-active")
            await pilot.click("#pro-run")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            assert [o["name"] for o in app.outputs] == ["pro_song_vocals.wav", "pro_song_guitar.wav"]
            assert "100%" in str(pro.query_one("#pro-percent", Static).render())
            outputs_text = str(pro.query_one("#pro-outputs", Static).render())
            assert "pro_song_vocals.wav" in outputs_text and "pro_song_guitar.wav" in outputs_text
            log_text = "\n".join(pro._log_lines)
            assert "StemStudio Terminal" in log_text
            assert "Done in" in log_text
            assert not _work_jobs(tmp_path)

            # Layout switch to wizard keeps state in sync.
            await pilot.press("v")
            await pilot.pause()
            await pilot.pause()
            assert app.layout == "wizard"
            wiz = app.query_one(WizardView)
            assert "pro_song.wav" in str(wiz.query_one("#wiz-file-name", Static).render())
            assert "pro_song_vocals.wav" in str(wiz.query_one("#wiz-result", Static).render())

    asyncio.run(scenario())


# ------------------------------------------------------------------ settings / history / help / models detection


def test_settings_dialog_saves_layout_output_and_toggles(app_env):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard", mode="low", output_dir=str(tmp_path / "oldout"))
    new_out = tmp_path / "newout"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            await pilot.press("s")
            assert await wait_until(pilot, lambda: isinstance(app.screen, SettingsScreen))
            await pilot.pause()
            screen = app.screen
            assert screen.query_one("#set-clean", Button).label.plain == "[ ON ]"
            assert screen.query_one("#set-raw", Button).label.plain == "[ OFF ]"
            assert str(screen.query_one("#set-models", Static).render())
            path_text = str(screen.query_one("#set-models-path", Static).render())
            assert str(tmp_path / "models") in path_text
            # Toggle "Keep raw vocals" ON and "Auto-clean temp" OFF.
            await pilot.click("#set-raw")
            await pilot.pause(0.3)
            assert screen.draft.keep_raw_vocals is True
            assert screen.query_one("#set-raw", Button).label.plain == "[ ON ]"
            await pilot.click("#set-clean")
            await pilot.pause(0.3)
            assert screen.draft.auto_clean_temp is False
            assert screen.query_one("#set-clean", Button).label.plain == "[ OFF ]"
            await pilot.click("#set-layout-pro")
            await pilot.pause(0.3)
            assert screen.draft.layout == "pro"
            screen.query_one("#set-output", Input).value = str(new_out)
            await pilot.click("#set-save")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, SettingsScreen))
            await pilot.pause()
            await pilot.pause()
            saved = load_config(cfg_path)
            assert saved.layout == "pro"
            assert saved.output_dir == str(new_out.resolve())
            assert saved.auto_clean_temp is False
            assert saved.keep_raw_vocals is True
            assert new_out.is_dir()
            assert app.layout == "pro"
            assert app.query_one("#layout-switcher", ContentSwitcher).current == "pro-view"
            assert app.config.keep_raw_vocals is True
            pro = app.query_one(ProView)
            assert "raw vocals ON" in str(pro.query_one("#pro-dsp-line", Static).render())
            assert "clean temp OFF" in str(pro.query_one("#pro-output-line", Static).render())

            # Re-open and cancel: nothing changes.
            await pilot.press("s")
            assert await wait_until(pilot, lambda: isinstance(app.screen, SettingsScreen))
            await pilot.pause()
            screen = app.screen
            await pilot.click("#set-layout-wizard")
            await pilot.pause()
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, SettingsScreen))
            await pilot.pause()
            assert app.config.layout == "pro"
            assert load_config(cfg_path).layout == "pro"

            # Invalid output folder pointing at a file shows an inline error without closing.
            await pilot.press("s")
            assert await wait_until(pilot, lambda: isinstance(app.screen, SettingsScreen))
            await pilot.pause()
            screen = app.screen
            bad_file = tmp_path / "not_a_folder.txt"
            bad_file.write_text("x", encoding="utf-8")
            screen.query_one("#set-output", Input).value = str(bad_file)
            await pilot.click("#set-save")
            await pilot.pause()
            assert isinstance(app.screen, SettingsScreen)
            assert "points to a file" in str(screen.query_one("#set-error", Static).render())
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, SettingsScreen))

    asyncio.run(scenario())


def test_history_view_lists_details_and_removes_entry(app_env):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard")
    source = make_wav(tmp_path, "hist_song.wav")
    hist_path = tmp_path / "config" / "history.json"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path, history_path=hist_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            # Empty history first.
            await pilot.press("h")
            assert await wait_until(pilot, lambda: isinstance(app.screen, HistoryScreen))
            await pilot.pause()
            screen = app.screen
            assert screen.query_one("#hist-list", OptionList).option_count == 1
            assert screen.query_one("#hist-open", Button).disabled
            assert screen.query_one("#hist-remove", Button).disabled
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, HistoryScreen))
            await pilot.pause()

            # Run one fast job, then check history details.
            app.select_file(source)
            await pilot.pause()
            await pilot.press("ctrl+r")
            assert await wait_until(pilot, lambda: app.status == "done", timeout=15.0)
            await pilot.pause()
            await pilot.press("h")
            assert await wait_until(pilot, lambda: isinstance(app.screen, HistoryScreen))
            await pilot.pause()
            screen = app.screen
            option_list = screen.query_one("#hist-list", OptionList)
            assert option_list.option_count == 1
            detail = str(screen.query_one("#hist-detail", Static).render())
            assert "hist_song.wav" in detail
            assert "Low" in detail and "MDX" in detail
            assert "hist_song_vocals.wav" in detail and "hist_song_guitar.wav" in detail
            assert "fake-model-low" in detail
            assert "1 run" in str(screen.query_one("#hist-count", Static).render())
            assert not screen.query_one("#hist-open", Button).disabled

            # Remove the entry from history (files on disk stay).
            out_files = sorted(p.name for p in (tmp_path / "out").iterdir())
            await pilot.press("x")
            await pilot.pause()
            assert len(app.history) == 0
            assert load_history(hist_path) == []
            assert option_list.option_count == 1  # placeholder "No completed runs yet"
            assert screen.query_one("#hist-remove", Button).disabled
            assert sorted(p.name for p in (tmp_path / "out").iterdir()) == out_files
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, HistoryScreen))

    asyncio.run(scenario())


def test_help_dialog_and_keybar(app_env):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard")

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            keybar = str(app.query_one("#keybar", Static).render())
            assert "Browse" in keybar and "Layout" in keybar and "History" in keybar
            await pilot.press("question_mark")
            assert await wait_until(pilot, lambda: isinstance(app.screen, HelpScreen))
            await pilot.pause()
            body = str(app.screen.query_one("#help-body", Static).render())
            assert "Switch between Simple Wizard" in body
            assert "Cancel" in body and "retry" in body
            assert app.screen.query_one("#help-close", Button).label.plain == "[ Close ]"
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, HelpScreen))
            await pilot.pause()
            # Pro keybar differs and includes Help.
            await pilot.press("v")
            await pilot.pause()
            await pilot.pause()
            keybar = str(app.query_one("#keybar", Static).render())
            assert "Select/Activate" in keybar and "Help" in keybar

    asyncio.run(scenario())


def test_shared_models_detection_and_desktop_label_via_env(monkeypatch, tmp_path):
    """End-to-end check that a Windows Desktop install makes the TUI reuse its models."""
    local = tmp_path / "LocalAppData"
    exe = local / "Programs" / "StemStudioAI" / "StemStudioAI.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"exe")
    models = local / "StemStudioAI" / "models"
    models.mkdir(parents=True)
    for name in (*LOW_MODEL_FILES, *HIGH_MODEL_FILES):
        (models / name).write_bytes(b"weights")
    env = {"LOCALAPPDATA": str(local)}
    status = inspect_models("windows", env, tmp_path / "home")
    assert status.label == "✓ Reusing installed models"
    assert status.low_ready and status.high_ready
    assert status.path == models

    # Now drive the app with this status object (and verify the Pro + Wizard labels).
    cfg_path = write_config(tmp_path, layout="wizard")

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path, models_status=status)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            wiz = app.query_one(WizardView)
            assert "✓ Reusing installed models" in str(wiz.query_one("#wiz-models-line", Static).render())
            await pilot.press("v")
            await pilot.pause()
            await pilot.pause()
            pro = app.query_one(ProView)
            assert "✓ Reusing installed models" in str(pro.query_one("#pro-models-line", Static).render())
            detail = str(pro.query_one("#pro-models-detail", Static).render())
            assert "Low 3/3" in detail and "High 10/10" in detail

    asyncio.run(scenario())


def test_start_without_file_is_rejected_cleanly(app_env):
    tmp_path = app_env
    cfg_path = write_config(tmp_path, layout="wizard")
    missing = tmp_path / "nope.wav"

    async def scenario():
        app = make_app(tmp_path, config_path=cfg_path, input_path=missing)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.pause()
            assert app.status == "error"
            assert "not found" in app.error.lower()
            assert app.file_path is None
            # Pressing Start without a file shows a warning and does not crash.
            await pilot.press("ctrl+r")
            await pilot.pause()
            assert app.status == "error"
            assert "choose an audio or video file" in app.error.lower()

    asyncio.run(scenario())
