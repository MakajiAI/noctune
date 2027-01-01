"""What one night hands to the next one: the confirmed settings, the right answers of the first baseline,
the earlier results, and the AI's notes.

A series of nights lives in one folder: night-001, night-002, ... Only nights under the same
conditions are used (engine, model, questions, space, floors, GPU budget, first baseline).
Neither the model's weights nor the tuner's own code ever change.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean

from .ledger import Ledger, of_budget, tried_keys
from .report import summary_from_records
from .runner import SETUP_FILE

META = "run.json"
START_FILE = "night.json"
NOTES_FILE = "notes.md"
LEFT = "left"  # a night that was cut off and cannot go on because the config changed
SAME = ("engine", "engine_info", "space", "floors", "questions_sha256")


@dataclass(frozen=True)
class Start:
    """How a night begins. Saved, so that a night that was cut off goes on the same way."""
    origin: dict             # the baseline of the config: where the series began
    baseline: dict           # the baseline of this night
    taken_from: str | None   # the night that confirmed it
    standard: float | None   # right answers per run with the origin, over all earlier nights


@dataclass(frozen=True)
class Night:
    name: str
    baseline: dict
    rows: list[dict]
    verdict: str | None
    best: dict | None


def _read(path: Path) -> dict | None:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return obj if isinstance(obj, dict) else None


def save(out: Path, start: Start) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / START_FILE).write_text(json.dumps(asdict(start), ensure_ascii=False, indent=1), encoding="utf-8")


def load(out: Path) -> Start | None:
    obj = _read(Path(out) / START_FILE)
    return Start(**obj) if obj else None


def standard_of(out: Path) -> float | None:
    start = load(out)
    return start.standard if start else None


def notes(out: Path) -> str:
    """What the AI noted at the end of this night, "" when there is nothing."""
    try:
        return (Path(out) / NOTES_FILE).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def tried(night: Night) -> set[str]:
    return tried_keys(night.rows)


def nights(home: Path) -> list[Path]:
    return sorted(p for p in Path(home).glob("night-*") if p.is_dir() and p.name[6:].isdigit())


def finished(out: Path) -> bool:
    meta = _read(out / META)
    return meta is not None and meta.get("stopped") in (None, LEFT)


def folder(home: Path) -> tuple[Path, bool]:
    """The folder for the next run, and whether it goes on with a night that was cut off."""
    done = nights(home)
    if done and not finished(done[-1]):
        return done[-1], True
    return Path(home) / f"night-{int(done[-1].name[6:]) + 1 if done else 1:03d}", False


def earlier(home: Path, setup: dict, origin: dict, budget: int | None, before: Path | None = None) -> list[Night]:
    """The nights whose results may be used under this setup, oldest first."""
    out = []
    for p in nights(home):
        start, theirs = load(p), _read(p / SETUP_FILE)
        if before is not None and p.name >= before.name:
            break
        if not start or not theirs or start.origin != origin or any(theirs.get(k) != setup.get(k) for k in SAME):
            continue
        rows = of_budget(Ledger(p / "results.jsonl").records(), budget)
        if not rows:
            continue
        stopped = None if finished(p) else (_read(p / META) or {}).get("stopped") or "interrupted"
        summary = summary_from_records(rows, stopped, start.standard)
        out.append(Night(p.name, start.baseline, rows, summary["verdict"], summary["best"]))
    return out


def next_start(home: Path, setup: dict, origin: dict, budget: int | None) -> Start:
    """The baseline of the next night: the last settings a final check confirmed as faster, else the config's."""
    done = earlier(home, setup, origin, budget)
    # settings with overrides (such as Strata's own tuning) cannot be written as a baseline
    winners = [n for n in done if n.verdict == "faster" and not n.best.get("overrides")]
    right = [r["correct"] for n in done for r in n.rows
             if r.get("status") == "ok" and r.get("settings") == origin and not r.get("overrides")]
    return Start(origin=origin, baseline=winners[-1].best["settings"] if winners else origin,
                 taken_from=winners[-1].name if winners else None, standard=mean(right) if right else None)


