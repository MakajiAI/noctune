"""A fake OpenAI-compatible engine for tests and dry runs.

Its speed and correctness are a function of the settings it was started with:
  speed      tokens per second it streams at
  broken     if true, always answers "correct" (misses every wrong answer)
  die_after  if n, the process dies in the middle of its n-th answer
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKENS_PER_ANSWER = 20


def make_handler(settings: dict, items: list[dict]):
    lock = threading.Lock()
    state = {"asked": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep test output quiet
            pass

        def _json(self, obj, code=200):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/v1/models":
                self._json({"data": [{"id": "fake"}]})
            else:
                self._json({"error": "not found"}, 404)

        def _chunk(self, delta: dict | None = None, usage: dict | None = None):
            obj = {"choices": [{"delta": delta}] if delta else []}
            if usage:
                obj["usage"] = usage
            self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self._json({"error": "not found"}, 404)
                return
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            with lock:
                state["asked"] += 1
                n = state["asked"]
            user = next((m["content"] for m in reversed(body.get("messages", [])) if m.get("role") == "user"), "")
            label = next((it["label"] for it in items if it["answer_text"].strip() in user), False)
            answer_correct = True if settings.get("broken") else label
            verdict = "判定: 正しい" if answer_correct else "判定: 間違い"
            half = TOKENS_PER_ANSWER / float(settings.get("speed", 10)) / 2

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self._chunk({"reasoning_content": "確かめます。"})
            time.sleep(half)
            if settings.get("die_after") and n >= int(settings["die_after"]):
                os._exit(1)  # simulate an engine crash mid-answer
            self._chunk({"content": "計算を確かめました。\n"})
            time.sleep(half)
            self._chunk({"content": verdict})
            self._chunk(usage={"completion_tokens": TOKENS_PER_ANSWER, "prompt_tokens": len(user)})
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

    return Handler


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="fake OpenAI-compatible engine")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--settings", default="{}")
    ap.add_argument("--questions", required=True)
    a = ap.parse_args(argv)
    settings = json.loads(a.settings)
    with open(a.questions, encoding="utf-8") as f:
        items = json.load(f)
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(settings, items))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
