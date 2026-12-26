"""Small findings of the whole-branch review of phase 1 (M1-M9)."""
import io
import json
import sys

import pytest

from yonabe_tune import cli, client, text
from yonabe_tune.config import ConfigError
from yonabe_tune.ledger import Ledger
from yonabe_tune.quality import QuestionResult, build_messages, load_questions, summarize
from yonabe_tune.report import summary_from_records

from conftest import FIXTURE_QUESTIONS, free_port
from test_fixes_5_8 import strata_engine
from test_minors_9_11 import Sim, table
from test_real_run_findings import report, slots
from test_report_cli import records_no_difference
from test_runner import FINE, write_cfg


# M1. a last line cut inside a Japanese character
def test_line_cut_inside_a_character_is_skipped(tmp_path):
    led = Ledger(tmp_path / "results.jsonl")
    led.append({"name": "a"})
    with open(led.path, "ab") as f:
        f.write('{"reason": "速'.encode("utf-8")[:-1])
    assert [r["name"] for r in led.records()] == ["a"]
    assert led.skipped_lines() == 1
    led.append({"name": "b"})
    assert [r["name"] for r in led.records()] == ["a", "b"]


# M2. an interrupted run is not a failed baseline
@pytest.mark.parametrize("call", [1, 4])  # during the baseline, during the final check
def test_report_after_ctrl_c_says_interrupted(tmp_path, monkeypatch, capsys, call):
    monkeypatch.setattr(cli, "make_engine", lambda cfg: Sim(monkeypatch, interrupt_at=call))
    write_cfg(tmp_path, max_trials=1)
    out = tmp_path / "run"
    assert cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(out)]) == 130
    assert cli.main(["report", "--out", str(out)]) == 0
    assert text.VERDICT["interrupted"] in (out / "report.md").read_text(encoding="utf-8")


def test_report_of_a_killed_run_says_interrupted(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "make_engine", lambda cfg: Sim(monkeypatch))
    write_cfg(tmp_path, max_trials=1)
    out = tmp_path / "run"
    cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(out)])
    (out / "run.json").unlink()  # a run that was killed never wrote it
    cli.main(["report", "--out", str(out)])
    assert text.VERDICT["interrupted"] in (out / "report.md").read_text(encoding="utf-8")


# M3. a wrong questions path
def cfg_with_questions(tmp_path, path):
    write_cfg(tmp_path, max_trials=1)
    cfg = tmp_path / "cfg.toml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(FIXTURE_QUESTIONS.as_posix(), path.as_posix()),
                   encoding="utf-8")
    return str(cfg)


def test_wrong_questions_path_is_a_config_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "make_engine", lambda cfg: Sim(monkeypatch))
    cfg = cfg_with_questions(tmp_path, tmp_path / "nowhere.json")
    assert cli.main(["run", "--config", cfg, "--out", str(tmp_path / "run")]) == 1
    assert text.CONFIG_ERROR.split("{")[0] in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


def test_undecodable_questions_are_a_config_error(tmp_path):
    (tmp_path / "q.json").write_bytes('[{"item_id": "あ"}]'.encode("cp932"))
    with pytest.raises(ConfigError):
        load_questions(tmp_path / "q.json")


def test_setup_of_a_run_without_results_does_not_refuse(tmp_path, monkeypatch):
    out = tmp_path / "run"
    out.mkdir()
    (out / "setup.json").write_text('{"old": 1}', encoding="utf-8")
    assert Sim(monkeypatch).go(write_cfg(tmp_path, max_trials=1), out)["exit_code"] == 0
    assert "old" not in json.loads((out / "setup.json").read_text(encoding="utf-8"))


# M4. consoles that cannot show every character
def test_output_survives_a_console_without_japanese(monkeypatch):
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0


# M5. a string here would silently match nothing
def test_process_names_must_be_a_list():
    with pytest.raises(ConfigError, match="process_names"):
        strata_engine(free_port(), process_names="strata.exe")


# M6. a competitor that was not measured is tried again on resume
def test_skipped_competitor_is_measured_on_resume(tmp_path, monkeypatch):
    comp = '[[competitors]]\nname = "rival"\noverrides = { x = "1" }\n'
    cfg, out = write_cfg(tmp_path, competitors=comp, max_trials=1), tmp_path / "run"

    first = Sim(monkeypatch)
    first.wait_ready = lambda timeout_s: None if len(table(out).records()) == 2 else "sim"
    first.go(cfg, out)
    Sim(monkeypatch).go(cfg, out)
    Sim(monkeypatch).go(cfg, out)
    assert [r["status"] for r in table(out).find("competitor")] == ["start_failed", "ok"]


# M8. nothing on the GPU is a number, not "unknown"
def test_zero_slots_is_shown_and_compared(tmp_path):
    recs = records_no_difference()
    recs[0], recs[1] = slots(recs[0], 0), slots(recs[1], 4000)
    body = report(tmp_path, recs)
    assert next(l for l in body.splitlines() if l.startswith("| baseline-1 |")).endswith("| 0 |")
    assert text.UNEVEN_SLOTS.format(names="baseline-1, baseline-2", low=0, high=4000) in body


# M9. prompt reading speed is recorded (never used for the ranking)
def test_prompt_speed_is_recorded(fake_engine):
    url = fake_engine({"speed": 100, "broken": False})
    item = load_questions(FIXTURE_QUESTIONS)[0]
    r = client.run_quality(url, "fake", [item], 10, None)[0]
    assert r.prompt_tokens == len(build_messages(item)[1]["content"])
    assert 0 < r.prompt_s <= r.total_s


def test_prompt_speed_is_tokens_over_reading_time():
    def q(**kw):
        return QuestionResult(item_id="a", label=True, verdict=True, ok=True, tokens=5, gen_s=1.0, total_s=2.0,
                              **{"error": None, **kw})

    rows = [q(prompt_tokens=1000, prompt_s=0.5), q(prompt_tokens=2000, prompt_s=0.5),
            q(prompt_tokens=9000, prompt_s=0.1, error="cut"), q()]
    assert summarize(rows)["prompt_tps"] == 3000
    assert summarize([q()])["prompt_tps"] is None


def test_prompt_speed_is_in_the_table(tmp_path, monkeypatch):
    Sim(monkeypatch).go(write_cfg(tmp_path, max_trials=1), tmp_path / "run")
    first = table(tmp_path / "run").records()[0]
    assert "prompt_tps" in first and {"prompt_tokens", "prompt_s"} <= set(first["questions"][0])
