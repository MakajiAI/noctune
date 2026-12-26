"""What an AI head is told, and how its reply is read.

The head sees scores only: never the questions or answers (it could tune the settings
to the test), error texts (they can hold paths) or the names of running programs.
"""
from __future__ import annotations

import json
import re
from typing import Callable

from ..pace import BASE_PHASES, percents, unsure
from ..space import Param

MAX_PROMPT_CHARS = 24_000  # a Windows command line holds 32,767 characters
MAX_REASON_CHARS = 300
MAX_PART_CHARS = 400       # one trial's settings, or the reasons it was rejected
KEEP_FASTEST, KEEP_NEWEST = 10, 20
MAX_PAST_CHARS = 8_000      # all earlier nights together
MAX_NOTES_CHARS = 2_000     # the notes the AI leaves for the next night
KEEP_PER_NIGHT = (None, 10, 5, 2)  # the fastest trials of each earlier night, when all are too many
HELP_CHARS = (None, 100, 0)  # the help texts are cut only when leaving out trials was not enough

_INTRO = """You tune the settings of a local LLM engine for speed. Propose the ONE next trial.

How it works
- Each trial starts the engine with your settings, answers the same fixed questions and measures tokens per second.
- A trial may answer at most one question fewer correctly than the worse baseline run. In the end all runs of the
  winner are added up, and it must be as right as the baseline.
- The baseline is measured again every few trials (check-1, check-2, ...), because the PC itself becomes faster or
  slower. Compare trials by "% of baseline" (the baseline of the same time), not by tok/s.
- "pace changed" means the speed of that trial says nothing. Its settings may be tried again.
- Identical settings vary by several percent from run to run. More free RAM and more model parts on the GPU (gpu_slots)
  or in RAM (ram_slots) at launch also make a run faster, whatever the settings.
- Trials are few. Use the results: say which effect you expect and test it.
- Settings measured tonight may be measured once more, not a third time. It costs a trial, and then the average of both
  runs counts. The winner is measured twice more at the end in any case. Never propose the baseline settings themselves,
  or settings that failed.
- You need no tools and no files: everything you may know is below."""

_OUTRO = """Reply with exactly one JSON object and nothing else. Give every setting, with the JSON types shown above:
{"settings": {%s}, "reason": "<one or two sentences in Japanese: what you expect and why>"}"""


def _describe(p: Param, floor: str | None, help_chars: int | None) -> str:
    kind = "one of" if p.kind != "int" else "whole number, one of"
    values = ", ".join(json.dumps(v, ensure_ascii=False) for v in p.points())
    if len(values) > MAX_PART_CHARS:
        values = f"{p.low} to {p.high} in steps of {p.step}" if p.kind == "int" else values
    line = f"- {p.name}: {kind} {values}"
    if floor is not None:
        line += f" (not below {floor})"
    help_text = p.help[:help_chars]
    return line + (f". {help_text}" if help_text else "")


def _short(text: str) -> str:
    return text if len(text) <= MAX_PART_CHARS else text[:MAX_PART_CHARS] + "..."


def _row(r: dict, percent: float | None, lost: bool) -> str:
    parts = [str(r.get("name")), str(r.get("status")),
             _short(json.dumps(r.get("settings"), ensure_ascii=False))]
    if r.get("correct") is not None:
        parts.append(f"correct {r['correct']}/{r.get('total')}")
    if r.get("tps") is not None:
        parts.append(f"{r['tps']:.1f} tok/s")
    if percent is not None:
        parts.append(f"{percent:.1f}% of baseline")
    if lost:
        parts.append("pace changed")
    info = r.get("engine_info") or {}
    parts += [f"{k} {info[k]}" for k in ("gpu_slots", "ram_slots") if info.get(k) is not None]
    ram = (r.get("state") or {}).get("ram_free_gib")
    if ram is not None:
        parts.append(f"free RAM {ram:.1f} GiB")
    if r.get("status") == "rejected":  # the rule check's own words about the proposal
        parts.append("rejected: " + _short("; ".join(r.get("errors_text", []))))
    return "- " + " | ".join(parts)


def _pick(records: list[dict], fastest: int, newest: int) -> list[dict]:
    """The baseline, the fastest and the newest trials, in their original order."""
    speed = percents(records)
    ranked = sorted((i for i, r in enumerate(records) if speed[i] is not None and r.get("phase") not in BASE_PHASES),
                    key=lambda i: -speed[i])
    keep = {i for i, r in enumerate(records) if r.get("phase") == "baseline"}
    keep |= set(ranked[:fastest]) | set(range(max(0, len(records) - newest), len(records)))
    return [records[i] for i in sorted(keep)]


def _night_text(night, keep: int | None) -> str:
    """One earlier night: its baseline, its result, and its trials in percent of its own baseline."""
    trials = [(percent, r) for percent, r in zip(percents(night.rows), night.rows)
              if percent is not None and r.get("phase") not in BASE_PHASES]
    if keep is not None:
        trials = sorted(trials, key=lambda t: -t[0])[:keep]
    result = str(night.verdict)
    if night.best and night.verdict in ("faster", "slower", "no_difference", "quality_failed"):
        result += f" for {_short(json.dumps(night.best['settings'], ensure_ascii=False))}"
    lines = [f"{night.name}: baseline {_short(json.dumps(night.baseline, ensure_ascii=False))}. Final check: {result}"]
    for label, rows in (("Baseline", [r for r in night.rows if r.get("phase") in BASE_PHASES or r.get("role") == "base"]),
                        ("The candidate in the final check", [r for r in night.rows if r.get("role") == "cand"])):
        done = [r for r in rows if r.get("status") == "ok" and r.get("correct") is not None]
        if done:
            lines.append(f"{label}: correct {', '.join(str(r['correct']) for r in done)} of {done[0].get('total')}")
    lines += [f"- {_short(json.dumps(r['settings'], ensure_ascii=False))} | correct {r.get('correct')}/{r.get('total')} | "
              f"{percent:.1f}% of that night's baseline" for percent, r in trials]
    return "\n".join(lines)


def past_text(nights: list) -> str:
    """The earlier nights, shortened to fit: first to their fastest trials, then by leaving out the oldest."""
    for keep in KEEP_PER_NIGHT:
        parts = [_night_text(n, keep) for n in nights]
        if sum(len(p) + 1 for p in parts) <= MAX_PAST_CHARS:
            return "\n".join(parts)
    while parts and sum(len(p) + 1 for p in parts) > MAX_PAST_CHARS:
        parts.pop(0)
    return "\n".join(parts)


def _from_before(past: str, notes: str) -> list[str]:
    out = []
    if past:
        out.append("Earlier nights (same PC, model and questions). A setting that was only measured once may have been lucky "
                   f"or unlucky; it may be proposed again if you say why.\n{past}")
    if notes:
        out.append(f"Your notes from the last night (an aid, not a rule)\n{notes}")
    return out


_NOTES_INTRO = """You tune the settings of a local LLM engine for speed, one night at a time. Tonight is over.
Rewrite your notes for the next night. They are the only words that are passed on, so keep what is still useful of the old
ones and correct what tonight showed to be wrong.

Write in Japanese, at most %d characters: which settings helped, which did not, how sure you are (measured once, or
confirmed), and what to try next. Differences of a few percent between single trials are noise. State only what the
numbers below show."""

_NOTES_OUTRO = """Reply with exactly one JSON object and nothing else:
{"notes": "<the new notes>"}"""


def build_notes_prompt(space: dict[str, Param], night, past: list, notes: str) -> str:
    settings = "\n".join(_describe(p, None, HELP_CHARS[1]) for p in space.values())[:MAX_PROMPT_CHARS // 4]
    tonight = _night_text(night, None)
    if len(tonight) > MAX_PAST_CHARS:
        tonight = _night_text(night, KEEP_FASTEST)
    parts = [_NOTES_INTRO % MAX_NOTES_CHARS, "Settings\n" + settings, "Tonight\n" + tonight[:MAX_PAST_CHARS],
             *_from_before(past_text(past)[:MAX_PAST_CHARS // 2], notes[:MAX_NOTES_CHARS])]
    return "\n\n".join([*parts, _NOTES_OUTRO])


def build_prompt(records: list[dict], space: dict[str, Param], floors: dict, remaining: dict,
                 problem: str = "", past: str = "", notes: str = "") -> str:
    example = ", ".join(f'"{name}": ...' for name in space)
    budget = records[-1].get("gpu_budget_mib") if records else None
    room = f"GPU memory the engine may use: {budget / 1024:.1f} GiB in every trial.\n" if budget else ""
    left = f"{room}Trials left: {remaining['trials']}. Time left: about {remaining['seconds'] / 60:.0f} minutes."

    # worked out from the whole table: leaving out rows must not change what a trial is compared with
    shown = {id(r): _row(r, percent, lost) for r, percent, lost in zip(records, percents(records), unsure(records))}

    def text(rows: list[dict], help_chars: int | None) -> str:
        settings = "\n".join(_describe(p, floors.get(name), help_chars) for name, p in space.items())
        dropped = len(records) - len(rows)
        note = f"\n({dropped} other trials are left out to keep this short.)" if dropped else ""
        parts = [_INTRO, "Settings\n" + settings, *_from_before(past, notes),
                 "Results of tonight so far\n" + ("\n".join(shown[id(r)] for r in rows) or "(none)") + note, left]
        if problem:
            parts.append(f"Your last reply could not be used: {problem}")
        return "\n\n".join([*parts, _OUTRO % example])

    for help_chars in HELP_CHARS:
        out = text(records, help_chars)
        fastest, newest = KEEP_FASTEST, KEEP_NEWEST
        while len(out) > MAX_PROMPT_CHARS and newest >= 1:
            out = text(_pick(records, fastest, newest), help_chars)
            fastest, newest = max(1, fastest // 2), newest // 2
        if len(out) <= MAX_PROMPT_CHARS:
            break
    return out


_UNSAVABLE = re.compile("[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff]")  # control characters and halves of a surrogate pair


def _clean(value):
    """A JSON value with every character that cannot be saved or put in a command line as "?"."""
    if isinstance(value, str):
        return _UNSAVABLE.sub("?", value)
    if isinstance(value, dict):
        return {_clean(k): _clean(v) for k, v in value.items()}
    return [_clean(v) for v in value] if isinstance(value, list) else value


def _last_object(text: str, wanted: Callable[[dict], object]):
    """What `wanted` makes of the last JSON object in the reply that it accepts (does not return None for)."""
    decoder = json.JSONDecoder()
    found = None
    at = text.find("{")
    while at != -1:
        try:
            obj, end = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            end = at + 1
        else:
            try:
                got = wanted(obj)
            except RecursionError:
                got = None
            found = found if got is None else got
        at = text.find("{", end)
    return found


def parse_reply(text: str) -> tuple[dict, str] | None:
    """The last JSON object with a "settings" object in the reply, and its reason. None if there is none."""
    def wanted(obj: dict):
        if not isinstance(obj.get("settings"), dict):
            return None
        settings, reason = _clean(obj["settings"]), _clean(obj.get("reason"))
        return settings, ("" if reason is None else str(reason))[:MAX_REASON_CHARS]
    return _last_object(text, wanted)


def parse_notes(text: str) -> str | None:
    """The notes in the reply, cut to their limit. None if there are none."""
    def wanted(obj: dict):
        notes = obj.get("notes")
        return _clean(notes).strip()[:MAX_NOTES_CHARS] or None if isinstance(notes, str) else None
    return _last_object(text, wanted)
