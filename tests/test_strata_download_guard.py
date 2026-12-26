"""A run must never start a multi-GB download while nobody is watching."""
import pytest

from yonabe_tune import text
from yonabe_tune.engines.base import EngineRefused
from yonabe_tune.engines.strata import StrataEngine

from conftest import fake_strata_cmd
from test_fixes_5_8 import strata_engine
from conftest import free_port

BASE = {"mtp": True, "context": "64k", "ja_head": False}


def engine(tmp_path, plan_line) -> tuple[StrataEngine, list]:
    cmd, marker = fake_strata_cmd(tmp_path, plan_line=plan_line)
    return strata_engine(free_port(), strata_cmd=str(cmd)), marker


def launches(marker):
    lines = marker.read_text(encoding="utf-8").splitlines() if marker.exists() else []
    return [l for l in lines if "--plan" not in l]


@pytest.mark.parametrize("plan_line, shown", [
    ('{"plan": {"download": {"gb": 38.8, "engine_missing": false, "engine_usable": true}}}', "38.8"),
    ('{"plan": {"download": {"gb": 0, "engine_missing": true, "engine_usable": false}}}', ""),
    # installed, but Strata's own check rejects it and would fetch a working one first
    ('{"plan": {"download": {"gb": 0, "engine_missing": false, "engine_usable": false}}}', text.DOWNLOAD_ENGINE),
    ('{"plan": {"download": {"gb": null, "engine_missing": false, "engine_usable": true}}}', None),
])
def test_start_refused_when_a_download_is_needed(tmp_path, plan_line, shown):
    eng, marker = engine(tmp_path, plan_line)
    with pytest.raises(EngineRefused) as e:
        eng.start(BASE, {}, tmp_path / "l.log")
    if shown is None:
        assert text.PLAN_UNREADABLE.split("{")[0] in str(e.value)
    else:
        assert shown in str(e.value) and text.WOULD_DOWNLOAD.split("{")[0] in str(e.value)
    eng.stop()
    assert launches(marker) == [], "nothing may be launched or stopped"


def test_start_refused_when_the_plan_cannot_be_read(tmp_path):
    eng, marker = engine(tmp_path, "unknown option --output")
    with pytest.raises(EngineRefused):
        eng.start(BASE, {}, tmp_path / "l.log")
    assert launches(marker) == []


def test_the_same_launch_is_planned_once(tmp_path):
    eng, marker = engine(tmp_path, '{"plan": {"download": {"gb": 0, "engine_missing": false, "engine_usable": true}}}')
    for _ in range(2):
        eng.start(BASE, {}, tmp_path / "l.log")
        eng.stop()
    lines = marker.read_text(encoding="utf-8").splitlines()
    assert sum("--plan" in l for l in lines) == 1
    assert sum("--stop" in l for l in lines) == 2
