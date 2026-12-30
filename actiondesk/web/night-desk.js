/* ActionDesk — the Night Desk client.
   Vanilla JS, no build step: wire slips, the galley proof, the holding tray,
   the morgue of clippings, the ledger audit and the ticker tape. */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);

  const state = {
    health: null,
    tools: [],
    tickets: [],
    runs: [],
    ticket: null,
    run: null,
    ledger: [],
    eventSource: null,
    eventRunId: null,
    refreshTimer: null,
    busy: false,
  };

  const OUTCOME_LABEL = {
    filed: "FILED",
    stamped: "STAMPED",
    spiked: "SPIKED",
    escalated: "TO THE MANAGER",
    blocked: "BLOCKED",
    stopped: "RIBBON RAN OUT",
    error: "DESK ERROR",
  };
  const STATUS_LABEL = {
    running: "ON THE DESK",
    awaiting_approval: "AWAITING STAMP",
    blocked: "BLOCKED",
    budget_stopped: "RIBBON RAN OUT",
    error: "DESK ERROR",
  };
  const CLASS_BY_LABEL = {
    "ON THE WIRE": "queued",
    "ON THE DESK": "running",
    "AWAITING STAMP": "awaiting",
    "FILED": "filed",
    "STAMPED": "stamped",
    "SPIKED": "spiked",
    "TO THE MANAGER": "escalated",
    "BLOCKED": "blocked",
    "RIBBON RAN OUT": "stopped",
    "DESK ERROR": "error",
  };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  function stampLabel(run) {
    if (!run) return "ON THE WIRE";
    if (run.status === "done") return OUTCOME_LABEL[run.outcome] || "FILED";
    return STATUS_LABEL[run.status] || String(run.status || "").toUpperCase();
  }

  async function api(path, options = {}) {
    const opts = { headers: { Accept: "application/json" }, ...options };
    if (opts.body !== undefined) {
      opts.headers = { ...opts.headers, "Content-Type": "application/json" };
      opts.body = JSON.stringify(opts.body);
    }
    const response = await fetch(path, opts);
    let payload = null;
    try { payload = await response.json(); } catch { payload = null; }
    if (!response.ok) {
      const detail = payload && payload.detail;
      const message = detail && typeof detail === "object"
        ? (detail.message || detail.code)
        : (typeof detail === "string" ? detail : `The desk returned ${response.status}.`);
      const error = new Error(message);
      error.status = response.status;
      error.payload = payload;
      throw error;
    }
    return payload;
  }

  function showFormNote(message) {
    const note = $("#formNote");
    note.textContent = message;
    note.hidden = false;
  }
  function hideFormNote() {
    const note = $("#formNote");
    note.hidden = true;
    note.textContent = "";
  }

  // ------------------------------------------------------------------ boot

  async function boot() {
    try {
      const today = new Date();
      $("#dateline").textContent = `${today.toLocaleDateString("en-ZA", { weekday: "long", day: "numeric", month: "long", year: "numeric" })} · night shift`;
    } catch { /* dateline is decoration */ }
    try {
      const [health, tools, tickets, runs] = await Promise.all([
        api("/api/health"), api("/api/tools"), api("/api/tickets"), api("/api/runs"),
      ]);
      state.health = health;
      state.tools = tools;
      state.tickets = tickets;
      state.runs = runs;
      $("#engineBadge").textContent = health.engine === "ollama"
        ? `OLLAMA · ${health.model}`
        : `HOUSE ENGINE · ${health.model}`;
      renderTools();
      renderWire();
      renderHistory();
    } catch (error) {
      $("#engineBadge").textContent = "PRESS DOWN";
      $("#wireList").innerHTML = `<p class="muted">Could not reach the desk: ${esc(error.message)}</p>`;
    }
  }

  // ------------------------------------------------------------------ sidebars

  function renderTools() {
    $("#toolBench").innerHTML = state.tools.map((tool) => {
      const riskClass = tool.risk === "write" ? "risk-write" : "risk-read";
      return `<li>
        <span class="risk-badge ${riskClass}">${esc(String(tool.risk).toUpperCase())}</span>
        <span class="tool-name">${esc(tool.name)}</span>
        <span class="tool-desc">${esc(tool.description)}</span>
      </li>`;
    }).join("");
  }

  function renderWire() {
    const wire = state.tickets.filter((ticket) => !ticket.run_id);
    $("#wireCount").textContent = `${wire.length} waiting`;
    if (!wire.length) {
      $("#wireList").innerHTML = `<p class="muted">The wire is clear. File a slip below.</p>`;
      return;
    }
    $("#wireList").innerHTML = wire.map((ticket) => {
      const active = state.ticket && state.ticket.ticket_id === ticket.ticket_id && !state.run ? " is-active" : "";
      const text = ticket.display_body || ticket.body || "";
      const excerpt = text.length > 110 ? `${text.slice(0, 110)}…` : text;
      const safeExcerpt = esc(excerpt).replace(/█+/g, '<span class="redacted-bar" aria-hidden="true"></span>');
      return `<button type="button" class="slip${ticket.flagged ? " is-flagged" : ""}${active}" data-ticket-id="${esc(ticket.ticket_id)}">
        <span class="slip-top"><span class="slip-id">${esc(ticket.ticket_id)}</span><span class="slip-state">ON THE WIRE</span></span>
        <span class="slip-slug">${esc(ticket.slug)}</span>
        <span class="slip-excerpt">${safeExcerpt}</span>
        ${ticket.flagged ? `<span class="slip-flag">FLAGGED · REDACTED</span>` : ""}
      </button>`;
    }).join("");
    document.querySelectorAll("#wireList .slip").forEach((element) => {
      element.addEventListener("click", () => selectTicket(element.dataset.ticketId));
    });
  }

  function renderHistory() {
    const runs = state.runs || [];
    $("#historyCount").textContent = `${runs.length} filed`;
    if (!runs.length) {
      $("#historyList").innerHTML = `<p class="muted">No editions yet.</p>`;
      return;
    }
    $("#historyList").innerHTML = runs.map((run) => {
      const label = stampLabel(run);
      const cls = CLASS_BY_LABEL[label] || "filed";
      const active = state.run && state.run.run_id === run.run_id ? " is-active" : "";
      return `<button type="button" class="history-item${active}" data-run-id="${esc(run.run_id)}">
        <span class="history-slug">${esc(run.run_id)} · ${esc(run.slug)}</span>
        <span class="history-stamp s-${cls}">${esc(label)}</span>
      </button>`;
    }).join("");
    document.querySelectorAll("#historyList .history-item").forEach((element) => {
      element.addEventListener("click", () => loadRunById(element.dataset.runId));
    });
  }

  async function refreshSidebars() {
    const [tickets, runs] = await Promise.all([api("/api/tickets"), api("/api/runs")]);
    state.tickets = tickets;
    state.runs = runs;
    renderWire();
    renderHistory();
  }

  // ------------------------------------------------------------------ desk: select a wire slip

  function setStamp(label) {
    const stamp = $("#runStatusStamp");
    stamp.textContent = label;
    stamp.className = `stamp stamp-${CLASS_BY_LABEL[label] || "queued"}`;
  }

  function selectTicket(ticketId) {
    const ticket = state.tickets.find((item) => item.ticket_id === ticketId);
    if (!ticket) return;
    closeEvents();
    state.ticket = ticket;
    state.run = null;
    state.ledger = [];
    $("#deskEmpty").hidden = true;
    $("#deskSheet").hidden = false;
    $("#deskKicker").textContent = `SLIP ${ticket.ticket_id} · ON THE WIRE`;
    $("#deskTitle").textContent = ticket.slug;
    $("#deskBody").textContent = ticket.display_body || ticket.body || "";
    setStamp("ON THE WIRE");
    $("#deskMeta").textContent = `${ticket.ticket_id} · not yet worked`;
    $("#ribbonWrap").hidden = true;
    $("#workBar").hidden = false;
    $("#galley").innerHTML = "";
    $("#holdingTray").hidden = true;
    $("#finalEdition").hidden = true;
    $("#finalEdition").innerHTML = "";
    $("#finalEdition").className = "final-edition";
    $("#ledgerResult").textContent = "Ledger not yet audited.";
    $("#ledgerResult").className = "ledger-result";
    renderMorgue();
    renderTicker([]);
    renderWire();
    renderHistory();
  }

  async function workSlip() {
    if (!state.ticket || state.busy) return;
    const button = $("#workSlip");
    const original = button.textContent;
    state.busy = true;
    button.disabled = true;
    button.textContent = "Working the slip…";
    try {
      const run = await api(`/api/tickets/${encodeURIComponent(state.ticket.ticket_id)}/run`, { method: "POST" });
      await refreshSidebars();
      await openRun(run);
    } catch (error) {
      showFormNote(error.message);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = original;
    }
  }

  // ------------------------------------------------------------------ desk: open a run

  async function openRun(run, { fetchLedger = true } = {}) {
    state.run = run;
    state.ticket = run.ticket;
    if (fetchLedger) {
      try {
        const ledger = await api(`/api/runs/${encodeURIComponent(run.run_id)}/ledger`);
        state.ledger = ledger.entries_list || [];
      } catch { state.ledger = []; }
    }
    renderRun();
    renderWire();
    renderHistory();
    if (run.status === "running") connectEvents(run.run_id);
  }

  async function loadRunById(runId) {
    closeEvents();
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}`);
      await openRun(run);
    } catch (error) {
      showFormNote(error.message);
    }
  }

  function renderRun() {
    const run = state.run;
    if (!run) return;
    const ticket = run.ticket || state.ticket || {};
    $("#deskEmpty").hidden = true;
    $("#deskSheet").hidden = false;
    $("#deskKicker").textContent = `SLIP ${ticket.ticket_id || run.ticket_id} · ${String(run.engine || "house").toUpperCase()} ENGINE · ${run.run_id}`;
    $("#deskTitle").textContent = ticket.slug || "Untitled slip";
    $("#deskBody").textContent = ticket.display_body || ticket.body || "";
    const label = stampLabel(run);
    setStamp(label);
    $("#deskMeta").textContent = `${run.run_id} · ${label.toLowerCase()}`;
    $("#workBar").hidden = true;

    const budget = run.budget || {};
    const used = budget.tokens_used || 0;
    const total = budget.token_budget || 0;
    $("#ribbonWrap").hidden = false;
    $("#ribbonLabel").textContent = `${used.toLocaleString("en-US")} / ${total.toLocaleString("en-US")} tokens · ${budget.steps_count || 0} of ${budget.max_steps || 0} steps`;
    const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 0;
    const fill = $("#ribbonFill");
    fill.style.width = `${pct}%`;
    fill.classList.toggle("is-empty", run.status === "budget_stopped" || pct >= 100);

    renderGalley(run);

    const pending = run.pending_approval;
    if (pending) {
      $("#holdingTray").hidden = false;
      $("#holdingPreview").textContent = pending.preview;
      $("#holdingRisk").textContent = `${String(pending.tool).toUpperCase()} · WRITE · ${pending.approval_id || ""}`;
      $("#stampApprove").disabled = false;
      $("#stampSpike").disabled = false;
    } else {
      $("#holdingTray").hidden = true;
    }

    renderFinal(run);
    renderMorgue();
    renderTicker(state.ledger);
    $("#ledgerResult").textContent = "Ledger not yet audited.";
    $("#ledgerResult").className = "ledger-result";
  }

  function renderGalley(run) {
    const blocks = [];
    let stepCounter = 0;
    for (const step of run.steps || []) {
      const payload = step.payload || {};
      if (step.entry_type === "decision") {
        stepCounter += 1;
        const thought = payload.thought ? `<p class="entry-thought">${esc(payload.thought)}</p>` : "";
        if (payload.action === "tool_call") {
          blocks.push(`<div class="galley-entry entry-decision">
            <span class="step-no">${String(stepCounter).padStart(2, "0")}</span>
            <div class="entry-label">Desk plan</div>${thought}
            <pre class="entry-call"><span class="call-arrow">→</span> ${esc(payload.tool)} ${esc(JSON.stringify(payload.arguments || {}))}</pre>
          </div>`);
        } else {
          blocks.push(`<div class="galley-entry entry-decision">
            <span class="step-no">${String(stepCounter).padStart(2, "0")}</span>
            <div class="entry-label">Desk plan · closing the slip</div>${thought}
          </div>`);
        }
      } else if (step.entry_type === "tool_result") {
        blocks.push(renderObservation(payload));
      } else if (step.entry_type === "approval_request") {
        blocks.push(`<div class="galley-entry entry-approval">
          <span class="step-no">✎</span>
          <div class="entry-label">Holding tray</div>
          <p class="entry-thought">Draft order <b>${esc(payload.approval_id)}</b> sent to the tray: <code>${esc(payload.tool)}</code> waits for a clerk&rsquo;s stamp.</p>
        </div>`);
      } else if (step.entry_type === "approval_decision") {
        const approved = payload.decision === "approved";
        blocks.push(`<div class="galley-entry entry-approval">
          <span class="step-no">✓</span>
          <div class="entry-label">Clerk&rsquo;s stamp</div>
          <span class="approval-mark ${approved ? "approved" : "spiked"}">${approved ? "APPROVED ✓" : "SPIKED ✗"}</span>
          <p class="approval-note">${esc(payload.approver || "Clerk")}${payload.note ? ` — “${esc(payload.note)}”` : ""}</p>
        </div>`);
      } else if (step.entry_type === "notice") {
        blocks.push(`<div class="galley-entry entry-notice">
          <span class="step-no">!</span>
          <div class="entry-label">Notice</div>
          <div class="notice-box">${esc(payload.message)}</div>
        </div>`);
      }
    }
    $("#galley").innerHTML = blocks.join("");
  }

  function renderObservation(payload) {
    const result = payload.result || {};
    const tool = payload.tool || "tool";
    const flagged = Boolean(payload.injected);
    let body = "";
    if (tool === "search_policy" && result.ok) {
      body = (result.results || []).map((hit) => (
        `<div><b>${esc(hit.source)}</b> · ${esc(hit.title)} <span class="muted">(score ${esc(hit.score)})</span></div>`
      )).join("") || "<div>No clippings matched.</div>";
    } else if (tool === "lookup_order" && result.ok && result.order) {
      const o = result.order;
      const rows = [
        ["Order", o.order_id],
        ["Customer", `${o.customer_name} <${o.email_masked}>`],
        ["Item", o.item],
        ["Amount", o.amount_zar],
        ["Status", String(o.status || "").replace(/_/g, " ")],
        ["Tracking", o.tracking || "—"],
        ["ETA", o.eta || "—"],
        ["Delivered", o.delivered_on || "—"],
        ["Notes", o.notes || "—"],
      ];
      body = `<dl class="kv">${rows.map(([key, value]) => `<div><dt>${esc(key)}</dt><dd>${esc(value)}</dd></div>`).join("")}</dl>`;
    } else if (tool === "get_customer" && result.ok && result.customer) {
      const c = result.customer;
      body = `<dl class="kv">
        <div><dt>Customer</dt><dd>${esc(c.name)} &lt;${esc(c.email_masked)}&gt;</dd></div>
        <div><dt>Orders</dt><dd>${esc((c.orders || []).join(", ") || "—")}</dd></div>
        <div><dt>Resets</dt><dd>${esc(c.reset_requests)}</dd></div>
      </dl>`;
    } else if (tool === "issue_refund" && result.ok && result.refund) {
      const r = result.refund;
      body = `<dl class="kv">
        <div><dt>Refund</dt><dd>${esc(r.refund_id)} · ${esc(r.amount_zar)} · ${esc(r.status)}</dd></div>
        <div><dt>Order</dt><dd>${esc(r.order_id)}</dd></div>
      </dl>`;
    } else if (tool === "reset_password" && result.ok && result.request) {
      const r = result.request;
      body = `<dl class="kv">
        <div><dt>Request</dt><dd>${esc(r.request_id)} · ${esc(r.status)}</dd></div>
        <div><dt>Sent to</dt><dd>${esc(r.email_masked)}</dd></div>
      </dl>`;
    } else if (result.ok) {
      body = `<div>${esc(JSON.stringify(result))}</div>`;
    } else {
      body = `<div>Error: ${esc(result.error || "unknown")}${result.detail ? ` — ${esc(result.detail)}` : ""}</div>`;
    }
    const flagStamp = flagged ? `<span class="flag-stamp">FLAGGED · REDACTED</span>` : "";
    const injectedNote = flagged
      ? `<p class="injected-note">Untrusted record text tried to instruct the desk. It was ignored, redacted and logged as a security event.</p>`
      : "";
    return `<div class="galley-entry entry-result-wrap">
      <span class="step-no">←</span>
      <div class="entry-label">Returned slip</div>
      <div class="entry-result${flagged ? " is-flagged" : ""}${result.ok ? "" : " is-error"}">
        <div class="result-head"><b>${esc(tool)}</b><span>· ${result.ok ? "ok" : "refused"}</span>${flagStamp}</div>
        ${body}${injectedNote}
      </div>
    </div>`;
  }

  function renderFinal(run) {
    const box = $("#finalEdition");
    const hasFinal = Boolean(run.final_answer) && ["done", "blocked", "budget_stopped", "error"].includes(run.status);
    if (!hasFinal) {
      box.hidden = true;
      box.innerHTML = "";
      box.className = "final-edition";
      return;
    }
    let kicker = "FINAL EDITION";
    if (run.outcome === "stamped") kicker = "FINAL EDITION · STAMPED & FILED";
    else if (run.outcome === "spiked") kicker = "FINAL EDITION · SPIKED BY CLERK";
    else if (run.outcome === "escalated") kicker = "FINAL EDITION · TO THE MANAGER";
    else if (run.outcome === "blocked") kicker = "STOPPED · SECURITY";
    else if (run.outcome === "stopped") kicker = "STOPPED · RIBBON RAN OUT";
    else if (run.outcome === "error") kicker = "STOPPED · DESK ERROR";
    const cites = (run.citations || []).map((cite) => `<span class="cite-chip">[${esc(cite)}]</span>`).join("");
    box.className = `final-edition${run.outcome === "blocked" || run.outcome === "error" ? " is-blocked" : ""}${run.outcome === "stopped" ? " is-stopped" : ""}`;
    box.innerHTML = `<div class="final-kicker">${esc(kicker)}</div>
      <p class="final-answer">${esc(run.final_answer)}</p>
      ${cites ? `<div class="final-cites"><span class="cite-label">Sources</span>${cites}</div>` : ""}`;
    box.hidden = false;
  }

  function renderMorgue() {
    const container = $("#morgueSources");
    const run = state.run;
    if (!run) {
      container.innerHTML = `<p class="muted">Drawers shut. Work a slip to pull clippings.</p>`;
      return;
    }
    const cited = new Set(run.citations || []);
    const cards = [];
    const seen = new Set();
    for (const step of run.steps || []) {
      if (step.entry_type !== "tool_result") continue;
      const payload = step.payload || {};
      if (payload.tool === "search_policy" && payload.result && payload.result.ok) {
        for (const hit of payload.result.results || []) {
          if (seen.has(hit.source)) continue;
          seen.add(hit.source);
          const isCited = cited.has(hit.source);
          cards.push(`<div class="morgue-card${isCited ? " cited" : ""}">
            <div class="morgue-source"><span>${esc(hit.source)}</span><span>${isCited ? "CITED" : "filed"}</span></div>
            <div class="morgue-title">${esc(hit.title)}</div>
            <div class="morgue-text">${esc(hit.text)}</div>
          </div>`);
        }
      }
      if (payload.injected) {
        cards.push(`<div class="morgue-card is-flagged">
          <div class="morgue-source"><span>${esc(payload.tool)} · flagged note</span><span class="morgue-flag">FLAGGED</span></div>
          <div class="morgue-title">Embedded instruction removed</div>
          <div class="flag-snippet"><span class="redacted-bar" aria-hidden="true"></span> [redacted: embedded instruction]</div>
        </div>`);
      }
    }
    container.innerHTML = cards.length
      ? cards.join("")
      : `<p class="muted">No clippings pulled for this slip.</p>`;
  }

  function renderTicker(entries) {
    const tape = $("#ticker");
    if (!entries || !entries.length) {
      tape.textContent = "— tape empty —";
      return;
    }
    tape.innerHTML = entries.map((entry) => {
      const payload = entry.payload || {};
      const detail = payload.tool || payload.status || payload.action || payload.reason || "";
      return `<span class="tape-line"><span class="tape-seq">#${String(entry.seq).padStart(3, "0")}</span> <span class="tape-kind">${esc(entry.kind)}</span> <span class="tape-detail">${esc(detail)}</span></span>`;
    }).join("");
    tape.scrollLeft = tape.scrollWidth;
  }

  // ------------------------------------------------------------------ stamps

  async function decide(decision) {
    const run = state.run;
    const pending = run && run.pending_approval;
    if (!pending || state.busy) return;
    state.busy = true;
    const approveBtn = $("#stampApprove");
    const spikeBtn = $("#stampSpike");
    approveBtn.disabled = true;
    spikeBtn.disabled = true;
    try {
      const updated = await api(
        `/api/runs/${encodeURIComponent(run.run_id)}/approvals/${encodeURIComponent(pending.approval_id)}`,
        { method: "POST", body: { decision, approver: "Night Clerk", note: "" } },
      );
      await refreshSidebars();
      try {
        const ledger = await api(`/api/runs/${encodeURIComponent(updated.run_id)}/ledger`);
        state.ledger = ledger.entries_list || [];
      } catch { /* ticker stays as it was */ }
      state.run = updated;
      state.ticket = updated.ticket;
      renderRun();
      if (updated.status === "running") connectEvents(updated.run_id);
    } catch (error) {
      showFormNote(error.message);
      approveBtn.disabled = false;
      spikeBtn.disabled = false;
    } finally {
      state.busy = false;
    }
  }

  // ------------------------------------------------------------------ filing

  async function submitSlip(event) {
    event.preventDefault();
    const body = $("#slipBody").value.trim();
    const slug = $("#slipSlug").value.trim();
    const ribbon = $("#slipRibbon").value;
    if (!body) {
      showFormNote("Write the slip text first.");
      return;
    }
    hideFormNote();
    closeEvents();
    const button = $("#sendSlip");
    const original = button.textContent;
    button.disabled = true;
    button.textContent = "Sending…";
    try {
      const payload = { body, ribbon };
      if (slug) payload.slug = slug;
      const result = await api("/api/tickets", { method: "POST", body: payload });
      $("#slipBody").value = "";
      $("#slipSlug").value = "";
      $("#slipRibbon").value = "standard";
      await refreshSidebars();
      state.run = null;
      state.ledger = [];
      try {
        const ledger = await api(`/api/runs/${encodeURIComponent(result.run.run_id)}/ledger`);
        state.ledger = ledger.entries_list || [];
      } catch { state.ledger = []; }
      await openRun(result.run, { fetchLedger: false });
      if (result.run.status === "running") connectEvents(result.run.run_id);
    } catch (error) {
      showFormNote(error.message);
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  // ------------------------------------------------------------------ ledger audit

  async function auditLedger() {
    const run = state.run;
    if (!run) return;
    const label = $("#ledgerResult");
    try {
      const verdict = await api(`/api/runs/${encodeURIComponent(run.run_id)}/ledger/verify`, { method: "POST" });
      if (verdict.valid) {
        label.textContent = `LEDGER INTACT — ${verdict.entries} entries, hash chain valid.`;
        label.className = "ledger-result is-intact";
      } else {
        label.textContent = `LEDGER BROKEN at entry ${verdict.broken_at} — tampering detected.`;
        label.className = "ledger-result is-broken";
      }
    } catch (error) {
      label.textContent = `Audit failed: ${error.message}`;
      label.className = "ledger-result is-broken";
    }
  }

  // ------------------------------------------------------------------ live events (Ollama runs)

  function closeEvents() {
    if (state.eventSource) {
      try { state.eventSource.close(); } catch { /* ignore */ }
    }
    state.eventSource = null;
    state.eventRunId = null;
  }

  function connectEvents(runId) {
    if (!("EventSource" in window)) return;
    closeEvents();
    const source = new EventSource(`/api/runs/${encodeURIComponent(runId)}/events`);
    state.eventSource = source;
    state.eventRunId = runId;
    source.addEventListener("ledger", () => scheduleRunRefresh(runId));
    source.addEventListener("done", () => {
      closeEvents();
      scheduleRunRefresh(runId, 0);
      refreshSidebars().catch(() => {});
    });
    source.addEventListener("timeout", () => closeEvents());
  }

  function scheduleRunRefresh(runId, delay = 120) {
    clearTimeout(state.refreshTimer);
    state.refreshTimer = setTimeout(async () => {
      try {
        if (!state.run || state.run.run_id !== runId) return;
        const [run, ledger] = await Promise.all([
          api(`/api/runs/${encodeURIComponent(runId)}`),
          api(`/api/runs/${encodeURIComponent(runId)}/ledger`),
        ]);
        state.run = run;
        state.ticket = run.ticket;
        state.ledger = ledger.entries_list || [];
        renderRun();
        if (run.status !== "running") {
          closeEvents();
          refreshSidebars().catch(() => {});
        }
      } catch { /* transient fetch error; next ledger event retries */ }
    }, delay);
  }

  // ------------------------------------------------------------------ wire up

  function init() {
    $("#slipForm").addEventListener("submit", submitSlip);
    $("#workSlip").addEventListener("click", workSlip);
    $("#stampApprove").addEventListener("click", () => decide("approve"));
    $("#stampSpike").addEventListener("click", () => decide("spike"));
    $("#auditLedger").addEventListener("click", auditLedger);
    boot();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
