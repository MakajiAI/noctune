"""Gaps found by the first run on a real engine (2026-12-19)."""
import pytest

from yonabe_tune import text
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records, write_report

from conftest import fake_strata_cmd, free_port
from test_fixes_5_8 import strata_engine
from test_minors_9_11 import Sim
from test_report_cli import records_no_difference, row
from test_runner import write_cfg

BASE = {"mtp": True, "context": "64k", "ja_head": False}
OLD = "strata generate: expert cache 1111 slots, 1.10 GiB of VRAM; policy is\n"
NEW = "strata generate: expert cache 4948 slots, 5.45 GiB of VRAM; policy is\n"


def report(tmp_path, recs):
    return write_report(tmp_path, summary_from_records(recs), recs, "fake").read_text(encoding="utf-8")


def slots(rec, n):
    return {**rec, "engine_info": {"gpu_slots": n}}


# the competitor was measured but had no place in the report
def test_report_shows_the_competitor(tmp_path):
    recs = records_no_difference()
    recs.insert(2, row(10, "competitor", "strata-tune-quick", 20, 51.5))
    section = report(tmp_path, recs).split(text.H_COMPETITOR)[1].split("\n## ")[0]
    assert "strata-tune-quick" in section and "51.5" in section and "4/4" in section


def test_report_without_competitors_says_none(tmp_path):
    section = report(tmp_path, records_no_difference()).split(text.H_COMPETITOR)[1].split("\n## ")[0]
    assert text.NONE_LINE in section


# the engine's GPU share differs between launches and moves the speed
def test_strata_reports_gpu_slots_of_this_launch_only(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    logs = tmp_path / "Strata" / "launch"
    logs.mkdir(parents=True)
    log = logs / "m-64k.engine.log"
    log.write_text(OLD, encoding="utf-8")
    cmd, _ = fake_strata_cmd(tmp_path, launch=f"echo   Engine log     {log}   (follow it: strata logs --follow)")
    eng = strata_engine(free_port(), strata_cmd=str(cmd))

    eng.start(BASE, {}, tmp_path / "l.log")
    eng._proc.wait(20)
    assert eng.run_info() == {}, "a line from an earlier launch must not be used"
    with open(log, "a", encoding="utf-8") as f:
        f.write(NEW)
    assert eng.run_info() == {"gpu_slots": 4948}
    eng.stop()


def test_strata_without_an_engine_log_reports_nothing(tmp_path):
    cmd, _ = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    assert eng.run_info() == {}
    eng.start(BASE, {}, tmp_path / "l.log")
    eng._proc.wait(20)
    assert eng.run_info() == {}
    eng.stop()


def test_runner_keeps_what_the_engine_said(tmp_path, monkeypatch):
    sim = Sim(monkeypatch)
    sim.run_info = lambda: {"gpu_slots": 4000 + sim.calls}
    sim.go(write_cfg(tmp_path), tmp_path / "run")
    rows = Ledger(tmp_path / "run" / "results.jsonl").records()
    assert [r["engine_info"]["gpu_slots"] for r in rows] == [4001 + i for i in range(len(rows))]


@pytest.mark.parametrize("last, warned", [(4443, True), (4838, False)])
def test_report_warns_when_the_same_settings_got_uneven_gpu_slots(tmp_path, last, warned):
    recs = records_no_difference()
    recs[5:] = [slots(r, n) for r, n in zip(recs[5:], (5003, 4838, 4838, last))]
    body = report(tmp_path, recs)
    note = text.UNEVEN_SLOTS.format(names="confirm-1-base, confirm-4-base", low=last, high=5003)
    assert (note in body) is warned
    assert "5003" in body.split(text.H_CONFIRM)[1].split("\n## ")[0], "the table shows the numbers"


def test_slots_that_differ_only_between_settings_are_not_blamed_on_luck(tmp_path):
    recs = records_no_difference()
    recs[0], recs[1], recs[2] = slots(recs[0], 4318), slots(recs[1], 4345), slots(recs[2], 4948)
    assert text.UNEVEN_SLOTS.split("{")[0] not in report(tmp_path, recs)
    recs[5:] = [slots(r, n) for r, n in zip(recs[5:], (4400, 5000, 5000, 4400))]
    body = report(tmp_path, recs)
    assert text.UNEVEN_SLOTS.split("{")[0] not in body
    assert text.CANDIDATE_SLOTS.format(base=4400, cand=5000) in body


def test_report_is_silent_when_the_engine_gives_no_slots(tmp_path):
    body = report(tmp_path, records_no_difference())
    assert text.H_NOTES not in body
