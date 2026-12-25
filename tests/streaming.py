"""A model provider that streams a scripted conversation, in the formats of OpenAI, Anthropic and Ollama."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeProvider:
    """An OpenAI-compatible server that plays back a script. Each step is a reply dict or a function of the request."""

    def __init__(self):
        self.script, self.requests, self.key = [], [], "sk-test-good-key-1234567890"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _send(self, status, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {outer.key}":
                    return self._send(401, {"error": {"message": "bad key"}})
                self._send(200, {"object": "list", "data": [{"id": "fake-coder", "object": "model", "context_length": 60000},
                                                            {"id": "text-embed-1", "object": "model"}]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not body.get("stream"):  # the small request that checks a key
                    return self._send(200, {"id": "x", "object": "chat.completion", "created": 0, "model": body["model"], "choices": [
                        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "OK"}}]})
                outer.requests.append(body)
                step = outer.script.pop(0) if outer.script else {"text": "out of script"}
                step = step(body) if callable(step) else step
                if "status" in step:
                    return self._send(step["status"], {"error": {"message": step["error"]}})
                if self.path.endswith("/api/chat"):
                    lines = [{"message": {"role": "assistant", "content": step.get("text", "")}},
                             {"message": {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in step.get("calls", [])]}},
                             {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 70, "eval_count": 7}]
                    return self._send(200, "\n".join(map(json.dumps, lines)).encode(), "application/x-ndjson")
                if self.path.endswith("/messages"):
                    return self._send(200, _anthropic_stream(step), "text/event-stream")
                self._send(200, _openai_stream(step), "text/event-stream")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def call(name, **args):
    return {"calls": [(name, args)]}


def _openai_stream(step):
    chunks = []

    def add(delta, finish=None):
        chunks.append({"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "fake-coder",
                       "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
    text = step.get("text", "")
    for i in range(0, len(text), 7):
        add({"content": text[i:i + 7]})
    for i, (name, args) in enumerate(step.get("calls", [])):
        raw = args if isinstance(args, str) else json.dumps(args)
        add({"tool_calls": [{"index": i, "id": f"call_{len(chunks)}_{i}", "type": "function", "function": {"name": name, "arguments": raw[:5]}}]})
        add({"tool_calls": [{"index": i, "function": {"arguments": raw[5:]}}]})
    add({}, step.get("finish") or ("tool_calls" if step.get("calls") else "stop"))
    chunks.append({"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "fake-coder", "choices": [],
                   "usage": {"prompt_tokens": step.get("prompt_tokens", 1000), "completion_tokens": 50, "total_tokens": 1050,
                             "prompt_tokens_details": {"cached_tokens": 200}}})
    return ("".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n").encode()


def _anthropic_stream(step):
    out = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-test", "content": [],
                                          "stop_reason": None, "stop_sequence": None,
                                          "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 5}}})]
    blocks = [({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "thinking_delta", "thinking": "hmm"}, {"type": "signature_delta", "signature": "sig1"}])]
    if step.get("text"):
        blocks.append(({"type": "text", "text": ""}, [{"type": "text_delta", "text": step["text"]}]))
    for i, (name, args) in enumerate(step.get("calls", [])):
        blocks.append(({"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": {}}, [{"type": "input_json_delta", "partial_json": json.dumps(args)}]))
    for i, (start, deltas) in enumerate(blocks):
        out.append(("content_block_start", {"index": i, "content_block": start}))
        out += [("content_block_delta", {"index": i, "delta": d}) for d in deltas]
        out.append(("content_block_stop", {"index": i}))
    out.append(("message_delta", {"delta": {"stop_reason": step.get("finish") or ("tool_use" if step.get("calls") else "end_turn"), "stop_sequence": None}, "usage": {"output_tokens": 20}}))
    out.append(("message_stop", {}))
    return "".join(f"event: {t}\ndata: {json.dumps({'type': t, **d})}\n\n" for t, d in out).encode()
