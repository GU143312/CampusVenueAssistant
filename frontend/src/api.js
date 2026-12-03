export const uuid = () => crypto.randomUUID();
export function identityFor(route) {
  const key = `campus-hybrid-v1-${route}`;
  let value;
  try {
    value = JSON.parse(localStorage.getItem(key));
  } catch {
    /* invalid local cache */
  }
  if (!value?.session_id || !value?.user_id)
    value = { session_id: uuid(), user_id: uuid() };
  localStorage.setItem(key, JSON.stringify(value));
  return value;
}
export function newIdentity(route, previous) {
  const value = { ...previous, session_id: uuid() };
  localStorage.setItem(`campus-hybrid-v1-${route}`, JSON.stringify(value));
  return value;
}
export async function request(route, endpoint, payload) {
  const base = ["7860", "8000"].includes(location.port)
    ? ""
    : `http://127.0.0.1:${route === "sdk" ? "7860" : "8000"}`;
  const response = await fetch(
    `${base}/api/hybrid/${endpoint}`,
    payload
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }
      : {},
  );
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "输入格式未通过校验，请检查后再试。",
    );
  return data;
}
export const names = {
  study: "自习",
  discussion: "小组讨论",
  CN: "国标",
  HK: "英标 / 港式",
  any: "不限类型",
  required: "必须满足",
  preferred: "优先满足",
  net: "净使用时长",
  window: "包含转场的时间窗",
  projector: "投影",
  whiteboard: "白板",
};
export const show = (value) =>
  value == null
    ? "未设置"
    : typeof value === "boolean"
      ? value
        ? "是"
        : "否"
      : Array.isArray(value)
        ? value.map(show).join("、") || "无要求"
        : names[value] || String(value);
export const clock = (value) => value?.slice(11, 16) || "";
export const stamp = (value) => value?.replace("T", " ").slice(0, 16) || "";
export const dateLabel = (value) =>
  value ? value.slice(5).replace("-", "月") + "日" : "待确定";
export const choiceSets = {
  purpose: ["study", "discussion"],
  building: ["B", "C", "O", "N"],
  preferred_building: ["B", "C", "O", "N"],
  socket_type: ["CN", "HK", "any"],
  socket_mode: ["required", "preferred"],
  duration_mode: ["net", "window"],
  flexible: [false, true],
  lift_only: [false, true],
  travel_priority: [false, true],
  allow_split: [false, true],
  equipment: [[], ["projector"], ["whiteboard"], ["projector", "whiteboard"]],
};
