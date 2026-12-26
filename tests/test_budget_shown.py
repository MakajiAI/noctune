"""The report, the comparison and the AI see one GPU memory budget at a time, and say which."""
import json

from yonabe_tune import text
from yonabe_tune.compare import compare_text
from yonabe_tune.heads.prompt import build_prompt
from yonabe_tune.ledger import Ledger
from yonabe_tune.report import summary_from_records, write_report

from test_report_cli import records_no_difference

REMAINING = {"trials": 3, "seconds": 600}


def rows(budget, factor=1.0, first=1):
    return [{**r, "trial": i, "gpu_budget_mib": budget, **({"tps": r["tps"] * factor} if r.get("tps") else {})}
            for i, r in enumerate(records_no_difference(), first)]


def two_budgets():
    """A night that began with 8 GB, and was finished, much slower, with 4.5 GB."""
    return rows(8192, 2.0)[:4] + rows(4608, first=5)


def report(tmp_path, records, waits=()):
    for w in waits:
        Ledger(tmp_path / "waits.jsonl").append(w)
    return write_report(tmp_path, summary_from_records(records), records, "fake").read_text(encoding="utf-8")


def test_the_summary_is_about_the_last_budget_only():
    assert summary_from_records(two_budgets()) == summary_from_records(rows(4608, first=5))


def test_the_report_names_the_budget_and_the_one_left_out(tmp_path):
    out = report(tmp_path, two_budgets())
    assert text.REPORT_BUDGET.format(budget=4.5) in out
    assert text.OTHER_BUDGET.format(budget="8.0", n=4) in out
    assert "| 122.0 |" not in out, "a speed measured with the other budget"


def test_the_report_counts_the_waits(tmp_path):
    waits = [{"minutes": 60.0, "reasons": ["a"], "answer": "room"}, {"minutes": 3.5, "reasons": ["b"], "answer": "continue"}]
    assert text.WAITED.format(n=2, minutes=63.5) in report(tmp_path, rows(4608), waits)


def test_the_report_says_when_the_engine_took_more_than_the_budget(tmp_path):
    over = rows(4608)
    over[0]["gpu_taken_mib"] = 5000
    assert text.OVER_BUDGET.format(n=1) in report(tmp_path, over)
    assert text.OVER_BUDGET.format(n=1) not in report(tmp_path, rows(4608))


def test_a_table_without_budgets_reads_as_before(tmp_path):
    out = report(tmp_path, records_no_difference())
    assert "枠" not in out


def make_run(folder, records):
    for r in records:
        Ledger(folder / "results.jsonl").append(r)
    (folder / "run.json").write_text(json.dumps({"engine": "fake", "stopped": None}), encoding="utf-8")
    (folder / "setup.json").write_text("{}", encoding="utf-8")
    return folder


def test_runs_with_different_budgets_are_not_concluded(tmp_path):
    a, b = make_run(tmp_path / "a", rows(8192)), make_run(tmp_path / "b", rows(4608))
    out = compare_text(a, b)
    assert text.COMPARE_DIFFERENT.format(names=text.COMPARE_GPU_BUDGET) in out


def test_a_comparison_uses_the_last_budget_of_each_run(tmp_path):
    a, b = make_run(tmp_path / "a", two_budgets()), make_run(tmp_path / "b", rows(4608))
    table = compare_text(a, b).split(text.COMPARE_COLUMNS)[1]
    assert len([x for x in table.splitlines() if x.startswith("| ")]) == 3, "three search trials, not five"


def test_the_ai_is_told_the_budget():
    assert "4.5 GiB" in build_prompt(rows(4608), {}, {}, REMAINING)
    assert "GPU memory the engine may use" not in build_prompt(records_no_difference(), {}, {}, REMAINING)
