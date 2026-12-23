"""Config + history persistence tests."""

from __future__ import annotations

import json

from stemstudio_tui import config as cfg
from stemstudio_tui.config import (
    HISTORY_LIMIT,
    HistoryEntry,
    TuiConfig,
    add_history_entry,
    load_config,
    load_history,
    new_history_entry,
    remove_history_entry,
    save_config,
    save_history,
)
from stemstudio_tui.paths import default_output_dir


def test_default_config_has_no_layout_until_first_launch():
    c = TuiConfig()
    assert c.layout == ""
    assert c.mode == "low"
    assert c.output_dir == str(default_output_dir())
    assert c.auto_clean_temp is True
    assert c.keep_raw_vocals is False


def test_load_config_missing_or_corrupt_falls_back(tmp_path):
    missing = tmp_path / "missing.json"
    assert load_config(missing) == TuiConfig()
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert load_config(corrupt) == TuiConfig()
    wrong = tmp_path / "wrong.json"
    wrong.write_text("[1, 2, 3]", encoding="utf-8")
    assert load_config(wrong) == TuiConfig()


def test_load_config_normalizes_invalid_values(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "layout": "weird",
                "mode": "ultra",
                "output_dir": "   ",
                "auto_clean_temp": "yes",
                "keep_raw_vocals": 1,
                "last_dir": 123,
            }
        ),
        encoding="utf-8",
    )
    c = load_config(path)
    assert c.layout == ""
    assert c.mode == "low"
    assert c.output_dir == str(default_output_dir())
    assert c.auto_clean_temp is True  # non-bool ignored -> default
    assert c.keep_raw_vocals is False
    assert c.last_dir == ""


def test_save_and_load_config_roundtrip(tmp_path):
    path = tmp_path / "deep" / "dir" / "config.json"
    out = tmp_path / "my output"
    original = TuiConfig(
        layout="pro",
        mode="high",
        output_dir=str(out),
        auto_clean_temp=False,
        keep_raw_vocals=True,
        last_dir=str(tmp_path),
    )
    save_config(original, path)
    assert path.is_file()
    loaded = load_config(path)
    assert loaded == original.normalized()
    assert loaded.layout == "pro" and loaded.mode == "high"
    assert loaded.auto_clean_temp is False and loaded.keep_raw_vocals is True
    # No temp files left beside the atomic write.
    assert sorted(p.name for p in path.parent.iterdir()) == ["config.json"]


def test_resolved_output_dir_expands_user(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    c = TuiConfig(output_dir="~/StemsOut")
    assert c.resolved_output_dir() == (home / "StemsOut").resolve()


def _entry(i: int) -> HistoryEntry:
    return new_history_entry(
        input_path=f"C:/music/song_{i}.wav",
        mode="high" if i % 2 else "low",
        elapsed_sec=12.34 + i,
        output_dir="C:/out",
        outputs=[f"C:/out/song_{i}_vocals.wav", f"C:/out/song_{i}_guitar.wav"],
        models_used=["model-a"],
    )


def test_new_history_entry_fields():
    e = _entry(1)
    assert e.input_name == "song_1.wav"
    assert e.mode == "high"
    assert e.elapsed_sec == 13.3
    assert len(e.id) == 12
    assert len(e.outputs) == 2 and e.models_used == ["model-a"]
    assert "T" in e.timestamp


def test_history_newest_first_and_capped_at_limit():
    entries: list[HistoryEntry] = []
    for i in range(HISTORY_LIMIT + 7):
        entries = add_history_entry(entries, _entry(i))
    assert len(entries) == HISTORY_LIMIT
    assert entries[0].input_name == f"song_{HISTORY_LIMIT + 6}.wav"
    assert entries[-1].input_name == f"song_7.wav"
    # Adding an existing id moves it to the front without duplicating.
    again = add_history_entry(entries, entries[3])
    assert len(again) == HISTORY_LIMIT
    assert again[0].id == entries[3].id


def test_remove_history_entry():
    entries = [_entry(1), _entry(2), _entry(3)]
    trimmed = remove_history_entry(entries, entries[1].id)
    assert [e.id for e in trimmed] == [entries[0].id, entries[2].id]
    assert remove_history_entry(trimmed, "missing") == trimmed


def test_history_save_load_and_limit(tmp_path):
    path = tmp_path / "history.json"
    entries = [_entry(i) for i in range(HISTORY_LIMIT + 5)]
    save_history(entries, path)
    loaded = load_history(path)
    assert len(loaded) == HISTORY_LIMIT
    assert loaded[0].id == entries[0].id

    # Unknown/malformed entries are skipped, bad files return [].
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.insert(1, {"id": "broken"})
    raw.insert(2, "not a dict")
    raw = raw[:4]
    path.write_text(json.dumps(raw), encoding="utf-8")
    loaded = load_history(path)
    assert [e.id for e in loaded] == [raw[0]["id"], raw[3]["id"]]
    assert load_history(tmp_path / "missing.json") == []
    path.write_text("{oops", encoding="utf-8")
    assert load_history(path) == []
    path.write_text('{"not": "list"}', encoding="utf-8")
    assert load_history(path) == []


def test_history_entry_from_dict_validation():
    assert HistoryEntry.from_dict({}) is None
    assert HistoryEntry.from_dict({"id": "x", "timestamp": "t", "input_path": "p", "input_name": "n", "mode": "low", "elapsed_sec": "bad", "output_dir": "o"}) is None
    entry = HistoryEntry.from_dict(
        {
            "id": "abc",
            "timestamp": "2026-01-01T10:00:00",
            "input_path": "p.wav",
            "input_name": "p.wav",
            "mode": "bogus",
            "elapsed_sec": -5,
            "output_dir": "out",
            "outputs": "not-a-list",
            "models_used": ["m1", 2],
        }
    )
    assert entry is not None
    assert entry.mode == "low"
    assert entry.elapsed_sec == 0.0
    assert entry.outputs == []
    assert entry.models_used == ["m1", "2"]


def test_config_module_exposes_limit():
    assert cfg.HISTORY_LIMIT == 50
