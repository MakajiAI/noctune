"""The head that asks an external command (an AI command line)."""
import json
import sys
import time
from pathlib import Path

import psutil
import pytest

from yonabe_tune.config import ConfigError, HeadCfg
from yonabe_tune.heads import RandomHead
from yonabe_tune.heads.command_head import CommandHead, head_name
from yonabe_tune.space import build_space

SPACE = build_space({"speed": {"kind": "int", "low": 1, "high": 9}}, {})
LEFT = {"trials": 5, "seconds": 3600}
GOOD = '{"settings": {"speed": 7}, "reason": "速いはず"}'

# Stands in for an AI command: counts its calls, notes what it saw, then runs BODY.
FAKE = """
import json, os, pathlib, sys, time, subprocess
home = pathlib.Path({home!r})
n = len(list(home.glob("call-*"))) + 1
prompt = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.buffer.read().decode("utf-8")
(home / f"call-{{n}}").write_text(json.dumps({{"prompt": prompt, "cwd": os.getcwd(), "files": sorted(os.listdir()),
    "keys": sorted(k for k in os.environ if "KEY" in k)}}), encoding="utf-8")
out = lambda s: (sys.stdout.buffer.write(s.encode("utf-8")), sys.stdout.flush())
{body}
"""


@pytest.fixture
def head(tmp_path):
    def make(body, *, arg=False, **cfg):
        script = tmp_path / "fake_ai.py"
        script.write_text(FAKE.format(home=str(tmp_path), body=body), encoding="utf-8")
        argv = [sys.executable, str(script)] + (["{prompt}"] if arg else [])
        return CommandHead(HeadCfg(kind="command", argv=argv, **cfg), {}, RandomHead(1), tmp_path / "head")
    make.calls = lambda: [json.loads(p.read_text(encoding="utf-8")) for p in sorted(tmp_path.glob("call-*"))]
    return make


@pytest.mark.parametrize("arg", [False, True])
def test_reply_becomes_a_proposal(head, arg):
    p = head(f"out({GOOD!r})", arg=arg).propose([], SPACE, LEFT)
    assert (p.settings, p.reason, p.source, p.note) == ({"speed": 7}, "速いはず", "ai", "")
    assert "speed" in head.calls()[0]["prompt"] and "Japanese" in head.calls()[0]["prompt"]


def test_json_wrapper_is_opened(head):
    p = head(f"out(json.dumps({{'status': 'SUCCESS', 'response': {GOOD!r}}}))", reply="response").propose([], SPACE, LEFT)
    assert (p.settings, p.source) == ({"speed": 7}, "ai")


def test_unreadable_reply_is_asked_once_more(head):
    p = head(f"out({GOOD!r} if n == 2 else '分かりません')").propose([], SPACE, LEFT)
    assert p.source == "ai"
    first, second = head.calls()
    assert "could not be used" not in first["prompt"] and "could not be used" in second["prompt"]


def test_two_bad_replies_fall_back_to_random(head):
    p = head("out('分かりません')").propose([], SPACE, LEFT)
    assert p.source == "fallback" and p.note and 1 <= p.settings["speed"] <= 9
    assert len(head.calls()) == 2


def test_a_failing_command_is_a_failure_with_its_reason(head):
    p = head(f"out({GOOD!r}); sys.stderr.write('quota exhausted'); sys.exit(3)").propose([], SPACE, LEFT)
    assert p.source == "fallback" and "quota exhausted" in p.note


def test_three_failures_in_a_row_stop_the_calls(head):
    h = head("sys.exit(1)")
    for _ in range(3):
        h.propose([], SPACE, LEFT)
    before = len(head.calls())
    p = h.propose([], SPACE, LEFT)
    assert p.source == "fallback" and len(head.calls()) == before


def test_a_success_resets_the_failure_count(head):
    h = head(f"out({GOOD!r}) if n == 5 else sys.exit(1)")  # two failed proposals (4 calls), then a good one
    assert [h.propose([], SPACE, LEFT).source for _ in range(4)] == ["fallback", "fallback", "ai", "fallback"]
    before = len(head.calls())
    h.propose([], SPACE, LEFT)
    assert len(head.calls()) > before


def test_hanging_command_is_ended_with_its_children(head, tmp_path):
    h = head("c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
             "(home / 'child').write_text(str(c.pid)); time.sleep(60)", timeout_min=3 / 60)
    t0 = time.monotonic()
    p = h.propose([], SPACE, LEFT)
    assert p.source == "fallback" and time.monotonic() - t0 < 20
    assert len(head.calls()) == 1, "a command that hangs is not asked again"
    assert not psutil.pid_exists(int((tmp_path / "child").read_text()))


def test_api_keys_are_not_passed_on(head, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "paid")
    monkeypatch.setenv("anthropic_api_key", "paid")
    head(f"out({GOOD!r})").propose([], SPACE, LEFT)
    assert not [k for k in head.calls()[0]["keys"] if k.upper().endswith("_API_KEY")]


def test_head_runs_in_a_fresh_folder_with_its_files(head, tmp_path):
    files = tmp_path / "agent"
    (files / ".agents").mkdir(parents=True)
    (files / "deny.json").write_text("{}", encoding="utf-8")
    h = head(f"pathlib.Path('left.txt').write_text('x'); out({GOOD!r})", files=files)
    h.propose([], SPACE, LEFT)
    h.propose([], SPACE, LEFT)
    a, b = head.calls()
    assert a["files"] == b["files"] == [".agents", "deny.json"]
    assert a["cwd"] != b["cwd"] and not Path(a["cwd"]).exists()
    assert sorted(x.name for x in files.iterdir()) == [".agents", "deny.json"]


def test_every_exchange_is_logged_and_numbered_on(head, tmp_path):
    head("out('分かりません')").propose([], SPACE, LEFT)
    head("out('分かりません')").propose([], SPACE, LEFT)  # a resumed run goes on counting
    logs = sorted((tmp_path / "head").iterdir())
    assert [p.name for p in logs] == ["001.txt", "002.txt", "003.txt", "004.txt"]
    text = logs[0].read_text(encoding="utf-8")
    assert "分かりません" in text and "Propose the ONE next trial" in text


def test_finished_space_returns_none_without_a_call(head):
    done = [{"key": json.dumps({"speed": i}), "status": "ok", "name": str(i), "settings": {"speed": i}}
            for i in range(1, 10)]
    assert head(f"out({GOOD!r})").propose(done, SPACE, LEFT) is None
    assert head.calls() == []


def test_missing_command_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="no-such-ai"):
        CommandHead(HeadCfg(kind="command", argv=["no-such-ai"]), {}, RandomHead(1), tmp_path)


def test_prompt_is_not_given_to_a_cmd_found_on_the_path(tmp_path, monkeypatch):
    """`claude` is really claude.cmd: cmd.exe would misread the prompt."""
    (tmp_path / "someai.cmd").write_text("@echo off\r\n", encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ConfigError, match="stdin"):
        CommandHead(HeadCfg(kind="command", argv=["someai", "{prompt}"]), {}, RandomHead(1), tmp_path)


def test_a_prompt_the_system_cannot_pass_on_is_only_a_failed_call(head):
    """A NUL cannot be in a command line: Popen raises ValueError, not OSError."""
    old = {"phase": "search", "name": "search-1", "status": "rejected", "settings": {"a": 1}, "errors_text": ["a\0b"]}
    p = head(f"out({GOOD!r})", arg=True).propose([old], SPACE, LEFT)
    assert p.source == "fallback" and p.note


def test_a_wrapper_nested_too_deeply_is_only_unreadable(head):
    p = head("out('[' * 200000)", reply="response").propose([], SPACE, LEFT)
    assert p.source == "fallback" and "response" in p.note


@pytest.mark.parametrize("argv, name", [
    (["C:/bin/agy.exe", "-p", "{prompt}", "--model", "gemini-4-hydrogen-medium"], "agy（gemini-4-hydrogen-medium）"),
    (["codex", "exec", "-m", "gpt-x"], "codex（gpt-x）"), (["claude", "--model=opus", "-p"], "claude（opus）"),
    (["claude", "-p"], "claude"), (["agy", "--model"], "agy")])
def test_the_head_is_named_by_its_command_and_model(argv, name):
    assert head_name(argv) == name
