import dataclasses
from pathlib import Path

import pytest

from yonabe_tune.config import ConfigError, load_config
from yonabe_tune.engines import make_engine
from yonabe_tune.engines.strata import StrataEngine

from conftest import NO_SUCH_PROCESS, fake_strata_cmd, free_port

ROOT = Path(__file__).resolve().parents[1]


def strata(tmp_path, **opts) -> StrataEngine:
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    options = {**cfg.engine.options, "ja_head_path": "X", "process_names": NO_SUCH_PROCESS, **opts}
    eng_cfg = dataclasses.replace(cfg.engine, port=free_port(), options=options)
    return StrataEngine(eng_cfg)


def test_example_strata_config_loads():
    cfg = load_config(ROOT / "configs" / "example-strata.toml")
    assert cfg.engine.kind == "strata"
    assert cfg.floors == {"context": "64k"}
    assert cfg.competitors[0].overrides == {"--tune": "quick"}


def test_strata_argv_mapping(tmp_path):
    argv = strata(tmp_path).build_argv(
        {"mtp": True, "context": "64k", "ja_head": True, "set.prefill": 65536}, {})
    joined = " ".join(argv)
    assert "--mtp on" in joined
    assert "--context 64k" in joined
    assert "--set native-head-gguf=X" in joined
    assert "--set prefill=65536" in joined
    assert argv[1] == "launch"
    assert "--no-tui" in argv and "--parallel" in argv


def test_strata_mtp_off_and_no_head(tmp_path):
    argv = strata(tmp_path).build_argv({"mtp": False, "context": "128k", "ja_head": False}, {})
    joined = " ".join(argv)
    assert "--mtp off" in joined
    assert "native-head-gguf" not in joined


def test_strata_override_replaces_tune(tmp_path):
    argv = strata(tmp_path).build_argv({"mtp": True, "context": "64k", "ja_head": False}, {"--tune": "quick"})
    assert argv.count("--tune") == 1
    assert argv[argv.index("--tune") + 1] == "quick"
    assert "skip" not in argv


def _recording_cmd(tmp_path):
    return fake_strata_cmd(tmp_path)


def test_strata_stop_noop_when_not_started(tmp_path):
    cmd, marker = _recording_cmd(tmp_path)
    eng = strata(tmp_path, strata_cmd=str(cmd))
    eng.stop()
    assert not marker.exists()
    eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "launch.log")
    eng.wait_ready(0.5)
    eng.stop()
    eng.stop()  # idempotent: the second call does nothing
    calls = marker.read_text(encoding="utf-8").splitlines()
    assert sum("--stop" in c for c in calls) == 1


def test_fake_engine_lifecycle(tmp_path):
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    cfg = dataclasses.replace(cfg, engine=dataclasses.replace(cfg.engine, port=free_port()))
    eng = make_engine(cfg)
    assert eng.already_running() is False
    eng.start({"speed": 50, "broken": False}, {}, tmp_path / "fake.log")
    assert eng.wait_ready(10) == "fake"
    assert eng.already_running() is True
    proc = eng._proc
    eng.stop()
    assert proc.poll() is not None


def test_fake_ready_timeout(tmp_path):
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    cfg = dataclasses.replace(cfg, engine=dataclasses.replace(
        cfg.engine, port=free_port(), options={"break_port": True}))
    eng = make_engine(cfg)
    eng.start({"speed": 50, "broken": False}, {}, tmp_path / "fake.log")
    try:
        assert eng.wait_ready(1) is None
    finally:
        eng.stop()


def test_unknown_engine_kind_rejected():
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    cfg = dataclasses.replace(cfg, engine=dataclasses.replace(cfg.engine, kind="nope"))
    with pytest.raises(ConfigError, match="nope"):
        make_engine(cfg)
