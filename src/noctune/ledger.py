"""The results table: one JSON object per line, appended and synced per trial.

A run that stops half-way (Ctrl+C, reboot, power loss) leaves at most one broken
last line; it is skipped on read, so a later run can resume from the table.
"""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

from .pace import measured, unsure

PHASES = ("baseline", "competitor", "search", "check", "confirm")
STATUSES = ("ok", "failed", "start_failed", "aborted", "off_conditions", "rejected")
# Settings skipped because the PC was busy were never measured, so they may be tried again.
NOT_TRIED = ("off_conditions",)
MAX_RUNS = 2  # how often one setting may be measured in the search of a night


def tried_keys(records: list[dict]) -> set[str]:
    """Settings that need no other try. Not those whose speed is unknown because the pace of the PC changed."""
    return {r["key"] for r, lost in zip(records, unsure(records))
            if r.get("key") and r.get("status") not in NOT_TRIED and not lost}


def closed_keys(records: list[dict]) -> set[str]:
    """Settings that may not be proposed (any more) tonight: measured often enough, failed, or the baseline itself."""
    runs = Counter(r["key"] for r, lost in zip(records, unsure(records))
                   if r.get("phase") == "search" and measured(r) and r.get("key") and not lost)
    other = {r.get("key") for r in records if r.get("status") not in (*NOT_TRIED, "rejected")
             and not (r.get("phase") == "search" and measured(r))}
    again = {k for k, n in runs.items() if n < MAX_RUNS} - other
    return tried_keys(records) - again


def of_budget(records: list[dict], budget_mib: int | None) -> list[dict]:
    """The rows measured with this GPU memory budget. Only those may be compared with each other."""
    return [r for r in records if r.get("gpu_budget_mib") == budget_mib]


def current(records: list[dict]) -> list[dict]:
    """The rows of the budget the run is using now (that of its last row)."""
    return of_budget(records, records[-1].get("gpu_budget_mib")) if records else []


class Ledger:
    def __init__(self, path: Path):
        self.path = Path(path)

    def append(self, rec: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        needs_newline = False
        if self.path.exists() and self.path.stat().st_size > 0:
            with open(self.path, "rb") as f:
                f.seek(-1, os.SEEK_END)
                needs_newline = f.read(1) != b"\n"
        line = json.dumps(rec, ensure_ascii=False)
        # errors="replace": half of a surrogate pair must not cost the row, or the rest of the night
        with open(self.path, "a", encoding="utf-8", errors="replace", newline="\n") as f:
            if needs_newline:
                f.write("\n")
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())

    def records(self) -> list[dict]:
        return self._read()[0]

    def skipped_lines(self) -> int:
        """How many non-empty lines could not be read (shown in the report)."""
        return self._read()[1]

    def _read(self) -> tuple[list[dict], int]:
        if not self.path.exists():
            return [], 0
        out, skipped = [], 0
        # errors="replace": a write can be cut inside a character; that line is then skipped below
        with open(self.path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    skipped += 1  # e.g. a line cut off by an interrupted write
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
                else:
                    skipped += 1
        return out, skipped

    def done_keys(self) -> set[str]:
        return tried_keys(self.records())

    def find(self, phase: str) -> list[dict]:
        return [r for r in self.records() if r.get("phase") == phase]
