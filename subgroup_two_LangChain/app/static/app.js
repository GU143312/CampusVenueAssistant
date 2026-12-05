const state = {
  sessionId: localStorage.getItem("campus-agent-session") || crypto.randomUUID(),
  userId: "demo-user",
  pendingAction: null,
  candidates: [],
  bookings: [],
  runId: null,
};
localStorage.setItem("campus-agent-session", state.sessionId);

const elements = {
  form: document.querySelector("#chatForm"),
  input: document.querySelector("#messageInput"),
  send: document.querySelector("#sendButton"),
  messages: document.querySelector("#messages"),
  systemStatus: document.querySelector("#systemStatus"),
  modelMode: document.querySelector("#modelMode"),
  goal: document.querySelector("#goalContent"),
  status: document.querySelector("#runStatus"),
  candidates: document.querySelector("#candidateContent"),
  candidateCount: document.querySelector("#candidateCount"),
  bookings: document.querySelector("#bookingContent"),
  trace: document.querySelector("#traceContent"),
  toast: document.querySelector("#toast"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function showToast(message) {
  elements.toast.textContent = message;
  elements.toast.classList.add("visible");
  window.setTimeout(() => elements.toast.classList.remove("visible"), 3600);
}

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((tab) => {
    const active = tab.dataset.tab === tabName;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.dataset.panel === tabName);
  });
}

function appendMessage(role, content, meta = "") {
  const article = document.createElement("article");
  article.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  article.innerHTML = `
    <div class="message-avatar">${role === "user" ? "你" : "AI"}</div>
    <div class="message-body">
      <p>${escapeHtml(content)}</p>
      ${meta ? `<div class="message-meta">${escapeHtml(meta)}</div>` : ""}
    </div>`;
  elements.messages.append(article);
  article.scrollIntoView({ behavior: "smooth", block: "end" });
}

function setLoading(loading) {
  elements.send.disabled = loading;
  elements.input.disabled = loading;
  elements.send.textContent = loading ? "处理中…" : "发送需求";
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || "请求失败");
  return payload;
}

function formatDateTime(value) {
  if (!value) return "—";
  const date = new Date(value);
  return new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(date);
}

function statusClass(status) {
  if (["succeeded"].includes(status)) return "good";
  if (["failed", "blocked"].includes(status)) return "bad";
  if (["recovering", "awaiting_confirmation", "committing"].includes(status)) return "warn";
  return "neutral";
}

function renderGoal(goal, status) {
  elements.status.textContent = status || "等待输入";
  elements.status.className = `status-pill ${statusClass(status)}`;
  if (!goal) return;
  const labels = {
    booking_date: "日期", earliest_start: "开始时间", duration_minutes: "使用时长",
    attendees: "人数", purpose: "用途", room_id: "教室", required_building: "楼栋",
    required_features: "设备", socket_requirement: "插座", commute_limit: "通勤上限",
  };
  const states = Object.entries(goal.field_states || {}).filter(([key]) => labels[key]);
  elements.goal.className = "goal-grid";
  elements.goal.innerHTML = `
    <dl class="goal-item"><dt>意图</dt><dd>${escapeHtml(goal.intent)}</dd></dl>
    <dl class="goal-item"><dt>需求版本</dt><dd>v${escapeHtml(goal.version)}</dd></dl>
    ${states.map(([key, item]) => {
      const raw = item.value == null || (Array.isArray(item.value) && !item.value.length)
        ? "—" : typeof item.value === "object" ? JSON.stringify(item.value) : String(item.value);
      const detail = item.reason ? ` · ${item.reason}` : "";
      return `<dl class="goal-item"><dt>${labels[key]}</dt><dd>${escapeHtml(raw)}<br><small>${escapeHtml(item.status)} · ${escapeHtml(item.evidence || "已知")}${escapeHtml(detail)}</small></dd></dl>`;
    }).join("")}
    <dl class="goal-item wide"><dt>偏好与口径</dt><dd>${escapeHtml(goal.preferred_buildings?.join("、") || goal.priority_note || "无")} · ${goal.duration_semantics === "net_use" ? "净使用时长" : "时间窗"}</dd></dl>`;
}

function renderCandidates(candidates, pendingAction, bookings = []) {
  state.candidates = candidates || [];
  state.pendingAction = pendingAction || null;
  elements.candidateCount.textContent = String(state.candidates.length);
  if (pendingAction?.action_type === "CANCEL_BOOKING") {
    elements.candidates.className = "candidate-list";
    elements.candidates.innerHTML = `
      <article class="candidate-card">
        <strong>取消操作等待确认</strong>
        <p class="candidate-meta">将取消以下完整方案的所有分段，尚未执行：</p>
        <ul>${bookings.map(b => `<li>${escapeHtml(b.room_id)} ${escapeHtml(b.start_at)} – ${escapeHtml(b.end_at)} · ${escapeHtml(b.booking_id)}</li>`).join("")}</ul>
        <div class="candidate-actions"><button class="primary-button" id="confirmCancel">确认取消</button></div>
      </article>`;
    document.querySelector("#confirmCancel").addEventListener("click", () => confirmAction(null));
    switchTab("candidates");
    return;
  }
  if (!state.candidates.length) {
    elements.candidates.className = "empty-state";
    elements.candidates.innerHTML = "<p>当前没有待确认候选。</p>";
    return;
  }
  elements.candidates.className = "candidate-list";
  elements.candidates.innerHTML = state.candidates.map((candidate, index) => `
    <article class="candidate-card">
      <div class="candidate-top">
        <div><strong>${escapeHtml(candidate.room_name)}</strong><div class="candidate-meta">${escapeHtml(candidate.building)} · 余位 ${candidate.remaining_seats} / ${candidate.capacity} · ${escapeHtml(candidate.features.join(" / "))}</div></div>
        <span class="score">${candidate.score}</span>
      </div>
      <p class="candidate-meta">${formatDateTime(candidate.start_at)} – ${new Date(candidate.end_at).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}</p>
      <p class="candidate-meta">净用房 ${candidate.usable_minutes} 分钟 · 插座 ${escapeHtml(candidate.socket_type)} / ${escapeHtml(candidate.socket_count)}（${escapeHtml(candidate.socket_evidence)}）${candidate.travel_minutes != null ? ` · 通勤约 ${candidate.travel_minutes} 分钟` : ""}</p>
      <p class="candidate-meta">${candidate.legs.map((leg) => `${escapeHtml(leg.room_id)} ${escapeHtml(leg.start_at.slice(11, 16))}–${escapeHtml(leg.end_at.slice(11, 16))}`).join(" → ")}</p>
      <ul class="reason-list">${candidate.reasons.slice(0, 3).map((reason) => `<li>${escapeHtml(reason)}</li>`).join("")}</ul>
      ${candidate.cautions?.length ? `<p class="candidate-meta">取舍：${escapeHtml(candidate.cautions.join("；"))}</p>` : ""}
      <div class="candidate-actions">
        <button class="primary-button confirm-candidate" data-index="${index}">确认此方案</button>
        <button class="secondary-button danger-button simulate-conflict" data-index="${index}">模拟被抢订</button>
      </div>
    </article>`).join("");
  document.querySelectorAll(".confirm-candidate").forEach((button) => {
    button.addEventListener("click", () => confirmAction(state.candidates[Number(button.dataset.index)]));
  });
  document.querySelectorAll(".simulate-conflict").forEach((button) => {
    button.addEventListener("click", () => simulateConflict(state.candidates[Number(button.dataset.index)]));
  });
  switchTab("candidates");
}

function renderBookings(bookings) {
  if (bookings) state.bookings = bookings;
  if (!state.bookings.length) {
    elements.bookings.className = "empty-state";
    elements.bookings.innerHTML = "<p>当前没有有效预约。</p>";
    return;
  }
  elements.bookings.className = "booking-list";
  elements.bookings.innerHTML = state.bookings.map((booking) => `
    <article class="booking-card">
      <strong>${escapeHtml(booking.room_name || booking.room_id)}</strong>
      <p class="booking-meta">${escapeHtml(booking.booking_id)} · ${escapeHtml(booking.building || "")}</p>
      <p class="booking-meta">${formatDateTime(booking.start_at)} – ${new Date(booking.end_at).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}</p>
    </article>`).join("");
}

function renderTrace(trace) {
  if (!trace?.length) return;
  elements.trace.className = "trace-list";
  elements.trace.innerHTML = trace.map((event, index) => `
    <article class="trace-item">
      <span class="trace-index">${index + 1}</span>
      <div><strong>${escapeHtml(event.tool_name)}</strong><p>${escapeHtml(event.phase)} · ${escapeHtml(event.summary || event.status)}</p></div>
      <span class="trace-time">${event.latency_ms}ms</span>
    </article>`).join("");
}

function applyResponse(data) {
  state.runId = data.run_id;
  appendMessage("assistant", data.message, `${data.status}${data.reflection ? " · 已完成一次有界复核" : ""}`);
  renderGoal(data.goal, data.status);
  renderCandidates(data.candidates, data.pending_action, data.bookings || []);
  if (data.bookings) renderBookings(data.bookings);
  renderTrace(data.trace);
  if (data.status === "succeeded") switchTab("bookings");
  if (data.status === "recovering") switchTab("candidates");
}

async function sendMessage(message) {
  appendMessage("user", message);
  setLoading(true);
  try {
    const data = await requestJson("/api/chat", {
      method: "POST",
      body: JSON.stringify({ message, session_id: state.sessionId, user_id: state.userId }),
    });
    applyResponse(data);
  } catch (error) {
    appendMessage("assistant", `请求失败：${error.message}`);
  } finally {
    setLoading(false);
    elements.input.focus();
  }
}

async function confirmAction(candidate) {
  if (!state.pendingAction) return showToast("没有可确认的操作。");
  setLoading(true);
  try {
    const data = await requestJson(`/api/actions/${state.pendingAction.action_id}/confirm`, {
      method: "POST",
      body: JSON.stringify({
        session_id: state.sessionId,
        user_id: state.userId,
        room_id: candidate?.room_id ?? null,
        start_at: candidate?.start_at ?? null,
        end_at: candidate?.end_at ?? null,
      }),
    });
    applyResponse(data);
  } catch (error) {
    showToast(error.message);
  } finally {
    setLoading(false);
  }
}

async function simulateConflict(candidate) {
  if (!state.pendingAction) return showToast("没有可注入冲突的待确认操作。");
  try {
    const data = await requestJson(`/api/actions/${state.pendingAction.action_id}/simulate-conflict`, {
      method: "POST",
      body: JSON.stringify({
        session_id: state.sessionId,
        user_id: state.userId,
        room_id: candidate.room_id,
        start_at: candidate.start_at,
        end_at: candidate.end_at,
      }),
    });
    showToast(data.message);
  } catch (error) {
    showToast(error.message);
  }
}

elements.form.addEventListener("submit", (event) => {
  event.preventDefault();
  const message = elements.input.value.trim();
  if (!message) return;
  elements.input.value = "";
  sendMessage(message);
});

elements.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    elements.form.requestSubmit();
  }
});

document.querySelectorAll(".prompt-chip").forEach((button) => {
  button.addEventListener("click", () => sendMessage(button.dataset.prompt));
});
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => switchTab(tab.dataset.tab)));
document.querySelector("#clearConversation").addEventListener("click", () => {
  state.sessionId = crypto.randomUUID();
  localStorage.setItem("campus-agent-session", state.sessionId);
  window.location.reload();
});

async function bootstrap() {
  try {
    const data = await requestJson(`/api/bootstrap?user_id=${encodeURIComponent(state.userId)}`);
    elements.systemStatus.textContent = `本地服务在线 · ${data.rooms.length} 间模拟场地`;
    elements.modelMode.textContent = data.llm_enabled ? "LangChain 结构化模型链已启用" : "离线确定性模式 · 可配置模型增强";
    renderBookings(data.bookings);
  } catch (error) {
    elements.systemStatus.textContent = "服务连接失败";
    elements.modelMode.textContent = error.message;
  }
}

bootstrap();



document.querySelector("#scheduleButton").addEventListener("click", async () => {
  const target = document.querySelector("#scheduleResult");
  target.textContent = "查询中…";
  try {
    const query = new URLSearchParams({room_id: document.querySelector("#scheduleRoom").value,
      date_local: document.querySelector("#scheduleDate").value});
    const data = await requestJson(`/api/room-schedule?${query}`);
    const labels = {teaching:"教学", class:"教学", cleaning:"清洁", maintenance:"维护", study:"自习", discussion:"讨论"};
    target.textContent = data.busy.map(e => `${e.start_local.slice(11,16)}–${e.end_local.slice(11,16)} ${labels[e.kind] || e.kind}${e.seats == null ? "（占用整间）" : `（${e.seats}席）`}`).join("\n") + "\n" + data.notice;
  } catch (error) { target.textContent = `查询失败：${error.message}`; }
});
