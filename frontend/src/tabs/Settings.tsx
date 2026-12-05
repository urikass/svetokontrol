import { useEffect, useRef, useState } from "react";
import { api, apiRaw, CATEGORY_GROUPS, post, postForm, put } from "../lib/api";
import type { AppSettings, TzParseResponse, TzRules, TzStateResponse } from "../types/api";
import { Badge, Btn, Card, inputCls, Loading, Note, Segmented, Spoiler, useErr } from "../components/ui";

type Unit = "sec" | "min" | "hour" | "day";
const UNIT_SEC: Record<Unit, number> = { sec: 1, min: 60, hour: 3600, day: 86400 };
const UNITS = [["sec", "сек"], ["min", "мин"], ["hour", "ч"], ["day", "сут."]] as const;

function splitSeconds(s: number): [number, Unit] {
  if (s % 86400 === 0) return [s / 86400, "day"];
  if (s % 3600 === 0) return [s / 3600, "hour"];
  if (s % 60 === 0) return [s / 60, "min"];
  return [s, "sec"];
}

export default function Settings({ theme, setTheme }: { theme: "light" | "dark"; setTheme: (t: "light" | "dark") => void }) {
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-fg">Настройки</h1>
        <p className="text-sm text-muted">Задаются один раз при заключении контракта (примерно раз в год) и применяются ко всем проверкам.</p>
      </div>
      <PhotoSettings />
      <TzSettings />
      <Card title="Оформление">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="text-fg2">Тема интерфейса</span>
          <Segmented value={theme} onChange={setTheme} options={[["light", "Светлая"], ["dark", "Тёмная"]] as const} />
          <span className="text-xs text-muted">Для проектора рекомендуется светлая.</span>
        </div>
      </Card>
    </div>
  );
}

/* ---------- 1. Проверка фото: режим, срок, категория объекта ---------- */
function PhotoSettings() {
  const [s, setS] = useState<AppSettings | null>(null);
  const [val, setVal] = useState(10);
  const [unit, setUnit] = useState<Unit>("sec");
  const [saved, setSaved] = useState("");
  const onErr = useErr();
  useEffect(() => {
    api<AppSettings>("/settings").then((r) => { setS(r); const [v, u] = splitSeconds(r.photo_deadline_seconds); setVal(v); setUnit(u); }).catch(onErr);
  }, []);
  if (!s) return <Card title="Проверка фото"><Loading /></Card>;

  const save = async () => {
    try {
      const r = await put<AppSettings>("/settings", { ...s, photo_deadline_seconds: Math.max(1, val * UNIT_SEC[unit]) });
      setS(r); setSaved("Сохранено. Новые проверки фото используют эти параметры.");
      setTimeout(() => setSaved(""), 4000);
    } catch (e) { onErr(e); }
  };
  const groupValue = CATEGORY_GROUPS.find((g) => g.codes.includes(s.default_gost_class))?.value ?? "P4";

  return (
    <Card title="Проверка фото" right={<Btn onClick={save}>Сохранить</Btn>}>
      <div className="grid gap-5 md:grid-cols-3">
        <div>
          <div className="mb-1.5 text-sm font-medium text-fg">Режим анализа</div>
          <Segmented value={s.photo_mode} onChange={(v) => setS({ ...s, photo_mode: v })} options={[["detailed", "Подробный"], ["fast", "Быстрый"]] as const} />
          <p className="mt-1.5 text-xs text-muted">{s.photo_mode === "detailed" ? "Максимальная точность анализа (1–2 с на фото). Можно переключать и на экране проверки." : "Ускоренная оценка яркости (доли секунды). Можно переключать и на экране проверки."}</p>
        </div>
        <div>
          <div className="mb-1.5 text-sm font-medium text-fg">Срок устранения</div>
          <div className="flex gap-2">
            <input type="number" min={1} value={val} onChange={(e) => setVal(Math.max(1, Number(e.target.value) || 1))} className={`${inputCls} num w-24 text-right`} />
            <select value={unit} onChange={(e) => setUnit(e.target.value as Unit)} className={inputCls}>
              {UNITS.map(([u, l]) => <option key={u} value={u}>{l}</option>)}
            </select>
          </div>
          <div className="mt-1.5 flex flex-wrap gap-1">
            {([[10, "sec", "10 с — демо на защите"], [24, "hour", "24 ч"], [2, "day", "2 сут."]] as const).map(([v, u, l]) => (
              <button key={l} onClick={() => { setVal(v); setUnit(u); }} className="rounded-md border border-line px-2 py-0.5 text-xs text-muted hover:bg-subtle hover:text-fg">{l}</button>
            ))}
          </div>
        </div>
        <div>
          <div className="mb-1.5 text-sm font-medium text-fg">Категория объекта</div>
          <label className="flex items-center gap-2 text-sm text-fg2">
            <input type="checkbox" checked={s.auto_gost_by_camera} onChange={(e) => setS({ ...s, auto_gost_by_camera: e.target.checked })} />
            Определять автоматически по камере
          </label>
          <div className="mt-2 text-xs text-muted">По умолчанию (если камера неизвестна):</div>
          <select value={groupValue} onChange={(e) => setS({ ...s, default_gost_class: e.target.value })} className={`${inputCls} mt-1 w-full`}>
            {CATEGORY_GROUPS.map((g) => <option key={g.value} value={g.value}>{g.label}</option>)}
          </select>
        </div>
      </div>
      {saved && <div className="mt-4 text-sm text-ok">{saved}</div>}
    </Card>
  );
}

/* ---------- 2. Параметры контракта (ТЗ) ---------- */
function TzSettings() {
  const [st, setSt] = useState<TzStateResponse | null>(null);
  const [res, setRes] = useState<TzParseResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const onErr = useErr();
  const load = () => api<TzStateResponse>("/tz").then(setSt);
  useEffect(() => { load(); }, []);

  const upload = async (f: File | Blob, name: string) => {
    setBusy(true); setMsg("");
    try {
      const fd = new FormData(); fd.append("file", f, name);
      setRes(await postForm<TzParseResponse>("/tz/parse", fd)); await load();
    } catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const sample = async () => { try { const b = await (await apiRaw("/tz/sample")).blob(); upload(b, "demo_tz_fragment.txt"); } catch (e) { onErr(e); } };
  const apply = async (id: number) => {
    const r = await post<{ retimed_incidents: number }>("/tz/apply", { profile_id: id });
    setMsg(`Параметры применены: пересчитаны сроки ${r.retimed_incidents} инцидентов на контроле.`); await load();
  };
  const saveManual = async (rules: TzRules) => {
    try {
      const r = await post<{ retimed_incidents: number }>("/tz/manual", { rules });
      setMsg(`Сохранено и применено: пересчитаны сроки ${r.retimed_incidents} инцидентов.`); await load();
    } catch (e) { onErr(e); }
  };
  const reset = async () => { await post("/tz/reset"); setMsg("Возврат к типовым значениям."); setRes(null); await load(); };

  if (!st) return <Card title="Параметры контракта (ТЗ)"><Loading /></Card>;
  return (
    <>
      <Card title="Техническое задание контракта (1 раз в год)">
        <p className="mb-3 text-sm text-fg2">Загрузите файл ТЗ (.docx / .txt) — система локально извлечёт норматив горения, сроки устранения и интервал повторной проверки с цитатами из документа.</p>
        <div className="flex flex-wrap gap-2">
          <input ref={file} type="file" accept=".docx,.txt" className="hidden" onChange={(e) => e.target.files?.[0] && upload(e.target.files[0], e.target.files[0].name)} />
          <Btn onClick={() => file.current?.click()} disabled={busy}>{busy ? "Разбираю…" : "Загрузить файл ТЗ"}</Btn>
          <Btn tone="ghost" onClick={sample} disabled={busy}>Пример фрагмента ТЗ</Btn>
          <Btn tone="ghost" onClick={reset}>Вернуть типовые значения</Btn>
        </div>
        {res && (
          <div className="mt-4 rounded-lg border border-line p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="text-sm font-medium text-fg">Найдено в документе ({res.chars.toLocaleString("ru-RU")} символов)</div>
              <Btn size="sm" onClick={() => apply(res.profile_id)}>Применить</Btn>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <RulesView r={res.effective_rules} found={res.found_fields} />
              <div>
                <div className="mb-2 text-xs font-medium text-muted">Цитаты-основания</div>
                <ul className="space-y-2 text-xs">{res.quotes.map((q, i) => <li key={i} className="rounded-md border border-line bg-subtle px-2 py-1.5 text-fg2">«{q}»</li>)}</ul>
                {res.missing_fields.length > 0 && <div className="mt-3 text-xs text-warn">Не найдено в тексте (оставлены типовые): {res.missing_fields.join(", ")}</div>}
              </div>
            </div>
          </div>
        )}
        {st.profiles.length > 0 && (
          <div className="mt-4 text-xs">
            <div className="mb-1 font-medium text-muted">История загруженных ТЗ</div>
            {st.profiles.map((p) => (
              <div key={p.id} className="flex items-center gap-2 border-b border-line py-1.5 text-fg2">
                <span>#{p.id} {p.name}</span>
                <Badge>{p.parser === "manual" ? "вручную" : "из файла"}</Badge>
                {p.is_active ? <Badge tone="ok">действует</Badge> : <button className="text-info hover:underline" onClick={() => apply(p.id)}>применить</button>}
                <span className="ml-auto text-muted">{p.created_at}</span>
              </div>
            ))}
          </div>
        )}
      </Card>
      {msg && <Note tone="ok">{msg}</Note>}

      <ManualForm key={st.active_profile_id ?? 0} initial={st.rules} onSave={saveManual} isDefault={!st.active_profile_id} />
    </>
  );
}

function RulesView({ r, found }: { r: TzRules; found?: string[] }) {
  const mark = (k: string) => (found ? (found.includes(k) ? "text-ok" : "text-muted") : "text-fg2");
  return (
    <div className="space-y-1.5 text-sm">
      <div className={mark("burning_norm")}>Норматив горения: <b>не менее {(r.burning_norm * 100).toFixed(0)}%</b></div>
      <div className={mark("recheck_hours")}>Повторная проверка: <b>через {r.recheck_hours} ч</b></div>
      <div className={mark("line_outage_hours")}>Полное погасание линии: <b>{r.line_outage_hours} ч</b></div>
      <div className={mark("deadlines")}>Сроки устранения: {r.deadlines.map((d) => `${d.category} — ${d.hours} ч`).join("; ")}</div>
    </div>
  );
}

const ARCH = { label: "Архитектурная подсветка", codes: ["ARCH"], value: "ARCH" };
const GROUPS = [...CATEGORY_GROUPS, ARCH];

function ManualForm({ initial, onSave, isDefault }: { initial: TzRules; onSave: (r: TzRules) => void; isDefault: boolean }) {
  const [r, setR] = useState<TzRules>(() => JSON.parse(JSON.stringify(initial)));
  const set = (k: keyof TzRules, v: unknown) => setR({ ...r, [k]: v });
  const setDl = (i: number, k: string, v: unknown) => set("deadlines", r.deadlines.map((d, j) => (j === i ? { ...d, [k]: v } : d)));
  const toggleGroup = (i: number, codes: string[], on: boolean) => {
    const cur = r.deadlines[i].applies_to;
    setDl(i, "applies_to", on ? Array.from(new Set([...cur, ...codes])) : cur.filter((c) => !codes.includes(c)));
  };
  const num = `${inputCls} num w-24 text-right`;
  const field = "flex items-center justify-between gap-3 rounded-lg border border-line px-3 py-2.5";
  return (
    <Card title="Параметры контракта (ТЗ)" right={<Btn onClick={() => onSave(r)}>Сохранить и применить</Btn>}>
      {isDefault && <div className="mb-4"><Note tone="warn">Сейчас действуют типовые значения, а не ТЗ Калининграда. Заполните поля по контракту или загрузите файл ТЗ ниже.</Note></div>}
      <div className="grid gap-3 text-sm md:grid-cols-3">
        <label className={field}>
          <span className="text-fg2">Повторная проверка, ч<span className="block text-xs text-muted">24 — следующим вечером</span></span>
          <input type="number" min={1} step={1} value={r.recheck_hours} onChange={(e) => set("recheck_hours", +e.target.value)} className={num} />
        </label>
        <label className={field}>
          <span className="text-fg2">Норматив горения, %</span>
          <input type="number" min={50} max={100} step={0.5} value={+(r.burning_norm * 100).toFixed(1)} onChange={(e) => set("burning_norm", +e.target.value / 100)} className={num} />
        </label>
        <label className={field}>
          <span className="text-fg2">Полное погасание линии, ч</span>
          <input type="number" min={1} value={r.line_outage_hours} onChange={(e) => set("line_outage_hours", +e.target.value)} className={num} />
        </label>
      </div>
      <div className="mt-4" />
      <Spoiler title="Сроки устранения по категориям объектов (ручная настройка)">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <tbody>
              {r.deadlines.map((d, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-2 pr-3"><input value={d.category} onChange={(e) => setDl(i, "category", e.target.value)} className={`${inputCls} w-full min-w-72`} /></td>
                  <td className="w-36 whitespace-nowrap py-2 pr-3"><input type="number" min={1} value={d.hours} onChange={(e) => setDl(i, "hours", +e.target.value)} className={num} /> <span className="text-muted">ч</span></td>
                  <td className="py-2 text-xs text-fg2">
                    {GROUPS.map((g) => (
                      <label key={g.value} className="mr-3 inline-flex items-center gap-1.5 whitespace-nowrap">
                        <input type="checkbox" checked={g.codes.some((c) => d.applies_to.includes(c))} onChange={(e) => toggleGroup(i, g.codes, e.target.checked)} />{g.label}
                      </label>
                    ))}
                  </td>
                  <td className="w-8"><button aria-label="Удалить" className="px-2 text-lg text-muted hover:text-bad" onClick={() => set("deadlines", r.deadlines.filter((_, j) => j !== i))}>×</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <button className="mt-2 text-[13px] font-medium text-info hover:underline" onClick={() => set("deadlines", [...r.deadlines, { category: "Новая категория", hours: 24, applies_to: [] }])}>+ добавить категорию</button>
      </Spoiler>

      <div className="mt-5" />
      <Spoiler title="Справочные параметры контракта (для оценки экономии)">
        <div className="grid gap-3 text-sm md:grid-cols-3">
          <label className={field}>
            <span className="text-fg2">Цена контракта, млн ₽</span>
            <input type="number" min={0} step={1} value={r.contract_price_rub ? +(r.contract_price_rub / 1e6).toFixed(1) : ""} onChange={(e) => set("contract_price_rub", e.target.value ? +e.target.value * 1e6 : null)} className={num} />
          </label>
          <label className={field}>
            <span className="text-fg2">Ключевая ставка ЦБ, %</span>
            <input type="number" min={1} max={40} step={0.25} value={+(r.key_rate * 100).toFixed(2)} onChange={(e) => set("key_rate", +e.target.value / 100)} className={num} />
          </label>
          <label className={field}>
            <span className="text-fg2">Пеня по контракту: 1 / N ставки</span>
            <input type="number" min={1} value={r.penalty_divisor} onChange={(e) => set("penalty_divisor", +e.target.value)} className={num} />
          </label>
        </div>
        <p className="mt-2 text-xs text-muted">Используются только для справочной оценки возможной экономии. Программа не начисляет штрафы и пени — решение принимает комиссия заказчика.</p>
      </Spoiler>
    </Card>
  );
}
