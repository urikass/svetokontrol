import { useEffect, useRef, useState } from "react";
import { api, post } from "../lib/api";
import type { TzParseResponse, TzRules, TzStateResponse } from "../types/api";
import { Badge, Btn, Card, Note, useErr } from "../components/ui";

export default function Tz() {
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
      const r = await fetch("/api/v1/tz/parse", { method: "POST", body: fd });
      if (!r.ok) throw new Error((await r.json()).detail);
      setRes(await r.json()); await load();
    } catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const sample = async () => { const b = await (await fetch("/api/v1/tz/sample")).blob(); upload(b, "demo_tz_fragment.txt"); };
  const apply = async (id: number) => {
    const r = await post<{ retimed_incidents: number }>("/tz/apply", { profile_id: id });
    setMsg(`ТЗ применено: пересчитаны сроки ${r.retimed_incidents} инцидентов на контроле.`); await load();
  };
  const saveManual = async (rules: TzRules) => {
    try {
      const r = await post<{ retimed_incidents: number }>("/tz/manual", { rules });
      setMsg(`Параметры сохранены вручную и применены: пересчитано ${r.retimed_incidents} инцидентов.`); await load();
    } catch (e) { onErr(e); }
  };
  const reset = async () => { await post("/tz/reset"); setMsg("Возврат к ориентирам по умолчанию."); setRes(null); await load(); };

  return (
    <div className="space-y-5">
      {st && <ManualForm key={st.active_profile_id ?? 0} initial={st.rules} onSave={saveManual} />}

      <Card title="Или: загрузка файла ТЗ (необязательно)" right={<Badge tone={st?.gigachat_available ? "green" : "slate"}>{st?.gigachat_available ? "Разбор: GigaChat API" : "Разбор: локальные правила (GigaChat — нет ключа)"}</Badge>}>
        <p className="mb-3 text-sm text-slate-300">Опция для тех, кто не хочет заполнять руками: система читает ТЗ (.docx/.txt) и извлекает: норматив горения, сроки устранения по категориям улиц, срок для полного погасания линии, порядок пеней. Каждый параметр подтверждается цитатой из документа. Сроки сразу применяются к таймерам инцидентов.</p>
        <div className="flex flex-wrap gap-2">
          <input ref={file} type="file" accept=".docx,.txt" className="hidden" onChange={(e) => e.target.files?.[0] && upload(e.target.files[0], e.target.files[0].name)} />
          <Btn onClick={() => file.current?.click()} disabled={busy}>{busy ? "Разбираю…" : "Загрузить ТЗ (.docx / .txt)"}</Btn>
          <Btn tone="ghost" onClick={sample} disabled={busy}>Демо-фрагмент ТЗ</Btn>
          <Btn tone="ghost" onClick={reset}>Сбросить к умолчанию</Btn>
        </div>
        {msg && <div className="mt-3 text-sm text-emerald-300">{msg}</div>}
      </Card>

      {res && (
        <Card title={`Результат разбора · ${res.parser === "gigachat" ? "GigaChat" : "локальный парсер"} · ${res.chars.toLocaleString("ru-RU")} символов`}
          right={<Btn onClick={() => apply(res.profile_id)}>Применить к инцидентам</Btn>}>
          {res.error && <Note>{res.error} — использован локальный парсер.</Note>}
          <div className="mt-2 grid gap-4 md:grid-cols-2">
            <RulesView r={res.effective_rules} found={res.found_fields} />
            <div>
              <div className="mb-2 text-xs uppercase text-slate-400">Цитаты-основания</div>
              <ul className="space-y-2 text-xs">{res.quotes.map((q, i) => <li key={i} className="rounded border-l-2 border-amber-400 bg-slate-950 px-2 py-1 text-slate-300">«{q}»</li>)}</ul>
              {res.missing_fields.length > 0 && <div className="mt-3 text-xs text-amber-300">Не найдено в тексте (взято по умолчанию): {res.missing_fields.join(", ")}</div>}
            </div>
          </div>
        </Card>
      )}

      {st && (
        <Card title={st.active_profile_id ? `Действующие правила · профиль #${st.active_profile_id}` : "Действующие правила · ориентиры по умолчанию"}>
          {!st.active_profile_id && <Note>Ориентиры по умолчанию — типовые значения, а не ТЗ Калининграда. Загрузите реальное ТЗ контракта с zakupki.gov.ru.</Note>}
          <div className="mt-3"><RulesView r={st.rules} /></div>
          {st.profiles.length > 0 && (
            <div className="mt-4 text-xs">
              <div className="mb-1 uppercase text-slate-400">История загрузок</div>
              {st.profiles.map((p) => (
                <div key={p.id} className="flex items-center gap-2 border-b border-slate-800 py-1">
                  <span>#{p.id} {p.name}</span><Badge>{p.parser}</Badge>{p.is_active ? <Badge tone="green">активен</Badge> : <button className="text-sky-300 hover:underline" onClick={() => apply(p.id)}>применить</button>}
                  <span className="ml-auto text-slate-500">{p.created_at}</span>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
    </div>
  );
}

function RulesView({ r, found }: { r: TzRules; found?: string[] }) {
  const mark = (k: string) => (found ? (found.includes(k) ? "text-emerald-300" : "text-slate-500") : "");
  return (
    <div className="space-y-2 text-sm">
      <div className={mark("burning_norm")}>Норматив горения: <b>не менее {(r.burning_norm * 100).toFixed(0)}%</b></div>
      <div className={mark("recheck_hours")}>Повторная проверка инцидента: <b>через {r.recheck_hours} ч</b></div>
      <div className={mark("line_outage_hours")}>Полное погасание линии: <b>{r.line_outage_hours} ч</b></div>
      <div className={mark("penalty_divisor")}>Пеня: <b>1/{r.penalty_divisor} ключевой ставки</b> ({(r.key_rate * 100).toFixed(1)}%)</div>
      <table className={`w-full text-xs ${mark("deadlines")}`}>
        <thead className="text-slate-400"><tr><th className="text-left">Категория</th><th>Срок</th><th className="text-left">Классы</th></tr></thead>
        <tbody>{r.deadlines.map((d, i) => <tr key={i} className="border-t border-slate-800"><td className="py-1">{d.category}</td><td className="num text-center font-semibold">{d.hours} ч</td><td>{d.applies_to.join(", ")}</td></tr>)}</tbody>
      </table>
    </div>
  );
}

const CLASSES = ["ROAD", "P1", "P2", "P3", "P4", "P5", "P6", "ARCH"];

function ManualForm({ initial, onSave }: { initial: TzRules; onSave: (r: TzRules) => void }) {
  const [r, setR] = useState<TzRules>(() => JSON.parse(JSON.stringify(initial)));
  const set = (k: keyof TzRules, v: unknown) => setR({ ...r, [k]: v });
  const setDl = (i: number, k: string, v: unknown) => set("deadlines", r.deadlines.map((d, j) => (j === i ? { ...d, [k]: v } : d)));
  const inp = "w-24 rounded bg-slate-800 px-2 py-1 text-right num";
  return (
    <Card title="Параметры контракта — ручной ввод (заполняется раз в год)" right={<Btn onClick={() => onSave(r)}>Сохранить и применить</Btn>}>
      <p className="mb-3 text-xs text-slate-400">ТЗ перезаключается примерно раз в год и меняется мало, поэтому достаточно один раз заполнить поля. ИИ-разбор файла ниже — дополнительная опция. Все поля необязательны: пустое поле берётся из значений по умолчанию.</p>
      <div className="grid gap-3 text-sm md:grid-cols-3">
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Повторная проверка инцидента, ч<div className="text-[11px] text-slate-500">рекомендуем 24 — следующим вечером</div></span>
          <input type="number" min={1} step={1} value={r.recheck_hours} onChange={(e) => set("recheck_hours", +e.target.value)} className={inp} />
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Норматив горения, %</span>
          <input type="number" min={50} max={100} step={0.5} value={+(r.burning_norm * 100).toFixed(1)} onChange={(e) => set("burning_norm", +e.target.value / 100)} className={inp} />
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Полное погасание линии, ч</span>
          <input type="number" min={1} value={r.line_outage_hours} onChange={(e) => set("line_outage_hours", +e.target.value)} className={inp} />
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Пеня: 1 / N ключевой ставки</span>
          <input type="number" min={1} value={r.penalty_divisor} onChange={(e) => set("penalty_divisor", +e.target.value)} className={inp} />
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Ключевая ставка ЦБ, %</span>
          <input type="number" min={1} max={40} step={0.25} value={+(r.key_rate * 100).toFixed(2)} onChange={(e) => set("key_rate", +e.target.value / 100)} className={inp} />
        </label>
        <label className="flex items-center justify-between gap-2 rounded-lg bg-slate-950 px-3 py-2">
          <span>Цена контракта, млн ₽</span>
          <input type="number" min={0} step={1} value={r.contract_price_rub ? +(r.contract_price_rub / 1e6).toFixed(1) : ""} onChange={(e) => set("contract_price_rub", e.target.value ? +e.target.value * 1e6 : null)} className={inp} />
        </label>
      </div>
      <div className="mt-4 text-xs uppercase text-slate-400">Сроки устранения по категориям</div>
      <table className="mt-1 w-full text-sm">
        <tbody>
          {r.deadlines.map((d, i) => (
            <tr key={i} className="border-t border-slate-800">
              <td className="py-1 pr-2"><input value={d.category} onChange={(e) => setDl(i, "category", e.target.value)} className="w-full rounded bg-slate-800 px-2 py-1" /></td>
              <td className="w-28"><input type="number" min={1} value={d.hours} onChange={(e) => setDl(i, "hours", +e.target.value)} className={inp} /> ч</td>
              <td className="text-xs">
                {CLASSES.map((c) => (
                  <label key={c} className="mr-2 inline-flex items-center gap-1">
                    <input type="checkbox" checked={d.applies_to.includes(c)} onChange={(e) => setDl(i, "applies_to", e.target.checked ? [...d.applies_to, c] : d.applies_to.filter((x) => x !== c))} />{c}
                  </label>
                ))}
              </td>
              <td><button className="px-2 text-slate-500 hover:text-red-400" onClick={() => set("deadlines", r.deadlines.filter((_, j) => j !== i))}>×</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="mt-2 text-xs text-sky-300 hover:underline" onClick={() => set("deadlines", [...r.deadlines, { category: "Новая категория", hours: 24, applies_to: [] }])}>+ добавить категорию</button>
    </Card>
  );
}
