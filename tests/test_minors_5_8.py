"""Tests for the minor points of the tasks 5-8 checkpoint review."""
import dataclasses
import time
from pathlib import Path

import pytest

from yonabe_tune.config import ConfigError, MachineCfg, load_config
from yonabe_tune.engines.strata import StrataEngine
from yonabe_tune.probe import Watchdog
from yonabe_tune.quality import QuestionResult, summarize

from conftest import NO_SUCH_PROCESS, fake_strata_cmd, free_port

ROOT = Path(__file__).resolve().parents[1]
BASE = {"mtp": True, "context": "64k", "ja_head": False}


def strata_engine(**opts):
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    return StrataEngine(dataclasses.replace(cfg.engine, port=free_port(),
                                            options={
        **cfg.engine.options, "process_names": NO_SUCH_PROCESS, **opts}))


# 1. shell metacharacters must not reach cmd.exe
@pytest.mark.parametrize("bad", ["1&calc", "a|b", "x>y", "50%", 'say"hi', "a^b", "a<b", "line\nbreak"])
def test_cmd_metacharacters_rejected(bad):
    eng = strata_engine(strata_cmd="C:/strata/strata.cmd")
    with pytest.raises(ConfigError, match="character"):
        eng.build_argv({**BASE, "set.prefill": bad}, {})


def test_cmd_metacharacters_in_paths_rejected():
    eng = strata_engine(strata_cmd="C:/strata/strata.cmd", ja_head_path="C:/a&b/head.gguf")
    with pytest.raises(ConfigError, match="character"):
        eng.build_argv({**BASE, "ja_head": True}, {})


def test_plain_values_and_spaces_allowed():
    eng = strata_engine(strata_cmd="C:/My Tools/strata.cmd", ja_head_path="C:/My Models/head.gguf")
    argv = eng.build_argv({**BASE, "ja_head": True, "set.prefill": 65536}, {})
    assert "--set" in argv


# 2. bool values for --set
def test_set_bool_values():
    argv = " ".join(strata_engine().build_argv(
        {**BASE, "set.draft": True, "set.STRATA_PIN_BY_NEED": False}, {}))
    assert "--set draft=on" in argv
    assert "--set STRATA_PIN_BY_NEED=0" in argv
    assert "True" not in argv and "False" not in argv


# 3. a launcher that fails at once does not wait the whole ready timeout
def test_failed_launcher_does_not_wait_full_timeout(tmp_path):
    cmd, _ = fake_strata_cmd(tmp_path, launch="exit /b 3")
    eng = strata_engine(strata_cmd=str(cmd))
    eng.start(BASE, {}, tmp_path / "l.log")
    t0 = time.monotonic()
    try:
        assert eng.wait_ready(20) is None
        assert time.monotonic() - t0 < 8
    finally:
        eng.stop()


# 4. no token counts is reported, not silent
def test_summarize_counts_answers_without_token_counts():
    r = QuestionResult(item_id="a", label=True, verdict=True, ok=True, tokens=None,
                       gen_s=1.0, total_s=1.5, error=None)
    s = summarize([r, r])
    assert s["tps"] is None
    assert s["no_token_counts"] == 2


# 5. short deadlines are shown in seconds
def test_short_deadline_message_in_seconds():
    m = MachineCfg(gpu_reserve_mib=1, ram_min_free_gib=0.0, gpu_temp_max_c=200,
                   watch_apps=[], wait_for_quiet_min=0)
    w = Watchdog(lambda: None, m, deadline_s=0.05, snap=lambda apps: {}, interval_s=0.01)
    w.start()
    time.sleep(0.2)
    w.stop()
    assert w.tripped and "秒" in w.tripped and "0 分" not in w.tripped
