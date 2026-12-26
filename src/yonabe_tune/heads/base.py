"""What every head (the part that proposes the next settings) looks like."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Proposal:
    settings: dict
    reason: str
    source: str = "random"  # "random", "ai", or "fallback": random because the AI gave nothing usable
    note: str = ""          # why it fell back


class Head(Protocol):
    def propose(self, history: list[dict], space: dict, remaining: dict) -> Proposal | None:
        """The next settings to try, or None when the head has nothing left to propose."""

    def write_notes(self, night, space: dict) -> str | None:
        """Notes for the next night, given the one that just ended (carry.Night). None: there are no new ones."""
