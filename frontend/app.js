const state = {
  cases: [],
  selectedCaseId: null,
  selectedThreadId: null,
  caseDetail: null,
  activeInspector: "trace",
};

const $ = (id) => document.getElementById(id);

function showToast(msg, isError = false) {
  const t = $("toast");
  t.textContent = msg;
  t.className = `toast ${isError ? "err" : ""}`;
  setTimeout(() => t.classList.add("hidden"), 4500);
}

let authToken = null;

async function login() {
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $("loginUser").value, password: $("loginPass").value }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    authToken = data.token;
    $("actorName").value = data.name;
    $("actorRole").value = data.role;
    $("loginPass").value = "";
    showToast(`Logged in as ${data.name} (${data.role})`);
    await loadCases();
  } catch (e) {
    showToast(e.message, true);
  }
}

async function api(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(res.status === 401 ? "Please log in" : data.detail || `HTTP ${res.status}`);
  }
  return data;
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

async function loadHealth() {
  try {
    const h = await api("/api/health");
    $("providerBadge").textContent = `Provider: ${h.provider} (${h.reasoning_model})`;
  } catch (e) {
    $("providerBadge").textContent = "Provider: error";
  }
}

async function loadCases() {
  try {
    const data = await api("/api/cases");
    state.cases = data.cases || [];
    renderCasesList();
    if (!state.selectedCaseId && state.cases.length > 0) {
      selectCase(state.cases[0].id);
    }
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderCasesList() {
  const el = $("casesList");
  if (!state.cases.length) {
    el.innerHTML = '<div class="empty-state">No cases yet. Launch a scenario above!</div>';
    return;
  }
  el.innerHTML = state.cases
    .map(
      (c) => `
    <div class="case-item ${c.id === state.selectedCaseId ? "active" : ""}" data-id="${c.id}">
      <div class="case-item-title">${escapeHtml(c.id)} — ${escapeHtml(c.title)}</div>
      <div class="badges">
        <span class="badge ${escapeHtml(c.classification)}">${escapeHtml(c.classification)}</span>
        <span class="badge">${escapeHtml(c.status)}</span>
        ${c.pending_approvals > 0 ? `<span class="badge warn">${c.pending_approvals} approval</span>` : ""}
        ${c.open_conflicts > 0 ? `<span class="badge danger">${c.open_conflicts} conflict</span>` : ""}
      </div>
    </div>`
    )
    .join("");
  el.querySelectorAll(".case-item").forEach((node) => {
    node.addEventListener("click", () => selectCase(node.dataset.id));
  });
}

async function selectCase(caseId) {
  state.selectedCaseId = caseId;
  renderCasesList();
  try {
    const detail = await api(`/api/cases/${caseId}`);
    state.caseDetail = detail;
    if (!state.selectedThreadId || !detail.threads.some((t) => t.id === state.selectedThreadId)) {
      state.selectedThreadId = detail.threads[0]?.id || null;
    }
    renderCaseDetail();
  } catch (e) {
    showToast(e.message, true);
  }
}

function renderCaseDetail() {
  const d = state.caseDetail;
  if (!d) return;
  const c = d.case;

  const historyBadges = (c.classification_history || [])
    .map((h) => `<span class="badge">${escapeHtml(h.from)} → ${escapeHtml(h.to)}</span>`)
    .join(" ");

  $("caseHeader").innerHTML = `
    <div class="panel-header">
      <div>
        <strong>${escapeHtml(c.id)}: ${escapeHtml(c.title)}</strong>
        <div class="muted">Reporter: ${escapeHtml(c.reporter_name)} (${escapeHtml(c.reporter_role)})</div>
      </div>
      <div class="badges">
        <span class="badge ${escapeHtml(c.classification)}">${escapeHtml(c.classification)} (${Math.round((c.classification_confidence || 0) * 100)}%)</span>
        <span class="badge">${escapeHtml(c.status)}</span>
      </div>
    </div>
    ${c.classification_rationale ? `<div class="muted" style="margin-top:4px">${escapeHtml(c.classification_rationale)}</div>` : ""}
    ${historyBadges ? `<div class="badges" style="margin-top:5px"><span class="muted">History:</span> ${historyBadges}</div>` : ""}
  `;

  // Threads bar (multi-conversation support)
  const tb = $("threadBar");
  tb.classList.remove("hidden");
  tb.innerHTML =
    d.threads
      .map(
        (t) =>
          `<button class="btn-sm ${t.id === state.selectedThreadId ? "btn-primary" : "btn-ghost"}" data-thr="${t.id}">
            ${escapeHtml(t.stakeholder_name)} (${escapeHtml(t.stakeholder_role)})
          </button>`
      )
      .join("") +
    `<button id="addThreadBtn" class="btn-ghost btn-sm">+ New Stakeholder Thread</button>`;

  tb.querySelectorAll("[data-thr]").forEach((b) => {
    b.addEventListener("click", () => {
      state.selectedThreadId = b.dataset.thr;
      renderCaseDetail();
    });
  });
  $("addThreadBtn").addEventListener("click", async () => {
    const name = prompt("Stakeholder name (e.g., Rohan - Compliance Lead):", "Rohan (Compliance)");
    if (!name) return;
    const role = $("actorRole").value;
    try {
      const res = await api(`/api/cases/${c.id}/threads`, {
        method: "POST",
        body: JSON.stringify({ stakeholder_name: name, stakeholder_role: role, topic: "Stakeholder Review" }),
      });
      state.selectedThreadId = res.thread_id;
      $("actorName").value = name;
      await selectCase(c.id);
      showToast(`Opened thread for ${name}`);
    } catch (e) {
      showToast(e.message, true);
    }
  });

  // Messages
  const msgs = d.messages.filter((m) => !state.selectedThreadId || m.thread_id === state.selectedThreadId);
  $("messagesList").innerHTML = msgs
    .map((m) => {
      const meta = m.metadata || {};
      const stats =
        m.sender_type === "agent" && meta.model
          ? `<span>${escapeHtml(meta.provider)}/${escapeHtml(meta.model)} • ${meta.latency_ms ?? 0}ms • $${meta.cost_usd ?? 0} • tools: ${(meta.tools_called || []).length}</span>`
          : "";
      return `
      <div class="msg ${escapeHtml(m.sender_type)}">
        <div class="msg-meta">
          <strong>${escapeHtml(m.sender_name)} (${escapeHtml(m.sender_role)})</strong>
          ${stats}
        </div>
        <div class="msg-body">${escapeHtml(m.content)}</div>
      </div>`;
    })
    .join("");
  $("messagesList").scrollTop = $("messagesList").scrollHeight;
  $("replyForm").classList.remove("hidden");

  renderInspector();
}

function renderInspector() {
  const d = state.caseDetail;
  if (!d) return;
  const body = $("inspectorBody");

  if (state.activeInspector === "trace") {
    const agentMsgs = d.messages.filter((m) => m.sender_type === "agent" && m.metadata?.trace);
    const traces = agentMsgs.flatMap((m) => m.metadata.trace || []);
    if (!traces.length) {
      body.innerHTML = '<div class="empty-state">No tool executions recorded yet.</div>';
      return;
    }
    body.innerHTML = traces
      .map(
        (s, idx) => `
      <div class="subcard">
        <div class="panel-header">
          <strong>#${idx + 1} ${escapeHtml(s.tool)}</strong>
        </div>
        <pre>${escapeHtml(JSON.stringify(s.args, null, 2))}</pre>
        <pre>${escapeHtml(JSON.stringify(s.result, null, 2).slice(0, 1400))}</pre>
      </div>`
      )
      .join("");
  } else if (state.activeInspector === "prd") {
    const conflictsHtml = (d.conflicts || [])
      .map(
        (cnf) => `
      <div class="${cnf.status === "OPEN" ? "conflict-box" : "subcard"}">
        <div class="panel-header">
          <strong>Conflict ${escapeHtml(cnf.id)} (${escapeHtml(cnf.field_name)})</strong>
          <span class="badge ${cnf.status === "OPEN" ? "danger" : "ok"}">${escapeHtml(cnf.status)}</span>
        </div>
        <div><strong>${escapeHtml(cnf.stakeholder_a)}:</strong> ${escapeHtml(cnf.claim_a)}</div>
        <div><strong>${escapeHtml(cnf.stakeholder_b)}:</strong> ${escapeHtml(cnf.claim_b)}</div>
        ${
          cnf.status === "OPEN"
            ? `<div style="display:flex; gap:6px; margin-top:8px; flex-wrap:wrap">
                <button class="btn-primary btn-sm" onclick="resolveConflict('${cnf.id}', '${escapeHtml(cnf.claim_a).replace(/'/g, "\\'")}')">Keep ${escapeHtml(cnf.stakeholder_a)}</button>
                <button class="btn-ghost btn-sm" onclick="resolveConflict('${cnf.id}', '${escapeHtml(cnf.claim_b).replace(/'/g, "\\'")}')">Adopt ${escapeHtml(cnf.stakeholder_b)}</button>
              </div>`
            : `<div class="muted" style="margin-top:4px">${escapeHtml(cnf.resolution_note)} (by ${escapeHtml(cnf.resolved_by)})</div>`
        }
      </div>`
      )
      .join("");

    if (!d.prd) {
      body.innerHTML = conflictsHtml || '<div class="empty-state">No PRD generated for this case yet.</div>';
      return;
    }
    const p = d.prd;
    const content = p.content || {};
    body.innerHTML =
      conflictsHtml +
      `<div class="subcard">
        <div class="panel-header">
          <strong>${escapeHtml(p.id)} v${p.current_version}: ${escapeHtml(content.title || "")}</strong>
          <span class="badge ${p.status === "CONFLICT_HOLD" ? "danger" : "ok"}">${escapeHtml(p.status)}</span>
        </div>
        <h4>Problem Statement</h4>
        <div>${escapeHtml(content.problem_statement)}</div>
        <h4>Proposed Solution</h4>
        <div>${escapeHtml(content.proposed_solution)}</div>
        <h4>Locked Agreed Decisions (${(p.agreed_decisions || []).length})</h4>
        <pre>${escapeHtml(JSON.stringify(p.agreed_decisions || [], null, 2))}</pre>
        <h4>Acceptance Criteria &amp; Metrics</h4>
        <pre>${escapeHtml(JSON.stringify({ acceptance_criteria: content.acceptance_criteria, success_metrics: content.success_metrics, edge_cases: content.edge_cases }, null, 2))}</pre>
        <h4>Version History</h4>
        ${(p.versions || []).map((v) => `<div class="muted">v${v.version}: ${escapeHtml(v.change_summary)}</div>`).join("")}
      </div>`;
  } else if (state.activeInspector === "prs") {
    const aprs = (d.approvals || [])
      .map(
        (a) => `
      <div class="subcard">
        <div class="panel-header">
          <strong>${escapeHtml(a.id)} — ${escapeHtml(a.action_type)}</strong>
          <span class="badge ${a.status === "PENDING" ? "warn" : a.status === "APPROVED" ? "ok" : "danger"}">${escapeHtml(a.status)}</span>
        </div>
        <div>${escapeHtml(a.summary)}</div>
        <div class="muted">Required roles: ${escapeHtml((a.required_roles || []).join(", "))}</div>
        ${
          a.status === "PENDING"
            ? `<div style="display:flex; gap:6px; margin-top:8px">
                <button class="btn-primary btn-sm" onclick="decideApproval('${a.id}', 'APPROVED')">Approve</button>
                <button class="btn-danger btn-sm" onclick="decideApproval('${a.id}', 'REJECTED')">Reject</button>
              </div>`
            : `<div class="muted">Decided by ${escapeHtml(a.decided_by)}: ${escapeHtml(a.decision_note)}</div>`
        }
      </div>`
      )
      .join("");

    const prs = (d.pull_requests || [])
      .map(
        (pr) => `
      <div class="subcard">
        <div class="panel-header">
          <strong>${escapeHtml(pr.id)} (${escapeHtml(pr.branch_name)})</strong>
          <span class="badge ${pr.test_status === "PASSED" ? "ok" : "danger"}">Tests: ${escapeHtml(pr.test_status)} • ${escapeHtml(pr.status)}</span>
        </div>
        <div><strong>Root Cause:</strong> ${escapeHtml(pr.root_cause)}</div>
        <h4>Unified Diff</h4>
        <pre>${escapeHtml(pr.diff_text || "No diff")}</pre>
        <h4>Test Output</h4>
        <pre>${escapeHtml(pr.test_output || "")}</pre>
      </div>`
      )
      .join("");

    body.innerHTML = (aprs + prs) || '<div class="empty-state">No pull requests or approvals yet.</div>';
  } else if (state.activeInspector === "ownership") {
    const tkts = (d.tickets || [])
      .map(
        (t) => `
      <div class="subcard">
        <div class="panel-header">
          <strong>${escapeHtml(t.id)} — ${escapeHtml(t.title)}</strong>
          <span class="badge">${escapeHtml(t.status)}</span>
        </div>
        <div class="muted">Team: ${escapeHtml(t.assignee_team)} • Reopens: ${t.reopen_count}</div>
        <div>${escapeHtml(t.description)}</div>
        ${t.blockers?.length ? `<div class="badge danger" style="margin-top:4px">Blockers: ${escapeHtml(t.blockers.join("; "))}</div>` : ""}
      </div>`
      )
      .join("");

    const fups = (d.followups || [])
      .map(
        (f) => `
      <div class="subcard">
        <strong>${escapeHtml(f.id)} → ${escapeHtml(f.target_stakeholder)} (${escapeHtml(f.target_role)})</strong>
        <span class="badge">${escapeHtml(f.status)}</span>
        <div>${escapeHtml(f.reason)}</div>
      </div>`
      )
      .join("");

    body.innerHTML = `
      <div class="subcard">
        <div class="panel-header">
          <strong>Ownership &amp; Post-Delivery Validation</strong>
          <button class="btn-ghost btn-sm" onclick="triggerFollowupSweep()">Run Follow-Up Sweep</button>
        </div>
        <div style="display:flex; gap:6px; margin-top:8px">
          <button class="btn-primary btn-sm" onclick="validateDelivery(true)">Validate Resolved</button>
          <button class="btn-danger btn-sm" onclick="validateDelivery(false)">Validation Failed → Reopen</button>
        </div>
      </div>
      ${tkts}
      ${fups}
    `;
  }
}

window.decideApproval = async (approvalId, decision) => {
  const note = prompt(`Optional note for ${decision}:`, decision === "APPROVED" ? "Reviewed and approved" : "Needs revision") ?? "";
  try {
    await api(`/api/approvals/${approvalId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, note }),
    });
    showToast(`Approval ${approvalId}: ${decision}`);
    await selectCase(state.selectedCaseId);
    await loadCases();
  } catch (e) {
    showToast(e.message, true);
  }
};

window.resolveConflict = async (conflictId, chosenDecision) => {
  const note = prompt("Resolution rationale:", "Aligned with Product & Compliance stakeholders") ?? "";
  try {
    await api(`/api/conflicts/${conflictId}/resolve`, {
      method: "POST",
      body: JSON.stringify({ chosen_decision: chosenDecision, resolution_note: note }),
    });
    showToast(`Conflict ${conflictId} resolved.`);
    await selectCase(state.selectedCaseId);
    await loadCases();
  } catch (e) {
    showToast(e.message, true);
  }
};

window.validateDelivery = async (passed) => {
  const note = prompt(
    passed ? "Validation evidence:" : "Why did the fix fail validation?",
    passed ? "Verified collections dashboard matches settled ledger." : "Discrepancy still observed in bucket breakdown."
  );
  if (note === null) return;
  try {
    const res = await api(`/api/cases/${state.selectedCaseId}/validate`, {
      method: "POST",
      body: JSON.stringify({ passed, note }),
    });
    showToast(res.summary, !passed);
    await selectCase(state.selectedCaseId);
    await loadCases();
  } catch (e) {
    showToast(e.message, true);
  }
};

window.triggerFollowupSweep = async () => {
  try {
    const res = await api("/api/followups/sweep", { method: "POST" });
    showToast(`Follow-up sweep dispatched ${res.followups_dispatched} reminders.`);
    await selectCase(state.selectedCaseId);
  } catch (e) {
    showToast(e.message, true);
  }
};

async function loadKnowledge(query = "") {
  try {
    const data = await api(`/api/knowledge?q=${encodeURIComponent(query)}`);
    $("kbList").innerHTML = (data.items || [])
      .map(
        (k) => `
      <div class="subcard">
        <div class="panel-header">
          <strong>${escapeHtml(k.id)} — ${escapeHtml(k.title)}</strong>
          <div class="badges">
            <span class="badge">${escapeHtml(k.kind)}</span>
            ${k.is_outdated ? `<span class="badge danger">OUTDATED → ${escapeHtml(k.superseded_by || "")}</span>` : `<span class="badge ok">conf ${k.confidence}</span>`}
          </div>
        </div>
        <div>${escapeHtml(k.content)}</div>
        ${k.conflict_note ? `<div class="muted" style="color:#fca5a5">${escapeHtml(k.conflict_note)}</div>` : ""}
        <div class="muted">Source: ${escapeHtml(k.source)}</div>
      </div>`
      )
      .join("");
  } catch (e) {
    showToast(e.message, true);
  }
}

async function loadSandbox() {
  try {
    const s = await api("/api/sandbox/overview");
    $("sandboxContent").innerHTML = `
      <div class="subcard"><strong>Payments Table (${s.payments.length})</strong><pre>${escapeHtml(JSON.stringify(s.payments, null, 2))}</pre></div>
      <div class="subcard"><strong>Call Attempts (${s.call_attempts.length})</strong><pre>${escapeHtml(JSON.stringify(s.call_attempts, null, 2))}</pre></div>
      <div class="subcard"><strong>WhatsApp Messages (${s.whatsapp_messages.length})</strong><pre>${escapeHtml(JSON.stringify(s.whatsapp_messages, null, 2))}</pre></div>
      <div class="subcard"><strong>Agent Metrics (${s.agent_metrics.length})</strong><pre>${escapeHtml(JSON.stringify(s.agent_metrics, null, 2))}</pre></div>
      <div class="subcard"><strong>Structured App Logs (${s.logs.length})</strong><pre>${escapeHtml(JSON.stringify(s.logs, null, 2))}</pre></div>
    `;
  } catch (e) {
    showToast(e.message, true);
  }
}

async function loadEvalsAndMetrics() {
  try {
    const [ev, m] = await Promise.all([api("/api/evals/latest"), api("/api/metrics")]);
    const r = ev.report;
    $("evalReportBox").innerHTML = r
      ? `
        <div class="kpi-row">
          <div class="kpi"><div class="kpi-val">${r.passed}/${r.total}</div><div class="kpi-lbl">Scenarios Passed</div></div>
          <div class="kpi"><div class="kpi-val">${Math.round((r.pass_rate || 0) * 100)}%</div><div class="kpi-lbl">Pass Rate</div></div>
          <div class="kpi"><div class="kpi-val">${r.avg_latency_ms || 0} ms</div><div class="kpi-lbl">Avg Latency</div></div>
          <div class="kpi"><div class="kpi-val">$${r.total_cost_usd || 0}</div><div class="kpi-lbl">Total Eval Cost</div></div>
        </div>
        ${(r.results || [])
          .map(
            (item) => `
          <div class="subcard">
            <div class="panel-header">
              <strong>${escapeHtml(item.name)}</strong>
              <span class="badge ${item.passed ? "ok" : "danger"}">${item.passed ? "PASS" : "FAIL"}</span>
            </div>
            <div class="muted">${escapeHtml(item.details)}</div>
          </div>`
          )
          .join("")}
      `
      : '<div class="empty-state">No eval report yet. Click "Run Full Eval Suite".</div>';

    $("metricsBox").innerHTML = `
      <div class="kpi-row">
        <div class="kpi"><div class="kpi-val">${m.cases_total}</div><div class="kpi-lbl">Cases</div></div>
        <div class="kpi"><div class="kpi-val">${m.avg_turn_latency_ms}ms</div><div class="kpi-lbl">Avg Latency</div></div>
        <div class="kpi"><div class="kpi-val">$${m.total_cost_usd}</div><div class="kpi-lbl">Total Cost</div></div>
        <div class="kpi"><div class="kpi-val">${m.rbac_denials} / ${m.patch_rollbacks}</div><div class="kpi-lbl">RBAC Denials / Rollbacks</div></div>
      </div>
      <div class="subcard"><strong>Recent Audit Events</strong><pre>${escapeHtml(JSON.stringify(m.recent_audit_logs, null, 2))}</pre></div>
    `;
  } catch (e) {
    showToast(e.message, true);
  }
}

// Event Wiring
document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const target = btn.dataset.view;
    ["workspace", "knowledge", "sandbox", "evals"].forEach((v) => {
      $(`view-${v}`).classList.toggle("hidden", v !== target);
    });
    if (target === "knowledge") loadKnowledge();
    if (target === "sandbox") loadSandbox();
    if (target === "evals") loadEvalsAndMetrics();
  });
});

document.querySelectorAll(".ins-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".ins-tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.activeInspector = btn.dataset.ins;
    renderInspector();
  });
});

document.querySelectorAll(".chip").forEach((ch) => {
  ch.addEventListener("click", () => {
    $("newCaseInput").value = ch.dataset.prompt;
  });
});

$("submitCaseBtn").addEventListener("click", async () => {
  const desc = $("newCaseInput").value.trim();
  if (!desc) return showToast("Enter an issue description first.", true);
  $("submitCaseBtn").disabled = true;
  $("submitCaseBtn").textContent = "Agent Investigating...";
  try {
    const res = await api("/api/cases", { method: "POST", body: JSON.stringify({ description: desc }) });
    $("newCaseInput").value = "";
    state.selectedThreadId = res.thread_id;
    await loadCases();
    await selectCase(res.case_id);
  } catch (e) {
    showToast(e.message, true);
  } finally {
    $("submitCaseBtn").disabled = false;
    $("submitCaseBtn").textContent = "Launch Autonomous Agent";
  }
});

$("replyForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const content = $("replyInput").value.trim();
  if (!content || !state.selectedCaseId) return;
  $("replyInput").value = "";
  try {
    await api(`/api/cases/${state.selectedCaseId}/messages`, {
      method: "POST",
      body: JSON.stringify({ content, thread_id: state.selectedThreadId }),
    });
    await selectCase(state.selectedCaseId);
    await loadCases();
  } catch (e) {
    showToast(e.message, true);
  }
});

$("refreshCasesBtn").addEventListener("click", loadCases);
$("kbSearchBtn").addEventListener("click", () => loadKnowledge($("kbSearchInput").value));
$("submitFeedbackBtn").addEventListener("click", async () => {
  try {
    const tags = $("fbTags").value.split(",").map((s) => s.trim()).filter(Boolean);
    await api("/api/knowledge/feedback", {
      method: "POST",
      body: JSON.stringify({
        case_id: state.selectedCaseId,
        title: $("fbTitle").value,
        correction: $("fbContent").value,
        tags,
        supersedes_id: $("fbSupersedes").value.trim() || null,
      }),
    });
    showToast("Feedback saved into Knowledge Base.");
    $("fbTitle").value = "";
    $("fbContent").value = "";
    loadKnowledge();
  } catch (e) {
    showToast(e.message, true);
  }
});

$("refreshSandboxBtn").addEventListener("click", loadSandbox);
$("resetSandboxBtn").addEventListener("click", async () => {
  try {
    await api("/api/sandbox/reset", { method: "POST" });
    showToast("Sandbox DB and logs reset.");
    loadSandbox();
  } catch (e) {
    showToast(e.message, true);
  }
});

$("runEvalsBtn").addEventListener("click", async () => {
  $("runEvalsBtn").disabled = true;
  $("runEvalsBtn").textContent = "Running Evals...";
  try {
    const res = await api("/api/evals/run", { method: "POST" });
    showToast(res.passed ? "All evaluations passed!" : "Some evaluations failed.", !res.passed);
    await loadEvalsAndMetrics();
  } catch (e) {
    showToast(e.message, true);
  } finally {
    $("runEvalsBtn").disabled = false;
    $("runEvalsBtn").textContent = "Run Full Eval Suite";
  }
});

$("refreshMetricsBtn").addEventListener("click", loadEvalsAndMetrics);

$("loginBtn").addEventListener("click", login);
loadHealth();
