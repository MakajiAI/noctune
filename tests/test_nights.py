"""Several nights in a row, and waiting for a GPU nobody uses. Simulated engine, clock and GPU."""
import dataclasses
import json

import pytest

from yonabe_tune import carry, client, room, text
from yonabe_tune.carry import load
from yonabe_tune.heads import RandomHead
from yonabe_tune.nights import night
from yonabe_tune.ledger import Ledger

from test_minors_9_11 import Sim
from test_runner import FINE, write_cfg


class Head(RandomHead):
    """Notes what it was given and leaves notes itself."""
    def __init__(self, seed, past, notes, log):
        super().__init__(seed, set().union(*(carry.tried(n) for n in past)))
        self.past, self.notes, self.log = past, notes, log
        log.append({"past": [n.name for n in past], "notes": notes})

    def write_notes(self, n, space):
        self.log[-1]["wrote_about"] = n.name
        return f"notes after {n.name}"


@pytest.fixture
def series(tmp_path, monkeypatch):
    class Series:
        home = tmp_path / "series"
        minute = 0.0

        def go(self, *, busy=lambda t: False, util=None, gain=lambda s: s["speed"], correct=lambda call, s: 4, idle=None,
               max_trials=2, interrupt_at=None, hours=3, notes=True, competitors="", baseline=50, own_engine=lambda t: False,
               free=lambda t: 11000, fail=lambda call: None, quit_at=None):
            cfg = write_cfg(tmp_path, speeds=tuple(range(50, 250, 10)), max_trials=max_trials, competitors=competitors,
                            baseline_speed=baseline)
            cfg = dataclasses.replace(cfg, budget=dataclasses.replace(cfg.budget, max_hours=hours),
                                      machine=dataclasses.replace(cfg.machine, gpu_budget_mib=8000))
            sim = self.sim = Sim(monkeypatch, trial_s=300, interrupt_at=interrupt_at,
                                 answer=lambda call, s: (gain(s), correct(call, s), fail(call)))
            sim.now = self.minute * 60
            begin = sim.now
            now = lambda: (sim.now - begin) / 60  # noqa: E731
            sim.already_running = lambda: own_engine(now())
            self.said, self.heads, self.started, plain = [], [], [], sim.start
            sim.start = lambda *a: (self.started.append(now()), plain(*a))
            load_of = util or (lambda t: 60 if busy(t) else 3)
            snap = lambda apps: {**FINE, "gpu_free_mib": free(now()), "gpu_used_mib": 900, "gpu_util": load_of(now())}  # noqa: E731

            def make_head(c, out, past, notes_text):
                return Head(c.seed, past, notes_text, self.heads) if notes else RandomHead(c.seed)

            def sleep(s):
                sim.now += s
                if quit_at is not None and now() >= quit_at:
                    room.send_answer(self.home / "night-001", "quit")

            try:
                self.out, self.summary = night(cfg, self.home, sim, make_head, idle_min=idle, clock=lambda: sim.now, snap=snap,
                                               say=self.said.append, sleep=sleep)
            finally:
                self.minute = sim.now / 60
            self.rows = Ledger(self.out / "results.jsonl").records()
            return self

        def names(self):
            return [p.name for p in sorted(self.home.glob("night-*"))]
    return Series()


# ---------- one night after another ----------
def test_each_night_starts_from_what_the_last_one_confirmed(series):
    first = series.go()
    best = first.summary["best"]["settings"]
    assert first.summary["verdict"] == "faster" and best["speed"] > 50
    second = series.go()
    assert series.names() == ["night-001", "night-002"]
    assert second.rows[0]["settings"] == best and load(second.out).taken_from == "night-001"
    assert text.NIGHT_FROM.format(name="night-002", source="night-001") in "\n".join(second.said)


def test_the_speed_only_climbs_and_the_overview_shows_it(series):
    speeds = [series.go().rows[0]["settings"]["speed"] for _ in range(4)]
    assert speeds == sorted(speeds) and speeds[-1] > speeds[0]
    table = (series.home / "nights.md").read_text(encoding="utf-8")
    assert all(f"| night-00{i} |" in table for i in range(1, 5)) and "%" in table


def test_a_night_does_not_repeat_what_earlier_nights_measured(series):
    a = {r["key"] for r in series.go().rows if r["phase"] == "search"}
    b = {r["key"] for r in series.go().rows if r["phase"] == "search"}
    assert not a & b


def test_results_and_notes_are_handed_on(series):
    series.go()
    assert series.heads[0] == {"past": [], "notes": "", "wrote_about": "night-001"}
    assert (series.home / "night-001" / "notes.md").read_text(encoding="utf-8") == "notes after night-001"
    series.go()
    assert series.heads[0] == {"past": ["night-001"], "notes": "notes after night-001", "wrote_about": "night-002"}


def test_the_old_notes_stay_when_no_new_ones_were_written(series):
    series.go()
    series.go(notes=False)
    series.go()
    assert series.heads[0]["notes"] == "notes after night-001"


def test_answers_may_not_get_worse_night_by_night(series):
    """Each step loses little against its own baseline; together it would be too much."""
    worse = lambda call, s: 4 if s["speed"] == 50 else 3  # noqa: E731
    n = series.go(correct=worse)
    assert n.summary["verdict"] == "quality_failed"
    assert series.go(correct=worse).rows[0]["settings"] == {"speed": 50}


def test_the_first_baseline_still_counts_on_later_nights(series):
    """On the second night everything misses a question, the new baseline too: only the first one shows it."""
    series.go()
    fast = '[[competitors]]\nname = "fast"\nsettings = { speed = 240 }\n'
    assert series.go(correct=lambda call, s: 3, competitors=fast).summary["verdict"] == "quality_failed"


def test_a_night_that_was_cut_off_goes_on_as_it_began(series):
    series.go()
    with pytest.raises(KeyboardInterrupt):
        series.go(interrupt_at=3)
    start = load(series.home / "night-002")
    n = series.go()
    assert series.names() == ["night-001", "night-002"] and load(n.out) == start
    assert n.rows[0]["settings"] == start.baseline and n.summary["verdict"] is not None
    assert n.heads[0]["past"] == ["night-001"], "not the night itself"
    assert text.NIGHT_RESUMED.format(name="night-002") in "\n".join(n.said)


def test_a_cut_off_night_with_another_config_is_left_and_a_new_one_begins(series):
    with pytest.raises(KeyboardInterrupt):
        series.go(interrupt_at=3)
    n = series.go(baseline=60)
    assert series.names() == ["night-001", "night-002"] and n.rows[0]["settings"] == {"speed": 60}
    assert series.go(baseline=60).out.name == "night-003"


def test_a_competitor_that_became_the_baseline_is_not_measured_again(series):
    comp = '[[competitors]]\nname = "old best"\nsettings = { speed = 240 }\n'
    first = series.go(competitors=comp)
    assert first.summary["best"]["name"] == "old best" and first.summary["verdict"] == "faster"
    second = series.go(competitors=comp)
    assert second.rows[0]["settings"] == {"speed": 240}
    assert not [r for r in second.rows if r["phase"] == "competitor"]


# ---------- starting when nobody uses the GPU ----------
def test_it_starts_after_ten_quiet_minutes(series):
    n = series.go(busy=lambda t: t < 45, idle=10)
    assert 53 <= n.started[0] <= 57 and n.summary["verdict"] == "faster"


def test_short_pauses_are_not_idle(series):
    n = series.go(busy=lambda t: t < 60 and t % 8 < 4, idle=10)
    assert n.started[0] >= 64


def test_a_quiet_gpu_with_too_little_memory_or_a_running_engine_is_not_idle(series):
    assert series.go(free=lambda t: 5000 if t < 30 else 11000, idle=10).started[0] >= 39.5
    assert series.go(own_engine=lambda t: t < 30, idle=10).started[0] >= 39.5


def test_now_and_then_a_busy_moment_does_not_matter(series):
    n = series.go(util=lambda t: 40 if int(t * 4) % 20 == 0 else 2, idle=10)
    assert n.started[0] <= 12


def test_when_the_owner_comes_back_the_next_trial_waits(series, toasts):
    n = series.go(busy=lambda t: 18 <= t < 80, idle=10)
    assert not [t for t in n.started if 18 <= t < 80]
    assert n.summary["verdict"] == "faster" and toasts == [], "somebody who works must not be disturbed"


def test_a_very_long_pause_is_not_the_end_of_the_night(series):
    n = series.go(busy=lambda t: 18 <= t < 600, idle=10, hours=3)
    assert series.names() == ["night-001"] and n.summary["verdict"] == "faster"
    assert min(t for t in n.started if t > 18) >= 608


def test_quit_is_quit_even_when_waiting_for_an_idle_gpu(series):
    n = series.go(busy=lambda t: t >= 18, idle=10, quit_at=60)
    assert n.summary["verdict"] == "no_room" and 60 <= n.minute <= 61


def test_without_when_idle_nothing_waits_for_a_quiet_gpu(series):
    assert series.go(busy=lambda t: True).started[0] == 0


def test_a_failed_night_is_not_repeated_for_ever(series):
    n = series.go(idle=10, fail=lambda call: "boom")
    assert n.summary["verdict"] == "baseline_failed" and n.sim.calls == 2


def test_the_command_line_runs_a_night(tmp_path, monkeypatch, capsys):
    from yonabe_tune import cli
    sim = Sim(monkeypatch)
    monkeypatch.setattr(cli, "make_engine", lambda cfg: sim)
    write_cfg(tmp_path, max_trials=1)
    home = tmp_path / "s"
    argv = ["night", "--config", str(tmp_path / "cfg.toml"), "--home", str(home)]
    assert cli.main(argv) == 0 and cli.main(argv) == 0
    assert {p.name for p in home.iterdir()} == {"night-001", "night-002", "nights.md"}
    for name in ("report.md", "best.txt", "run.json", "night.json"):
        assert (home / "night-002" / name).exists()
    assert json.loads((home / "night-002" / "run.json").read_text(encoding="utf-8"))["stopped"] is None
    report = (home / "night-002" / "report.md").read_text(encoding="utf-8")
    assert "night-001" in report, "says where its baseline comes from"
    assert client.run_quality == sim.run_quality
