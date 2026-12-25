"""A local stand-in for the model: Claude Code runs for real, the 'model' replays fixed tool calls."""
import contextlib
import http.server
import json
import threading


@contextlib.contextmanager
def fake_model(calls):
    """Serve one tool call per turn, then finish. Yields (connection env, tool results)."""
    results = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        do_HEAD = do_GET

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
            for message in body.get("messages", []):
                for item in message["content"] if isinstance(message["content"], list) else []:
                    if item.get("type") == "tool_result":
                        content = item["content"]
                        text = content if isinstance(content, str) else " ".join(x.get("text", "") for x in content)
                        results[int(item["tool_use_id"].split("_")[1])] = (bool(item.get("is_error")), text)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            tool = body.get("tools") and len(results) < len(calls)
            if tool:
                name, value = calls[len(results)]
                block = {"type": "tool_use", "id": f"toolu_{len(results)}", "name": name, "input": {}}
                delta = {"type": "input_json_delta", "partial_json": json.dumps(value)}
            else:
                block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": "STAND-IN DONE"}
            message = {"id": "msg_1", "type": "message", "role": "assistant", "model": body.get("model", "m"),
                       "content": [], "stop_reason": None, "stop_sequence": None,
                       "usage": {"input_tokens": 1, "output_tokens": 1}}
            for event in ({"type": "message_start", "message": message},
                          {"type": "content_block_start", "index": 0, "content_block": block},
                          {"type": "content_block_delta", "index": 0, "delta": delta},
                          {"type": "content_block_stop", "index": 0},
                          {"type": "message_delta", "usage": {"output_tokens": 1},
                           "delta": {"stop_reason": "tool_use" if tool else "end_turn", "stop_sequence": None}},
                          {"type": "message_stop"}):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield ({"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                "ANTHROPIC_API_KEY": "local-stand-in"}, results)
    finally:
        server.shutdown()
        server.server_close()
