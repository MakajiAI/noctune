"""Minimal OpenAI-compatible client (standard library only) for local engines."""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from .quality import QuestionResult, build_messages, parse_verdict

MAX_TOKENS = 8000

# Engines are on 127.0.0.1: never route prompts through HTTP_PROXY or the system proxy.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# The TCP handshake is done by the OS, so a listening engine accepts within milliseconds
# even when busy. Windows makes a refused localhost connect wait about 2 s; this short
# probe answers "nothing is listening" without that wait.
PORT_PROBE_S = 0.3


def _listening(base_url: str) -> bool:
    u = urllib.parse.urlsplit(base_url)
    try:
        with socket.create_connection((u.hostname, u.port or 80), timeout=PORT_PROBE_S):
            return True
    except OSError:
        return False


def list_model(base_url: str, timeout: float) -> str | None:
    """Return the first model id the engine serves, or None if it does not answer."""
    if not _listening(base_url):
        return None
    try:
        with _OPENER.open(f"{base_url}/v1/models", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return str(data["data"][0]["id"])
    except Exception:  # not up yet, refused, bad JSON: all mean "not ready"
        return None


def ask(base_url: str, model: str, messages: list, timeout_s: float, extra: dict | None,
        deadline_s: float | None = None) -> dict:
    """Stream one chat completion. Never raises: failures come back in "error".

    timeout_s is the idle limit for a single read; deadline_s (if given) caps the
    whole answer. gen_s runs from the first streamed text (reasoning or content)
    to the end, so tokens / gen_s is the generation speed while the model wrote.
    """
    body = {"model": model, "messages": messages, "stream": True,
            "stream_options": {"include_usage": True}, "max_tokens": MAX_TOKENS}
    if extra:
        body.update(extra)
    req = urllib.request.Request(f"{base_url}/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()  # not monotonic(): on Windows it moves in steps of about 16 ms
    first = None
    parts: list[str] = []
    usage = None
    done = False
    error = None
    try:
        with _OPENER.open(req, timeout=timeout_s) as r:
            for raw in r:
                if deadline_s is not None and time.perf_counter() - t0 > deadline_s:
                    error = f"deadline: answer took longer than {deadline_s:.0f} s"
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done = True
                    break
                obj = json.loads(data)
                if obj.get("usage"):
                    usage = obj["usage"]
                for ch in obj.get("choices") or []:
                    d = ch.get("delta") or {}
                    thinking = d.get("reasoning_content") or d.get("reasoning") or ""
                    if (thinking or d.get("content")) and first is None:
                        first = time.perf_counter()
                    if d.get("content"):
                        parts.append(d["content"])
        if not done and error is None:
            error = "stream ended before [DONE]"
    except Exception as e:  # refused, reset, timeout, bad chunk
        error = repr(e)[:300]
    t1 = time.perf_counter()
    tokens = (usage or {}).get("completion_tokens")
    prompt = (usage or {}).get("prompt_tokens")
    cached = ((usage or {}).get("prompt_tokens_details") or {}).get("cached_tokens")
    if isinstance(prompt, int) and isinstance(cached, int):
        prompt -= cached
    return {"text": "".join(parts), "tokens": tokens if isinstance(tokens, int) else None,
            "prompt_tokens": prompt if isinstance(prompt, int) else None,
            "prompt_s": (first - t0) if first is not None else None,
            "gen_s": (t1 - first) if first is not None else None, "total_s": t1 - t0, "error": error}


def run_quality(base_url: str, model: str, items: list[dict], timeout_s: float,
                extra: dict | None, deadline_s: float | None = None) -> list[QuestionResult]:
    results = []
    for it in items:
        a = ask(base_url, model, build_messages(it), timeout_s, extra, deadline_s)
        verdict = parse_verdict(a["text"]) if a["error"] is None else None
        results.append(QuestionResult(
            item_id=str(it["item_id"]), label=bool(it["label"]), verdict=verdict,
            ok=(verdict == it["label"]) if verdict is not None else False,
            tokens=a["tokens"], gen_s=a["gen_s"], total_s=a["total_s"], error=a["error"],
            prompt_tokens=a["prompt_tokens"], prompt_s=a["prompt_s"]))
    return results
