import { Fragment, useEffect, useState } from "react";
import { api, dtRu, LC_RU, pct, post, rub, TYPE_RU } from "../lib/api";
import type { LifecycleResponse, RecheckResponse } from "../types/api";
import { Badge, Btn, Card, Kpi, Note, useErr } from "../components/ui";

const TONE: Record<string, "sky" | "red" | "green" | "amber" | "slate"> = { unconfirmed: "slate", notified: "sky", claim: "red", resolved_on_time: "green", resolved_overdue: "amber" };

export default function Lifecycle() {
  const [d, setD] = useState<LifecycleResponse | null>(null);
  const [last, setLast] = useState<RecheckResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const onErr = useErr();
  const load = () => api<LifecycleResponse>("/lifecycle").then(setD);
  useEffect(() => { post("/lifecycle/start").then(load).catch(onErr); }, []);

  const step = async (body: Record<string, unknown>) => {
    setBusy(true);
    try { setLast(await post<RecheckResponse>("/incidents/recheck", body)); await load(); } catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const [open, setOpen] = useState<number | null>(null);
  const reset = async () => { setBusy(true); await post("/lifecycle/reset"); await post("/lifecycle/start"); setLast(null); await load(); setBusy(false); };
  const observe = async (id: number, observation: "lit" | "dark" | null) => { await post(`/incidents/${id}/observation`, { observation }); await load(); };

  if (!d) return <div className="text-slate-400">Загрузка…</div>;
  const s = d.stats;
  const items = d.items.filter((i) => !filter || i.lifecycle_status === filter);
  return (
    <div className="space-y-5">
      <Card>
        <div className="flex flex-wrap items-center gap-3">
          <div>
            <div className="text-xs text-slate-400">Демо-часы системы</div>
            <div className="num text-2xl font-bold">{dtRu(s.sim_now)} <span className="text-base">{s.is_night ? "🌙 освещение включено" : "☀️ день — подрядчик ремонтирует, проверка вечером"}</span></div>
            <div className="mt-1 text-xs text-slate-400">Следующая повторная проверка: <b className="text-slate-200">{dtRu(s.next_check_at)}</b> · интервал {s.recheck_hours} ч (из правил ТЗ, меняется по требованию заказчика)</div>
          </div>
          <div className="ml-auto flex flex-wrap gap-2">
            <Btn onClick={() => step({ until_next: true })} disabled={busy}>▶ Следующая проверка (вечер)</Btn>
            <Btn onClick={() => step({ advance_hours: 24 })} disabled={busy} tone="ghost">+1 сутки</Btn>
            <Btn onClick={() => step({ advance_hours: 72 })} disabled={busy} tone="ghost">+3 суток</Btn>
            <Btn onClick={reset} disabled={busy} tone="danger">Сброс</Btn>
          </div>
        </div>
        {last && (
          <div className="mt-3 text-sm text-slate-300">
            Последний шаг: проверено <b>{last.checked}</b>, всё ещё темно <b>{last.still_dark}</b>, устранено <b className="text-emerald-400">{last.resolved}</b>,
            новых претензий <b className="text-red-400">{last.new_claims}</b>, <b className="text-amber-300">подавлено повторных уведомлений: {last.duplicates_suppressed}</b>
          </div>
        )}
      </Card>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label="Подтверждено и на контроле" value={s.incidents_on_control} hint={`исключено засветов фар: ${s.glare_frames_excluded}${s.unconfirmed ? ` · не подтверждено ${s.unconfirmed}` : ""}`} />
        <Kpi label="Среднее время устранения" value={s.mttr_hours != null ? `${s.mttr_hours} ч` : "—"} tone="sky" />
        <Kpi label="Устранено в срок" value={pct(s.on_time_share)} tone="green" hint={`${s.resolved_on_time} в срок / ${s.resolved_overdue} с просрочкой`} />
        <Kpi label="Активные претензии" value={s.active_claims} tone="red" hint={`${s.stale_claims ? `🔥 давно висят: ${s.stale_claims} · ` : ""}${rub(s.claims_underpayment_rub)} + пени ${rub(s.claims_penalty_rub, 2)}`} />
        <Kpi label="Уведомлений / подавлено дублей" value={`${s.notifications_sent.notify ?? 0} / ${s.duplicates_suppressed}`} tone="amber" hint={`горит ${pct(s.burning_share_observed, 1)} при норме ТЗ ${pct(s.burning_norm)}`} />
      </div>
      <Note>
        <b>1. Обнаружили</b> → <b>2. Подтвердили серией кадров</b> (3 выборки × 5 кадров через 15 с; кадры с засветом фар и вспышками исключаются) →
        <b> 3. Одно уведомление</b> оператору «Безопасного города» и подрядчику → <b>4. Повторная проверка следующим вечером</b>: лампу меняют днём,
        потому что для замены обесточивают всю линию, и результат виден только при следующем включении. Пока темно — повтор не отправляется («подавлено дублей»).
        Истёк срок по ТЗ — одна претензия; давно висящие претензии поднимаются наверх и подсвечиваются красным.
        Подтверждение — по <b>реальным</b> кадрам серии камеры; время ремонта в пилоте <b>моделируется</b> (архив — разовый снимок). «Горит/Темно» — ручная проверка оператора.
      </Note>
      <div className="flex flex-wrap gap-2">
        {[["", "Все"], ["unconfirmed", "Не подтверждено"], ["notified", "Таймер идёт"], ["claim", "Претензии"], ["resolved_on_time", "В срок"], ["resolved_overdue", "С просрочкой"]].map(([v, l]) => (
          <button key={v} onClick={() => setFilter(v)} className={`rounded-lg px-3 py-1 text-sm ${filter === v ? "bg-slate-200 text-slate-900" : "bg-slate-800"}`}>{l}</button>
        ))}
      </div>
      <div className="overflow-x-auto rounded-xl border border-slate-800">
        <table className="w-full text-sm">
          <thead className="bg-slate-900 text-left text-xs text-slate-400">
            <tr>{["Камера / адрес", "Подтверждение", "Категория ТЗ", "Уведомлён", "Срок", "Проверок", "Статус", "Просрочка", "Удержание", "Оператор"].map((h) => <th key={h} className="px-3 py-2">{h}</th>)}</tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <Fragment key={i.incident_id}>
              <tr className={`border-t border-slate-800 ${i.is_stale ? "bg-red-950/60 font-semibold text-red-200 hover:bg-red-950/80" : "hover:bg-slate-900/60"}`}>
                <td className="px-3 py-2"><div className="font-medium">{i.is_stale && "🔥 "}{i.camera_id}</div><div className="text-xs text-slate-500">{i.site_display_name} · {TYPE_RU[i.incident_type]}</div></td>
                <td className="px-3 py-2 text-xs">
                  <button onClick={() => setOpen(open === i.incident_id ? null : i.incident_id)} className="text-left hover:underline">
                    {i.confirmation?.status === "confirmed" ? "✅" : "⏳"} {i.confirmation?.valid}/{i.confirmation?.total} кадров
                    {i.confirmation?.glare ? <span className="ml-1 text-amber-300">· фары/засвет: {i.confirmation.glare}</span> : null}
                  </button>
                </td>
                <td className="px-3 py-2 text-xs">{i.tz_category} <span className="text-slate-500">({i.deadline_hours} ч)</span></td>
                <td className="num px-3 py-2 text-xs">{dtRu(i.notified_at)}</td>
                <td className="num px-3 py-2 text-xs">{dtRu(i.deadline_at)}</td>
                <td className="num px-3 py-2 text-center">{i.rechecks_count}{i.next_check_at && <div className="text-[10px] font-normal text-slate-500">след. {dtRu(i.next_check_at)}</div>}</td>
                <td className="px-3 py-2"><Badge tone={TONE[i.lifecycle_status]}>{LC_RU[i.lifecycle_status]}</Badge>{i.resolved_at && <div className="num mt-1 text-[11px] text-slate-500">{dtRu(i.resolved_at)} · {i.reaction_hours} ч</div>}</td>
                <td className={`num px-3 py-2 text-center ${i.is_stale ? "text-lg font-extrabold text-red-400" : ""}`}>{i.overdue_days ? `${i.overdue_days} сут.` : "—"}</td>
                <td className="num px-3 py-2 text-right">{i.underpayment_rub ? rub(i.underpayment_rub) : "—"}</td>
                <td className="px-3 py-2">
                  {["notified", "claim"].includes(i.lifecycle_status) && (
                    <div className="flex gap-1">
                      <button title="Камера видит: горит" onClick={() => observe(i.incident_id, "lit")} className="rounded bg-emerald-600/30 px-2 py-0.5 text-xs hover:bg-emerald-600/50">Горит</button>
                      <button title="Камера видит: темно" onClick={() => observe(i.incident_id, "dark")} className="rounded bg-slate-700 px-2 py-0.5 text-xs hover:bg-slate-600">Темно</button>
                    </div>
                  )}
                </td>
              </tr>
              {open === i.incident_id && (
                <tr className="bg-slate-950"><td colSpan={10} className="px-4 py-3 text-xs">
                  <div className="mb-2 text-slate-300">{i.confirmation.note} · план в бою: {i.confirmation.plan} · источник: {i.confirmation.source}</div>
                  <div className="flex flex-wrap gap-2">
                    {i.confirmation.frames.map((f, k) => (
                      <div key={f.frame_id} className={`rounded border px-2 py-1 ${f.excluded ? "border-amber-500/50 bg-amber-500/10 text-amber-200" : "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"}`}>
                        кадр {k + 1}: яркость {f.y_mean}, пик {f.y_p995} {f.excluded ? `— исключён: ${f.reason}` : "— чистый"}
                      </div>
                    ))}
                  </div>
                </td></tr>
              )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      <Card title="Журнал перепроверок">
        <div className="max-h-56 overflow-y-auto text-xs">
          {d.recheck_log.map((r) => (
            <div key={r.id} className="num flex gap-3 border-b border-slate-800 py-1 text-slate-400">
              <span className="w-28 text-slate-300">{dtRu(r.sim_time)}</span>
              {r.checked ? <span>вечерняя проверка: проверено {r.checked} · темно {r.still_dark} · устранено {r.resolved} · претензий {r.new_claims} · подавлено дублей {r.duplicates_suppressed}</span> : <span>день — проверка не выполняется</span>}
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
