import React, { useState } from "react";
import { Dialog } from "@base-ui/react/dialog";
import {
  Check,
  X,
  Pencil,
  Circle,
  CircleAlert,
  ChevronDown,
  ArrowRight,
  Building2,
  Clock3,
  Plug,
  Footprints,
  Users,
  CalendarDays,
  MapPin,
  ShieldCheck,
} from "lucide-react";
import { choiceSets, show, stamp, clock, dateLabel } from "./api";

export function Badge({ children, tone = "", ...rest }) {
  return (
    <span className={`badge ${tone}`} {...rest}>
      {children}
    </span>
  );
}
export function Mark() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <span />
      <span />
      <span />
      <span />
    </span>
  );
}

export function FieldEditor({ row, onClose, onApply }) {
  const options = choiceSets[row.field];
  const [value, setValue] = useState(
    options ? JSON.stringify(row.value ?? options[0]) : String(row.value ?? ""),
  );
  const type =
    row.field === "date"
      ? "date"
      : ["start", "end", "departure", "arrival"].includes(row.field)
        ? "time"
        : ["duration", "people", "socket_min", "travel_max"].includes(row.field)
          ? "number"
          : "text";
  const submit = (event) => {
    event.preventDefault();
    onApply(
      options
        ? value
        : JSON.stringify(
            type === "number" ? (value === "" ? null : Number(value)) : value,
          ),
    );
  };
  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Backdrop className="dialog-backdrop" />
        <Dialog.Popup className="dialog-popup">
          <div className="dialog-heading">
            <div>
              <span className="overline">更新需求</span>
              <Dialog.Title>{row.label}</Dialog.Title>
            </div>
            <Dialog.Close className="icon-button" aria-label="关闭编辑">
              <X size={18} />
            </Dialog.Close>
          </div>
          <Dialog.Description className="muted">
            修改将同步到对话，并重新核验方案。原来的确认操作会失效。
          </Dialog.Description>
          <form onSubmit={submit}>
            <label className="input-label" htmlFor="field-edit">
              {row.label}
            </label>
            {options ? (
              <select
                id="field-edit"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              >
                {options.map((option) => (
                  <option
                    key={JSON.stringify(option)}
                    value={JSON.stringify(option)}
                  >
                    {show(option)}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id="field-edit"
                type={type}
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            )}
            <div className="dialog-actions">
              <button
                type="button"
                className="text-button"
                onClick={() => onApply("null")}
              >
                清除此项
              </button>
              <div>
                <Dialog.Close className="button secondary">返回</Dialog.Close>
                <button className="button primary" type="submit">
                  应用修改 <ArrowRight size={15} />
                </button>
              </div>
            </div>
          </form>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

const fieldIcons = {
  date: CalendarDays,
  start: Clock3,
  duration: Clock3,
  people: Users,
  purpose: Building2,
};
export function RequirementRow({ row, busy, onEdit }) {
  const Icon = fieldIcons[row.field] || Circle;
  const known = row.status === "已明确",
    warn = ["有歧义", "不符合规则"].includes(row.status);
  return (
    <div className={`requirement ${warn ? "needs-attention" : ""}`}>
      <Icon size={16} className="field-icon" />
      <div className="requirement-content">
        <span className="field-label">{row.label}</span>
        <div className={`field-value ${!known ? "muted-value" : ""}`}>
          {row.value == null
            ? warn
              ? row.status
              : "等你补充"
            : show(row.value)}
          {row.field === "duration" && row.value != null
            ? " 分钟"
            : row.field === "people" && row.value != null
              ? " 人"
              : ""}
        </div>
        {warn && row.reason && <p className="field-reason">{row.reason}</p>}
      </div>
      <button
        disabled={busy}
        className="field-edit"
        title={row.source || "修改" + row.label}
        aria-label={"修改" + row.label}
        onClick={() => onEdit(row)}
      >
        {known ? (
          <Check size={15} className="known-icon" />
        ) : warn ? (
          <CircleAlert size={15} />
        ) : (
          <Pencil size={13} />
        )}
      </button>
    </div>
  );
}

export function Candidate({ candidate: c, action, fields, busy, onConfirm }) {
  const [expanded, setExpanded] = useState(false);
  const ready = c.bookable && action?.kind === "book";
  return (
    <article className="candidate">
      <div className="candidate-head">
        <span className="room-symbol">
          <Building2 size={21} strokeWidth={1.5} />
        </span>
        <div className="room-title">
          <h3>{c.legs.map((l) => l.room_id).join(" → ")}</h3>
          <p>
            {c.legs.length > 1
              ? "跨教室分段方案"
              : `${c.building} 栋 · ${String(c.room_id).slice(1, 2)} 楼`}
          </p>
        </div>
        <Badge tone={c.bookable ? "success" : "warning"}>
          {c.bookable ? "满足要求" : "需调整"}
        </Badge>
      </div>
      <div className="candidate-time">
        <span>{clock(c.start_at)}</span>
        <span className="time-rule" />
        <span>{clock(c.end_at)}</span>
        <small>{dateLabel(fields.date)}</small>
      </div>
      <div className="candidate-facts">
        <span>
          <Clock3 size={14} />
          净使用 {c.usable_minutes} 分钟
        </span>
        <span>
          <Users size={14} />
          {fields.people} 人 · {show(fields.purpose)}
        </span>
        <span>余位 {c.remaining_seats}</span>
      </div>
      {c.legs.length > 1 && (
        <div className="itinerary">
          {c.legs.map((l, i) => (
            <React.Fragment key={i}>
              <div>
                <i /> <b>{l.room_id}</b>
                <span>
                  {clock(l.start_at)}–{clock(l.end_at)}
                </span>
              </div>
              {c.transfers[i] && (
                <p>
                  <Footprints size={13} /> 通勤约 {c.transfers[i].minutes} 分钟
                  + 整理 {c.transfers[i].packing_minutes} 分钟 + 缓冲{" "}
                  {c.transfers[i].buffer_minutes} 分钟
                </p>
              )}
            </React.Fragment>
          ))}
          <small>
            总历时 {c.elapsed_minutes} 分钟，净使用 {c.usable_minutes} 分钟
          </small>
        </div>
      )}
      {c.approach && (
        <p className="travel-summary">
          <MapPin size={14} />
          {c.approach.origin} · {clock(c.approach.departure)} 出发，约{" "}
          {c.approach.minutes} 分钟，{clock(c.approach.arrival)} 抵达
        </p>
      )}
      <div className="candidate-sockets">
        {c.sockets.map((s, i) => (
          <span key={i}>
            <Plug size={13} />
            {c.legs.length > 1 ? s.room_id + " · " : ""}
            {s.type_label} <em>{s.count_raw}</em>
            <span className="precision">{s.precision}</span>
          </span>
        ))}
      </div>
      {c.problems.map((p) => (
        <p className="warning-text" key={p}>
          {p}
        </p>
      ))}
      <div className="candidate-footer">
        <button
          className="text-button"
          onClick={() => setExpanded(!expanded)}
          aria-expanded={expanded}
        >
          核验详情 <ChevronDown size={13} />
        </button>
        <button
          className="button primary compact"
          disabled={busy || !ready}
          onClick={() =>
            onConfirm({
              action_id: action.action_id,
              version: action.version,
              candidate_id: c.candidate_id,
            })
          }
        >
          {busy
            ? "处理中"
            : ready
              ? "确认预约"
              : c.bookable
                ? "请重新查询"
                : "请先修改需求"}
          <ArrowRight size={14} />
        </button>
      </div>
      {expanded && (
        <div className="candidate-details">
          <p>
            设备要求：{show(fields.equipment)}。
            {fields.allow_split ? "接受最多两间教室。" : "仅接受单间教室。"}
          </p>
          {c.sockets.map((s, i) => (
            <p key={i}>
              {s.room_id}：
              {s.reasons.join("；") || "现有记录满足所设插座条件。"} {s.notice}
            </p>
          ))}
          {c.approach && (
            <p>
              {c.approach.mode}；
              {c.approach.peak ? "处于高峰时段" : "非高峰时段"}。
              {c.approach.assumptions.join("；")}。通勤为模拟估算。
            </p>
          )}
          <p>提交时再次复核余位；此候选尚未占座。</p>
        </div>
      )}
    </article>
  );
}

export function Information({ state, onApply, busy }) {
  const info = state.information;
  if (!info) return null;
  return (
    <section className="information-result">
      <div className="section-heading">
        <h3>
          {state.kind === "schedule"
            ? `${info.room_id} · 整日课表`
            : state.kind === "travel"
              ? "这段路怎么走"
              : `${info.room_id} · 插座设施`}
        </h3>
        <Badge>{state.kind === "travel" ? "模拟估算" : "公共数据"}</Badge>
      </div>
      {state.kind === "sockets" && (
        <>
          <div className="socket-result">
            <Plug size={28} strokeWidth={1.3} />
            <div>
              <strong>{info.type_label}</strong>
              <p>
                数量记录：{info.count_raw}{" "}
                <Badge tone="quiet">{info.precision}</Badge>
              </p>
            </div>
          </div>
          <p className="fine-print">{info.notice}</p>
        </>
      )}
      {state.kind === "travel" && (
        <>
          <div className="route-result">
            <div>
              <small>{clock(info.departure)} 出发</small>
              <strong>{info.origin}</strong>
            </div>
            <div className="route-duration">
              <Footprints size={17} />
              <b>约 {info.minutes} 分钟</b>
              <span />
            </div>
            <div>
              <small>{clock(info.arrival)} 抵达</small>
              <strong>{info.destination}</strong>
            </div>
          </div>
          <p className="fine-print">
            {info.mode} · {info.peak ? "高峰等待" : "非高峰"}。
            {info.assumptions.join("；")}。
          </p>
        </>
      )}
      {state.kind === "schedule" && (
        <>
          <p className="fine-print">
            {info.date_local} · 开放 {info.opening?.join("—")}
          </p>
          <div className="schedule-list">
            {info.busy?.length ? (
              info.busy.map((event, i) => (
                <div key={i}>
                  <span>
                    {clock(event.start_local)}
                    <br />
                    <small>{clock(event.end_local)}</small>
                  </span>
                  <i />
                  <div>
                    <b>
                      {{
                        Class: "正课",
                        Meeting: "会议",
                        Cleaning: "清洁",
                        Maintenance: "维护",
                        Closed: "停用",
                        "Shared study": "共享自习",
                        study: "自习预约",
                        discussion: "讨论预约",
                      }[event.kind] || event.kind}
                    </b>
                    <small>
                      {event.seats == null
                        ? "整间占用"
                        : `${event.seats} 席占用`}
                    </small>
                  </div>
                </div>
              ))
            ) : (
              <p>当天暂无占用记录。</p>
            )}
          </div>
          <p className="fine-print">{info.notice}</p>
        </>
      )}
      <button className="button secondary" disabled={busy} onClick={onApply}>
        将这些条件用于预约 <ArrowRight size={14} />
      </button>
    </section>
  );
}

export function Bookings({ rows = [], busy, onCancel }) {
  const groups = new Map();
  rows.forEach((row) => {
    if (!groups.has(row.plan_id)) groups.set(row.plan_id, []);
    groups.get(row.plan_id).push(row);
  });
  if (!groups.size)
    return (
      <div className="empty-bookings">
        <CalendarDays size={34} strokeWidth={1} />
        <h3>还没有预约</h3>
        <p>
          和助手聊聊需求，确认后
          <br />
          就会出现在这里。
        </p>
      </div>
    );
  return (
    <div className="booking-list">
      {[...groups].map(([id, legs]) => (
        <article key={id}>
          <div className="section-heading">
            <h3>{legs.map((l) => l.room_id).join(" → ")}</h3>
            <Badge tone="success">已预约</Badge>
          </div>
          {legs.map((l) => (
            <p key={l.booking_id}>
              {dateLabel(l.start_at.slice(0, 10))} · {clock(l.start_at)}–
              {clock(l.end_at)}
              <br />
              <small>
                {l.seats} 人 · {show(l.purpose)}
              </small>
            </p>
          ))}
          <button
            className="text-button danger"
            disabled={busy}
            onClick={() => onCancel(legs[0].booking_id)}
          >
            取消这份预约
          </button>
        </article>
      ))}
    </div>
  );
}

export function CancelPreview({ state, busy, onConfirm }) {
  if (state.kind !== "cancel" || !state.action) return null;
  return (
    <section className="cancel-preview">
      <CircleAlert size={20} />
      <h3>确认取消这份预约？</h3>
      <p>整个方案的所有分段会一起取消。</p>
      {state.cancel_preview.map((row) => (
        <div key={row.booking_id}>
          <b>{row.room_id}</b>
          <span>
            {stamp(row.start_at)}–{clock(row.end_at)}
          </span>
        </div>
      ))}
      <button
        disabled={busy}
        className="button destructive"
        onClick={() =>
          onConfirm({
            action_id: state.action.action_id,
            version: state.action.version,
          })
        }
      >
        确认取消整个方案
      </button>
    </section>
  );
}
