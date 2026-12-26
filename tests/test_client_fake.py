from yonabe_tune.client import list_model, run_quality
from yonabe_tune.quality import load_questions, summarize

from conftest import FIXTURE_QUESTIONS, free_port

ITEMS = load_questions(FIXTURE_QUESTIONS)


def test_fake_correct_and_speed(fake_engine):
    url = fake_engine({"speed": 50, "broken": False})
    assert list_model(url, 2) == "fake"
    s = summarize(run_quality(url, "fake", ITEMS, 10, None))
    assert s["correct"] == 4
    assert s["errors"] == 0
    assert 30 <= s["tps"] <= 70


def test_fake_broken_misses_errors(fake_engine):
    url = fake_engine({"speed": 50, "broken": True})
    assert summarize(run_quality(url, "fake", ITEMS, 10, None))["correct"] == 2


def test_connection_drop_is_error_not_exception(fake_engine):
    url = fake_engine({"speed": 50, "broken": False, "die_after": 2})
    results = run_quality(url, "fake", ITEMS, 5, None)
    assert len(results) == 4
    assert results[0].error is None
    assert all(r.error for r in results[1:])
    assert summarize(results)["errors"] == 3


def test_list_model_none_when_closed():
    assert list_model(f"http://127.0.0.1:{free_port()}", 1) is None


def test_list_model_on_closed_port_is_quick():
    import time as _t
    from conftest import free_port as _fp
    t0 = _t.monotonic()
    assert list_model(f"http://127.0.0.1:{_fp()}", 5) is None
    assert _t.monotonic() - t0 < 1.0
