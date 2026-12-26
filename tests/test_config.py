from pathlib import Path

import pytest

from yonabe_tune.config import ConfigError, load_config

ROOT = Path(__file__).resolve().parents[1]


def test_load_example_fake():
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    assert cfg.engine.kind == "fake"
    assert cfg.budget.max_trials > 0
    assert cfg.quality.questions.is_absolute()


def test_missing_section_raises(tmp_path):
    text = (ROOT / "configs" / "example-fake.toml").read_text(encoding="utf-8")
    cut = text.split("[budget]")[0] + "\n[quality]\n" + text.split("[quality]")[1]
    p = tmp_path / "c.toml"
    p.write_text(cut, encoding="utf-8")
    with pytest.raises(ConfigError, match="budget"):
        load_config(p)


def _variant(tmp_path, old, new):
    text = (ROOT / "configs" / "example-fake.toml").read_text(encoding="utf-8")
    assert old in text
    p = tmp_path / "v.toml"
    p.write_text(text.replace(old, new), encoding="utf-8")
    return p


def test_floor_conflict_rejected_at_load(tmp_path):
    p = _variant(tmp_path, "[floors]\n", "[floors]\nspeed = \"30\"\n")
    with pytest.raises(ConfigError, match="speed"):
        load_config(p)


def test_baseline_outside_space_rejected_at_load(tmp_path):
    p = _variant(tmp_path, "speed = 20\nbroken = false", "speed = 25\nbroken = false")
    with pytest.raises(ConfigError, match="baseline"):
        load_config(p)


def test_competitor_settings_checked_at_load(tmp_path):
    p = _variant(tmp_path, "[budget]", "[[competitors]]\nname = \"bad\"\nsettings = {speed = 99, broken = false}\n\n[budget]")
    with pytest.raises(ConfigError, match="bad"):
        load_config(p)


def test_watch_apps_must_be_a_list(tmp_path):
    p = _variant(tmp_path, "watch_apps = []", 'watch_apps = "chrome.exe"')
    with pytest.raises(ConfigError, match="watch_apps"):
        load_config(p)


def test_wait_for_quiet_keeps_fractions(tmp_path):
    p = _variant(tmp_path, "wait_for_quiet_min = 0", "wait_for_quiet_min = 0.5")
    assert load_config(p).machine.wait_for_quiet_min == 0.5


def test_negative_wait_rejected(tmp_path):
    p = _variant(tmp_path, "wait_for_quiet_min = 0", "wait_for_quiet_min = -1")
    with pytest.raises(ConfigError, match="wait_for_quiet_min"):
        load_config(p)


@pytest.mark.parametrize("name", ["trial_timeout_min", "ready_timeout_min"])
def test_timeouts_must_be_positive(tmp_path, name):
    text = (ROOT / "configs" / "example-fake.toml").read_text(encoding="utf-8")
    import re
    p = tmp_path / "t.toml"
    p.write_text(re.sub(rf"{name} = [0-9.]+", f"{name} = 0", text), encoding="utf-8")
    with pytest.raises(ConfigError, match=name):
        load_config(p)
