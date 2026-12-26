"""Another program takes GPU memory just while the engine starts (seen on 2026-12-26: 3000 parts planned, 0 placed)."""
import dataclasses

import pytest

from yonabe_tune import probe, text
from yonabe_tune.engines import strata
from yonabe_tune.ledger import Ledger, tried_keys
from yonabe_tune.report import summary_from_records, write_report
from yonabe_tune.room import crowded_out

from conftest import fake_strata_cmd, free_port
from test_fixes_5_8 import strata_engine
from test_minors_9_11 import Sim
from test_runner import write_cfg

PLAN = ("strata generate: expert cache auto: 7.27 GiB free, 3686 MiB reserved (+178 MiB for the draft head, "
        "+192 MiB for what is allocated after the cache) -> 3000 slots\n")
SHRUNK = "strata generate: only 531 MiB free once the slots are written (need 4056 MiB); shrinking the expert cache\n"
NONE_LEFT = PLAN + SHRUNK + "strata generate: pre-filled 0 of 0 slots from the profile in 0.0 s (0 MB/s)\n"
USUAL = PLAN + SHRUNK + "strata generate: expert cache 2300 slots, 2.50 GiB of VRAM; policy is\n"


# ---- what counts as crowded out ----
@pytest.mark.parametrize("parts, seen, crowded", [
    ((3000, 0), [], True), ((3526, 330), [], True), ((4765, 2851), [], True),  # the three bad starts
    ((4170, 3135), [], False), ((3000, 3000), [], False),                      # the lowest and highest good ones
    ((3000, 2000), [], False), ((3000, 1999), [], True),
    (None, [], False), ((0, 0), [], False),
    ((3000, 1500), [1450], False), ((3000, 1500), [100], True),  # the same again: that is how this PC is
    ((3000, 0), [0], False), ((3000, 1500), [1450, 100], True),  # only the start just before counts
])
def test_crowded_out(parts, seen, crowded):
    assert crowded_out(parts, seen) is crowded


# ---- reading Strata's log ----
@pytest.mark.parametrize("log_text, placed, info", [
    (NONE_LEFT, (3000, 0), {"gpu_slots": 0}), (USUAL, (3000, 2300), {"gpu_slots": 2300}),
    ("strata generate: session is up\n", None, {}), (PLAN, None, {}),
])
def test_strata_says_how_many_parts_were_planned_and_placed(tmp_path, monkeypatch, log_text, placed, info):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    log = tmp_path / "Strata" / "launch" / "m-64k.engine.log"
    log.parent.mkdir(parents=True)
    log.write_text(USUAL, encoding="utf-8")  # an earlier start
    cmd, _ = fake_strata_cmd(tmp_path)
    eng = strata_engine(free_port(), strata_cmd=str(cmd))
    assert eng.placed() is None
    eng.start({"mtp": True, "context": "64k", "ja_head": False}, {}, tmp_path / "l.log")
    eng._proc.wait(20)
    with open(log, "a", encoding="utf-8") as f:
        f.write(log_text)
    assert eng.placed() == placed and eng.run_info() == info
    eng.stop()


# ---- the night ----
@pytest.fixture
def night(tmp_path, monkeypatch):
    """parts(start number, settings) -> what the engine placed. Returns (summary, rows, sim)."""
    def go(parts, hours=1.0, **kw):
        cfg = write_cfg(tmp_path, **kw)
        cfg = dataclasses.replace(cfg, budget=dataclasses.replace(cfg.budget, max_hours=hours))
        sim = Sim(monkeypatch)
        sim.stops = 0
        plain = sim.stop
        sim.placed = lambda: parts(len(sim.logs), sim.settings)

        def stop():
            sim.stops += 1
            return plain()
        sim.stop = stop
        summary = sim.go(cfg, tmp_path / "run")
        return summary, Ledger(tmp_path / "run" / "results.jsonl").records(), sim
    return go


def test_a_crowded_start_is_repeated_and_not_measured(night):
    _, rows, sim = night(lambda n, s: (3000, 0) if n == 1 else (3000, 2300))
    assert all(r["status"] == "ok" for r in rows)
    assert rows[0]["name"] == "baseline-1" and rows[0]["crowded_starts"] == [0]
    assert len(sim.logs) == len(rows) + 1 and sim.calls == len(rows), "nothing was asked at the bad start"
    assert not any("crowded_starts" in r for r in rows[1:])


def test_the_same_low_number_again_is_how_this_pc_is(night):
    summary, rows, _ = night(lambda n, s: (3000, 1000))
    assert summary["verdict"] == "faster" and all(r["status"] == "ok" for r in rows)


def crowded_at(speed):
    return lambda n, s: (3000, 100 * (n % 7)) if s["speed"] == speed else (3000, 2300)


def test_settings_never_started_properly_are_no_result(night, tmp_path):
    summary, rows, sim = night(crowded_at(200))
    lost = [r for r in rows if r["status"] == "off_conditions"]
    assert lost and all(r["settings"]["speed"] == 200 and r.get("tps") is None for r in lost)
    assert len(lost[0]["crowded_starts"]) == 3 and lost[0]["key"] not in tried_keys(rows)
    assert summary["best"]["settings"]["speed"] == 150
    body = write_report(tmp_path, summary_from_records(rows), rows, "fake").read_text(encoding="utf-8")
    assert text.CROWDED_OUT.format(placed=lost[0]["crowded_starts"][-1], planned=3000) in body


def test_it_costs_no_try(night):
    _, rows, _ = night(crowded_at(200), hours=100, max_trials=2)
    search = [r for r in rows if r["phase"] == "search"]
    assert sum(r["status"] == "ok" for r in search) == 2


def test_only_crowded_starts_end_the_search(night):
    _, rows, _ = night(lambda n, s: (3000, 2300) if s["speed"] == 50 else (3000, 100 * (n % 7)), hours=100, max_trials=2)
    assert [r["status"] for r in rows if r["phase"] == "search"] == ["off_conditions"] * 2


def test_an_engine_that_does_not_stop_after_a_crowded_start(night, monkeypatch):
    monkeypatch.setattr(Sim, "stop", lambda self: False)
    summary, rows, sim = night(lambda n, s: (3000, 0))
    assert summary["verdict"] == "engine_stuck" and len(sim.logs) == 1 and sim.calls == 0
    assert rows[0]["status"] == "off_conditions"


def test_the_report_counts_repeated_starts(night, tmp_path):
    _, rows, _ = night(lambda n, s: (3000, 0) if n in (1, 4) else (3000, 2300))
    body = write_report(tmp_path, summary_from_records(rows), rows, "fake").read_text(encoding="utf-8")
    assert text.CROWDED_STARTS.format(n=2) in body
    clean = [{k: v for k, v in r.items() if k != "crowded_starts"} for r in rows]
    body = write_report(tmp_path, summary_from_records(clean), clean, "fake").read_text(encoding="utf-8")
    assert text.CROWDED_STARTS.split("{")[0] not in body


# ---- another program at the moment the budget is checked ----
@pytest.mark.parametrize("readings, missed_by", [
    ([1000, 4000], 0),             # gone at the next look: not the engine
    ([1000, 1100, 1000], 1900),     # still there: count it, by the smallest reading
    ([4000], 0),
])
def test_the_budget_is_judged_by_what_stays(monkeypatch, readings, missed_by):
    eng = strata_engine(free_port())
    eng.gpu_budget_mib, eng._free_before = 6000, 9000
    left = list(readings)
    monkeypatch.setattr(probe, "gpu_free_mib", lambda: left.pop(0))
    monkeypatch.setattr(strata.time, "sleep", lambda s: None)
    assert eng._budget_missed_by({"set.vram-reserve-mib": 0}) == missed_by
    assert left == []
