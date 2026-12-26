"""What the heads learn from earlier nights, and the notes the AI leaves for the next one."""
import json
import sys

import pytest

from yonabe_tune.carry import Night
from yonabe_tune.config import HeadCfg
from yonabe_tune.heads import RandomHead
from yonabe_tune.heads.command_head import CommandHead
from yonabe_tune.heads.prompt import (MAX_NOTES_CHARS, MAX_PAST_CHARS, MAX_PROMPT_CHARS, build_notes_prompt, build_prompt,
                                   parse_notes, past_text)
from yonabe_tune.space import build_space, key

SPACE = build_space({"speed": {"kind": "int", "low": 1, "high": 9, "help": "how fast"}}, {})
LEFT = {"trials": 5, "seconds": 3600}


def row(name, phase, speed, tps, correct=32, status="ok", **more):
    return {"name": name, "phase": phase, "status": status, "tps": tps, "correct": correct, "total": 32,
            "settings": {"speed": speed}, "overrides": {}, "key": key({"speed": speed}), **more}


def night(n=1, trials=((2, 110.0), (3, 90.0)), verdict="faster"):
    rows = [row("baseline-1", "baseline", 1, 100.0), row("baseline-2", "baseline", 1, 100.0)]
    rows += [row(f"search-{i}", "search", s, t, questions=[{"item_id": "SECRET"}]) for i, (s, t) in enumerate(trials, 1)]
    return Night(f"night-{n:03d}", {"speed": 1}, rows, verdict, rows[2] if len(rows) > 2 else None)


def test_an_earlier_night_is_told_in_percent_of_its_own_baseline():
    p = past_text([night()])
    assert "night-001" in p and '{"speed": 1}' in p and "110.0%" in p and "90.0%" in p and "faster" in p
    assert "SECRET" not in p and "tok/s" not in p, "speeds of another evening are not comparable"


def test_trials_during_a_change_of_pace_are_left_out():
    n = night()
    n.rows.append(row("check-1", "check", 1, 150.0))
    assert "110.0" not in past_text([n])


def test_many_nights_stay_short_and_the_newest_and_the_fastest_are_kept():
    many = [night(i, [(2 + j % 8, 90.0 + (30 if j == 3 else j / 10)) for j in range(40)]) for i in range(1, 60)]
    p = past_text(many)
    assert len(p) <= MAX_PAST_CHARS and "night-059" in p and "120.0%" in p


def test_the_prompt_holds_the_earlier_nights_and_the_notes():
    p = build_prompt([], SPACE, {}, LEFT, past="EARLIER-NIGHTS", notes="メモ：speed は 3 まで")
    assert "EARLIER-NIGHTS" in p and "メモ：speed は 3 まで" in p
    assert "notes" not in build_prompt([], SPACE, {}, LEFT).lower()
    long = [row(f"search-{i}", "search", 1 + i % 9, 100.0, why="x") for i in range(500)]
    assert len(build_prompt(long, SPACE, {}, LEFT, past="p" * MAX_PAST_CHARS, notes="n" * MAX_NOTES_CHARS)) <= MAX_PROMPT_CHARS


def test_the_notes_prompt_shows_tonight_and_the_old_notes_but_no_questions():
    n = night(2, verdict="no_difference")
    p = build_notes_prompt(SPACE, n, [night(1)], "古いメモ")
    for shown in ("night-002", "no_difference", "night-001", "古いメモ", "how fast", "110.0%", str(MAX_NOTES_CHARS)):
        assert shown in p, shown
    assert "SECRET" not in p and len(p) <= MAX_PROMPT_CHARS


@pytest.mark.parametrize("reply, notes", [
    ('考えた結果です。{"notes": "- kv は効かない"} 以上', "- kv は効かない"), ('{"notes": ""}', None), ('{"notes": 3}', None),
    ("分かりません", None), ('{"notes": "a\\u0000b\\ud83d"}', "a?b?"), ('{"notes": "' + "x" * 5000 + '"}', "x" * MAX_NOTES_CHARS)])
def test_notes_are_read_like_any_reply(reply, notes):
    assert parse_notes(reply) == notes


def test_the_random_head_leaves_what_was_tried_before_for_later():
    skip = {key({"speed": i}) for i in range(1, 9)}
    assert RandomHead(1, skip).propose([], SPACE, LEFT).settings == {"speed": 9}
    done = [row("search-1", "search", 9, 100.0)]
    assert RandomHead(1, skip).propose(done, SPACE, LEFT).settings["speed"] != 9, "then the old ones again"
    assert RandomHead(1).write_notes(night(), SPACE) is None


@pytest.fixture
def ai(tmp_path):
    def make(body, past=(), notes=""):
        script = tmp_path / "ai.py"
        script.write_text("import json, pathlib, sys\nprompt = sys.stdin.buffer.read().decode('utf-8')\n"
                          f"home = pathlib.Path({str(tmp_path)!r}); n = len(list(home.glob('seen-*')))\n"
                          "(home / f'seen-{n}').write_text(prompt, encoding='utf-8')\n"
                          "out = lambda s: sys.stdout.buffer.write(s.encode('utf-8'))\n" + body, encoding="utf-8")
        return CommandHead(HeadCfg(kind="command", argv=[sys.executable, str(script)]), {}, RandomHead(1), tmp_path / "head",
                           past=past, notes=notes)
    make.seen = lambda: [p.read_text(encoding="utf-8") for p in sorted(tmp_path.glob("seen-*"))]
    return make


def test_the_ai_head_uses_the_past_and_writes_new_notes(ai):
    head = ai("""out(json.dumps({'notes': '次は 5'} if 'notes' in prompt.split('Reply with')[-1] else {'settings': {'speed': 5}}))""",
              past=[night()], notes="古いメモ")
    assert head.propose([], SPACE, LEFT).settings == {"speed": 5}
    assert head.write_notes(night(2), SPACE) == "次は 5"
    first, second = ai.seen()
    assert "night-001" in first and "古いメモ" in first and "night-002" in second and "古いメモ" in second


def test_failing_to_write_notes_is_not_an_error(ai):
    assert ai("sys.exit(1)").write_notes(night(), SPACE) is None
    assert len(ai.seen()) == 2, "asked once more"
