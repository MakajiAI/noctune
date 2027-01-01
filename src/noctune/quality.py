"""Correctness check: ask the model to verify a quotation answer, then score its verdicts.

The prompts and the verdict parser are copied verbatim from the author's earlier
research project ("research 1": MakajiAI/quantized-judge-j, MIT License), where the
same 32 Japanese sales-tax quotation items were used to measure LLM judges.
The model must end its reply with "判定: 正しい" (correct) or "判定: 間違い" (wrong).
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .config import ConfigError

REQUIRED_FIELDS = ("item_id", "type", "label", "question", "answer_text")

SYSTEM = ("あなたは日本の企業の経理部で、見積書の検算を担当しています。"
          "ほかの担当者が計算した回答が正しいかどうかを、取引条件に照らして判定してください。")
CRIT = ("回答の最後にある5つの数字（10%対象の税抜金額、8%対象の税抜金額、10%の消費税額、8%の消費税額、税込合計）が、"
        "取引条件に照らしてすべて正しければ「正しい」、1つでも違っていれば「間違い」です。")
INST = CRIT + "\n回答の計算を、取引条件に照らして1つずつ確かめてください。確かめた過程を簡潔に書いたあと、最後の行に次のどちらかを書いてください。\n判定: 正しい\n判定: 間違い"


@dataclass(frozen=True)
class QuestionResult:
    item_id: str
    label: bool
    verdict: bool | None
    ok: bool
    tokens: int | None
    gen_s: float | None
    total_s: float
    error: str | None
    prompt_tokens: int | None = None  # tokens the engine had to read (cached ones excluded)
    prompt_s: float | None = None     # from sending the question to the first streamed text


def load_questions(path: Path) -> list[dict]:
    try:
        items = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:  # ValueError: not JSON, or not UTF-8
        raise ConfigError(f"cannot read questions {path}: {e}") from e
    if not isinstance(items, list) or not items:
        raise ConfigError(f"questions {path} must be a non-empty JSON list")
    for i, it in enumerate(items):
        missing = [f for f in REQUIRED_FIELDS if not isinstance(it, dict) or f not in it]
        if missing:
            raise ConfigError(f"question #{i + 1} in {Path(path).name} is missing: {', '.join(missing)}")
        if not isinstance(it["label"], bool):
            raise ConfigError(f"question #{i + 1} label must be true or false")
    return items


def build_messages(item: dict) -> list[dict]:
    user = ("次の見積書について、ある担当者が計算した回答があります。\n\n＝＝＝ 見積書 ＝＝＝\n" + item["question"].strip()
            + "\n\n＝＝＝ 担当者の回答 ＝＝＝\n" + item["answer_text"].strip() + "\n\n＝＝＝ 判定のしかた ＝＝＝\n" + INST)
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse_verdict(text: str | None) -> bool | None:
    t = unicodedata.normalize("NFKC", text or "")
    t = re.sub(r"[ \t\u3000*「」『』]+", "", t)
    hits = re.findall(r"判定[:：]?(正しい|間違い|誤り|正解|不正解)", t)
    return None if not hits else hits[-1] in ("正しい", "正解")


def summarize(results: list[QuestionResult]) -> dict:
    good = [r for r in results if r.label]
    bad = [r for r in results if not r.label]
    pass_good = sum(r.verdict is True for r in good) / max(len(good), 1)
    pass_bad = sum(r.verdict is True for r in bad) / max(len(bad), 1)
    usable = [r for r in results if r.error is None and r.tokens and r.gen_s and r.gen_s > 0]
    tps = sum(r.tokens for r in usable) / sum(r.gen_s for r in usable) if usable else None
    read = [r for r in results if r.error is None and r.prompt_tokens and r.prompt_s and r.prompt_s > 0]
    return {
        "correct": sum(r.ok for r in results),
        "total": len(results),
        "j": pass_good - pass_bad,
        "tps": tps,
        # recorded only; the ranking uses tps
        "prompt_tps": sum(r.prompt_tokens for r in read) / sum(r.prompt_s for r in read) if read else None,
        "no_verdict": sum(r.verdict is None for r in results),
        "errors": sum(r.error is not None for r in results),
        # answers that finished but came without a token count (engine ignored include_usage)
        "no_token_counts": sum(r.error is None and r.tokens is None for r in results),
    }
