"""Two runs side by side, e.g. an AI head and the random one under the same conditions."""
from __future__ import annotations

import json
from pathlib import Path
from statistics import mean

from . import text
from .carry import META, standard_of
from .confirm import average, candidate_id, final_speeds, passes, quality_floor
from .ledger import Ledger, current
from .pace import percents, unnoticed
from .report import head_counts, head_names, summary_from_records
from .runner import SETUP_FILE


def _baseline(records: list[dict]) -> list[dict]:
    """The measured baseline runs, or nothing when there are fewer than two (as in the run itself)."""
    ok = [r for r in records if r.get("phase") == "baseline" and r.get("status") == "ok" and r.get("tps")]
    return ok if len(ok) >= 2 else []


def progress(records: list[dict], standard: float | None = None) -> list[float | None]:
    """After each search trial: the fastest one so far that passed, in percent of the baseline of its own time.

    Speeds in tokens per second are not comparable between days, or even hours: the baseline itself moves.
    """
    base = _baseline(records)
    floor = quality_floor([b["correct"] for b in base], standard) if base else None
    runs, out = {}, []
    for percent, r in ((p, r) for p, r in zip(percents(records), records) if r.get("phase") == "search"):
        if base and percent is not None and r.get("correct") is not None:
            runs.setdefault(candidate_id(r), []).append((percent, r))
        passed = [speed for speed, _, correct in map(average, runs.values()) if passes(correct, floor)]
        out.append(round(max(passed), 1) if passed else None)
    return out


def run_result(out: Path, records: list[dict]) -> tuple[dict, float | None, float | None, float]:
    """(the run's summary, the best candidate's speed in the final check, the best search trial's, the noise).

    All in percent of the baseline of the same time. The final check is the fairer number: the best of several
    trials is partly the luckiest one. The noise is the gap between the slowest and the fastest
    run of the baseline settings.
    """
    meta = _load(out / META)
    summary = summary_from_records(records, stopped=meta.get("stopped") if meta else "interrupted",
                                   standard=standard_of(out))
    first, best = _baseline(records), summary["best"]
    if not first:
        return summary, None, None, 0.0
    judged = summary["verdict"] in ("faster", "slower", "no_difference")
    base, cand = final_speeds(records, best) if judged else ([r["tps"] for r in first], [])
    noise = 100 * (max(base) - min(base)) / mean(base)
    if summary["verdict"] in ("quality_failed", "moved"):  # wrong answers, or no baseline to compare with
        return summary, None, None, noise
    checked = 100 * mean(cand) / mean(base) if judged else None
    return summary, checked, next(reversed(progress(records, standard_of(out))), None), noise


def _conclusion(a: tuple, b: tuple) -> list[str]:
    """Which run ended faster, or that this pair of runs cannot tell.

    The gap must exceed the larger noise of the two. In a simulation with 3 to 6 percent of noise
    per run, two equally good heads then still look different in about 8 of 100 comparisons.
    """
    both_checked = a[1] is not None and b[1] is not None
    x, y = (a[1], b[1]) if both_checked else (a[2], b[2])
    if x is None or y is None:
        return [text.COMPARE_UNKNOWN]
    gap, noise = abs(x - y), max(a[3], b[3])
    line = text.COMPARE_SAME.format(gap=gap, noise=noise) if gap <= noise else \
        text.COMPARE_GAP.format(letter="A" if x > y else "B", gap=gap, noise=noise)
    return [line] + ([] if both_checked else [text.COMPARE_SEARCH_ONLY])


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _differences(a: Path, b: Path, rows: dict[Path, list[dict]]) -> list[str]:
    """What else differed between the two runs. The head and the seed are what is being compared."""
    sa, sb = _load(a / SETUP_FILE), _load(b / SETUP_FILE)
    names = [label for k, label in text.COMPARE_PARTS.items() if sa.get(k) != sb.get(k)]
    if len({r.get("gpu_budget_mib") for p in (a, b) for r in rows[p]}) > 1:
        names.append(text.COMPARE_GPU_BUDGET)
    budgets = [_load(p / META).get("budget") for p in (a, b)]
    if None not in budgets and budgets[0] != budgets[1]:
        names.append(text.COMPARE_BUDGET)
    return names


def _about(letter: str, out: Path, records: list[dict], result: tuple) -> str:
    base = [r["tps"] for r in _baseline(records)]
    speed = text.NOT_RECORDED
    if base:
        speed = text.COMPARE_BASE.format(tps=mean(base), spread=100 * (max(base) - min(base)) / mean(base))
    verdict, checked = result[0]["verdict"], result[1]
    final = text.COMPARE_NOT_CHECKED if checked is None else text.COMPARE_CHECKED.format(percent=checked)
    search = [r for r in records if r.get("phase") == "search"]
    counts, names = head_counts(search), head_names(search)
    who = text.HEAD_COUNTS.format(**counts).removeprefix("- ") if counts else text.COMPARE_NO_AI
    if names:
        who = f"{text.HEAD_NAME.format(name=names).removeprefix('- ')}。{who}"
    return text.COMPARE_ABOUT.format(letter=letter, name=out.name, speed=speed, who=who, final=final,
                                     verdict=text.VERDICT.get(verdict, str(verdict)))


def compare_text(a: Path, b: Path) -> str:
    a, b = Path(a), Path(b)
    rows = {p: current(Ledger(p / "results.jsonl").records()) for p in (a, b)}
    pa, pb = (progress(rows[p], standard_of(p)) for p in (a, b))
    cell = lambda p, i: "-" if i >= len(p) or p[i] is None else f"{p[i]:.1f}%"  # noqa: E731
    results = [run_result(p, rows[p]) for p in (a, b)]
    lines = [text.COMPARE_TITLE, "", _about("A", a, rows[a], results[0]), _about("B", b, rows[b], results[1]), ""]
    different = _differences(a, b, rows)
    if different:
        lines += [text.COMPARE_DIFFERENT.format(names="、".join(different)), ""]
    elif unseen := "と".join(letter for letter, p in zip("AB", (a, b)) if unnoticed(rows[p])):
        lines += [text.COMPARE_UNSEEN.format(letters=unseen), ""]
    else:
        lines += [*_conclusion(*results), ""]
    lines += [text.COMPARE_COLUMNS]
    lines += [f"| {i + 1} | {cell(pa, i)} | {cell(pb, i)} |" for i in range(max(len(pa), len(pb)))]
    return "\n".join([*lines, "", text.COMPARE_NOTE])
