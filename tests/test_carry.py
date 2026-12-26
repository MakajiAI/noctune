"""From one night to the next: the confirmed settings, the first baseline's answers, and the earlier results."""
import json

import pytest

from yonabe_tune import carry
from yonabe_tune.confirm import candidate_id
from yonabe_tune.ledger import Ledger
from yonabe_tune.space import key

SETUP = {"engine": {"kind": "sim"}, "space": {"speed": {}}, "floors": {}, "questions_sha256": "q", "engine_info": {"v": 1},
         "baseline": {"speed": 50}, "competitors": [], "seed": 1, "gpu_budget_mib": 8000}
ORIGIN = {"speed": 50}


def row(name, phase, speed, tps=None, correct=32, status="ok", budget=8000, **more):
    s = {"speed": speed}
    return {"name": name, "phase": phase, "status": status, "tps": float(tps or speed), "correct": correct, "total": 32,
            "settings": s, "overrides": {}, "key": key(s), "gpu_budget_mib": budget, **more}


def night_rows(base, best, base_correct=32, best_correct=32, budget=8000, **kw):
    confirm = [(1, "base", base), (2, "cand", best), (3, "cand", best), (4, "base", base)]
    return [row("baseline-1", "baseline", base, correct=base_correct, budget=budget),
            row("baseline-2", "baseline", base, correct=base_correct, budget=budget),
            row("search-1", "search", best, correct=best_correct, budget=budget, **kw),
            row("check-1", "check", base, correct=base_correct, budget=budget)] + [
        row(f"confirm-{i}-{role}", "confirm", speed, correct=best_correct if role == "cand" else base_correct, budget=budget,
            role=role, confirm_for=key({"speed": best})) for i, role, speed in confirm]


@pytest.fixture
def home(tmp_path):
    def add(rows, setup=None, stopped=None, done=True, origin=ORIGIN, baseline=None, standard=None):
        n = len(list(tmp_path.glob("night-*"))) + 1
        out = tmp_path / f"night-{n:03d}"
        out.mkdir()
        led = Ledger(out / "results.jsonl")
        for r in rows:
            led.append(r)
        (out / "setup.json").write_text(json.dumps({**SETUP, "baseline": baseline or origin, **(setup or {})}), encoding="utf-8")
        carry.save(out, carry.Start(origin=origin, baseline=baseline or origin, taken_from=None, standard=standard))
        if done:
            (out / "run.json").write_text(json.dumps({"engine": "sim", "stopped": stopped}), encoding="utf-8")
        return out
    add.path = tmp_path
    return add


def start(home, setup=None, budget=8000, origin=ORIGIN):
    return carry.next_start(home.path, {**SETUP, **(setup or {})}, origin, budget)


def test_the_first_night_starts_from_the_config(home):
    s = start(home)
    assert (s.baseline, s.taken_from, s.standard) == (ORIGIN, None, None)


def test_a_confirmed_setting_is_the_next_baseline(home):
    home(night_rows(50, 80))
    s = start(home)
    assert (s.baseline, s.taken_from, s.origin) == ({"speed": 80}, "night-001", ORIGIN)


def test_the_last_confirmed_setting_counts_even_when_a_later_night_found_nothing(home):
    home(night_rows(50, 80))
    home(night_rows(80, 70), baseline={"speed": 80})
    assert start(home).baseline == {"speed": 80} and start(home).taken_from == "night-001"
    home(night_rows(80, 120), baseline={"speed": 80})
    assert start(home).baseline == {"speed": 120}


def test_what_was_not_confirmed_is_not_carried_over(home):
    home(night_rows(50, 80, best_correct=30))      # too many wrong answers
    home(night_rows(50, 80)[:5])                   # no final check
    home(night_rows(50, 80), stopped="no_room")    # not finished
    home(night_rows(50, 80), done=False)
    assert start(home).baseline == ORIGIN


@pytest.mark.parametrize("change", [{"questions_sha256": "other"}, {"space": {"speed": {"high": 9}}}, {"engine_info": {"v": 2}},
                                    {"floors": {"speed": "9"}}, {"engine": {"kind": "other"}}])
def test_nights_under_other_conditions_are_not_used(home, change):
    home(night_rows(50, 80), setup=change)
    assert start(home).baseline == ORIGIN and carry.earlier(home.path, SETUP, ORIGIN, 8000) == []


def test_another_budget_or_another_first_baseline_is_another_story(home):
    home(night_rows(50, 80, budget=4000))
    home(night_rows(60, 90), origin={"speed": 60})
    assert start(home).baseline == ORIGIN
    assert start(home, budget=4000).baseline == {"speed": 80}


@pytest.mark.parametrize("change", [{"seed": 7}, {"head": {"kind": "command"}}, {"competitors": [["x", {}, {}]]}])
def test_seed_head_and_competitors_may_differ(home, change):
    home(night_rows(50, 80), setup=change)
    assert start(home).baseline == {"speed": 80}


def test_a_winner_with_overrides_cannot_become_the_baseline(home):
    rows = night_rows(50, 80, overrides={"--tune": "quick"})
    for r in rows:
        if r["phase"] == "confirm":
            r["confirm_for"] = candidate_id(rows[2])
    home(rows)
    assert start(home).baseline == ORIGIN


def test_the_standard_is_every_run_of_the_first_baseline(home):
    home(night_rows(50, 80, base_correct=32))                    # 5 runs of the first baseline: 32
    home(night_rows(80, 90, base_correct=31), baseline={"speed": 80})  # none of it
    assert start(home).standard == 32
    home(night_rows(50, 80, base_correct=30)[:2], stopped="no_room")
    assert start(home).standard == pytest.approx((5 * 32 + 2 * 30) / 7)


def test_earlier_nights_are_told_with_their_own_percentages(home):
    home(night_rows(50, 80))
    [n] = carry.earlier(home.path, SETUP, ORIGIN, 8000)
    assert n.name == "night-001" and n.verdict == "faster" and n.baseline == ORIGIN
    assert [r["name"] for r in n.rows if r["phase"] == "search"] == ["search-1"]


def test_folders_count_on_and_an_unfinished_night_is_continued(home):
    assert carry.folder(home.path) == (home.path / "night-001", False)
    home(night_rows(50, 80))
    assert carry.folder(home.path) == (home.path / "night-002", False)
    home(night_rows(50, 80)[:3], done=False)
    assert carry.folder(home.path) == (home.path / "night-002", True)
    (home.path / "night-002" / "run.json").write_text('{"stopped": "no_room"}', encoding="utf-8")
    assert carry.folder(home.path) == (home.path / "night-002", True)


def test_the_start_of_a_night_is_kept_for_its_continuation(home, tmp_path):
    s = carry.Start(origin=ORIGIN, baseline={"speed": 80}, taken_from="night-001", standard=31.5)
    out = tmp_path / "night-009"
    carry.save(out, s)
    assert carry.load(out) == s and carry.load(tmp_path / "none") is None
