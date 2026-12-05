import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Tabs } from "@base-ui/react/tabs";
import {
  ArrowUp,
  ArrowUpRight,
  ArrowRight,
  MessageSquare,
  CalendarDays,
  Plus,
  BookOpen,
  Plug,
  Footprints,
  RefreshCw,
  ChevronRight,
  Check,
  CircleAlert,
  PanelRight,
  Pencil,
  X,
  LoaderCircle,
  Building2,
  SlidersHorizontal,
  Info,
} from "lucide-react";
import { request, identityFor, newIdentity, uuid, show, stamp } from "./api";
import {
  Badge,
  Mark,
  FieldEditor,
  RequirementRow,
  Candidate,
  Information,
  Bookings,
  CancelPreview,
} from "./components";
import "./styles.css";

const requiredFields = ["date", "start", "duration", "people", "purpose"];
const suggestions = [
  {
    icon: BookOpen,
    title: "找个地方自习",
    sub: "时间、人数，告诉我就好",
    text: "12月7日18:30，2人自习半小时",
  },
  {
    icon: CalendarDays,
    title: "看看教室课表",
    sub: "查一整天的使用安排",
    text: "查看12月7日C508的课表",
  },
  {
    icon: Plug,
    title: "带电脑去学习",
    sub: "先查查插座类型和数量",
    text: "C406是什么插座，有几个？",
  },
  {
    icon: Footprints,
    title: "估算一下路程",
    sub: "楼栋、楼层和等电梯",
    text: "从B101到O805，只坐电梯，要多久？",
  },
];
function initialRoute() {
  return location.port === "7860"
    ? "sdk"
    : location.port === "8000"
      ? "langchain"
      : localStorage.getItem("campus-route") || "sdk";
}

function App() {
  const [route, setRoute] = useState(initialRoute);
  const [state, setState] = useState(null);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [view, setView] = useState("chat");
  const [editing, setEditing] = useState(null);
  const [sideOpen, setSideOpen] = useState(false);
  const [extrasOpen, setExtrasOpen] = useState(false);
  const identity = useRef(identityFor(route));
  const inFlight = useRef(false);
  const feedEnd = useRef(null);
  const textarea = useRef(null);
  const direct = ["7860", "8000"].includes(location.port);

  async function refresh(target = route, id = identity.current) {
    const next = await request(target, "state?" + new URLSearchParams(id));
    setState(next);
    return next;
  }
  useEffect(() => {
    let cancelled = false;
    identity.current = identityFor(route);
    setBusy(true);
    setState(null);
    setError("");
    request(route, "state?" + new URLSearchParams(identity.current))
      .then((next) => {
        if (!cancelled) setState(next);
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      })
      .finally(() => {
        if (!cancelled) setBusy(false);
      });
    localStorage.setItem("campus-route", route);
    return () => {
      cancelled = true;
    };
  }, [route]);
  useEffect(() => {
    if (state?.history?.length)
      feedEnd.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [state?.history?.length, busy]);

  async function operate(endpoint, extra) {
    if (inFlight.current || !state) return false;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      const next = await request(route, endpoint, {
        ...identity.current,
        version: state.version,
        ...extra,
      });
      setState(next);
      return true;
    } catch (e) {
      setError(e.message + " 请刷新核对当前状态。");
      try {
        await refresh();
      } catch {
        setState((old) => (old ? { ...old, action: null } : null));
      }
      return false;
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  async function send(text) {
    if (!text.trim()) return;
    setView("chat");
    if (await operate("message", { message: text, request_id: uuid() }))
      setMessage("");
  }
  async function reload() {
    if (inFlight.current) return;
    setBusy(true);
    setError("");
    try {
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  async function restart() {
    if (busy) return;
    identity.current = newIdentity(route, identity.current);
    setMessage("");
    setView("chat");
    setBusy(true);
    try {
      await refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }
  const rows = state?.checklist || [];
  const required = rows.filter((row) => requiredFields.includes(row.field));
  const optional = rows.filter((row) => !requiredFields.includes(row.field));
  const specified = optional.filter((row) => row.status !== "未设要求");
  const complete = required.filter((row) => row.status === "已明确").length;
  const history = state?.history || [];
  const errors = rows.filter((row) =>
    ["有歧义", "不符合规则"].includes(row.status),
  );
  const candidates = state?.candidates || [];
  const groups = new Set((state?.bookings || []).map((b) => b.plan_id));
  const parserMode = state?.parser_mode || "连接中";
  const parserHint = !state?.parser_mode
    ? "正在连接服务。"
    : state.parser_mode.includes("离线")
      ? "当前由本地规则解析需求，没有调用大模型。"
      : "当前由大模型提取需求，再用规则核验。";

  return (
    <div className="app-shell">
      <nav className="sidebar" aria-label="主导航">
        <a
          href="#"
          className="brand"
          onClick={(e) => {
            e.preventDefault();
            setView("chat");
          }}
        >
          <Mark />
          <div>
            <strong>校园空间</strong>
            <span>Campus Spaces</span>
          </div>
        </a>
        <button
          className={`new-conversation ${busy ? "is-busy" : ""}`}
          disabled={busy}
          onClick={restart}
        >
          <Plus size={17} />
          新建对话
        </button>
        <span className="nav-caption">工作空间</span>
        <button
          className={`nav-item ${view === "chat" ? "active" : ""}`}
          onClick={() => setView("chat")}
        >
          <MessageSquare size={17} />
          预约助手
        </button>
        <button
          className={`nav-item ${view === "bookings" ? "active" : ""}`}
          onClick={() => setView("bookings")}
        >
          <CalendarDays size={17} />
          我的预约
          {groups.size > 0 && <span className="nav-count">{groups.size}</span>}
        </button>
        <div className="sidebar-note">
          <Building2 size={20} strokeWidth={1.4} />
          <strong>从教室到学习空间</strong>
          <p>
            课表、插座、通勤，
            <br />
            一次对话说清。
          </p>
        </div>
        <div className="sidebar-bottom">
          <span className="avatar">访</span>
          <div>
            <b>访客同学</b>
            <span>本机演示身份</span>
          </div>
          <span className="status-dot" />
        </div>
      </nav>
      <div className="workspace">
        <header className="topbar">
          <div className="breadcrumb">
            <span>工作空间</span>
            <ChevronRight size={13} />
            <b>{view === "chat" ? "预约助手" : "我的预约"}</b>
          </div>
          <div className="topbar-actions">
            <span className="demo-badge">模拟校园</span>
            <button
              className={`icon-button ${busy ? "is-busy" : ""}`}
              aria-label="刷新状态"
              title="刷新状态"
              disabled={busy}
              onClick={reload}
            >
              <RefreshCw size={16} className={busy ? "spin" : ""} />
            </button>
            <button
              className="icon-button mobile-summary"
              aria-label="查看需求清单"
              onClick={() => setSideOpen(!sideOpen)}
            >
              <PanelRight size={17} />
            </button>
          </div>
        </header>
        <div className="workarea">
          <main className="main-pane">
            <div className="conversation-heading">
              <div>
                <h1>{view === "chat" ? "预约助手" : "我的预约"}</h1>
                <p>
                  {view === "chat"
                    ? "聊清楚需求，再确定一个合适的地方。"
                    : "在这里管理你已确认的空间与时间。"}
                </p>
              </div>
              <Badge tone="quiet" title={parserHint}>
                {parserMode}
              </Badge>
            </div>
            {error && (
              <div className="error-banner" role="alert">
                <CircleAlert size={17} />
                <span>{error}</span>
                <button
                  className="icon-button"
                  onClick={reload}
                  aria-label="重新加载"
                >
                  <RefreshCw size={15} />
                </button>
              </div>
            )}
            {view === "bookings" ? (
              <div className="bookings-page">
                <Bookings
                  rows={state?.bookings}
                  busy={busy}
                  onCancel={(id) => send("取消预约 " + id)}
                />
              </div>
            ) : (
              <>
                <div
                  className={`conversation-feed ${!history.length ? "is-empty" : ""}`}
                  role="log"
                  aria-label="预约对话"
                  aria-live="polite"
                >
                  {!history.length ? (
                    <div className="welcome">
                      <div className="welcome-icon">
                        <Building2 size={29} strokeWidth={1.3} />
                      </div>
                      <span className="overline">
                        一段对话，安排好下一段时间
                      </span>
                      <h2>这次，想找什么样的空间？</h2>
                      <p>
                        独自复习，或和小组一起讨论。
                        <br />
                        告诉我时间、人数和用途，其他的我们慢慢补齐。
                      </p>
                      <div className="suggestion-grid">
                        {suggestions.map((item) => (
                          <button
                            disabled={busy || !state}
                            key={item.title}
                            onClick={() => send(item.text)}
                          >
                            <item.icon size={19} strokeWidth={1.5} />
                            <span>
                              <b>{item.title}</b>
                              <small>{item.sub}</small>
                            </span>
                            <ArrowUpRight size={15} />
                          </button>
                        ))}
                      </div>
                      <span className="welcome-note">
                        信息不完整时，助手会先询问，再查询。
                      </span>
                    </div>
                  ) : (
                    <>
                      <div className="conversation-date">
                        <span />
                        本次对话
                        <span />
                      </div>
                      {history.map((item, index) => (
                        <div key={index} className={`message ${item.role}`}>
                          <div className="message-avatar">
                            {item.role === "user" ? "你" : <Mark />}
                          </div>
                          <div>
                            <span className="message-author">
                              {item.role === "user" ? "你" : "校园助手"}
                            </span>
                            <div className="message-content">
                              {item.content}
                            </div>
                          </div>
                        </div>
                      ))}
                      {state?.message &&
                        history.at(-1)?.content !== state.message && (
                          <p className="latest-notice" role="status">
                            {state.message}
                          </p>
                        )}
                      {!!state?.questions?.length && (
                        <div className="quick-replies">
                          {state.questions.flatMap((q) =>
                            (q.choices || []).map((value) => {
                              const isTime = /^\d\d:\d\d$/.test(value);
                              const h = Number(value.slice(0, 2));
                              const text = isTime
                                ? `${h >= 18 ? "晚上" : h >= 12 ? "下午" : h < 6 ? "凌晨" : "上午"} ${h % 12 || 12}:${value.slice(3)}`
                                : value;
                              return (
                                <button
                                  disabled={busy}
                                  key={q.field + value}
                                  onClick={() =>
                                    isTime &&
                                    !["sockets", "travel", "schedule"].includes(
                                      state.kind,
                                    )
                                      ? operate("edit", {
                                          field: q.field,
                                          value: JSON.stringify(value),
                                          request_id: uuid(),
                                        })
                                      : send(text)
                                  }
                                >
                                  {text}
                                  <ArrowRight size={13} />
                                </button>
                              );
                            }),
                          )}
                        </div>
                      )}
                      {candidates.length > 0 && (
                        <div className="candidate-section">
                          <div className="section-heading">
                            <h3>
                              可选方案 <span>{candidates.length}</span>
                            </h3>
                            <small>确认前不占座</small>
                          </div>
                          {candidates.map((c) => (
                            <Candidate
                              key={c.candidate_id}
                              candidate={c}
                              action={state.action}
                              fields={state.fields}
                              busy={busy}
                              onConfirm={(args) => operate("confirm", args)}
                            />
                          ))}
                        </div>
                      )}
                      {state && (
                        <Information
                          state={state}
                          busy={busy}
                          onApply={() => send("应用到预约")}
                        />
                      )}
                      {state && (
                        <CancelPreview
                          state={state}
                          busy={busy}
                          onConfirm={(args) => operate("confirm", args)}
                        />
                      )}
                    </>
                  )}
                  {busy && (
                    <div className="working" role="status">
                      <span />
                      <span />
                      <span />
                      正在核对需求与课表
                    </div>
                  )}
                  <div ref={feedEnd} />
                </div>
                <div className="composer-area">
                  <form
                    className="composer"
                    onSubmit={(e) => {
                      e.preventDefault();
                      send(message);
                    }}
                  >
                    <textarea
                      ref={textarea}
                      aria-label="描述或补充需求"
                      rows={2}
                      maxLength={1200}
                      value={message}
                      onChange={(e) => setMessage(e.target.value)}
                      placeholder="例如：明天下午 3 点，4 个人讨论一小时，需要投影…"
                      onKeyDown={(e) => {
                        if (
                          e.key === "Enter" &&
                          !e.shiftKey &&
                          !e.nativeEvent.isComposing
                        ) {
                          e.preventDefault();
                          send(message);
                        }
                      }}
                    />
                    <div className="composer-toolbar">
                      <span>
                        <MessageSquare size={13} />
                        直接说需求，也可以随时修改
                      </span>
                      <button
                        className={`send-button ${busy ? "is-busy" : ""}`}
                        type="submit"
                        aria-label="发送需求"
                        disabled={busy || !state || !message.trim()}
                      >
                        {busy ? (
                          <LoaderCircle size={18} className="spin" />
                        ) : (
                          <ArrowUp size={19} />
                        )}
                      </button>
                    </div>
                  </form>
                  <p className="composer-note">
                    预约与取消都需要你单独确认。
                    <span>Enter 发送 · Shift + Enter 换行</span>
                  </p>
                </div>
              </>
            )}
            <footer className="workspace-footer">
              <span className="status-dot" />
              <span>演示时间 {stamp(state?.clock)} · UTC+8</span>
              <span>课表 12.07 — 12.20</span>
            </footer>
          </main>
          <aside
            className={`requirements-pane ${sideOpen ? "mobile-open" : ""}`}
            aria-label="需求清单"
          >
            <div className="requirements-heading">
              <div>
                <SlidersHorizontal size={16} />
                <h2>需求清单</h2>
              </div>
              <button
                className="icon-button close-summary"
                aria-label="关闭需求清单"
                onClick={() => setSideOpen(false)}
              >
                <X size={17} />
              </button>
              <span className="version">v{state?.version || 0}</span>
            </div>
            <p className="requirements-intro">
              对话中说清楚的，都会记在这里。
              <br />
              点击一项，可以直接修改。
            </p>
            <div className="progress-label">
              <span>
                {complete === 5 ? "基本需求已明确" : `还差 ${5 - complete} 项`}
              </span>
              <b>
                {complete}
                <small> / 5</small>
              </b>
            </div>
            <div className="progress-track">
              {requiredFields.map((field, i) => (
                <span
                  key={field}
                  className={
                    required.find((r) => r.field === field)?.status === "已明确"
                      ? "filled"
                      : ""
                  }
                />
              ))}
            </div>
            <div className="requirements-scroll">
              <div className="requirements-list">
                {required.map((row) => (
                  <RequirementRow
                    key={row.field}
                    row={row}
                    busy={busy}
                    onEdit={setEditing}
                  />
                ))}
              </div>
              <div className="optional-heading">
                <h3>其他偏好与限制</h3>
                <button
                  className="icon-button"
                  aria-expanded={extrasOpen}
                  aria-label={extrasOpen ? "收起可选条件" : "添加可选条件"}
                  onClick={() => setExtrasOpen(!extrasOpen)}
                >
                  {extrasOpen ? <X size={15} /> : <Plus size={16} />}
                </button>
              </div>
              {(extrasOpen ? optional : specified)
                .filter(
                  (row) =>
                    Object.hasOwn(state?.fields || {}, row.field) ||
                    row.field === "end",
                )
                .map((row) => (
                  <button
                    className={`optional-row ${row.status === "有歧义" || row.status === "不符合规则" ? "warning-text" : ""}`}
                    key={row.field}
                    disabled={busy}
                    onClick={() => setEditing(row)}
                  >
                    <span>{row.label}</span>
                    <b>{row.value == null ? "未设置" : show(row.value)}</b>
                    <Pencil size={11} />
                  </button>
                ))}
              {!specified.length && !extrasOpen && (
                <div className="no-preferences">
                  <Plug size={14} />
                  <span>
                    插座、位置、通勤…
                    <br />
                    你需要时再补充。
                  </span>
                </div>
              )}
              {errors
                .filter(
                  (row) =>
                    !Object.hasOwn(state?.fields || {}, row.field) &&
                    !requiredFields.includes(row.field),
                )
                .map((row) => (
                  <p className="unresolved-issue" key={row.field}>
                    <CircleAlert size={14} />
                    {row.reason}
                  </p>
                ))}
            </div>
            <div className="requirements-note">
              <Info size={14} />
              <p>
                勾选表示需求明确，
                <br />
                是否有空位仍需查看候选结果。
              </p>
            </div>
            <div className="route-switch">
              <span>技术路线</span>
              {direct ? (
                <b>{route === "sdk" ? "OpenAI Agents SDK" : "LangChain"}</b>
              ) : (
                <Tabs.Root
                  value={route}
                  onValueChange={(value) => {
                    if (!busy && value) {
                      setRoute(value);
                      setMessage("");
                    }
                  }}
                >
                  <Tabs.List aria-label="切换技术路线">
                    <Tabs.Tab value="sdk" disabled={busy}>
                      OpenAI SDK
                    </Tabs.Tab>
                    <Tabs.Tab value="langchain" disabled={busy}>
                      LangChain
                    </Tabs.Tab>
                  </Tabs.List>
                </Tabs.Root>
              )}
              <small>共享课表 · 对话各自保留</small>
            </div>
          </aside>
        </div>
      </div>
      {editing && (
        <FieldEditor
          key={editing.field}
          row={editing}
          onClose={() => setEditing(null)}
          onApply={(value) => {
            const field = editing.field;
            setEditing(null);
            operate("edit", { field, value, request_id: uuid() });
          }}
        />
      )}
    </div>
  );
}

class PageBoundary extends React.Component {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (this.state.failed)
      return (
        <div className="page-failure">
          <CircleAlert size={30} />
          <h1>页面暂时未能显示</h1>
          <p>对话与预约保存在服务端。请重新加载，核对当前状态。</p>
          <button className="button primary" onClick={() => location.reload()}>
            重新加载页面
          </button>
        </div>
      );
    return this.props.children;
  }
}
createRoot(document.getElementById("root")).render(
  <PageBoundary>
    <App />
  </PageBoundary>,
);
