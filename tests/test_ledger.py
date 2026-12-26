from yonabe_tune.ledger import Ledger


def rec(n, phase="search", key=None):
    return {"n": n, "phase": phase, "name": f"t{n}", "settings": {"x": n},
            "key": key or f"k{n}", "status": "ok"}


def test_append_and_reload(tmp_path):
    p = tmp_path / "results.jsonl"
    led = Ledger(p)
    led.append(rec(1))
    led.append(rec(2, phase="baseline"))
    again = Ledger(p)
    assert [r["n"] for r in again.records()] == [1, 2]
    assert [r["n"] for r in again.find("baseline")] == [2]


def test_truncated_last_line_is_skipped(tmp_path):
    p = tmp_path / "results.jsonl"
    led = Ledger(p)
    led.append(rec(1))
    led.append(rec(2))
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"n": 3, "ph')
    assert [r["n"] for r in Ledger(p).records()] == [1, 2]


def test_append_after_truncated_line_stays_readable(tmp_path):
    p = tmp_path / "results.jsonl"
    led = Ledger(p)
    led.append(rec(1))
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"n": 2, "ph')
    led.append(rec(3))
    assert [r["n"] for r in Ledger(p).records()] == [1, 3]


def test_done_keys(tmp_path):
    led = Ledger(tmp_path / "r.jsonl")
    assert led.done_keys() == set()
    led.append(rec(1, key="a"))
    led.append(rec(2, phase="baseline", key="b"))
    assert led.done_keys() == {"a", "b"}


def test_skipped_lines_are_counted(tmp_path):
    p = tmp_path / "results.jsonl"
    led = Ledger(p)
    led.append(rec(1))
    with open(p, "a", encoding="utf-8") as f:
        f.write("not json\n")
    led.append(rec(2))
    assert len(led.records()) == 2
    assert led.skipped_lines() == 1


def test_a_character_utf8_cannot_hold_does_not_lose_the_row(tmp_path):
    led = Ledger(tmp_path / "r.jsonl")
    led.append({"phase": "search", "error": "a\ud83db"})
    led.append({"phase": "search", "error": "速い😀"})
    assert [r["error"] for r in led.records()] == ["a?b", "速い😀"]
