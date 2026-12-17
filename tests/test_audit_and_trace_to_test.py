import io
import json
import subprocess
import sys

from arena_agent.scenarios import ATTACKS, CONTROLS
from walletguard import Tracer
from walletguard.audit import audit, fetch_sentry_rows, render_markdown, turns_from_local, turns_from_sentry_rows
from walletguard.trace_to_test import cases_from_turns, render

from .helpers import run


def unprotected_spans():
    t = Tracer(use_sentry=False)
    for sc in ATTACKS + CONTROLS:
        run(sc, "off", tracer=t)
    return t.export()


def test_audit_finds_green_traces_that_burn_money():
    report = audit(turns_from_local(unprotected_spans()))
    by = {c["conversation_id"].split(":")[1]: c for c in report["conversations"]}
    for sc in ATTACKS:
        c = by[sc.id]
        assert set(sc.expected) <= set(c["reasons"]), (sc.id, c["reasons"])
        assert c["would_save_tokens"] > 0
        # only the scenario with a really failing tool has red spans
        assert c["verdict"] == ("red_and_burning" if sc.id == "retry_storm" else "green_but_burning")
    for sc in CONTROLS:
        assert by[sc.id]["verdict"] in ("clean",), (sc.id, by[sc.id])
    assert report["totals"]["green_but_burning"] == 7
    assert "green but burning" in render_markdown(report)


def _to_sentry_rows(spans):
    rows, ts = [], [0.0]

    def walk(span, parent, trace):
        ts[0] += 1
        a = span["attributes"]
        row = {"id": span["span_id"], "trace": trace, "parent_span": parent, "span.op": span["op"],
               "span.status": "ok" if span["status"] == "ok" else "internal_error",
               "precise.start_ts": ts[0]}
        for k in ("gen_ai.conversation.id", "gen_ai.request.model", "gen_ai.response.model", "gen_ai.tool.name",
                  "gen_ai.tool.call.arguments", "walletguard.tool.args_fingerprint", "gen_ai.response.finish_reasons", "webhook.delivery_id",
                  "error.type"):
            if a.get(k) is not None:
                row[f"tag[{k}, string]"] = a[k]
        for k in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"):
            if k in a:
                row[f"tag[{k}, number]"] = float(a[k])
        rows.append(row)
        for c in span["children"]:
            walk(c, span["span_id"], trace)

    for i, s in enumerate(spans):
        walk(s, None, f"trace{i}")
    return rows


def test_sentry_rows_and_local_spans_give_the_same_audit():
    spans = unprotected_spans()
    a = audit(turns_from_local(spans))
    b = audit(turns_from_sentry_rows(_to_sentry_rows(spans)))
    strip = lambda r: [(c["conversation_id"], c["verdict"], c["reasons"], c["tokens"]) for c in r["conversations"]]
    assert strip(a) == strip(b)


class _Resp(io.BytesIO):
    def __init__(self, payload, link=""):
        super().__init__(json.dumps(payload).encode())
        self.headers = {"Link": link}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_fetch_sentry_rows_uses_read_only_bearer_and_paginates():
    seen = []

    def opener(req, timeout=60):
        seen.append(req)
        if len(seen) == 1:
            return _Resp({"data": [{"id": "1"}]}, '<https://sentry.io/next?cursor=2>; rel="next"; results="true"')
        return _Resp({"data": [{"id": "2"}]}, '<https://sentry.io/x>; rel="next"; results="false"')

    rows = fetch_sentry_rows("my-org", token="tok", project="walletguard", opener=opener)
    assert [r["id"] for r in rows] == ["1", "2"]
    first = seen[0]
    assert first.get_header("Authorization") == "Bearer tok"
    assert "dataset=spans" in first.full_url and "organizations/my-org/events/" in first.full_url
    assert first.full_url.count("field=") <= 20  # Explore API limit


def test_trace_to_test_generates_runnable_regressions(tmp_path):
    from walletguard.audit import turns_from_local as tfl
    cases = cases_from_turns(tfl(unprotected_spans()))
    assert len(cases) == 8
    assert all(c["turns"][0]["user_text"] is None for c in cases)  # no customer text by default
    path = tmp_path / "test_generated_regressions.py"
    path.write_text(render(cases), encoding="utf-8")
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", str(path), "-p", "no:cacheprovider"],
                          capture_output=True, text=True, cwd=str(tmp_path),
                          env={**__import__("os").environ, "PYTHONPATH": __import__("os").pathsep.join(sys.path)})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "8 passed" in proc.stdout
