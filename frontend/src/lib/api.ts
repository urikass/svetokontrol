// Обёртка над API: токен авторизации (Bearer) добавляется ко всем запросам.
const TOKEN_KEY = "sk-token";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t: string | null) => (t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY));

/** Событие «сессия истекла»: App показывает экран входа. */
export const AUTH_EXPIRED = "sk-auth-expired";

function authHeaders(extra?: HeadersInit): Headers {
  const h = new Headers(extra);
  const t = getToken();
  if (t) h.set("Authorization", `Bearer ${t}`);
  return h;
}

export async function apiRaw(path: string, init: RequestInit = {}): Promise<Response> {
  const r = await fetch(`/api/v1${path}`, { ...init, headers: authHeaders(init.headers) });
  if (r.status === 401 && !path.startsWith("/auth/login")) window.dispatchEvent(new Event(AUTH_EXPIRED));
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail ?? msg; } catch { /* ignore */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return r;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return (await apiRaw(path, init)).json() as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export const put = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });

export const postForm = <T,>(path: string, fd: FormData) => api<T>(path, { method: "POST", body: fd });

/** Скачивание файла с Bearer-токеном (обычная ссылка <a href> заголовок не передаёт). */
export async function download(url: string, fallbackName: string) {
  const path = url.replace(/^\/api\/v1/, "");
  const r = await apiRaw(path);
  const cd = r.headers.get("Content-Disposition") ?? "";
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(cd);
  const name = m ? decodeURIComponent(m[1]) : fallbackName;
  const blob = await r.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

/** URL картинки с токеном в query (для <img>, которому нельзя передать заголовок). */
export const img = (url: string | null | undefined) => {
  if (!url) return undefined;
  const t = getToken();
  return t ? `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(t)}` : url;
};

export const rub = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${v.toLocaleString("ru-RU", { maximumFractionDigits: digits, minimumFractionDigits: digits })} ₽`;

export const pct = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${(v * 100).toLocaleString("ru-RU", { maximumFractionDigits: digits })}%`;

export const dtRu = (s: string | null | undefined) => {
  if (!s) return "—";
  const d = new Date(s.length <= 19 ? s : s.slice(0, 19));
  return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
};

export function fmtSec(sec: number | null | undefined): string {
  if (sec == null) return "—";
  const s = Math.max(0, sec);
  if (s < 60) return `${s.toFixed(1).replace(".", ",")} с`;
  if (s < 3600) return `${Math.floor(s / 60)} мин ${Math.floor(s % 60)} с`;
  if (s < 86400 * 2) return `${(s / 3600).toFixed(1).replace(".", ",")} ч`;
  return `${(s / 86400).toFixed(1).replace(".", ",")} сут.`;
}

/** Просрочка в часах и сутках: «26 ч (1 сут.)». */
export function fmtOverdue(days: number | null | undefined, hours?: number | null): string {
  const h = hours ?? (days ? days * 24 : 0);
  if (!h && !days) return "—";
  return `${Math.round(h)} ч (${days ?? Math.floor(h / 24)} сут.)`;
}

export const TYPE_RU: Record<string, string> = {
  lamp_outage: "Подозрение на отказ",
  line_outage: "Отказ линии",
  daytime_burning: "Горение днём",
  chronic_dark: "Тёмный тротуар",
  camera_fault: "ТО камеры (АПК «БГ»)",
};

export const SEVERITY_RU: Record<string, string> = { critical: "Критично", high: "Высокий", medium: "Средний", low: "Низкий" };

/** Статусы работ — те же формулировки, что в отчёте для МКУ «КСЗ». */
export const LC_RU: Record<string, string> = {
  unconfirmed: "Не подтверждено",
  notified: "В работе (срок идёт)",
  claim: "Просрочено (на комиссию)",
  resolved_on_time: "Выполнено в срок",
  resolved_overdue: "Выполнено с просрочкой",
  ok: "Норма",
};

export const LC_TONE: Record<string, "neutral" | "info" | "bad" | "ok" | "warn"> = {
  unconfirmed: "neutral",
  notified: "info",
  claim: "bad",
  resolved_on_time: "ok",
  resolved_overdue: "warn",
  ok: "ok",
};

/** Категории объектов по-русски вместо кодов ГОСТ P1–P6 на рабочих экранах. */
export const CATEGORY_GROUPS: { label: string; codes: string[]; value: string }[] = [
  { label: "Магистрали и площади", codes: ["ROAD", "P1", "P2"], value: "P2" },
  { label: "Улицы и тротуары", codes: ["P3", "P4"], value: "P4" },
  { label: "Парки и скверы", codes: ["P5", "P6"], value: "P5" },
];
export const categoryRu = (code: string | null | undefined) =>
  CATEGORY_GROUPS.find((g) => g.codes.includes(String(code ?? "").toUpperCase()))?.label ?? (code === "ARCH" ? "Архитектурная подсветка" : "—");
