"""POST /api/run: one real conversation against DeepSeek, OFF or ENFORCE."""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "_lib"))

from arena_agent.live import (  # noqa: E402
    BadRequest, flush_sentry, handle_request, parse_body, report_run_failure,
)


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
        code, payload = 500, {"error": "internal"}
        try:
            try:
                body = parse_body(self.headers.get("content-type"), self.headers.get("content-length"),
                                  self.rfile.read)
            except BadRequest as exc:
                code, payload = exc.status, {"error": exc.error, "message": exc.message}
                return
            try:
                code, payload = handle_request(body, client_ip(self.headers))
            except Exception as exc:  # noqa: BLE001
                report_run_failure(exc)
                code, payload = 500, {"error": "internal", "type": type(exc).__name__}
        finally:
            # One short flush for every exit: 200, 4xx, 502, and unexpected 500s.
            flush_sentry()
            self._send(code, payload)

    def do_GET(self) -> None:
        self._send(405, {"error": "use POST"})
