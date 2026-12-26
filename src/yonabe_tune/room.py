"""Room on the GPU: how much memory the engine may use, and asking the owner when there is less.

Engines such as Strata fill whatever is free when they start, so the same settings run at
another speed when other programs use more or less. One budget for the whole night keeps
the trials comparable, and lets somebody with a small or busy GPU tune for that size.
"""
from __future__ import annotations

import contextlib
import sys
from pathlib import Path
from typing import Callable

from .config import MachineCfg

CROWDED = 2 / 3  # 127 undisturbed starts placed 75 to 100 percent of the planned parts, three disturbed ones 0, 9 and 60
SAME_PLACED = 0.10
MARGIN_MIB = 512  # other programs' use moves all the time; with 256 a night on a busy PC stopped again soon
STEP_MIB = 256


def default_budget(state: dict, m: MachineCfg) -> int | None:
    """The budget a night starts with; None means the GPU memory is not checked."""
    if m.gpu_budget_mib is not None:
        return m.gpu_budget_mib
    used, free = state.get("gpu_used_mib"), state.get("gpu_free_mib")
    if used is None or free is None:
        return None
    left = used + free - m.gpu_reserve_mib
    return left if left > 0 else None


def smaller_budget(state: dict) -> int | None:
    """A budget that fits into what is free now; None if nothing useful is."""
    free = state.get("gpu_free_mib")
    if free is None:
        return None
    return (free - MARGIN_MIB) // STEP_MIB * STEP_MIB or None if free > MARGIN_MIB else None


ANSWERS = ("wait", "continue", "quit")
QUESTION_FILE, ANSWER_FILE = "question.txt", "answer.txt"
_OFFERED = "answers: "  # the last line of the question file


def _typed_key() -> str | None:
    """A key pressed in the tuner's own window, if it has one."""
    if sys.platform != "win32" or not sys.stdin or not sys.stdin.isatty():
        return None
    import msvcrt
    if not msvcrt.kbhit():
        return None
    key = msvcrt.getwch()
    if key in ("\x00", "\xe0"):  # an arrow or function key comes as two; the second may look like a letter
        msvcrt.getwch()
        return None
    return key


class Question:
    """One open question to the owner, answered by a key or by `yonabe_tune answer` in another window."""

    def __init__(self, out_dir: Path, keys: Callable[[], str | None] = _typed_key):
        self.out_dir = Path(out_dir)
        self.file = self.out_dir / QUESTION_FILE
        self._answer = self.out_dir / ANSWER_FILE
        self._keys = keys
        self._offered: tuple[str, ...] = ()

    def ask(self, message: str, answers: tuple[str, ...]) -> None:
        self.close()
        while self._keys() is not None:  # typed before the question was there
            pass
        self._offered = answers
        with contextlib.suppress(OSError):  # the keys still work
            self.out_dir.mkdir(parents=True, exist_ok=True)
            self.file.write_text(f"{message}\n{_OFFERED}{' '.join(answers)}\n", encoding="utf-8")

    def poll(self) -> str | None:
        """The answer, once, or None."""
        key = (self._keys() or "").lower()
        word = next((a for a in ANSWERS if key and a[0] == key), None)
        if word is None and self._answer.exists():
            try:
                word = self._answer.read_text(encoding="utf-8").strip()
                self._answer.unlink()
            except OSError:
                return None  # being written right now: read it at the next look
        return word if word in self._offered else None

    def close(self) -> None:
        self._offered = ()
        for path in (self.file, self._answer):
            with contextlib.suppress(OSError):  # e.g. open in an editor; must not end the night
                path.unlink(missing_ok=True)


def send_answer(out_dir: Path, word: str) -> tuple[str, ...] | None:
    """Answer the open question of another window. Returns what it offers, or None if nothing is asked."""
    question = Path(out_dir) / QUESTION_FILE
    if not question.exists():
        return None
    last = question.read_text(encoding="utf-8").rstrip().splitlines()[-1]
    offered = tuple(last.removeprefix(_OFFERED).split())
    if word in offered:
        part = Path(out_dir) / (ANSWER_FILE + ".part")
        part.write_text(word, encoding="utf-8")
        part.replace(Path(out_dir) / ANSWER_FILE)  # never seen half-written
    return offered


def crowded_out(parts: tuple[int, int] | None, seen: list[int]) -> bool:
    """Did another program take GPU memory while the engine started?

    parts: how many parts of the model the engine planned to put on the GPU, and how many it did.
    seen: what was placed at the crowded starts of the same settings just before. The same number
    again is no accident: these settings get no more on this PC, so they are measured like that.
    """
    if parts is None or not parts[0]:
        return False
    planned, placed = parts
    again = bool(seen) and abs(placed - seen[-1]) <= SAME_PLACED * max(placed, seen[-1])
    return placed < CROWDED * planned and not again
