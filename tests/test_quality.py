from pathlib import Path

import pytest

from yonabe_tune.config import ConfigError
from yonabe_tune.quality import (QuestionResult, build_messages, load_questions,
                              parse_verdict, summarize)

ROOT = Path(__file__).resolve().parents[1]

# Pinned verbatim from local-llm-bench/hard/run_hard.py (research 1, MakajiAI/quantized-judge-j, MIT).
RUN_HARD_SYSTEM = ("あなたは日本の企業の経理部で、見積書の検算を担当しています。"
                   "ほかの担当者が計算した回答が正しいかどうかを、取引条件に照らして判定してください。")


def qr(item_id="q", label=True, verdict=True, tokens=100, gen_s=1.0, error=None):
    ok = (verdict == label) if verdict is not None else False
    return QuestionResult(item_id=item_id, label=label, verdict=verdict, ok=ok,
                          tokens=tokens, gen_s=gen_s, total_s=gen_s + 0.5, error=error)


def test_parse_verdict():
    assert parse_verdict("確かめました。\n判定: 正しい") is True
    assert parse_verdict("**判定：間違い**") is False
    assert parse_verdict("判定: 正しい\nやはり違う。判定: 誤り") is False
    assert parse_verdict("わかりません") is None
    assert parse_verdict(None) is None


def test_no_verdict_counts_wrong():
    s = summarize([qr(verdict=None), qr(verdict=True)])
    assert s["correct"] == 1
    assert s["no_verdict"] == 1
    assert s["total"] == 2


def test_summarize_tps_ignores_errors():
    s = summarize([qr(tokens=100, gen_s=1.0),
                   qr(tokens=900, gen_s=1.0, error="connection reset"),
                   qr(tokens=300, gen_s=2.0)])
    assert s["tps"] == pytest.approx(400 / 3.0)
    assert s["errors"] == 1


def test_summarize_tps_none_without_usable_questions():
    assert summarize([qr(tokens=None)])["tps"] is None
    assert summarize([])["tps"] is None


def test_j_matches_score_py():
    rs = [qr(label=True, verdict=True), qr(label=True, verdict=True),
          qr(label=False, verdict=True), qr(label=False, verdict=False)]
    assert summarize(rs)["j"] == pytest.approx(0.5)


def test_messages_match_run_hard():
    item = load_questions(ROOT / "tests" / "fixtures" / "questions4.json")[0]
    msgs = build_messages(item)
    assert msgs[0] == {"role": "system", "content": RUN_HARD_SYSTEM}
    user = msgs[1]["content"]
    assert user.startswith("次の見積書について、ある担当者が計算した回答があります。\n\n＝＝＝ 見積書 ＝＝＝\n")
    assert item["answer_text"] in user
    assert user.endswith("判定: 正しい\n判定: 間違い")


def test_load_questions_requires_fields(tmp_path):
    p = tmp_path / "q.json"
    p.write_text('[{"item_id": "a", "type": "OK", "label": true, "question": "x"}]', encoding="utf-8")
    with pytest.raises(ConfigError, match="answer_text"):
        load_questions(p)


def test_hard32_loads():
    items = load_questions(ROOT / "questions" / "mitsumori-hard32.json")
    assert len(items) == 32
    assert sum(it["label"] for it in items) == 12
