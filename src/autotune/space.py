"""The settings the tuner may change: their kinds, ranges and floors."""
from __future__ import annotations

import itertools
import json
import random
from dataclasses import dataclass, field

from .config import ConfigError, check_names

KINDS = {"int": ("kind", "help", "low", "high", "step"),  # the kinds, and what each may be given
         "choice": ("kind", "help", "values"), "bool": ("kind", "help")}
_FULL_LIST_LIMIT = 10_000
_RANDOM_TRIES = 1_000


@dataclass(frozen=True)
class Param:
    name: str
    kind: str
    low: int | None = None
    high: int | None = None
    step: int | None = None
    values: list = field(default_factory=list)
    help: str = ""  # what the setting does, for an AI head

    def points(self) -> list:
        if self.kind == "int":
            return list(range(self.low, self.high + 1, self.step))
        if self.kind == "bool":
            return [False, True]
        return list(self.values)


def _parse_bool(text: str, name: str) -> bool:
    t = text.strip().lower()
    if t in ("true", "on", "1", "yes"):
        return True
    if t in ("false", "off", "0", "no"):
        return False
    raise ConfigError(f"floor for '{name}' must be true/false, got {text!r}")


def _below_floor(p: Param, value, floor: str) -> bool:
    """True if value is below the floor (floor is the smallest allowed value)."""
    if p.kind == "int":
        try:
            return value < int(floor)
        except ValueError:
            raise ConfigError(f"floor for '{p.name}' must be a whole number, got {floor!r}") from None
    if p.kind == "bool":
        return _parse_bool(floor, p.name) and value is False
    if floor not in p.values:
        raise ConfigError(f"floor '{floor}' for '{p.name}' is not one of its values {p.values}")
    return value in p.values and p.values.index(value) < p.values.index(floor)


def build_space(space: dict, floors: dict) -> dict[str, Param]:
    params: dict[str, Param] = {}
    for name, spec in space.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"[space.{name}] must be a table")
        kind = spec.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise ConfigError(f"[space.{name}] kind must be one of {tuple(KINDS)}, got {kind!r}")
        check_names(spec, f"[space.{name}]", KINDS[kind])
        help_text = spec.get("help", "")
        if not isinstance(help_text, str):
            raise ConfigError(f"[space.{name}] help must be text")
        if kind == "int":
            try:
                low, high, step = int(spec["low"]), int(spec["high"]), int(spec.get("step", 1))
            except (KeyError, TypeError, ValueError) as e:
                raise ConfigError(f"[space.{name}] int needs low, high (and step): {e}") from e
            if step <= 0 or low > high:
                raise ConfigError(f"[space.{name}] needs low <= high and step > 0")
            p = Param(name, kind, low=low, high=high, step=step, help=help_text)
        elif kind == "choice":
            values = spec.get("values")
            if not isinstance(values, list) or not values or len(set(map(repr, values))) != len(values):
                raise ConfigError(f"[space.{name}] choice needs a non-empty list of distinct values")
            p = Param(name, kind, values=list(values), help=help_text)
        else:
            p = Param(name, kind, help=help_text)
        params[name] = p
    for name, floor in floors.items():
        if name not in params:
            raise ConfigError(f"[floors] {name} is not in [space]")
        low_points = [v for v in params[name].points() if _below_floor(params[name], v, floor)]
        if low_points:
            raise ConfigError(f"[space.{name}] has values below the floor {floor!r}: {low_points}")
    return params


def _type_ok(p: Param, value) -> bool:
    if p.kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if p.kind == "bool":
        return isinstance(value, bool)
    return True


def validate(settings: dict, space: dict[str, Param], floors: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(settings, dict):
        return ["settings must be a table/object"]
    for name in space:
        if name not in settings:
            errors.append(f"{name}: missing")
    for name, value in settings.items():
        p = space.get(name)
        if p is None:
            errors.append(f"{name}: not a tunable setting")
            continue
        if not _type_ok(p, value):
            errors.append(f"{name}: wrong type {value!r}")
            continue
        if not any(v == value and type(v) is type(value) for v in p.points()):
            errors.append(f"{name}: {value!r} is outside the allowed range")
            continue
        if name in floors and _below_floor(p, value, floors[name]):
            errors.append(f"{name}: {value!r} is below the floor {floors[name]!r}")
    return errors


def key(settings: dict) -> str:
    return json.dumps(settings, sort_keys=True, ensure_ascii=False)


def all_points(space: dict[str, Param]) -> int:
    n = 1
    for p in space.values():
        n *= len(p.points())
    return n


def sample(space: dict[str, Param], seed: int, exclude: set[str]) -> dict | None:
    """Return the first not-yet-tried point of a fixed order derived from seed.

    The order depends only on (space, seed), never on earlier calls, so a run that
    is interrupted and resumed with the tried keys excluded picks exactly what an
    uninterrupted run would have picked next. None means every point was tried
    (or, in a space too large to list, that 1000 draws found nothing new).
    """
    names = list(space)
    rng = random.Random(seed)
    if all_points(space) <= _FULL_LIST_LIMIT:
        combos = list(itertools.product(*(space[n].points() for n in names)))
        rng.shuffle(combos)
        for combo in combos:
            s = dict(zip(names, combo))
            if key(s) not in exclude:
                return s
        return None
    for _ in range(_RANDOM_TRIES):
        s = {n: rng.choice(space[n].points()) for n in names}
        if key(s) not in exclude:
            return s
    return None
