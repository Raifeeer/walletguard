"""Arena error paths: budget fields, private provider diagnostics, Sentry flush."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from arena_agent import live
from arena_agent.providers import ProviderError, safe_provider_detail
from arena_agent.scenarios import BY_ID
from walletguard import Tracer

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / "arena" / "app.js"


class MemoryStore:
    def __init__(self, spent: float = 0.0) -> None:
        self.spent, self.runs = spent, []

    def status(self):
        return {"day": "2026-12-21", "spent_usd": self.spent, "requests": 0, "hour": "h",
                "daily_cap_usd": live.DAILY_CAP_USD, "remaining_usd": live.DAILY_CAP_USD - self.spent}

    def reserve(self, ip_hash, amount):
        if self.spent + amount > live.DAILY_CAP_USD:
            return False, "daily_cap"
        self.spent += amount
        return True, None

    def settle(self, ip_hash, reserved, actual, *, day, hour, row):
        self.spent += actual - reserved
        self.runs.append(row)
        return self.spent


class Boom:
    provider, model = "deepseek", "deepseek-chat"

    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def complete(self, system, messages, tools, max_tokens=1024):
        raise self.exc


@pytest.fixture(autouse=True)
def no_sentry(monkeypatch):
    monkeypatch.setattr(live, "Tracer", lambda: Tracer(use_sentry=False))


def test_budget_store_still_exposes_settle():
    assert callable(getattr(live.BudgetStore, "settle", None))
    assert callable(getattr(live.BudgetStore, "reserve", None))
    assert callable(getattr(live.BudgetStore, "status", None))


def test_502_budget_exposes_remaining_today_and_alias():
    store = MemoryStore(spent=0.01)
    secret = "provider-body-should-stay-private"
    code, out = live.handle_request(
        {"mode": "off", "scenario": "tool_loop"}, "ip", store=store,
        provider=Boom(ProviderError(f"HTTP 401: {secret}", status_code=401)))
    assert code == 502 and out["error"] == "model_error"
    assert secret not in json.dumps(out)
    assert "HTTP 401" not in json.dumps(out)
    assert "ProviderError" not in json.dumps(out)
    budget = out["budget"]
    expected = round(max(live.DAILY_CAP_USD - store.spent, 0), 6)
    assert budget["remaining_today_usd"] == expected
    assert budget["remaining_usd"] == budget["remaining_today_usd"]
    assert budget["daily_cap_usd"] == live.DAILY_CAP_USD
    assert expected < live.DAILY_CAP_USD


def test_success_budget_still_has_remaining_today():
    from arena_agent.providers import ScriptedProvider
    code, out = live.handle_request(
        {"mode": "enforce", "scenario": "tool_loop"}, "ip", store=MemoryStore(),
        provider=ScriptedProvider(BY_ID["tool_loop"].behavior, model="scripted"))
    assert code == 200
    assert out["budget"]["remaining_today_usd"] is not None
    assert out["budget"]["remaining_usd"] == out["budget"]["remaining_today_usd"]


def test_429_budget_includes_both_remaining_fields():
    store = MemoryStore(spent=0.99)
    code, out = live.handle_request({"mode": "off", "scenario": "normal_booking"}, "ip", store=store)
    assert code == 429
    assert out["budget"]["remaining_usd"] == pytest.approx(live.DAILY_CAP_USD - 0.99)
    assert out["budget"]["remaining_today_usd"] == out["budget"]["remaining_usd"]


def test_provider_failure_is_logged_privately(capsys, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-live-secret-key-xyz")
    store = MemoryStore()
    detail = "HTTP 402: Insufficient Balance Bearer sk-live-secret-key-xyz"
    code, out = live.handle_request(
        {"mode": "off", "scenario": "custom", "text": "hello"}, "ip", store=store,
        provider=Boom(ProviderError(detail, status_code=402)))
    err = capsys.readouterr().err
    assert code == 502
    assert "arena run failed:" in err
    assert "type=ProviderError" in err
    assert "http_status=402" in err
    assert "Insufficient Balance" in err
    assert "sk-live-secret-key-xyz" not in err
    assert "sk-live-secret-key-xyz" not in json.dumps(out)
    assert "Insufficient Balance" not in json.dumps(out)
    assert store.runs[0]["reason"] == "error:ProviderError:402"


def test_arena_runs_reason_includes_http_status_when_present():
    store = MemoryStore()
    code, out = live.handle_request(
        {"mode": "off", "scenario": "tool_loop"}, "ip", store=store,
        provider=Boom(ProviderError("HTTP 402: Insufficient Balance", status_code=402)))
    assert code == 502 and out["error"] == "model_error"
    assert "402" not in json.dumps(out)
    assert "Insufficient Balance" not in json.dumps(out)
    assert store.runs[0]["reason"] == "error:ProviderError:402"


def test_arena_runs_reason_omits_status_when_provider_error_has_none():
    store = MemoryStore()
    code, out = live.handle_request(
        {"mode": "off", "scenario": "tool_loop"}, "ip", store=store,
        provider=Boom(ProviderError("network: TimeoutError")))
    assert code == 502 and out["error"] == "model_error"
    assert store.runs[0]["reason"] == "error:ProviderError"


def test_arena_runs_reason_omits_status_for_non_http_timeout():
    store = MemoryStore()
    code, _ = live.handle_request(
        {"mode": "off", "scenario": "tool_loop"}, "ip", store=store,
        provider=Boom(TimeoutError("read timeout")))
    assert code == 502
    assert store.runs[0]["reason"] == "error:TimeoutError"


def test_safe_provider_detail_redacts_keys_and_truncates(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "abcd1234secret")
    text = "Authorization: Bearer abcd1234secret " + ("x" * 400)
    cleaned = safe_provider_detail(text)
    assert "abcd1234secret" not in cleaned
    assert "[redacted]" in cleaned
    assert len(cleaned) <= 300


def test_handle_request_does_not_flush_sentry_itself(monkeypatch):
    flushed = []

    class TrackingTracer(Tracer):
        def flush(self, timeout: float = 5.0) -> None:
            flushed.append(timeout)
            super().flush(timeout)

    monkeypatch.setattr(live, "Tracer", lambda: TrackingTracer(use_sentry=False))
    sentry_flushed = []
    monkeypatch.setattr(live, "flush_sentry", lambda timeout=live.SENTRY_FLUSH_TIMEOUT_S: sentry_flushed.append(timeout))
    code, _ = live.handle_request(
        {"mode": "off", "scenario": "tool_loop"}, "ip", store=MemoryStore(),
        provider=Boom(ProviderError("HTTP 503: upstream", status_code=503)))
    assert code == 502
    assert flushed == []
    assert sentry_flushed == []


def test_run_handler_flushes_sentry_once_on_success_and_errors(monkeypatch):
    import importlib.util
    from io import BytesIO

    spec = importlib.util.spec_from_file_location("arena_api_run", ROOT / "arena" / "api" / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    flushes = []
    monkeypatch.setattr(mod, "flush_sentry", lambda timeout=live.SENTRY_FLUSH_TIMEOUT_S: flushes.append(timeout))

    class FakeHandler(mod.handler):
        def __init__(self, body: bytes, content_type: str = "application/json"):
            self.headers = {"content-type": content_type, "content-length": str(len(body)),
                            "x-forwarded-for": "1.2.3.4"}
            self.rfile = BytesIO(body)
            self.wfile = BytesIO()
            self.sent = []

        def send_response(self, code, message=None):
            self.sent.append(code)

        def send_header(self, *a, **k):
            return None

        def end_headers(self):
            return None

    def post(body: bytes, content_type: str = "application/json"):
        h = FakeHandler(body, content_type)
        h.do_POST()
        return h

    monkeypatch.setattr(mod, "handle_request", lambda body, ip: (200, {"ok": True}))
    post(b'{"mode":"off","scenario":"tool_loop"}')
    assert flushes == [live.SENTRY_FLUSH_TIMEOUT_S]

    flushes.clear()
    monkeypatch.setattr(mod, "handle_request", lambda body, ip: (502, {"error": "model_error"}))
    post(b'{"mode":"off","scenario":"tool_loop"}')
    assert flushes == [live.SENTRY_FLUSH_TIMEOUT_S]

    flushes.clear()

    def boom(body, ip):
        raise RuntimeError("handler exploded")

    monkeypatch.setattr(mod, "handle_request", boom)
    monkeypatch.setattr(mod, "report_run_failure", lambda exc: None)
    h = post(b'{"mode":"off","scenario":"tool_loop"}')
    assert h.sent == [500]
    assert flushes == [live.SENTRY_FLUSH_TIMEOUT_S]

    flushes.clear()
    post(b"{}", content_type="text/plain")
    assert flushes == [live.SENTRY_FLUSH_TIMEOUT_S]
    assert live.SENTRY_FLUSH_TIMEOUT_S <= 2.0


def test_app_js_reads_run_budget_fields_on_error():
    src = APP_JS.read_text()
    subprocess.run(["node", "--check", str(APP_JS)], check=True)
    helper = src.split("function budgetRemaining(budget)", 1)[1].split("document.querySelectorAll", 1)[0]
    script = "function budgetRemaining(budget)" + helper + """
    const cases = [
      [{ remaining_today_usd: 0.1991, remaining_usd: 0.1991, daily_cap_usd: 0.2 }, 0.1991],
      [{ remaining_usd: 0.18, daily_cap_usd: 0.2 }, 0.18],
      [{ remaining_today_usd: 0.17, daily_cap_usd: 0.2 }, 0.17],
      [{}, null],
    ];
    for (const [budget, expected] of cases) {
      const got = budgetRemaining(budget);
      if (got !== expected) {
        console.error(JSON.stringify({ budget, expected, got }));
        process.exit(1);
      }
    }
    """
    subprocess.run(["node", "-e", script], check=True)
    error_branch = src.split("if (!r.ok)", 1)[1].split("render(j);", 1)[0]
    assert "budgetRemaining(j.budget)" in error_branch
    assert "j.budget.remaining_usd" not in error_branch


SENTRY_FAIL_SCRIPT = textwrap.dedent(r'''
    import json, sys
    import sentry_sdk
    from sentry_sdk.transport import Transport

    got = []
    flushed = []

    class Capture(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                got.append({"type": item.headers.get("type"), "payload": item.payload.json})

    sentry_sdk.init(dsn="https://public@example.invalid/1", transport=Capture, traces_sample_rate=1.0)
    real_flush = sentry_sdk.flush
    def tracking_flush(timeout=None, callback=None):
        flushed.append(timeout)
        return real_flush(timeout=timeout, callback=callback)
    sentry_sdk.flush = tracking_flush

    from arena_agent import live
    from arena_agent.providers import ProviderError
    from walletguard import Tracer

    live.Tracer = lambda: Tracer()

    class Store:
        spent = 0.0
        def status(self):
            return {"day": "d", "spent_usd": self.spent, "requests": 0, "hour": "h",
                    "daily_cap_usd": live.DAILY_CAP_USD, "remaining_usd": live.DAILY_CAP_USD}
        def reserve(self, ip_hash, amount):
            self.spent += amount
            return True, None
        def settle(self, ip_hash, reserved, actual, *, day, hour, row):
            self.spent += actual - reserved
            return self.spent

    class Boom:
        provider, model = "deepseek", "deepseek-chat"
        def complete(self, system, messages, tools, max_tokens=1024):
            raise ProviderError("HTTP 401: Authentication Fails sk-live-secret-key-xyz", status_code=401)

    code, out = live.handle_request({"mode": "off", "scenario": "tool_loop"}, "ip",
                                    store=Store(), provider=Boom())
    # Production flushes once at the HTTP handler exit, after handle_request returns.
    live.flush_sentry()
    print(json.dumps({"code": code, "out": out, "flushed": flushed, "sentry": got}, default=str))
''')


def test_failed_run_sends_error_and_spans_to_sentry_without_leaking_into_502():
    proc = subprocess.run([sys.executable, "-c", SENTRY_FAIL_SCRIPT], capture_output=True, text=True,
                          env={"PYTHONPATH": ":".join(sys.path), "PATH": "/usr/bin:/bin",
                               "DEEPSEEK_API_KEY": "sk-live-secret-key-xyz"})
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["code"] == 502
    public = json.dumps(payload["out"])
    assert "sk-live-secret-key-xyz" not in public
    assert "Authentication Fails" not in public
    assert payload["out"]["error"] == "model_error"
    assert payload["flushed"] == [live.SENTRY_FLUSH_TIMEOUT_S]
    assert live.SENTRY_FLUSH_TIMEOUT_S <= 2.0
    types = {item["type"] for item in payload["sentry"]}
    assert "event" in types
    events = [item["payload"] for item in payload["sentry"] if item["type"] == "event"]
    blob = json.dumps(events)
    assert "ProviderError" in blob
    assert "Authentication Fails" in blob
    assert "sk-live-secret-key-xyz" not in blob
    assert "arena run failed:" in proc.stderr
    assert "http_status=401" in proc.stderr
    assert "sk-live-secret-key-xyz" not in proc.stderr
    # Spans may arrive as span items and/or inside a transaction; either is a capture.
    span_items = [item for item in payload["sentry"] if item["type"] in ("span", "transaction")]
    assert span_items, payload["sentry"]
    assert "sk-live-secret-key-xyz" not in json.dumps(payload["sentry"])


def test_http_post_keeps_status_and_redacts_error_body(monkeypatch):
    import urllib.error
    from arena_agent import providers

    monkeypatch.setattr(providers, "HTTP_RETRIES", 0)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-provider-secret-1")

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(
            req.full_url, 401, "unauthorized", hdrs=None,
            fp=io.BytesIO(b'{"error":"bad key sk-provider-secret-1"}'))

    monkeypatch.setattr(providers.urllib.request, "urlopen", boom)
    with pytest.raises(ProviderError) as caught:
        providers._http_post("https://api.deepseek.com/chat/completions",
                             {"Authorization": "Bearer sk-provider-secret-1"}, {"model": "deepseek-chat"})
    assert caught.value.status_code == 401
    assert "sk-provider-secret-1" not in str(caught.value)
    assert "HTTP 401" in str(caught.value)
