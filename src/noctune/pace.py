"""How fast the PC itself was at each moment of the night.

The same settings can become much faster or slower while the tuner runs (on 2026-12-23 the
baseline went from 123 to 173 tokens per second in the middle of a night). So the baseline is
measured again every few trials, and a trial is compared with the baseline of its own time.
"""
from __future__ import annotations

from statistics import mean

CHECK_EVERY = 4   # measured trials between two runs of the baseline
MOVED = 0.10      # identical settings under one GPU budget differ by about 2 percent
BASE_PHASES = ("baseline", "check")
CANDIDATE_PHASES = ("search", "competitor")


def moved(a: float, b: float) -> bool:
    return abs(a - b) > MOVED * min(a, b)


def measured(r: dict) -> bool:
    return r.get("status") == "ok" and bool(r.get("tps"))


def _groups(records: list[dict]) -> list[tuple[int, int, float]]:
    """(first row, last row, mean speed) of the baseline runs made in a row at the same pace."""
    groups: list[list[int]] = []
    in_a_row = False
    for i, r in enumerate(records):
        if r.get("phase") not in BASE_PHASES:
            in_a_row = False
        elif measured(r):
            if in_a_row and not moved(records[groups[-1][-1]]["tps"], r["tps"]):
                groups[-1].append(i)
            else:
                groups.append([i])
            in_a_row = True
    return [(g[0], g[-1], mean(records[i]["tps"] for i in g)) for g in groups]


def _around(records: list[dict]) -> list[tuple[float | None, float | None]]:
    """For each row, the baseline before and after it. Both the same for a baseline run itself."""
    groups = _groups(records)
    out = []
    for i in range(len(records)):
        own = next((m for a, b, m in groups if a <= i <= b), None)
        before = next((m for _, b, m in reversed(groups) if b < i), None)
        after = next((m for a, _, m in groups if a > i), None)
        out.append((before, after) if own is None else (own, own))
    return out


def unsure(records: list[dict]) -> list[bool]:
    """Per row: a measured trial during which the pace may have changed, so its speed says nothing."""
    return [r.get("phase") in CANDIDATE_PHASES and measured(r) and None not in (a, b) and moved(a, b)
            for r, (a, b) in zip(records, _around(records))]


def percents(records: list[dict]) -> list[float | None]:
    """Per row: its speed in percent of the baseline of its own time, None if that is not known."""
    out = []
    for r, (before, after), lost in zip(records, _around(records), unsure(records)):
        known = r.get("phase") in BASE_PHASES + CANDIDATE_PHASES and measured(r) and before is not None and not lost
        out.append(100 * r["tps"] / mean(m for m in (before, after) if m is not None) if known else None)
    return out


def shifts(records: list[dict]) -> list[tuple[dict, dict]]:
    """Each pair of neighbouring runs of the baseline settings between which the pace changed."""
    base = [r for r in records if measured(r) and (r.get("phase") in BASE_PHASES or r.get("role") == "base")]
    return [(a, b) for a, b in zip(base, base[1:]) if moved(a["tps"], b["tps"])]


def unnoticed(records: list[dict]) -> int:
    """Measured trials since the last check run, when the final check then found another pace.

    Happens with tables from before the check runs: nobody can say which of these speeds are comparable.
    """
    base = [r for r in records if measured(r) and (r.get("phase") in BASE_PHASES or r.get("role") == "base")]
    first = next((i for i, r in enumerate(base) if r.get("role") == "base"), 0)
    return candidates_since_check(records) if first and moved(base[first - 1]["tps"], base[first]["tps"]) else 0


def candidates_since_check(records: list[dict]) -> int:
    """Measured trials since the baseline was last run (or tried: a failed check is not repeated at once)."""
    last = max((i for i, r in enumerate(records) if r.get("phase") in BASE_PHASES), default=-1)
    return sum(r.get("phase") in CANDIDATE_PHASES and measured(r) for r in records[last + 1:])
