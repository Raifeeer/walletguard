(() => {
  const $ = (id) => document.getElementById(id);
  let mode = "enforce";
  let busy = false;
  let history = [];
  let showingExample = false;
  const TITLES = { tool_loop: "Tool loop", retry_storm: "Retry storm", oscillation: "Oscillation",
    context_bloat: "Context bloat", duplicate_webhook: "Duplicate webhook", normal_booking: "Normal booking", custom: "Custom" };

  const usd = (v, d = 6) => v == null ? "–" : "$" + Number(v).toFixed(d);
  const num = (v) => v == null ? "–" : Number(v).toLocaleString("en-US");
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  async function loadBudget() {
    try {
      const r = await fetch("/api/status", { cache: "no-store" });
      const j = await r.json();
      if (!r.ok) { $("budget").textContent = "Budget tracker unavailable"; return; }
      setBudget(j.remaining_usd, j.daily_cap_usd);
    } catch { $("budget").textContent = "Budget tracker unavailable"; }
  }
  function setBudget(remaining, cap) {
    const b = $("budget"); b.textContent = "";
    b.append("Today's demo budget: ", el("b", null, usd(remaining, 4)), " of " + usd(cap, 2) + " left");
  }
  function budgetRemaining(budget) {
    if (!budget) return null;
    if (budget.remaining_today_usd != null) return budget.remaining_today_usd;
    if (budget.remaining_usd != null) return budget.remaining_usd;
    return null;
  }

  document.querySelectorAll(".mode").forEach((btn) => btn.addEventListener("click", () => {
    mode = btn.dataset.mode;
    document.querySelectorAll(".mode").forEach((b) => { b.classList.toggle("active", b === btn); b.setAttribute("aria-checked", b === btn); });
  }));
  document.querySelectorAll(".sc").forEach((btn) => btn.addEventListener("click", () => run({ scenario: btn.dataset.sc })));
  $("custom").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("text").value.trim();
    if (!text) { $("text").focus(); return; }
    run({ scenario: "custom", text, fault: $("fault").value });
  });

  function setBusy(v) {
    busy = v;
    document.querySelectorAll(".sc, .send, .mode").forEach((b) => { b.disabled = v; });
  }

  function addMsg(kind, who, text, extra) {
    const m = el("div", "msg " + kind + (extra ? " " + extra : "") + (showingExample ? " example" : ""));
    if (who) m.append(el("span", "who", who));
    m.append(document.createTextNode(text || ""));
    $("chat").append(m); $("chat").scrollTop = $("chat").scrollHeight;
    return m;
  }

  function clearExample() {
    if (!showingExample) return;
    showingExample = false;
    history = [];
    $("chat").querySelectorAll(".example").forEach((n) => n.remove());
    $("example-note").hidden = true;
  }

  function clearResults() {
    for (const id of ["m-in", "m-cache", "m-out", "m-calls", "m-tools", "m-lat", "c-real", "c-sentry", "c-fixed", "trace", "conv"])
      $(id).textContent = "–";
    $("c-price").textContent = "";
    $("c-sentry-diff").textContent = "";
    $("c-fixed-note").textContent = "exact cost sent as gen_ai.cost.*";
    $("span-count").textContent = "";
    const w = $("waterfall"); w.textContent = ""; w.append(el("p", "hint", "No spans yet."));
    if (!history.length) {
      const tb = $("compare").querySelector("tbody"); tb.textContent = "";
      const td = el("td", "hint", "Run the same scenario with the breaker off and on.");
      td.colSpan = 6;
      const tr = el("tr"); tr.append(td); tb.append(tr);
    }
  }

  async function run(payload) {
    if (busy) return;
    clearExample();
    setBusy(true);
    const label = TITLES[payload.scenario] || payload.scenario;
    addMsg("sys", null, "▶ " + label + " · WalletGuard " + (mode === "off" ? "OFF" : "ON"));
    const st = $("state"); st.className = "state running"; st.textContent = "RUNNING";
    $("reason").textContent = "Talking to DeepSeek…";
    try {
      const r = await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, mode }) });
      const j = await r.json().catch(() => ({ error: "bad_response" }));
      if (!r.ok) {
        st.className = "state idle"; st.textContent = r.status === 429 ? "LIMIT" : "ERROR";
        $("reason").textContent = j.message || j.error || ("HTTP " + r.status);
        addMsg("sys", null, j.message || ("Request failed: " + (j.error || r.status)));
        clearResults();
        const left = budgetRemaining(j.budget);
        if (left != null) setBudget(left, j.budget.daily_cap_usd);
        return;
      }
      render(j);
    } catch (e) {
      st.className = "state idle"; st.textContent = "ERROR";
      $("reason").textContent = "Network error. Try again.";
      clearResults();
    } finally { setBusy(false); }
  }

  function render(j) {
    for (const t of j.transcript) {
      addMsg("user", "Customer", t.user);
      if (t.skipped) addMsg("sys", null, "Duplicate delivery skipped by WalletGuard (no model call).");
      else addMsg("bot", "Agent" + (t.hit_max_steps ? " · hit max steps" : ""), t.reply || "(no reply)", t.stopped ? "stop" : "");
    }
    if (j.arena_capped) addMsg("sys", null, j.arena_cap_reason === "time_limit"
      ? "Arena time limit reached, so no new model call started. This is the demo's own limit, not WalletGuard."
      : "Arena per-request cap reached. This is the demo's own safety net, not WalletGuard.");

    const st = $("state"), b = j.breaker.state;
    st.className = "state " + (b === "TRIPPED" ? "tripped" : b === "OFF" ? "off" : "armed");
    st.textContent = b;
    const reason = $("reason"); reason.textContent = "";
    if (b === "TRIPPED") reason.append("Stopped: ", el("b", null, j.breaker.reasons.join(", ")));
    else if (b === "OFF") reason.textContent = "No breaker. The agent runs until it gives up or hits the arena cap.";
    else reason.textContent = j.breaker.reasons.length ? "Warning: " + j.breaker.reasons.join(", ") : "Armed. Nothing looked like runaway spend.";

    const t = j.totals;
    $("m-in").textContent = num(t.input_tokens);
    $("m-cache").textContent = num(t.cached_tokens) + (t.input_tokens ? " (" + Math.round(100 * t.cached_tokens / t.input_tokens) + "%)" : "");
    $("m-out").textContent = num(t.output_tokens);
    $("m-calls").textContent = num(t.model_calls);
    $("m-tools").textContent = num(t.tool_calls);
    $("m-lat").textContent = (t.latency_ms / 1000).toFixed(1) + " s";
    $("c-real").textContent = usd(t.real_cost_usd);
    $("c-price").textContent = "$" + j.pricing.input_per_m + " in / $" + j.pricing.cached_input_per_m + " cached / $" + j.pricing.output_per_m + " out per M" + (j.pricing.peak ? " (peak)" : " (off-peak)");
    $("c-sentry").textContent = usd(t.sentry_default_cost_usd);
    const diff = t.real_cost_usd ? Math.round(100 * (t.sentry_default_cost_usd - t.real_cost_usd) / t.real_cost_usd) : 0;
    $("c-sentry-diff").textContent = t.real_cost_usd ? (diff >= 0 ? "+" : "") + diff + "% vs the real bill" : "";
    if (t.sentry_corrected_cost_usd == null) {
      $("c-fixed").textContent = "not sent"; $("c-fixed-note").textContent = "breaker off, so Sentry prices it itself";
    } else {
      $("c-fixed").textContent = usd(t.sentry_corrected_cost_usd); $("c-fixed-note").textContent = "price-table cost sent as gen_ai.cost.*, which Sentry keeps";
    }

    waterfall(j.spans);
    $("trace").textContent = j.trace_ids.join(", ") || "–";
    $("conv").textContent = j.conversation_id;
    const left = budgetRemaining(j.budget);
    if (left != null) setBudget(left, j.budget.daily_cap_usd);

    history.unshift({ sc: j.title + (showingExample ? " (example)" : ""), mode: j.mode, calls: t.model_calls, tokens: t.input_tokens + t.output_tokens, cost: t.real_cost_usd, state: b, reasons: j.breaker.reasons });
    const tb = $("compare").querySelector("tbody"); tb.textContent = "";
    for (const h of history.slice(0, 8)) {
      const tr = el("tr");
      tr.append(el("td", null, h.sc));
      const m = el("td"); m.append(el("span", "tag " + (h.mode === "off" ? "off" : "on"), h.mode === "off" ? "OFF" : "ON")); tr.append(m);
      tr.append(el("td", null, num(h.calls)), el("td", null, num(h.tokens)), el("td", "mono", usd(h.cost)),
        el("td", null, h.state + (h.reasons.length ? " · " + h.reasons.join(", ") : "")));
      tb.append(tr);
    }
  }

  const COLORS = { "gen_ai.invoke_agent": "var(--invoke)", "gen_ai.chat": "var(--chat)", "gen_ai.execute_tool": "var(--tool)",
    "walletguard.check": "var(--check)", "walletguard.trip": "var(--trip)" };

  function waterfall(spans) {
    const w = $("waterfall"); w.textContent = "";
    const shown = spans.filter((s) => COLORS[s.op]);
    $("span-count").textContent = "· " + shown.length + " spans";
    const end = Math.max(1, ...shown.map((s) => s.offset_ms + s.duration_ms));
    for (const s of shown) {
      const row = el("div", "span" + (s.status === "error" ? " err" : ""));
      const a = s.attrs || {};
      let detail = "";
      if (s.op === "gen_ai.chat") detail = " · " + num(a["gen_ai.usage.input_tokens"]) + " in / " + num(a["gen_ai.usage.output_tokens"]) + " out";
      if (s.op === "walletguard.trip") detail = " · " + (a["walletguard.reason"] || a["walletguard.trip_reason"] || "");
      if (s.status === "error" && a["error.type"]) detail += " · " + a["error.type"];
      const label = el("div", "label", s.name + detail);
      if (s.depth) label.style.paddingLeft = (s.depth * 14) + "px";
      label.title = s.op + " · span " + s.span_id;
      const track = el("div", "track");
      const bar = el("div", "bar");
      bar.style.left = (100 * s.offset_ms / end) + "%";
      bar.style.width = Math.max(0.3, 100 * s.duration_ms / end) + "%";
      bar.style.background = COLORS[s.op];
      track.append(bar);
      row.append(label, track, el("div", "dur", s.duration_ms >= 1 ? Math.round(s.duration_ms) + " ms" : s.duration_ms.toFixed(2) + " ms"));
      w.append(row);
    }
  }

  // A real OFF/ON pair recorded on the deployed arena, shown before anyone presses Run.
  async function loadExample() {
    try {
      const r = await fetch("/example.json", { cache: "no-store" });
      if (!r.ok) return;
      const ex = await r.json();
      if (busy || history.length) return;
      showingExample = true;
      for (const j of ex.runs) {
        addMsg("sys", null, "Example · " + (TITLES[j.scenario] || j.title) + " · WalletGuard " + (j.mode === "off" ? "OFF" : "ON"));
        render(j);
      }
      $("example-note").hidden = false;
      $("example-when").textContent = ex.recorded;
    } catch { /* the arena works without the example */ }
  }

  loadBudget();
  loadExample();
})();
