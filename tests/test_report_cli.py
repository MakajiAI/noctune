import json
from pathlib import Path

from yonabe_tune import text
from yonabe_tune.cli import main
from yonabe_tune.config import load_config
from yonabe_tune.engines import make_engine
from yonabe_tune.report import summary_from_records, write_best, write_report

ROOT = Path(__file__).resolve().parents[1]


def row(trial, phase, name, speed, tps, correct=4, status="ok", **kw):
    r = {"trial": trial, "phase": phase, "name": name, "settings": {"speed": speed, "broken": False},
         "overrides": {}, "key": json.dumps({"broken": False, "speed": speed}, sort_keys=True),
         "status": status, "tps": tps, "correct": correct, "total": 4, "reason": kw.pop("reason", ""),
         "state": {"apps_running": kw.pop("apps", [])}}
    r.update(kw)
    return r


def records_no_difference():
    best_key = json.dumps({"broken": False, "speed": 40}, sort_keys=True)
    return [
        row(1, "baseline", "baseline-1", 20, 50.12),
        row(2, "baseline", "baseline-2", 20, 49.87, apps=["chrome.exe"]),
        row(3, "search", "search-1", 40, 61.0, reason="もっと速い所を見る"),
        row(4, "search", "search-2", 30, None, status="failed", error="stream ended before [DONE]"),
        row(5, "search", "search-3", 10, None, status="off_conditions", errors_text=["GPU が熱すぎます"]),
        row(6, "confirm", "confirm-1-base", 20, 50.0, role="base", confirm_for=best_key),
        row(7, "confirm", "confirm-2-cand", 40, 55.0, role="cand", confirm_for=best_key),
        row(8, "confirm", "confirm-3-cand", 40, 52.0, role="cand", confirm_for=best_key),
        row(9, "confirm", "confirm-4-base", 20, 53.0, role="base", confirm_for=best_key),
    ]


def test_summary_from_records():
    s = summary_from_records(records_no_difference())
    assert s["floor"] == 3
    assert s["best"]["name"] == "search-1"
    assert s["verdict"] == "no_difference"


def test_report_has_sections_and_numbers(tmp_path):
    recs = records_no_difference()
    path = write_report(tmp_path, summary_from_records(recs), recs, "fake")
    body = path.read_text(encoding="utf-8")
    assert path.name == "report.md"
    assert "50.1" in body and "49.9" in body           # baseline speeds come from the table
    assert text.VERDICT["no_difference"] in body
    for heading in (text.H_BASELINE, text.H_BEST, text.H_CONFIRM, text.H_EFFECT, text.H_REASONS,
                    text.H_PROBLEMS, text.H_CLOSE_APPS):
        assert heading in body
    assert "もっと速い所を見る" in body                   # the head's reason
    assert "stream ended before [DONE]" in body and "GPU が熱すぎます" in body
    assert "chrome.exe" in body


def test_report_mentions_missing_token_counts(tmp_path):
    recs = records_no_difference()
    recs[2]["no_token_counts"] = 3
    body = write_report(tmp_path, summary_from_records(recs), recs, "fake").read_text(encoding="utf-8")
    assert text.NO_TOKEN_COUNTS.format(n=3) in body


def test_best_falls_back_to_baseline(tmp_path):
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    summary = summary_from_records(records_no_difference())
    path = write_best(tmp_path, summary, make_engine(cfg), cfg)
    assert path.name == "best.txt"
    assert json.loads(path.read_text(encoding="utf-8").strip()) == {"settings": cfg.baseline, "overrides": {}}


def test_best_uses_winner_when_faster(tmp_path):
    cfg = load_config(ROOT / "configs" / "example-fake.toml")
    summary = {"verdict": "faster", "best": {"settings": {"speed": 40, "broken": False},
                                            "overrides": {"x": "1"}}}
    path = write_best(tmp_path, summary, make_engine(cfg), cfg)
    assert json.loads(path.read_text(encoding="utf-8")) == {"settings": {"speed": 40, "broken": False},
                                                            "overrides": {"x": "1"}}


def test_cli_run_with_fake(tmp_path):
    out = tmp_path / "run"
    assert main(["run", "--config", str(ROOT / "configs" / "example-fake.toml"), "--out", str(out)]) == 0
    assert (out / "report.md").exists() and (out / "best.txt").exists()
    first = (out / "report.md").read_text(encoding="utf-8")
    (out / "report.md").unlink()
    assert main(["report", "--out", str(out)]) == 0
    assert (out / "report.md").read_text(encoding="utf-8") == first


def test_report_marks_trials_below_floor(tmp_path):
    recs = records_no_difference()
    recs.insert(3, row(10, "search", "search-9", 50, 99.0, correct=2, reason="壊れた速い設定"))
    body = write_report(tmp_path, summary_from_records(recs), recs, "fake").read_text(encoding="utf-8")
    line = next(l for l in body.splitlines() if l.startswith("| search-9 |"))
    assert "2/4" in line and text.BELOW_FLOOR in line
    effect = body.split(text.H_EFFECT)[1].split("\n## ")[0]
    assert text.COL_EFFECT.splitlines()[0] in effect and "合格" in text.COL_EFFECT
