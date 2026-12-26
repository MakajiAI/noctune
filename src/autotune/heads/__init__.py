"""The heads: who proposes the next settings."""
from __future__ import annotations

from pathlib import Path

from ..config import Config
from ..ledger import tried_keys
from .base import Head, Proposal
from .command_head import CommandHead, head_name
from .random_head import RandomHead

__all__ = ["CommandHead", "Head", "Proposal", "RandomHead", "head_name", "make_head"]


def make_head(cfg: Config, out_dir: Path, past: list = (), notes: str = "") -> Head:
    """past: earlier nights under the same conditions (carry.Night). notes: what the AI wrote after the last one."""
    spare = RandomHead(cfg.seed, set().union(*(tried_keys(n.rows) for n in past)))
    if cfg.head.kind == "random":
        return spare
    return CommandHead(cfg.head, cfg.floors, spare, Path(out_dir) / "head", past, notes)
