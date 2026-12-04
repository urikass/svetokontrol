export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api/v1${path}`, init);
  if (!r.ok) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail ?? msg; } catch { /* ignore */ }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

export const rub = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${v.toLocaleString("ru-RU", { maximumFractionDigits: digits, minimumFractionDigits: digits })} ₽`;

export const pct = (v: number | null | undefined, digits = 0) =>
  v == null ? "—" : `${(v * 100).toLocaleString("ru-RU", { maximumFractionDigits: digits })}%`;

export const dtRu = (s: string | null | undefined) => {
  if (!s) return "—";
  const d = new Date(s.length <= 19 ? s : s.slice(0, 19));
  return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
};

export const TYPE_RU: Record<string, string> = {
  lamp_outage: "Подозрение на отказ",
  line_outage: "Отказ линии",
  daytime_burning: "Горение днём",
  chronic_dark: "Тёмный тротуар",
  camera_fault: "Сбой камеры",
};

export const LC_RU: Record<string, string> = {
  unconfirmed: "Не подтверждено",
  notified: "Таймер идёт",
  claim: "Претензия",
  resolved_on_time: "Решён в срок",
  resolved_overdue: "Решён с просрочкой",
};
