"""POST /api/run: one real conversation against DeepSeek, OFF or ENFORCE."""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "_lib"))

from arena_agent.live import handle_request  # noqa: E402


def client_ip(headers) -> str:
    fwd = headers.get("x-forwarded-for") or ""
    return (fwd.split(",")[0].strip() or headers.get("x-real-ip") or "unknown")[:64]


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self) -> None:
        try:
            length = min(int(self.headers.get("content-length") or 0), 8192)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, {"error": "bad_json"})
        try:
            code, payload = handle_request(body, client_ip(self.headers))
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": "internal", "type": type(exc).__name__})
        self._send(code, payload)

    def do_GET(self) -> None:
        self._send(405, {"error": "use POST"})
