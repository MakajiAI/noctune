"""The no-AI head: picks untried settings at random with a fixed seed."""
from __future__ import annotations

from .. import text
from ..ledger import NOT_TRIED, tried_keys
from ..space import sample
from .base import Proposal


class RandomHead:
    def __init__(self, seed: int, skip: set[str] = frozenset()):
        self.seed, self.skip = seed, skip  # skip: measured on earlier nights, so only when nothing else is left

    def propose(self, history: list[dict], space: dict, remaining: dict) -> Proposal | None:
        done = tried_keys(history)
        later = {r["key"] for r in history if r.get("status") in NOT_TRIED and r.get("key")}  # spoiled by a busy PC
        settings = (sample(space, self.seed, done | self.skip | later) or sample(space, self.seed, done | later)
                    or sample(space, self.seed, done))
        return None if settings is None else Proposal(settings, text.RANDOM_REASON)

    def write_notes(self, night, space: dict) -> str | None:
        return None
