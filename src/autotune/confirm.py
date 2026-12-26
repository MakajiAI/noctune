"""The quality floor, picking the best trial, and the final base/cand/cand/base check."""
from __future__ import annotations

import json
from statistics import mean

from .pace import BASE_PHASES, CANDIDATE_PHASES, moved, percents, unsure

ABBA_ORDER = ["base", "cand", "cand", "base"]
SEARCH_SLACK = 1    # questions a single trial may miss more than the worse baseline run
FINAL_SLACK = 0.5   # questions per run the candidate may miss more than the baseline, over all runs
LAST_BASELINES = 2  # baseline runs before the final check that are used in it
MIN_BASELINES = 3   # with only two, equal settings would look faster in 14 of 100 checks (simulated)


def quality_floor(baseline_correct: list[int], standard: float | None = None) -> int:
    """How many questions one trial must get right. One question is noise: the baseline misses one too at times.

    standard: right answers per run with the first baseline of a series of nights.
    """
    return max(min(baseline_correct), int(standard or 0)) - SEARCH_SLACK


def right_enough(candidate: list[int], baseline: list[int]) -> bool:
    """All runs of the candidate against all runs of the baseline: at most half a question per run worse."""
    return bool(candidate) and bool(baseline) and mean(candidate) >= mean(baseline) - FINAL_SLACK


def passes(correct: float | None, floor: int) -> bool:
    return correct is not None and correct >= floor


def by_candidate(records: list[dict]) -> dict[str, list[tuple[float | None, dict]]]:
    """Every candidate's usable runs of the search, each with its speed in percent of the baseline of its own time."""
    out: dict[str, list[tuple[float | None, dict]]] = {}
    for percent, lost, r in zip(percents(records), unsure(records), records):
        if r.get("status") == "ok" and r.get("phase") in CANDIDATE_PHASES and r.get("tps") is not None and not lost \
                and r.get("correct") is not None:
            out.setdefault(candidate_id(r), []).append((percent, r))
    return out


def average(runs: list[tuple[float | None, dict]]) -> tuple[float, float, float]:
    """(percent of the baseline, tokens per second, right answers) of one candidate over all its runs.

    The better one of two runs would mostly be the luckier one.
    """
    return mean(p or 0 for p, _ in runs), mean(r["tps"] for _, r in runs), mean(r["correct"] for _, r in runs)


def pick_best(records: list[dict], floor: int) -> dict | None:
    """The first run of the candidate that passed the quality floor and was the fastest, both on average."""
    ok = [(average(runs), runs[0][1]) for runs in by_candidate(records).values()]
    return max((c for c in ok if passes(c[0][2], floor)), key=lambda c: c[0][:2], default=(None, None))[1]


def candidate_id(rec: dict) -> str:
    """Names a candidate by its settings and its overrides (competitors can differ only in those)."""
    if not rec.get("overrides"):
        return rec["key"]
    return f"{rec['key']} + {json.dumps(rec['overrides'], sort_keys=True, ensure_ascii=False)}"


def final_baseline(baseline: list[dict], rows: list[dict]) -> list[dict]:
    """The baseline runs the final check is judged by: its own two, and the last ones before it at the same pace."""
    own = [r for r, role in zip(rows, ABBA_ORDER) if role == "base"]
    first = own[0].get("tps") if own else None
    before: list[dict] = []
    for r in reversed(baseline):
        if len(before) == LAST_BASELINES or (first and r.get("tps") and moved(first, r["tps"])):
            break
        before.insert(0, r)
    return before + own


def judge_rows(rows: list[dict], baseline: list[dict] = (), earlier: list[dict] = (),
               standard: float | None = None) -> str:
    """Verdict of the final check.

    rows: the four confirmation rows in ABBA_ORDER. baseline: the baseline runs of the night before them.
    earlier: the candidate's runs of the search. Only the answers of those are used: it was
    picked for its speed there, so that speed is partly luck. standard: right answers per run with
    the first baseline of a series of nights, so that the answers do not get worse night by night.
    """
    if len(rows) != len(ABBA_ORDER):
        return "inconclusive"

    def ok(role):
        return [r for r, rl in zip(rows, ABBA_ORDER) if rl == role and r.get("status") == "ok"]

    base, cand = ok("base"), ok("cand")
    # A run that was skipped, failed to start or crashed says nothing about the answers.
    if cand and base:
        right = [r["correct"] for r in [*earlier, *cand]]
        if not right_enough(right, [r["correct"] for r in [*baseline, *base]]) \
                or (standard is not None and not right_enough(right, [standard])):
            return "quality_failed"
    if any(r.get("status") != "ok" or r.get("tps") is None for r in rows):
        return "inconclusive"
    if moved(base[0]["tps"], base[1]["tps"]):
        return "moved"
    used = final_baseline(list(baseline), rows)
    verdict = judge([r.get("tps") for r in used], [r["tps"] for r in cand])
    return "moved" if verdict == "faster" and len(used) < MIN_BASELINES else verdict


def confirm_rows(records: list[dict], best: dict) -> list[dict]:
    """The confirmation rows of this candidate in ABBA_ORDER; a later row of the same name (a redo) wins."""
    rows = {r["name"]: r for r in records
            if r.get("phase") == "confirm" and r.get("confirm_for") == candidate_id(best)}
    return [rows[n] for n in sorted(rows)]


def baseline_runs(records: list[dict]) -> list[dict]:
    """Every finished run of the baseline settings before the final check."""
    return [r for r in records if r.get("phase") in BASE_PHASES and r.get("status") == "ok"]


def candidate_runs(records: list[dict], best: dict) -> list[dict]:
    """Every finished run of this candidate during the search."""
    return [r for r in records if r.get("phase") in CANDIDATE_PHASES and r.get("status") == "ok"
            and candidate_id(r) == candidate_id(best)]


def final_speeds(records: list[dict], best: dict) -> tuple[list[float], list[float]]:
    """The speeds of the baseline runs and of the candidate's runs that the final check compares."""
    rows = confirm_rows(records, best)
    cand = [r for r in rows if r.get("role") == "cand"]
    base = final_baseline(baseline_runs(records), rows) if any(r.get("role") == "base" and r.get("status") == "ok"
                                                               for r in rows) else []
    return tuple([r["tps"] for r in runs if r.get("status") == "ok" and r.get("tps") is not None] for runs in (base, cand))


def final_verdict(records: list[dict], best: dict, standard: float | None = None) -> str:
    return judge_rows(confirm_rows(records, best), baseline_runs(records), candidate_runs(records, best), standard)


def verdict_without_confirm(best: dict | None, records: list[dict]) -> str | None:
    """A verdict that needs no confirmation runs, or None if the candidate must be confirmed.

    A candidate no faster than the slowest baseline run (each against the baseline of its own
    time) cannot win the final check, so the baseline is kept without spending four more trials.
    """
    if best is None:
        return "no_candidate"
    base = baseline_runs(records)
    if base and best.get("key") == base[0].get("key") and not best.get("overrides"):
        return "baseline_best"
    slowest = min((p for p, r in zip(percents(records), records) if p is not None and r.get("phase") in BASE_PHASES),
                  default=None)
    runs = [(p, r) for p, r in by_candidate(records).get(candidate_id(best), []) if p is not None]
    own = average(runs)[0] if runs else None
    return "baseline_best" if None not in (own, slowest) and own <= slowest else None


def judge(base_tps: list[float | None], cand_tps: list[float | None]) -> str:
    """The speeds of the final check.

    "faster" only when every candidate run beat every baseline run and the gap between
    the averages is larger than the spread of the baseline runs: two lucky runs of
    identical settings must not look like an improvement ("slower" likewise). A missing
    speed means the check could not be judged ("inconclusive").
    """
    if not base_tps or not cand_tps or any(t is None for t in base_tps + cand_tps):
        return "inconclusive"
    spread = max(base_tps) - min(base_tps)
    gap = mean(cand_tps) - mean(base_tps)
    if min(cand_tps) > max(base_tps) and gap > spread:
        return "faster"
    if max(cand_tps) < min(base_tps) and -gap > spread:
        return "slower"
    return "no_difference"
