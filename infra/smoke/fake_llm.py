"""A scripted OpenAI-compatible model for the smoke test.

Stdlib only. It answers the first request with a get_facts tool call for
INFY revenue from operations, then copies the matching figure from the tool
result into a claim, matching the JSON protocol in backend/agent/loop.py.
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def tool_result(messages: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    for message in reversed(messages):
        content = message.get("content")
        if not isinstance(content, str):
            continue
        try:
            body = json.loads(content)
        except ValueError:
            continue
        if isinstance(body, dict) and isinstance(body.get("result"), list):
            return [row for row in body["result"] if isinstance(row, dict)]
    return None


def reply(messages: list[dict[str, Any]]) -> dict[str, Any]:
    rows = tool_result(messages)
    if not rows:
        return {
            "tool": "get_facts",
            "args": {
                "companies": ["INFY"],
                "metrics": ["revenue_from_operations"],
                "periods": None,
                "basis": "consolidated",
            },
        }
    figures = [row for row in rows if row.get("metric") == "revenue_from_operations"]
    if not figures:
        figures = rows
    # Tool results come back oldest first, so the last figure is the latest.
    figure = figures[-1]
    claim = {
        "id": "c1",
        "value": figure["value"],
        "unit": figure["unit"],
        "scale": figure["scale"],
        "metric": figure["metric"],
        "company": figure["company"],
        "period": figure["period"],
        "basis": figure["basis"],
        "source": figure["id"],
    }
    return {
        "answer": {
            "text": f"{figure['company']} revenue from operations was {{c1}}.",
            "claims": [claim],
            "answer_claims": ["c1"],
            "passages": [],
        }
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        if self.path in ("/healthz", "/v1/healthz"):
            self.send_json(200, {"status": "ok"})
        else:
            self.send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        if self.path != "/v1/chat/completions":
            self.send_json(404, {"error": "not_found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self.send_json(400, {"error": "bad_request"})
            return
        messages = body.get("messages") if isinstance(body, dict) else None
        if not isinstance(messages, list):
            self.send_json(400, {"error": "bad_request"})
            return
        content = json.dumps(reply(messages))
        self.send_json(
            200,
            {
                "id": "chatcmpl-fake",
                "object": "chat.completion",
                "model": body.get("model", "fake"),
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "total_tokens": 20,
                },
            },
        )

    def send_json(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(description="Scripted fake LLM for smoke tests.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"port={server.server_address[1]}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
