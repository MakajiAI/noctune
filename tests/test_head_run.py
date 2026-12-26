"""Whole runs on the fake engine with a stand-in for the AI command."""
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from yonabe_tune import cli, text
from yonabe_tune.config import HeadCfg
from yonabe_tune.engines import make_engine
from yonabe_tune.heads import make_head
from yonabe_tune.ledger import Ledger
from yonabe_tune.runner import run

from test_runner import snap, write_cfg

CLIMB = """
import json, re, sys
prompt = sys.stdin.buffer.read().decode("utf-8")
tried = [int(x) for x in re.findall(r'"speed": (\\d+)\\}', prompt)]
sys.stdout.buffer.write(json.dumps({"settings": {"speed": max(tried) + 50}, "reason": "もっと上げる"}).encode("utf-8"))
"""


@pytest.fixture
def night(tmp_path):
    def go(script, **cfg):
        ai = tmp_path / "ai.py"
        ai.write_text(script, encoding="utf-8")
        c = replace(write_cfg(tmp_path, **cfg), head=HeadCfg(kind="command", argv=[sys.executable, str(ai)]))
        out, said = tmp_path / "run", []
        summary = run(c, out, make_head(c, out), make_engine(c), snap=snap, say=said.append, sleep=lambda s: None)
        return summary, Ledger(out / "results.jsonl").find("search"), out, "\n".join(said)
    return go


def test_ai_head_climbs_to_the_fastest_setting(night):
    summary, rows, _, _ = night(CLIMB, max_trials=3)
    assert [r["settings"]["speed"] for r in rows] == [100, 150, 200]
    assert summary["best"]["settings"]["speed"] == 200 and summary["verdict"] == "faster"
    assert all(r["head"]["source"] == "ai" and r["head"]["seconds"] >= 0 for r in rows)


def test_rejected_proposal_is_explained_to_the_head(night):
    """250 is outside the range: it costs one trial and the next prompt says why."""
    _, rows, out, _ = night(CLIMB, max_trials=3, baseline_speed=150)
    assert [(r["settings"]["speed"], r["status"]) for r in rows] == [(200, "ok"), (250, "rejected"), (300, "rejected")]
    prompts = [(out / "head" / f"00{i}.txt").read_text(encoding="utf-8") for i in (2, 3)]
    assert "250 is outside the allowed range" not in prompts[0]
    assert "250 is outside the allowed range" in prompts[1]


def test_the_ai_may_measure_the_same_settings_twice_but_not_three_times(night):
    summary, rows, out, _ = night("""print('{"settings": {"speed": 100}, "reason": "again"}')""", max_trials=3)
    assert [r["status"] for r in rows] == ["ok", "ok", "rejected"]
    assert summary["best"]["name"] == "search-1" and summary["verdict"] == "faster"


def test_dead_head_does_not_stop_the_night(night):
    summary, rows, _, said = night("import sys; sys.exit('no quota')", max_trials=2)
    assert summary["exit_code"] == 0 and summary["verdict"] == "faster"
    assert [r["head"]["source"] for r in rows] == ["fallback"] * 2
    assert "no quota" in rows[0]["head"]["note"] and "no quota" in said


def test_unusable_settings_from_the_head_are_only_rejected(night):
    """Types JSON allows but the settings do not."""
    summary, rows, _, _ = night("""print('{"settings": {"speed": {"x": [null, NaN]}, "rm -rf": 1}}')""", max_trials=2)
    assert [r["status"] for r in rows] == ["rejected", "rejected"] and summary["exit_code"] == 0


def write_head_cfg(tmp_path, script, tools_off):
    (tmp_path / "ai.py").write_text(script, encoding="utf-8")
    write_cfg(tmp_path, max_trials=2)
    p = tmp_path / "cfg.toml"
    argv = json.dumps([sys.executable, str(tmp_path / "ai.py")])
    p.write_text(p.read_text(encoding="utf-8") + f'\n[head]\nkind = "command"\nargv = {argv}\n'
                 f"tools_off = {str(tools_off).lower()}\n", encoding="utf-8")
    return ["run", "--config", str(p), "--out", str(tmp_path / "run")]


ONE_GOOD = CLIMB.replace("import json, re, sys", "import json, pathlib, re, sys\n"
                         "seen = pathlib.Path(__file__).with_suffix('.seen')\n"
                         "if seen.exists(): sys.exit('no quota')\nseen.touch()")


@pytest.mark.parametrize("tools_off", [True, False])
def test_report_says_who_decided_and_warns_about_an_open_head(tmp_path, capsys, tools_off):
    assert cli.main(write_head_cfg(tmp_path, ONE_GOOD, tools_off)) == 0
    report = (tmp_path / "run" / "report.md").read_text(encoding="utf-8")
    assert "AI が決めた 1 回" in report and "無作為に切り替えた 1 回" in report
    assert "no quota" in report and "もっと上げる" in report
    assert text.HEAD_NAME.format(name=Path(sys.executable).stem) in report
    assert "AI なし" not in report
    warned = "道具を止めていない" in capsys.readouterr().out
    assert warned is not tools_off
    assert ("道具を止めていない" in report) is not tools_off


def test_report_of_a_random_run_has_no_ai_line(tmp_path):
    write_cfg(tmp_path, max_trials=1)
    assert cli.main(["run", "--config", str(tmp_path / "cfg.toml"), "--out", str(tmp_path / "run")]) == 0
    assert "AI が決めた" not in (tmp_path / "run" / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("reply", [
    r'{"settings": {"speed": 100}, "reason": "\ud83d"}',
    r'{"settings": {"\ud83d": 100}, "reason": "x"}',
    r'{"settings": {"a\u0000b": 100}, "reason": "x"}'])
def test_broken_characters_from_the_head_do_not_stop_the_night(night, reply):
    summary, rows, out, _ = night(f"print({reply!r})", max_trials=2)
    assert summary["exit_code"] == 0 and len(rows) == 2
    assert all(r["head"]["source"] == "ai" for r in rows)
