"""The AI head: asks an external command (agy, codex, claude ...) for the next settings.

The command may be an agent that can change the PC by itself, so the config must call it
with its tools off. It runs in a fresh folder, without API keys (those would cost money).
Whatever it answers is only a proposal: the runner checks it like any other.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from .. import text
from ..config import ConfigError, HeadCfg
from ..proc import run_captured
from .base import Head, Proposal
from .prompt import build_notes_prompt, build_prompt, parse_notes, parse_reply, past_text

ASKS_PER_PROPOSAL = 2       # an unusable reply is asked for once more
GIVE_UP_AFTER = 3           # proposals in a row without a usable reply: random for the rest of this run
_NO_OBJECT = 'it held no JSON object with "settings"'


def head_name(argv: list[str]) -> str:
    """The command and the model it was given, for the report: "agy（gemini-4-hydrogen-medium）"."""
    command, model = Path(argv[0]).stem, ""
    for flag, value in zip(argv, [*argv[1:], ""]):
        if flag in ("--model", "-m"):
            model = value
        elif flag.startswith("--model="):
            model = flag.removeprefix("--model=")
    return text.HEAD_WITH_MODEL.format(command=command, model=model) if model else command


class CommandHead:
    def __init__(self, cfg: HeadCfg, floors: dict, fallback: Head, log_dir: Path, past: list = (), notes: str = ""):
        command = shutil.which(cfg.argv[0])
        if command is None:
            raise ConfigError(f"[head] argv: the command '{cfg.argv[0]}' was not found")
        if command.lower().endswith((".cmd", ".bat")) and any("{prompt}" in a for a in cfg.argv):
            raise ConfigError(f"[head] argv: '{cfg.argv[0]}' is a .cmd file and cmd.exe would misread {{prompt}}; "
                              "leave it out to send it on stdin")
        self.cfg, self.floors, self.fallback = cfg, floors, fallback
        self.argv = [command, *cfg.argv[1:]]
        self.log_dir = Path(log_dir)
        self.past, self.notes = list(past), notes  # earlier nights (carry.Night) and what the AI noted then
        self._failed_in_a_row = 0

    def propose(self, history: list[dict], space: dict, remaining: dict) -> Proposal | None:
        spare = self.fallback.propose(history, space, remaining)
        if spare is None:  # every combination was tried
            return None
        if self._failed_in_a_row >= GIVE_UP_AFTER:
            return Proposal(spare.settings, spare.reason, "fallback", text.HEAD_GIVEN_UP)
        problem = why = ""
        for _ in range(ASKS_PER_PROPOSAL):
            try:
                answer, why = self._ask(build_prompt(history, space, self.floors, remaining, problem,
                                                          past_text(self.past), self.notes))
            except subprocess.TimeoutExpired:  # asking again would only wait as long again
                why = text.HEAD_TIMEOUT.format(n=self.cfg.timeout_min)
                break
            if answer is not None:
                self._failed_in_a_row = 0
                return Proposal(answer[0], answer[1], "ai")
            problem = "" if why else _NO_OBJECT  # a failed command is not the AI's mistake
            why = why or text.HEAD_UNREADABLE
        self._failed_in_a_row += 1
        return Proposal(spare.settings, spare.reason, "fallback", why)

    def write_notes(self, night, space: dict) -> str | None:
        for _ in range(ASKS_PER_PROPOSAL):
            try:
                notes, _why = self._ask(build_notes_prompt(space, night, self.past, self.notes), parse_notes)
            except subprocess.TimeoutExpired:
                return None
            if notes is not None:
                return notes
        return None

    def _ask(self, prompt: str, read=parse_reply) -> tuple:
        """(what `read` found in the answer, or None; why the command itself failed, or "")."""
        env = {k: v for k, v in os.environ.items() if not k.upper().endswith("_API_KEY")}
        by_arg = any("{prompt}" in a for a in self.argv)
        code, out, err = None, "", ""
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="yonabe-tune-head-", ignore_cleanup_errors=True) as folder:
            if self.cfg.files is not None:
                shutil.copytree(self.cfg.files, folder, dirs_exist_ok=True)
            argv = [a.replace("{workdir}", folder).replace("{prompt}", prompt) for a in self.argv]
            try:
                code, out, err = run_captured(argv, timeout_s=self.cfg.timeout_min * 60, cwd=folder, env=env,
                                              stdin=None if by_arg else prompt.encode("utf-8"))
            except (OSError, ValueError) as e:  # ValueError: a character no command line can hold
                err = str(e)
            finally:
                self._log(prompt, code, out, err, time.monotonic() - started)
        if code != 0:
            return None, text.HEAD_COMMAND_FAILED.format(code=code, detail=(err or out)[-200:])
        if self.cfg.reply:
            try:
                out = str(json.loads(out)[self.cfg.reply])
            except (ValueError, KeyError, TypeError, RecursionError):
                return None, text.HEAD_NO_REPLY_KEY.format(key=self.cfg.reply, detail=out[:200])
        return read(out), ""

    def _log(self, prompt: str, code: int | None, out: str, err: str, seconds: float) -> None:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        n = max((int(p.stem) for p in self.log_dir.glob("*.txt") if p.stem.isdigit()), default=0) + 1
        (self.log_dir / f"{n:03d}.txt").write_text(
            f"# exit code {code}, {seconds:.1f} s\n\n## prompt\n{prompt}\n\n## stdout\n{out}\n\n## stderr\n{err}\n",
            encoding="utf-8")
