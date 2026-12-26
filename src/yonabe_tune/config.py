"""Load a tuning config (TOML) into frozen dataclasses."""
from __future__ import annotations

import difflib
import math
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path


class ConfigError(ValueError):
    """Raised when a config file is missing something or has a bad value."""


WHEN_SHORT = ("ask", "wait", "continue")


@dataclass(frozen=True)
class MachineCfg:
    gpu_reserve_mib: int
    ram_min_free_gib: float
    gpu_temp_max_c: int
    watch_apps: list[str]
    wait_for_quiet_min: float          # how long to wait for room at least, and before shrinking by itself
    gpu_budget_mib: int | None = None  # GPU memory the engine may use; None: all but gpu_reserve_mib
    when_short: str = "ask"            # when there is less than that: one of WHEN_SHORT
    gpu_util_max: int | None = None    # wait while other programs use the GPU more than this (percent)


@dataclass(frozen=True)
class EngineCfg:
    kind: str
    port: int
    options: dict


@dataclass(frozen=True)
class QualityCfg:
    questions: Path


@dataclass(frozen=True)
class BudgetCfg:
    max_trials: int
    max_hours: float
    trial_timeout_min: float
    ready_timeout_min: float


@dataclass(frozen=True)
class Competitor:
    name: str
    settings: dict
    overrides: dict[str, str]


@dataclass(frozen=True)
class HeadCfg:
    """Who proposes the next settings: "random" (no AI) or "command" (an external AI command)."""
    kind: str = "random"
    argv: list[str] = field(default_factory=list)  # {prompt} and {workdir} are filled in per call
    reply: str = ""                 # the key of the answer when the command prints JSON; "" = plain text
    files: Path | None = None       # copied into the fresh folder the command runs in
    timeout_min: float = 5.0
    tools_off: bool = False         # the owner's word that this command cannot touch the PC


@dataclass(frozen=True)
class Config:
    machine: MachineCfg
    engine: EngineCfg
    space: dict
    floors: dict[str, str]
    quality: QualityCfg
    budget: BudgetCfg
    baseline: dict
    competitors: list[Competitor] = field(default_factory=list)
    seed: int = 0
    path: Path | None = None
    head: HeadCfg = field(default_factory=HeadCfg)


def names_of(cls) -> list[str]:
    return [f.name for f in fields(cls)]


def check_names(sec: dict, where: str, known) -> None:
    """A misspelled name must not be ignored: the owner would believe it is in force."""
    for name in sec:
        if name not in known:
            near = difflib.get_close_matches(name, list(known), n=1)
            hint = f"did you mean '{near[0]}'?" if near else f"known: {', '.join(known)}"
            raise ConfigError(f"{where} does not know '{name}'; {hint}")


def _table(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a table, got {value!r}")
    return value


def _section(data: dict, name: str) -> dict:
    if name not in data:
        raise ConfigError(f"missing section [{name}]")
    return _table(data[name], f"[{name}]")


def _get(sec: dict, sec_name: str, key: str, typ):
    if key not in sec:
        raise ConfigError(f"missing key '{key}' in [{sec_name}]")
    value = sec[key]
    if typ is float and isinstance(value, int) and not isinstance(value, bool):
        value = float(value)
    if not isinstance(value, typ) or (typ is int and isinstance(value, bool)):
        raise ConfigError(f"[{sec_name}] {key} must be {typ.__name__}, got {value!r}")
    if typ is float and not math.isfinite(value):
        raise ConfigError(f"[{sec_name}] {key} must be an ordinary number, got {value!r}")
    return value


def str_list(value, sec_name: str, key: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"[{sec_name}] {key} must be a list of strings, e.g. [\"chrome.exe\"]")
    return list(value)


def _takes_the_brakes_off(arg: str) -> bool:
    """Flags (and their values) that let an AI command change the PC without asking."""
    a = arg.lower()
    return "dangerously" in a or "danger-full-access" in a or "bypasspermissions" in a \
        or a.lstrip("-") == "yolo" or a.endswith("=yolo")


def _load_head(sec: dict, base: Path) -> HeadCfg:
    check_names(sec, "[head]", names_of(HeadCfg))
    if sec and "kind" not in sec:
        raise ConfigError("[head] needs kind = \"command\" (or \"random\" for no AI)")
    kind = sec.get("kind", "random")
    if kind == "random":
        if len(sec) > 1:
            raise ConfigError(f"[head] kind 'random' asks no AI, so it takes no {', '.join(k for k in sec if k != 'kind')}")
        return HeadCfg()
    if kind != "command":
        raise ConfigError(f"[head] kind must be 'random' or 'command', got {kind!r}")
    argv = str_list(sec.get("argv", []), "head", "argv")
    if not argv:
        raise ConfigError("[head] argv is needed for kind 'command', e.g. [\"agy\", \"-p\", \"{prompt}\"]")
    loose = [a for a in argv if _takes_the_brakes_off(a)]
    if loose:
        raise ConfigError(f"[head] argv has {loose[0]!r}; a head must not be able to change the PC")
    through_cmd = argv[0].lower().endswith((".cmd", ".bat")) or Path(argv[0]).stem.lower() == "cmd"
    if through_cmd and any("{prompt}" in a for a in argv):
        raise ConfigError("[head] argv: cmd.exe would misread {prompt}; leave it out to send it on stdin")
    opt = {"reply": "", "timeout_min": 5.0, "tools_off": False, **sec}
    timeout = _get(opt, "head", "timeout_min", float)
    if timeout <= 0:
        raise ConfigError("[head] timeout_min must be greater than 0")
    files = None
    if "files" in sec:
        files = (base / _get(sec, "head", "files", str)).resolve()
        if not files.is_dir():
            raise ConfigError(f"[head] files is not a folder: {files}")
    return HeadCfg(kind, argv, _get(opt, "head", "reply", str), files, timeout, _get(opt, "head", "tools_off", bool))


def load_config(path: Path) -> Config:
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"cannot read config {path.name}: {e}") from e
    base = path.parent
    check_names(data, "the config", [n for n in names_of(Config) if n != "path"])

    m = _section(data, "machine")
    check_names(m, "[machine]", names_of(MachineCfg))
    machine = MachineCfg(
        gpu_reserve_mib=_get(m, "machine", "gpu_reserve_mib", int),
        ram_min_free_gib=_get(m, "machine", "ram_min_free_gib", float),
        gpu_temp_max_c=_get(m, "machine", "gpu_temp_max_c", int),
        watch_apps=str_list(m.get("watch_apps", []), "machine", "watch_apps"),
        wait_for_quiet_min=_get({"wait_for_quiet_min": m.get("wait_for_quiet_min", 10)},
                                "machine", "wait_for_quiet_min", float),
        gpu_budget_mib=_get(m, "machine", "gpu_budget_mib", int) if "gpu_budget_mib" in m else None,
        when_short=m.get("when_short", "ask"),
        gpu_util_max=_get(m, "machine", "gpu_util_max", int) if "gpu_util_max" in m else None,
    )
    if machine.gpu_budget_mib is not None and machine.gpu_budget_mib <= 0:
        raise ConfigError("[machine] gpu_budget_mib must be greater than 0")
    if machine.gpu_util_max is not None and not 0 < machine.gpu_util_max <= 100:
        raise ConfigError("[machine] gpu_util_max must be between 1 and 100")
    if machine.when_short not in WHEN_SHORT:
        raise ConfigError(f"[machine] when_short must be one of {WHEN_SHORT}, got {machine.when_short!r}")
    if machine.wait_for_quiet_min < 0:
        raise ConfigError("[machine] wait_for_quiet_min must be 0 or more")
    e = _section(data, "engine")
    check_names(e, "[engine]", names_of(EngineCfg))
    engine = EngineCfg(
        kind=_get(e, "engine", "kind", str),
        port=_get(e, "engine", "port", int),
        options=dict(_table(e.get("options", {}), "[engine.options]")),
    )
    if not 1 <= engine.port <= 65535:
        raise ConfigError(f"[engine] port must be between 1 and 65535, got {engine.port}")
    space = _section(data, "space")
    floors = {str(k): str(v) for k, v in _table(data.get("floors", {}), "[floors]").items()}
    q = _section(data, "quality")
    check_names(q, "[quality]", names_of(QualityCfg))
    questions = Path(_get(q, "quality", "questions", str))
    if not questions.is_absolute():
        questions = (base / questions).resolve()
    b = _section(data, "budget")
    check_names(b, "[budget]", names_of(BudgetCfg))
    budget = BudgetCfg(
        max_trials=_get(b, "budget", "max_trials", int),
        max_hours=_get(b, "budget", "max_hours", float),
        trial_timeout_min=_get(b, "budget", "trial_timeout_min", float),
        ready_timeout_min=_get(b, "budget", "ready_timeout_min", float),
    )
    for name in ("max_trials", "max_hours", "trial_timeout_min", "ready_timeout_min"):
        if getattr(budget, name) <= 0:
            raise ConfigError(f"[budget] {name} must be greater than 0")
    baseline = dict(_section(data, "baseline"))
    competitors = []
    if not isinstance(data.get("competitors", []), list):
        raise ConfigError("competitors must be written as [[competitors]] tables")
    for i, c in enumerate(data.get("competitors", [])):
        where = f"[[competitors]] #{i + 1}"
        check_names(_table(c, where), where, names_of(Competitor))
        if "name" not in c:
            raise ConfigError(f"{where} needs a name")
        competitors.append(Competitor(
            name=str(c["name"]),
            settings=dict(_table(c.get("settings", baseline), f"{where} settings")),
            overrides={str(k): str(v) for k, v in _table(c.get("overrides", {}), f"{where} overrides").items()},
        ))
    seed = data.get("seed", 0)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ConfigError("seed must be an integer")
    _check_settings(space, floors, baseline, competitors)
    return Config(machine=machine, engine=engine, space=dict(space), floors=floors,
                  quality=QualityCfg(questions=questions), budget=budget,
                  baseline=baseline, competitors=competitors, seed=seed, path=path,
                  head=_load_head(_table(data.get("head", {}), "[head]"), base))


def _check_settings(space: dict, floors: dict, baseline: dict, competitors: list[Competitor]) -> None:
    """Fail at load time if the space breaks its floors or a fixed setting is not allowed."""
    from .space import build_space, validate  # local import: space imports ConfigError from here

    params = build_space(space, floors)
    errors = validate(baseline, params, floors)
    if errors:
        raise ConfigError("[baseline] is not allowed by [space]/[floors]: " + "; ".join(errors))
    for c in competitors:
        errors = validate(c.settings, params, floors)
        if errors:
            raise ConfigError(f"[[competitors]] {c.name}: settings not allowed: " + "; ".join(errors))
