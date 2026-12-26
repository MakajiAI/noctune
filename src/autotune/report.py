"""The morning report and the best-settings file. Every number comes from the results table."""
from __future__ import annotations

import json
import statistics
from pathlib import Path

from . import text
from .confirm import (FINAL_SLACK, baseline_runs, candidate_id, candidate_runs, final_speeds, final_verdict,
                      passes, pick_best, quality_floor, verdict_without_confirm)
from .ledger import Ledger, current
from .pace import BASE_PHASES, percents, shifts, unnoticed, unsure

NOT_OK_STATUSES = ("failed", "start_failed", "aborted", "off_conditions", "rejected")
UNEVEN_SLOTS = 0.05  # gaps in GPU slots above this moved the speed of identical settings by 10% or more
STOP_VERDICTS = ("baseline_failed", "engine_stuck", "interrupted", "no_room")
WAITS_FILE = "waits.jsonl"


def summary_from_records(records: list[dict], stopped: str | None = None, standard: float | None = None) -> dict:
    """Rebuild the run's summary from the table (used by `report` and after `run`). standard: see judge_rows."""
    records = current(records)
    base = [r for r in records if r.get("phase") == "baseline"]
    trials = sum(r.get("phase") == "search" for r in records)
    summary = {"verdict": None, "best": None, "floor": None, "trials": trials}
    ok_base = [r for r in base if r.get("status") == "ok"]
    if len(ok_base) < 2:
        summary["verdict"] = stopped if stopped in STOP_VERDICTS else "baseline_failed"
        return summary
    floor = quality_floor([r["correct"] for r in ok_base], standard)
    best = pick_best(records, floor)
    summary.update(floor=floor, best=best)
    early = verdict_without_confirm(best, records)
    if stopped in STOP_VERDICTS:
        summary["verdict"] = stopped
    elif early:
        summary["verdict"] = early
    else:
        summary["verdict"] = final_verdict(records, best, standard)
    return summary


def _tps(v) -> str:
    return "-" if v is None else f"{v:.1f}"


def head_counts(search: list[dict]) -> dict[str, int]:
    """Who chose the trials. Empty when no AI head was used."""
    heads = [r["head"] for r in search if r.get("head")]
    return {s: sum(h.get("source") == s for h in heads) for s in ("ai", "fallback")} if heads else {}


def head_names(search: list[dict]) -> str:
    """The AI that was asked, "" when there was none (or a table from before it was recorded)."""
    return ", ".join(sorted({n for r in search if (n := (r.get("head") or {}).get("name"))}))


def _head_lines(search: list[dict]) -> list[str]:
    counts = head_counts(search)
    if not counts:
        return []
    closed = all(r["head"].get("tools_off") for r in search if r.get("head"))
    names = head_names(search)
    return ([text.HEAD_NAME.format(name=names)] if names else []) + [text.HEAD_COUNTS.format(**counts)] + ([] if closed else ["", text.HEAD_OPEN])


def _reason(r: dict) -> str:
    note = (r.get("head") or {}).get("note")
    return text.HEAD_REASON_FALLBACK.format(note=note) if note else r.get("reason", "")


def _settings(s) -> str:
    return json.dumps(s, ensure_ascii=False, sort_keys=True)


def _cell(v) -> str:
    return str(v).replace("|", "\\|").replace("\n", " ")


def _slots(r: dict) -> int | None:
    return (r.get("engine_info") or {}).get("gpu_slots")


def _uneven(slots: list[float]) -> bool:
    return bool(slots) and max(slots) - min(slots) > UNEVEN_SLOTS * max(slots)


def _slot_notes(records: list[dict], confirm: list[dict]) -> list[str]:
    """Notes about trials in which the engine put clearly different shares of the model on the GPU.

    Only runs of the same settings can be compared: other settings need other
    amounts of GPU memory, and that may be exactly why they are faster.
    """
    same: dict[str, list[dict]] = {}
    for r in records:
        if r.get("status") == "ok" and _slots(r) is not None:
            same.setdefault(candidate_id(r), []).append(r)
    notes = []
    for rows in same.values():
        slots = [_slots(r) for r in rows]
        if _uneven(slots):
            names = ", ".join(r["name"] for r in rows)
            notes.append(f"- {text.UNEVEN_SLOTS.format(names=names, low=min(slots), high=max(slots))}")
    base, cand = ([_slots(r) for r in confirm if r.get("role") == role and r.get("status") == "ok" and _slots(r) is not None]
                  for role in ("base", "cand"))
    if base and cand and not _uneven(base) and not _uneven(cand):
        means = [statistics.mean(base), statistics.mean(cand)]
        if _uneven(means):
            notes.append(f"- {text.CANDIDATE_SLOTS.format(base=round(means[0]), cand=round(means[1]))}")
    return notes


def _difference(records: list[dict], best: dict, base: list[dict]) -> list[str]:
    """How far the best candidate was from the baseline: the final check, else the search."""
    def speeds(rows):
        return [r["tps"] for r in rows if r.get("status") == "ok" and r.get("tps") is not None]

    b, c = final_speeds(records, best)
    line = text.DIFF_CONFIRM
    if not b or not c:
        b, c, line = speeds(base), speeds(candidate_runs(records, best)), text.DIFF_SEARCH
    if not b or not c:
        return []
    diff = statistics.mean(c) - statistics.mean(b)
    return [line.format(diff=diff, percent=100 * diff / statistics.mean(b), nb=len(b), nc=len(c))]


def _right_answers(records: list[dict], best: dict, confirm: list[dict]) -> list[str]:
    """The answers of all runs, which is what the final check judges by."""
    done = [r for r in confirm if r.get("status") == "ok"]
    cand = [r["correct"] for r in candidate_runs(records, best) + [r for r in done if r.get("role") == "cand"]]
    base = [r["correct"] for r in baseline_runs(records) + [r for r in done if r.get("role") == "base"]]
    if not done or not cand or not base:
        return []
    return [text.RIGHT_ANSWERS.format(cand=statistics.mean(cand), nc=len(cand), base=statistics.mean(base), nb=len(base),
                                      slack=FINAL_SLACK)]


def _pace_notes(records: list[dict]) -> list[str]:
    """When the PC became faster or slower during the night, and what that cost."""
    notes = [f"- {text.PACE_NOTE.format(before=a['name'], after=b['name'], a=a['tps'], b=b['tps'])}"
             for a, b in shifts(records)]
    lost, unseen = sum(unsure(records)), unnoticed(records)
    notes += [f"- {text.PACE_UNSEEN.format(n=unseen)}"] if unseen else []
    return notes + ([f"- {text.PACE_LOST.format(n=lost)}"] if lost else [])


def _versions(records: list[dict]) -> str:
    """Every engine and driver version in the table (an update during the run would show here)."""
    def seen(part, name):
        return ", ".join(sorted({v for r in records if (v := (r.get(part) or {}).get(name))})) or text.NOT_RECORDED

    return text.REPORT_VERSIONS.format(engine=seen("engine_info", "engine_version"), driver=seen("state", "gpu_driver"))


def _budget_lines(out_dir: Path, records: list[dict], everything: list[dict]) -> list[str]:
    """The GPU memory budget this report is about, what was measured with another one, and the waits."""
    budget = records[-1].get("gpu_budget_mib") if records else None
    lines = [] if budget is None else [text.REPORT_BUDGET.format(budget=budget / 1024)]
    left_out = [r.get("gpu_budget_mib") for r in everything if r.get("gpu_budget_mib") != budget]
    lines += [text.OTHER_BUDGET.format(budget="-" if b is None else f"{b / 1024:.1f}", n=left_out.count(b))
              for b in dict.fromkeys(left_out)]
    waits = Ledger(out_dir / WAITS_FILE).records()
    if waits:
        lines.append(text.WAITED.format(n=len(waits), minutes=sum(w.get("minutes", 0) for w in waits)))
    return lines


def _run_table(rows: list[dict]) -> list[str]:
    out = [text.COL_RUN]
    for r in rows:
        correct = f"{r.get('correct', '-')}/{r.get('total', '-')}"
        out.append(f"| {r['name']} | {r['status']} | {correct} | {_tps(r.get('tps'))} | "
                   f"{'-' if _slots(r) is None else _slots(r)} |")
    return out


def _correct(r: dict, floor: int | None) -> str:
    if r.get("correct") is None:
        return "-"
    mark = text.BELOW_FLOOR if floor is not None and not passes(r["correct"], floor) else ""
    return f"{r['correct']}/{r.get('total', '-')}{mark}"


def _effects(records: list[dict], floor: int | None) -> list[str]:
    measured = [(percent, r) for percent, r in zip(percents(records), records) if percent is not None]
    names = sorted({k for _, r in measured for k in r.get("settings", {})})
    out = []
    for name in names:
        by_value: dict[str, list[tuple[float, dict]]] = {}
        for percent, r in measured:
            if name in r["settings"]:
                by_value.setdefault(_settings(r["settings"][name]), []).append((percent, r))
        out += [f"### {name}", "", text.COL_EFFECT]
        for value in sorted(by_value):
            rows = by_value[value]
            passed = sum(floor is not None and passes(r.get("correct"), floor) for _, r in rows)
            median = text.PERCENT.format(percent=statistics.median(percent for percent, _ in rows))
            out.append(f"| {value} | {len(rows)} | {median} | {passed}/{len(rows)} |")
        out.append("")
    return out or [text.NONE_LINE, ""]


def write_report(out_dir: Path, summary: dict, records: list[dict], engine_name: str,
                 skipped_lines: int = 0, about: list[str] = ()) -> Path:
    """about: more lines for the top, such as which night the baseline comes from."""
    out_dir = Path(out_dir)
    everything, records = records, current(records)
    by_phase = lambda p: [r for r in records if r.get("phase") == p]  # noqa: E731
    floor = summary.get("floor")
    total = next((r.get("total") for r in records if r.get("total")), "-")
    lines = [text.REPORT_TITLE, "",
             text.REPORT_META.format(engine=engine_name, trials=summary.get("trials", 0),
                                     floor="-" if floor is None else f"{floor}/{total}"),
             *about, _versions(records), *_budget_lines(out_dir, records, everything), *_head_lines(by_phase("search")), "",
             text.H_SUMMARY, "", text.VERDICT.get(summary.get("verdict"), str(summary.get("verdict"))), ""]

    lines += [text.H_BASELINE, ""] + _run_table([r for r in records if r.get("phase") in BASE_PHASES]) + [""]

    rivals = by_phase("competitor")
    lines += [text.H_COMPETITOR, ""] + (_run_table(rivals) if rivals else [text.NONE_LINE]) + [""]

    best = summary.get("best")
    confirm = [r for r in by_phase("confirm") if best and r.get("confirm_for") == candidate_id(best)]
    # what best.txt holds: the baseline, unless the final check said "faster"
    lines += [text.H_BEST, ""]
    measured_base = [r for r in by_phase("baseline") if r.get("status") == "ok"]
    if summary.get("verdict") != "faster" and measured_base:
        lines += [text.BEST_IS_BASELINE.format(settings=_settings(measured_base[0]["settings"])), "",
                  text.H_NOT_ADOPTED, ""]
    if best:
        lines.append(text.BEST_LINE.format(name=best["name"], settings=_settings(best["settings"]),
                                           overrides=_settings(best.get("overrides", {})),
                                           tps=_tps(best.get("tps")), correct=best.get("correct"),
                                           total=best.get("total")))
        runs = candidate_runs(records, best)
        if len(runs) > 1:
            lines.append(text.SEARCH_RUNS.format(n=len(runs), speeds=text.RUN_SEP.join(_tps(r.get("tps")) for r in runs),
                                                 correct=text.RUN_SEP.join(str(r.get("correct")) for r in runs)))
        lines += _difference(records, best, measured_base) + _right_answers(records, best, confirm)
        if best.get("reason"):
            lines.append(text.REASON_LINE.format(reason=_cell(_reason(best))))
    else:
        lines.append(text.BEST_NONE)
    lines.append("")

    lines += [text.H_CONFIRM, ""]
    lines += (_run_table(sorted(confirm, key=lambda r: r["name"])) if confirm else [text.NONE_LINE])
    lines += [""]

    lines += [text.H_EFFECT, ""] + _effects(records, floor)

    lines += [text.H_REASONS, "", text.COL_REASONS]
    for percent, lost, r in zip(percents(records), unsure(records), records):
        if r.get("phase") != "search":
            continue
        ratio = text.NOT_COMPARABLE if lost else "-" if percent is None else text.PERCENT.format(percent=percent)
        lines.append(f"| {r['name']} | `{_cell(_settings(r.get('settings')))}` | {r['status']} | "
                     f"{_correct(r, floor)} | {_tps(r.get('tps'))} | {ratio} | {_cell(_reason(r))} |")
    lines.append("")

    problems = [r for r in records if r.get("status") in NOT_OK_STATUSES]
    lines += [text.H_PROBLEMS, ""]
    if problems:
        lines.append(text.COL_PROBLEMS)
        for r in problems:
            detail = r.get("error") or "; ".join(r.get("errors_text", [])) or ""
            lines.append(f"| {r['name']} | {r['status']} | {_cell(detail)} |")
    else:
        lines.append(text.NONE_LINE)
    lines.append("")

    apps = sorted({a for r in records for a in (r.get("state") or {}).get("apps_running", [])})
    lines += [text.H_CLOSE_APPS, ""] + ([f"- {a}" for a in apps] or [text.NONE_LINE]) + [""]

    notes = _pace_notes(records) + _slot_notes(records, confirm)
    unchecked = sum(r.get("settings_checked") is False for r in records)
    if unchecked:
        notes.append(f"- {text.SETTINGS_UNCHECKED.format(n=unchecked)}")
    over = sum((r.get("gpu_taken_mib") or 0) > (r.get("gpu_budget_mib") or float("inf")) for r in records)
    if over:
        notes.append(f"- {text.OVER_BUDGET.format(n=over)}")
    crowded = sum(len(r.get("crowded_starts") or []) for r in records)
    if crowded:
        notes.append(f"- {text.CROWDED_STARTS.format(n=crowded)}")
    missing = sum(r.get("no_token_counts", 0) or 0 for r in records)
    if missing:
        notes.append(f"- {text.NO_TOKEN_COUNTS.format(n=missing)}")
    if skipped_lines:
        notes.append(f"- {text.SKIPPED_LINES.format(n=skipped_lines)}")
    if notes:
        lines += [text.H_NOTES, ""] + notes + [""]

    path = out_dir / "report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def write_best(out_dir: Path, summary: dict, engine, cfg) -> Path:
    """The settings to use from now on: the winner only if the final check said "faster"."""
    best = summary.get("best")
    if summary.get("verdict") == "faster" and best:
        command = engine.best_command(best["settings"], best.get("overrides", {}))
    else:
        command = engine.best_command(cfg.baseline, {})
    path = Path(out_dir) / "best.txt"
    path.write_text(command + "\n", encoding="utf-8")
    return path
