"""Asking the owner: a notice on the screen and in Windows, and an answer by key or from another window."""
import subprocess
import sys

import pytest

from yonabe_tune import cli, notify, text
from yonabe_tune.room import Question


@pytest.fixture
def q(tmp_path):
    keys = []
    question = Question(tmp_path / "run", keys=lambda: keys.pop(0) if keys else None)
    question.typed = keys
    return question


def answer(q, word):
    return cli.main(["answer", "--out", str(q.out_dir), word])


@pytest.mark.parametrize("word", ["wait", "continue", "quit"])
def test_an_answer_from_another_window_arrives_once(q, word):
    q.ask("VRAM?", ("wait", "continue", "quit"))
    assert q.poll() is None
    assert answer(q, word) == 0
    assert (q.poll(), q.poll()) == (word, None)


@pytest.mark.parametrize("key, word", [("w", "wait"), ("C", "continue"), ("q", "quit"), ("x", None)])
def test_an_answer_by_key(q, key, word):
    q.ask("VRAM?", ("wait", "continue", "quit"))
    q.typed.append(key)
    assert q.poll() == word


def test_an_answer_that_is_not_offered_is_refused(q, capsys):
    q.ask("own engine", ("wait", "quit"))
    assert answer(q, "continue") == 1 and "wait" in capsys.readouterr().err
    q.typed.append("c")
    assert q.poll() is None


def test_there_must_be_a_question(q, capsys):
    assert answer(q, "wait") == 1
    assert text.NO_QUESTION.format(out=q.out_dir) in capsys.readouterr().err
    q.ask("VRAM?", ("wait",))
    q.close()
    assert answer(q, "wait") == 1


def test_an_old_answer_is_not_the_answer_to_the_next_question(q):
    q.ask("first", ("continue",))
    answer(q, "continue")
    q.close()
    q.typed.append("c")  # typed while nothing was asked
    q.ask("second", ("continue",))
    assert q.poll() is None


def test_a_changed_question_drops_the_answer_to_the_old_one(q):
    q.ask("6 GB?", ("continue",))
    answer(q, "continue")
    q.ask("3 GB?", ("continue",))
    assert q.poll() is None


def test_the_question_can_be_read_from_outside(q):
    q.ask("VRAM は 5.0 GB", ("wait", "continue"))
    assert "VRAM は 5.0 GB" in q.file.read_text(encoding="utf-8")
    q.close()
    assert not q.file.exists()


# ---------- the Windows notification ----------
def test_the_message_is_data_not_code(monkeypatch):
    seen = {}
    monkeypatch.setattr(notify.sys, "platform", "win32")
    monkeypatch.setattr(notify.subprocess, "Popen", lambda argv, **k: seen.update(argv=argv, env=k["env"]))
    nasty = "</text>'; calc.exe; $(calc)"
    notify.toast_now(nasty, "b")
    assert nasty not in " ".join(seen["argv"]) and seen["env"]["YONABE_TUNE_TITLE"] == nasty


@pytest.mark.parametrize("error", [OSError("no powershell"), ValueError("embedded null")])
def test_a_failed_notification_is_not_an_error(monkeypatch, error):
    def fail(*a, **k):
        raise error
    monkeypatch.setattr(notify.sys, "platform", "win32")
    monkeypatch.setattr(notify.subprocess, "Popen", fail)
    notify.toast_now("a", "b")


def test_tests_never_show_a_notification():
    assert notify.toast is not notify.toast_now
