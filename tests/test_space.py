import pytest

from yonabe_tune.config import ConfigError
from yonabe_tune.space import all_points, build_space, key, sample, validate

SPEED = {"speed": {"kind": "int", "low": 10, "high": 50, "step": 10},
         "broken": {"kind": "bool"}}


def test_validate_ok_and_out_of_range():
    sp = build_space(SPEED, {})
    assert validate({"speed": 30, "broken": False}, sp, {}) == []
    errs = validate({"speed": 60, "broken": False}, sp, {})
    assert errs and any("speed" in e for e in errs)


def test_validate_missing_extra_and_type():
    sp = build_space(SPEED, {})
    assert any("broken" in e for e in validate({"speed": 30}, sp, {}))
    assert any("zzz" in e for e in validate({"speed": 30, "broken": True, "zzz": 1}, sp, {}))
    assert any("broken" in e for e in validate({"speed": 30, "broken": "yes"}, sp, {}))
    assert any("speed" in e for e in validate({"speed": 35, "broken": True}, sp, {}))


def test_floor_rejects_low_choice():
    sp = build_space({"context": {"kind": "choice", "values": ["32k", "64k", "128k"]}}, {})
    errs = validate({"context": "32k"}, sp, {"context": "64k"})
    assert errs and any("context" in e for e in errs)
    assert validate({"context": "128k"}, sp, {"context": "64k"}) == []


def test_build_space_rejects_floor_conflict():
    build_space({"context": {"kind": "choice", "values": ["64k", "128k"]}}, {"context": "64k"})
    with pytest.raises(ConfigError):
        build_space({"context": {"kind": "choice", "values": ["32k", "64k"]}}, {"context": "64k"})


def test_key_is_order_independent():
    assert key({"a": 1, "b": 2}) == key({"b": 2, "a": 1})


def test_sample_exhausts_then_none():
    sp = build_space({"x": {"kind": "bool"}}, {})
    assert all_points(sp) == 2
    seen = set()
    for _ in range(2):
        s = sample(sp, 1, seen)
        assert s is not None
        seen.add(key(s))
    assert len(seen) == 2
    assert sample(sp, 1, seen) is None


def test_sample_order_survives_resume():
    sp = build_space({"a": {"kind": "int", "low": 1, "high": 6, "step": 1}, "b": {"kind": "bool"}}, {})
    full, done = [], set()
    for _ in range(6):
        s = sample(sp, 1, done)
        full.append(s)
        done.add(key(s))
    # interrupted after 3 trials, then resumed with a fresh start
    resumed_done = {key(s) for s in full[:3]}
    resumed = []
    for _ in range(3):
        s = sample(sp, 1, resumed_done)
        resumed.append(s)
        resumed_done.add(key(s))
    assert resumed == full[3:]


def test_int_floor_must_be_numeric():
    with pytest.raises(ConfigError, match="speed"):
        build_space(SPEED, {"speed": "64k"})


def test_int_and_bool_floors():
    sp = build_space({"speed": {"kind": "int", "low": 30, "high": 50, "step": 10},
                      "fast": {"kind": "bool"}}, {})
    floors = {"speed": "40", "fast": "true"}
    assert any("speed" in e for e in validate({"speed": 30, "fast": True}, sp, floors))
    assert any("fast" in e for e in validate({"speed": 40, "fast": False}, sp, floors))
    assert validate({"speed": 40, "fast": True}, sp, floors) == []
    with pytest.raises(ConfigError):
        build_space({"fast": {"kind": "bool"}}, {"fast": "true"})  # False is in the space


def test_choice_value_type_must_match():
    sp = build_space({"x": {"kind": "choice", "values": [1, 2]}}, {})
    assert validate({"x": 1}, sp, {}) == []
    assert any("x" in e for e in validate({"x": True}, sp, {}))
