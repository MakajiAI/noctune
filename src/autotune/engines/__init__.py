"""Engine adapters."""
from __future__ import annotations

from ..config import Config, ConfigError
from .base import Engine


def make_engine(cfg: Config) -> Engine:
    kind = cfg.engine.kind
    if kind == "fake":
        from .fake import FakeEngine
        return FakeEngine(cfg.engine, cfg.quality.questions)
    if kind == "strata":
        from .strata import StrataEngine
        return StrataEngine(cfg.engine)
    raise ConfigError(f"[engine] kind '{kind}' is not supported (use 'fake' or 'strata')")
