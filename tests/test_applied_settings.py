"""A trial must be measured with the settings it asked for.

On 2026-12-19 Strata 0.1.78 ignored --kv (the context and MTP were the same as in the launch
before), so a "baseline" ran with q4_0 instead of int8 and nobody noticed.
"""
import pytest

from yonabe_tune import text
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records, write_report

from conftest import fake_strata_cmd, free_port
from test_minors_9_11 import Sim
from test_fixes_5_8 import strata_engine
from test_runner import write_cfg

ASKED = {"mtp": True, "context": "64k", "ja_head": True, "kv": "int8", "set.vram-reserve-mib": 960, "set.prefill": 4096}
STARTED = ("[strata] 2026-12-19 00:46:02 engine started: C:\\s\\strata.exe --serve --prefill 4096 --vram-reserve-mib 960 "
           "--kv int8 --max-context 65536 --kv-resident 16384 --native-head-gguf C:/h.gguf --mtp C:\\m\\mtp --spec 3\n")


def sets(argv):
    return [argv[i + 1] for i, a in enumerate(argv) if a == "--set"]


def test_kv_is_given_twice_because_strata_may_ignore_the_flag_alone():
    eng = strata_engine(free_port(), ja_head_path="X")
    argv = eng.build_argv({"context": "64k", "kv": "q4_0"}, {})
    assert argv[argv.index("--kv") + 1] == "q4_0" and "kv=q4_0" in sets(argv)
    argv = eng.build_argv({"context": "64k", "kv": "q4_0"}, {"--kv": "int8"})
    assert argv[argv.index("--kv") + 1] == "int8" and "kv=int8" in sets(argv)


def test_kv_is_given_once_for_other_model_families():
    argv = strata_engine(free_port(), family="hy4-flash").build_argv({"context": "64k", "kv": "q4_0"}, {})
    assert argv[argv.index("--kv") + 1] == "q4_0" and sets(argv) == []


@pytest.fixture
def started(tmp_path, monkeypatch):
    """A Strata whose engine log gained `line` after our launch."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log = tmp_path / "Strata" / "launch" / "m-64k.engine.log"
    log.parent.mkdir(parents=True)
    log.write_text(STARTED.replace("int8", "fp16"), encoding="utf-8")  # an earlier launch
    cmd, _ = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd), ja_head_path="C:/h.gguf")

    def go_(line, settings=ASKED, overrides=None):
        eng.start(settings, overrides or {}, tmp_path / "l.log")
        eng._proc.wait(20)
        with open(log, "a", encoding="utf-8") as f:
            f.write(line)
        return eng.not_applied(settings, overrides or {})
    yield go_
    eng.stop()


def test_matching_start_line_is_fine(started):
    assert started(STARTED) == []


@pytest.mark.parametrize("old, new, name", [
    ("--kv int8", "--kv q4_0", "--kv"),
    ("--max-context 65536", "--max-context 131072", "--max-context"),
    ("--vram-reserve-mib 960", "--vram-reserve-mib 512", "--vram-reserve-mib"),
    (" --prefill 4096", "", "--prefill"),
    (" --mtp C:\\m\\mtp", "", "--mtp"),
    (" --native-head-gguf C:/h.gguf", "", "--native-head-gguf")])
def test_each_setting_that_was_not_applied_is_named(started, old, new, name):
    wrong = started(STARTED.replace(old, new))
    assert len(wrong) == 1 and name in wrong[0]


def test_a_switched_off_setting_must_be_absent(started):
    wrong = started(STARTED, {**ASKED, "mtp": False, "ja_head": False})
    assert len(wrong) == 2


def test_the_last_start_counts(started):
    assert started(STARTED.replace("int8", "q4_0") + STARTED) == []


def test_without_a_start_line_the_check_cannot_tell(started):
    assert started("something else\n") is None


def test_settings_chosen_by_stratas_own_tuning_are_not_an_error(started):
    assert started(STARTED.replace("--prefill 4096", "--prefill 2048"), overrides={"--tune": "quick"}) == []


# ---------- the runner ----------
def test_a_trial_with_other_settings_is_not_measured(tmp_path, monkeypatch):
    sim = Sim(monkeypatch)
    sim.not_applied = lambda settings, overrides: ["--kv: int8 -> q4_0"] if settings["speed"] != 50 else []
    cfg = write_cfg(tmp_path, max_trials=2)
    sim.go(cfg, tmp_path / "run")
    rows = Ledger(tmp_path / "run" / "results.jsonl").records()
    assert [r["status"] for r in rows if r["phase"] == "baseline"] == ["ok", "ok"]
    for r in (r for r in rows if r["phase"] == "search"):
        assert r["status"] == "start_failed" and "--kv: int8 -> q4_0" in r["error"] and r.get("tps") is None


def test_the_report_says_when_the_settings_could_not_be_checked(tmp_path, monkeypatch):
    sim = Sim(monkeypatch)
    sim.not_applied = lambda settings, overrides: None
    sim.go(write_cfg(tmp_path, max_trials=1), tmp_path / "run")
    rows = Ledger(tmp_path / "run" / "results.jsonl").records()
    assert rows[0]["settings_checked"] is False
    out = write_report(tmp_path, summary_from_records(rows), rows, "sim").read_text(encoding="utf-8")
    assert text.SETTINGS_UNCHECKED.format(n=len(rows)) in out
