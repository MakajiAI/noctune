"""A night on a PC that other programs use too. Simulated engine, clock and GPU."""
import dataclasses

import pytest

from yonabe_tune import room, text
from yonabe_tune.engines.base import EngineBusy
from yonabe_tune.heads import RandomHead
from yonabe_tune.ledger import Ledger
from yonabe_tune.runner import EXIT_OK, EXIT_STOPPED, run

from test_minors_9_11 import Sim
from test_runner import FINE, write_cfg

TRIAL_MIN = 5


class Head(RandomHead):
    asked = 0

    def propose(self, history, space, remaining):
        self.asked += 1
        self.asked_at.append(self.minute())
        self.history = history
        return super().propose(history, space, remaining)


@pytest.fixture
def night(tmp_path, monkeypatch):
    """free(minute) -> free GPU MiB. answers: {minute: word}. Speeds follow the budget, as with a real engine."""
    class Night:
        out = tmp_path / "run"

        def go(self, free, answers=None, ram=lambda t: 64.0, own_engine=lambda t: False, refuse=lambda t: False, ai=False, hours=3, **machine):
            cfg = write_cfg(tmp_path, speeds=(50, 100, 150, 200, 250), max_trials=4)
            cfg = dataclasses.replace(
                cfg, budget=dataclasses.replace(cfg.budget, max_hours=hours),
                head=dataclasses.replace(cfg.head, kind="command", argv=["ai"], tools_off=True) if ai else cfg.head,
                machine=dataclasses.replace(cfg.machine, **{"gpu_reserve_mib": 4000, "ram_min_free_gib": 4.0, **machine}))
            sim = self.sim = Sim(monkeypatch, trial_s=TRIAL_MIN * 60)
            sim.now = getattr(self, "until", 0.0)
            begin = sim.now
            minute = lambda: (sim.now - begin) / 60  # noqa: E731
            sim.answer = lambda call, s: (s["speed"] * (sim.gpu_budget_mib or 8000) / 8000, 4, None)
            sim.already_running = lambda: own_engine(minute())
            plain, self.budgets, self.started_at = sim.start, [], []

            def start(settings, overrides, log_path):
                if own_engine(minute()) or refuse(minute()):
                    raise EngineBusy("running")
                self.budgets.append(sim.gpu_budget_mib)
                self.started_at.append(minute())
                plain(settings, overrides, log_path)
                taken[0] = 6500
            sim.start = start
            taken = [0]  # what the engine itself holds while it runs
            sim.stop = lambda: taken.__setitem__(0, 0) is None
            due = dict(answers or {})

            def sleep(s):
                sim.now += s
                for t in [t for t in due if minute() >= t]:
                    room.send_answer(self.out, due.pop(t))

            snap = lambda apps: {**FINE, "gpu_used_mib": 12000 - free(minute()) + taken[0],  # noqa: E731
                                 "gpu_free_mib": free(minute()) - taken[0],
                                 "gpu_util": 30, "ram_free_gib": ram(minute())}
            self.said, self.head = [], Head(cfg.seed)
            self.head.asked_at, self.head.minute = [], minute
            self.summary = run(cfg, self.out, self.head, sim, clock=lambda: sim.now, snap=snap,
                               say=self.said.append, sleep=sleep)
            self.until = sim.now
            self.rows = Ledger(self.out / "results.jsonl").records()
            return self

        def names(self, phase):
            return [r["name"] for r in self.rows if r["phase"] == phase]
    return Night()


busy = lambda a, b, less=5000, more=11000: (lambda t: less if a <= t < b else more)  # noqa: E731


def test_with_room_nothing_is_asked_and_every_trial_has_the_same_budget(night, toasts):
    n = night.go(lambda t: 11000 if t < 12 else 9000)
    assert n.summary["exit_code"] == EXIT_OK and toasts == []
    assert set(n.budgets) == {8000} and {r["gpu_budget_mib"] for r in n.rows} == {8000}


def test_a_busy_hour_costs_no_trial_and_no_question_to_the_ai(night, toasts):
    n = night.go(busy(12, 72), ai=True)
    assert n.names("search") == ["search-1", "search-2", "search-3", "search-4"]
    assert all(r["status"] == "ok" for r in n.rows) and n.head.asked == 4
    assert not [t for t in n.started_at if 12 <= t < 72]
    assert n.summary["verdict"] == "faster" and set(n.budgets) == {8000}
    [(title, body)] = toasts
    assert "4.9" in body and "30" in body, "free memory and GPU load"


def test_a_short_spike_is_waited_out_without_a_notification(night, toasts):
    n = night.go(busy(15, 15.5))
    assert toasts == [] and Ledger(n.out / "waits.jsonl").records()


def test_waiting_time_is_not_part_of_the_trial(night):
    n = night.go(busy(12, 72))
    assert all(r["elapsed_s"] == TRIAL_MIN * 60 for r in n.rows)


def test_continue_starts_over_with_a_smaller_budget(night):
    """Two trials at 8000 are done; after that only 5000 are free for good."""
    n = night.go(busy(20, 999), {30: "continue"})
    assert sorted(set(n.budgets)) == [4352, 8000]
    small = [r for r in n.rows if r["gpu_budget_mib"] == 4352]
    assert [r["name"] for r in small[:2]] == ["baseline-1", "baseline-2"]
    assert len([r for r in small if r["phase"] == "search"]) == 4, "a new budget is a new count"
    assert n.summary["verdict"] == "faster" and n.summary["best"]["gpu_budget_mib"] == 4352
    assert all(r["gpu_budget_mib"] == 4352 for r in n.head.history), "the AI is not shown speeds of another budget"


def test_a_pc_that_is_full_from_the_start(night):
    n = night.go(lambda t: 7157, {1: "continue"})
    assert set(n.budgets) == {6400} and n.summary["exit_code"] == EXIT_OK


def test_wait_keeps_waiting_and_may_be_changed_later(night):
    n = night.go(busy(12, 999), {14: "wait", 40: "continue"})
    assert min(t for t, b in zip(n.started_at, n.budgets) if b == 4352) >= 40


def test_quit_ends_the_night_and_a_resume_goes_on(night):
    n = night.go(busy(12, 999), {14: "quit"})
    assert (n.summary["verdict"], n.summary["exit_code"]) == ("no_room", EXIT_STOPPED)
    before = len(n.rows)
    assert all(r["status"] == "ok" for r in n.rows)
    n = night.go(lambda t: 11000)
    assert n.summary["verdict"] == "faster" and n.names("baseline") == ["baseline-1", "baseline-2"] and len(n.rows) > before


def test_a_resume_keeps_the_smaller_budget(night):
    night.go(busy(12, 999), {13: "continue", 30: "quit"}, ram=lambda t: 1.0 if t > 25 else 64.0)
    n = night.go(lambda t: 11000)
    assert set(n.budgets) == {4352}
    assert [r["name"] for r in n.rows if r["gpu_budget_mib"] == 4352 and r["phase"] == "baseline"] == ["baseline-1", "baseline-2"]


def test_without_an_answer_it_ends_at_the_time_limit(night):
    n = night.go(busy(12, 9999), hours=2)
    assert n.summary["verdict"] == "no_room" and 120 <= n.sim.now / 60 <= 121
    assert not (n.out / room.QUESTION_FILE).exists()


def test_the_owner_may_decide_beforehand(night, toasts):
    n = night.go(busy(12, 9999), when_short="continue", wait_for_quiet_min=10)
    first_small = min(t for t, b in zip(n.started_at, n.budgets) if b == 4352)
    assert 22 <= first_small <= 26 and n.summary["verdict"] == "faster"
    toasts.clear()


def test_decided_to_wait_means_no_notification(night, toasts):
    n = night.go(busy(12, 72), when_short="wait")
    assert toasts == [] and n.summary["verdict"] == "faster"


@pytest.mark.parametrize("what", ["engine", "ram"])
def test_continue_is_not_possible_for_other_reasons(night, what):
    """The owner's own engine, or too little RAM: wait or quit only. Nothing is started meanwhile."""
    kw = {"own_engine": busy(12, 72, True, False)} if what == "engine" else {"ram": busy(12, 72, 1.0, 64.0)}
    n = night.go(lambda t: 11000, {20: "continue"}, ai=True, **kw)
    assert not [t for t in n.started_at if 12 <= t < 72] and set(n.budgets) == {8000}
    assert len(n.names("search")) == 4 and n.head.asked == 4 and n.summary["verdict"] == "faster"


def test_an_engine_that_appears_only_at_the_start_is_waited_for(night, toasts):
    """already_running() sees nothing, start() does: no endless loop and no lost trial."""
    n = night.go(lambda t: 11000, refuse=busy(0.5, 9999, True, False), hours=1)
    assert n.summary["verdict"] == "no_room" and n.sim.now / 60 <= 61
    assert len(toasts) == 1 and len(Ledger(n.out / "waits.jsonl").records()) == 1


def test_every_wait_is_recorded(night):
    n = night.go(busy(20, 999), {30: "continue"})
    [w] = Ledger(n.out / "waits.jsonl").records()
    assert w["answer"] == "continue" and 5 <= w["minutes"] <= 11 and w["budget_mib"] == 8000 and w["reasons"]


def test_what_the_engine_really_took_is_recorded(night):
    n = night.go(lambda t: 11000)
    assert {r["gpu_taken_mib"] for r in n.rows} == {6500}


def test_a_budget_set_in_the_config_is_part_of_the_setup(night):
    night.go(lambda t: 11000, gpu_budget_mib=6000)
    assert set(night.budgets) == {6000}
    assert night.go(lambda t: 11000, gpu_budget_mib=5000).summary["verdict"] == "setup_changed"


# ---------- the owner gets the budget that was on the screen ----------
def free_steps(*steps):
    """free_steps((0, 11000), (12, 5000)) -> free(minute)"""
    return lambda t: [mib for start, mib in steps if t >= start][-1]


def test_a_little_more_room_does_not_change_what_was_offered(night):
    assert set(night.go(free_steps((0, 11000), (12, 5000), (20, 5600)), {30: "continue"}).budgets) == {8000, 4352}


def test_much_more_room_is_offered_again(night):
    n = night.go(free_steps((0, 11000), (12, 5000), (20, 7000)), {30: "continue"})
    assert set(n.budgets) == {8000, 6400}
    assert any(text.OPTION_CONTINUE.format(budget=6400 / 1024) in line for line in n.said)


def test_less_room_is_offered_again(night):
    n = night.go(free_steps((0, 11000), (12, 7000), (20, 5000)), {30: "continue"})
    assert set(n.budgets) == {8000, 4352}
    assert any(text.OPTION_CONTINUE.format(budget=4352 / 1024) in line for line in n.said)


def test_an_answer_given_just_before_the_room_shrank_still_counts(night):
    n = night.go(free_steps((0, 11000), (12, 7000), (20, 5000)), {20: "continue"})
    assert set(n.budgets) == {8000, 4352} and min(t for t, b in zip(n.started_at, n.budgets) if b == 4352) < 21


@pytest.mark.parametrize("what", ["gpu", "engine"])
def test_the_ai_is_not_asked_while_there_is_no_room(night, what):
    free, own = (busy(12, 72), lambda t: False) if what == "gpu" else (lambda t: 11000, busy(12, 72, True, False))
    n = night.go(free, own_engine=own, ai=True)
    assert len(n.head.asked_at) == 4 and not [t for t in n.head.asked_at if 12 <= t < 72]


def test_the_owners_own_engine_is_never_answered_with_a_smaller_budget(night):
    """It also fills the GPU, but a second engine beside it must not start."""
    n = night.go(busy(12, 72), {20: "continue"}, own_engine=busy(12, 72, True, False))
    assert set(n.budgets) == {8000} and not [t for t in n.started_at if 12 <= t < 72]
    assert n.summary["verdict"] == "faster"
