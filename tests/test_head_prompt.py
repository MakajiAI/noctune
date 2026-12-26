"""What an AI head is told, and how its reply is read."""
import json

import pytest

from yonabe_tune.heads.prompt import MAX_PROMPT_CHARS, build_prompt, parse_reply
from yonabe_tune.space import build_space

SPACE = build_space({"threads": {"kind": "int", "low": 4, "high": 8, "step": 2, "help": "CPU worker threads"},
                     "kv": {"kind": "choice", "values": ["int8", "q4_0"], "help": "memory format"},
                     "mtp": {"kind": "bool"}}, {"threads": "4"})
LEFT = {"trials": 5, "seconds": 3600}


def row(name, phase="search", status="ok", tps=100.0, threads=4, **more):
    return {"name": name, "phase": phase, "status": status, "tps": tps, "correct": 30, "total": 32,
            "settings": {"threads": threads, "kv": "int8", "mtp": True}, **more}


def test_the_head_never_sees_questions_errors_or_apps():
    rec = row("baseline-1", "baseline", questions=[{"item_id": "SECRET-ID", "verdict": True}],
              error=r"C:\Users\someone\x failed", overrides={"--x": "SECRET-PATH"},
              state={"apps_running": ["chrome.exe"], "ram_free_gib": 55.23, "gpu_used_mib": 900},
              engine_info={"gpu_slots": 4287, "ram_slots": 5200, "engine_version": "9"})
    busy = row("search-1", status="off_conditions", tps=None, errors_text=["SECRET-REASON"])
    p = build_prompt([rec, busy], SPACE, {"threads": "4"}, LEFT)
    for secret in ("SECRET", "someone", "chrome.exe"):
        assert secret not in p
    for shown in ("55.2", "4287", "5200", "100.0", "30/32", "off_conditions"):
        assert shown in p


def test_prompt_names_every_setting_with_values_help_and_floor():
    p = build_prompt([], SPACE, {"threads": "6"}, LEFT)
    for shown in ("threads", "4, 6, 8", "CPU worker threads", "kv", '"int8", "q4_0"', "memory format", "mtp",
                  "true", "false", "not below 6", "5", "60 minutes"):
        assert shown in p, shown


def test_prompt_shows_why_a_proposal_was_rejected():
    rec = row("search-1", status="rejected", tps=None, threads=5,
              errors_text=["threads: 5 is outside the allowed range"])
    assert "threads: 5 is outside the allowed range" in build_prompt([rec], SPACE, {}, LEFT)


def test_prompt_carries_the_problem_of_the_last_reply():
    assert "no JSON object" in build_prompt([], SPACE, {}, LEFT, problem="no JSON object")


def test_long_history_fits_and_keeps_baseline_best_and_newest():
    recs = [row("baseline-1", "baseline")] + [row(f"search-{i}", tps=50 + i % 7, why="x") for i in range(1, 500)]
    recs[100]["tps"] = 999.0
    recs.append(row("search-huge", status="rejected", tps=None, errors_text=["e" * 50_000]))
    recs[-1]["settings"] = {"threads": "y" * 50_000}
    p = build_prompt(recs, SPACE, {}, LEFT)
    assert len(p) <= MAX_PROMPT_CHARS
    for shown in ("baseline-1", "999.0", "search-499", "search-huge"):
        assert shown in p


@pytest.mark.parametrize("text", [
    '{"settings": {"a": 1}, "reason": "r"}',
    'まず考えます {x}\n```json\n{"settings": {"a": 1}, "reason": "r"}\n```\n以上',
    'Example: {"settings": {"a": 9}, "reason": "example"}\nMine: {"settings": {"a": 1}, "reason": "r"}',
    '{"settings": {"a": 1}, "reason": "r"} and {"settings": "no"}',
])
def test_reply_is_found(text):
    assert parse_reply(text) == ({"a": 1}, "r")


@pytest.mark.parametrize("text", ["", "分かりません", '{"settings": [1]}', '{"reason": "r"}', '{"settings": {"a": 1'])
def test_unreadable_reply(text):
    assert parse_reply(text) is None


def test_reason_is_optional_and_kept_short():
    assert parse_reply('{"settings": {"a": 1}}') == ({"a": 1}, "")
    assert parse_reply('{"settings": {"a": 1}, "reason": 5}') == ({"a": 1}, "5")
    long = json.dumps({"settings": {"a": 1}, "reason": "あ" * 1000}, ensure_ascii=False)
    assert len(parse_reply(long)[1]) == 300


def test_a_setting_called_settings_does_not_hide_the_reply():
    """Objects inside an accepted one are not looked at again."""
    assert parse_reply('{"settings": {"a": {"settings": {"b": 2}}}, "reason": "r"}')[0] == {"a": {"settings": {"b": 2}}}


# an AI can write half of a surrogate pair or a NUL as a JSON escape; neither can be saved or passed on
@pytest.mark.parametrize("bad", ["\\ud83d", "\\u0000"])
def test_characters_that_cannot_be_saved_are_replaced(bad):
    reply = '{"settings": {"aX": ["bX", {"cX": 1}]}, "reason": "dX"}'.replace("X", bad)
    settings, reason = parse_reply(reply)
    assert settings == {"a?": ["b?", {"c?": 1}]} and reason == "d?"


def test_normal_characters_are_kept():
    settings, reason = parse_reply('{"settings": {"速さ": 1}, "reason": "速い \\ud83d\\ude00\\n次"}')
    assert settings == {"速さ": 1} and reason == "速い 😀\n次"


@pytest.mark.parametrize("settings, help_chars", [(80, 300), (200, 300)])
def test_many_settings_still_fit_with_every_name_and_value(settings, help_chars):
    names = [f"set.k{i}" for i in range(settings)]
    space = build_space({n: {"kind": "choice", "values": ["aa", "bb"], "help": "h" * help_chars} for n in names}, {})
    rows = [{"phase": "baseline" if i < 2 else "search", "name": f"t-{i}", "status": "ok", "tps": 1.0, "correct": 1,
             "total": 1, "settings": {n: "aa" for n in names}} for i in range(60)]
    out = build_prompt(rows, space, {}, {"trials": 5, "seconds": 60})
    assert len(out) <= MAX_PROMPT_CHARS
    assert all(f'- {n}: one of "aa", "bb"' in out for n in names) and "t-0" in out and "t-59" in out


def test_help_is_only_shortened_when_there_is_no_room():
    space = build_space({"a": {"kind": "bool", "help": "h" * 300}}, {})
    assert "h" * 300 in build_prompt([], space, {}, {"trials": 5, "seconds": 60})


def test_the_head_compares_with_the_baseline_of_the_same_time():
    recs = [row("baseline-1", "baseline", tps=100.0), row("search-1", tps=110.0), row("check-1", "check", tps=100.0),
            row("search-2", tps=115.0), row("check-2", "check", tps=150.0), row("search-3", tps=165.0)]
    line = {x.split(" |")[0][2:]: x for x in build_prompt(recs, SPACE, {}, LEFT).splitlines() if x.startswith("- ")}
    assert "110.0% of baseline" in line["search-1"] and "110.0% of baseline" in line["search-3"]
    assert "pace changed" in line["search-2"] and "of baseline" not in line["search-2"]
    assert "pace changed" not in line["search-1"]


def test_leaving_out_trials_does_not_change_what_the_others_are_compared_with():
    recs = [row("baseline-1", "baseline", tps=100.0)]
    for i in range(1, 400):
        recs.append(row(f"search-{i}", tps=100.0 + (20 if i == 5 else 0)))
        if i % 4 == 0:
            recs.append(row(f"check-{i // 4}", "check", tps=100.0))
    p = build_prompt(recs, SPACE, {}, LEFT)
    assert len(p) <= MAX_PROMPT_CHARS and "left out" in p
    assert "120.0% of baseline" in next(x for x in p.splitlines() if x.startswith("- search-5 "))
