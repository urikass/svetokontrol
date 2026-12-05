import { Fragment, useEffect, useState } from "react";
import { api, dtRu, fmtOverdue, LC_RU, LC_TONE, pct, post, TYPE_RU } from "../lib/api";
import type { LifecycleResponse, RecheckResponse } from "../types/api";
import { Badge, Btn, Card, Kpi, Loading, Segmented, Spoiler, useErr } from "../components/ui";

const FILTERS = [["", "Все"], ["notified", "В работе"], ["claim", "Просрочено"], ["resolved_on_time", "Выполнено в срок"], ["resolved_overdue", "С просрочкой"], ["unconfirmed", "Не подтверждено"]] as const;
type F = (typeof FILTERS)[number][0];

export default function Lifecycle({ initialStatus = "" }: { initialStatus?: string }) {
  const [d, setD] = useState<LifecycleResponse | null>(null);
  const [last, setLast] = useState<RecheckResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<F>((FILTERS.some(([v]) => v === initialStatus) ? initialStatus : "") as F);
  const [open, setOpen] = useState<number | null>(null);
  const onErr = useErr();
  const load = () => api<LifecycleResponse>("/lifecycle").then(setD);
  useEffect(() => { post("/lifecycle/start").then(load).catch(onErr); }, []);

  const step = async (body: Record<string, unknown>) => {
    setBusy(true);
    try { setLast(await post<RecheckResponse>("/incidents/recheck", body)); await load(); } catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const reset = async () => { setBusy(true); try { await post("/lifecycle/reset"); await post("/lifecycle/start"); setLast(null); await load(); } catch (e) { onErr(e); } finally { setBusy(false); } };
  const observe = async (id: number, observation: "lit" | "dark" | null) => { await post(`/incidents/${id}/observation`, { observation }); await load(); };

  if (!d) return <Loading />;
  const s = d.stats;
  const items = d.items.filter((i) => !filter || i.lifecycle_status === filter);
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg">Контроль сроков</h1>
          <p className="text-sm text-muted">Обнаружили → подтвердили серией кадров → одно уведомление подрядчику → повторная проверка следующим вечером</p>
        </div>
      </div>

      <Card>
        <div className="flex flex-wrap items-center gap-4">
          <div>
            <div className="text-xs text-muted">Демо-часы системы</div>
            <div className="num text-2xl font-semibold text-fg">{dtRu(s.sim_now)}</div>
            <div className="mt-0.5 text-[13px] text-muted">
              {s.is_night ? "Вечер: освещение включено, идёт проверка" : "День: подрядчик ремонтирует, проверка — вечером"} · следующая проверка <b className="text-fg">{dtRu(s.next_check_at)}</b> (интервал {s.recheck_hours} ч по ТЗ)
            </div>
          </div>
          <div className="ml-auto flex flex-wrap gap-2">
            <Btn onClick={() => step({ until_next: true })} disabled={busy}>Следующая проверка (вечер)</Btn>
            <Btn onClick={() => step({ advance_hours: 24 })} disabled={busy} tone="ghost">+1 сутки</Btn>
            <Btn onClick={() => step({ advance_hours: 72 })} disabled={busy} tone="ghost">+3 суток</Btn>
            <Btn onClick={reset} disabled={busy} tone="danger">Сброс</Btn>
          </div>
        </div>
        {last && (
          <div className="mt-3 border-t border-line pt-3 text-[13px] text-fg2">
            Последняя проверка: проверено <b>{last.checked}</b> · всё ещё темно <b>{last.still_dark}</b> · устранено <b className="text-ok">{last.resolved}</b> ·
            просрочено <b className="text-bad">{last.new_claims}</b> · повторных уведомлений не отправлено: <b>{last.duplicates_suppressed}</b>
          </div>
        )}
      </Card>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label="На контроле (подтверждено)" value={s.incidents_on_control} hint={`исключено кадров с фарами: ${s.glare_frames_excluded}${s.unconfirmed ? ` · не подтверждено: ${s.unconfirmed}` : ""}`} />
        <Kpi label="Среднее время устранения" value={s.mttr_hours != null ? `${s.mttr_hours} ч` : "—"} />
        <Kpi label="Выполнено в срок" value={pct(s.on_time_share)} tone="ok" hint={`${s.resolved_on_time} в срок / ${s.resolved_overdue} с просрочкой`} />
        <Kpi label="Просрочено (на комиссию)" value={s.active_claims} tone={s.active_claims ? "bad" : "neutral"} hint={s.stale_claims ? `из них давно висят: ${s.stale_claims}` : "передаются комиссии заказчика"} onClick={() => setFilter("claim")} />
        <Kpi label="Уведомлений / не отправлено дублей" value={`${s.notifications_sent?.notify ?? 0} / ${s.duplicates_suppressed}`} hint={`горит ${pct(s.burning_share_observed, 1)} при норме ${pct(s.burning_norm)}`} />
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Segmented value={filter} onChange={setFilter} options={FILTERS} />
        <span className="text-sm text-muted">показано: {items.length}</span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-line bg-panel shadow-[var(--shadow)]">
        <table className="w-full text-sm">
          <thead className="border-b border-line bg-subtle text-left text-xs text-muted">
            <tr>{["Адрес / камера", "Подтверждение", "Срок по ТЗ", "Фиксация", "Предельный срок", "Проверок", "Статус работ", "Просрочка", "Оператор"].map((h) => <th key={h} className="whitespace-nowrap px-3 py-2.5 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody>
            {items.map((i) => (
              <Fragment key={i.incident_id}>
                <tr className={`border-t border-line ${i.is_stale ? "bg-bad-bg" : "hover:bg-subtle"}`}>
                  <td className="px-3 py-2.5">
                    <div className={`font-medium ${i.is_stale ? "text-bad" : "text-fg"}`}>{i.site_display_name}</div>
                    <div className="text-xs text-muted">камера {i.camera_id}{i.incident_type !== "lamp_outage" ? ` · ${TYPE_RU[i.incident_type]}` : ""}</div>
                    {i.is_stale && <div className="mt-0.5 text-xs font-medium text-bad">давно не устранено</div>}
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs">
                    <button onClick={() => setOpen(open === i.incident_id ? null : i.incident_id)} className="text-left text-fg2 hover:text-fg hover:underline">
                      <span className={i.confirmation?.status === "confirmed" ? "text-ok" : "text-muted"}>{i.confirmation?.status === "confirmed" ? "Подтверждено" : "Ожидает"}</span>
                      <span className="text-muted"> · {i.confirmation?.valid}/{i.confirmation?.total} кадров</span>
                      {i.confirmation?.glare ? <span className="block text-warn">фары/засвет: {i.confirmation.glare}</span> : null}
                    </button>
                  </td>
                  <td className="num whitespace-nowrap px-3 py-2.5 text-xs text-fg2">{i.deadline_hours} ч</td>
                  <td className="num whitespace-nowrap px-3 py-2.5 text-xs text-fg2">{dtRu(i.notified_at)}</td>
                  <td className="num whitespace-nowrap px-3 py-2.5 text-xs text-fg2">{dtRu(i.deadline_at)}</td>
                  <td className="num px-3 py-2.5 text-center text-fg2">{i.rechecks_count}</td>
                  <td className="px-3 py-2.5"><Badge tone={LC_TONE[i.lifecycle_status]}>{LC_RU[i.lifecycle_status]}</Badge>{i.resolved_at && <div className="num mt-1 text-[11px] text-muted">{dtRu(i.resolved_at)} · за {i.reaction_hours} ч</div>}</td>
                  <td className={`num whitespace-nowrap px-3 py-2.5 text-xs ${i.is_stale ? "font-semibold text-bad" : "text-fg2"}`}>{fmtOverdue(i.overdue_days, (i as any).overdue_hours)}</td>
                  <td className="px-3 py-2.5">
                    {["notified", "claim"].includes(i.lifecycle_status) && (
                      <div className="flex gap-1">
                        <button title="Оператор видит на камере: горит" onClick={() => observe(i.incident_id, "lit")} className="rounded-md border border-ok-line bg-ok-bg px-2 py-0.5 text-xs text-ok hover:brightness-95">Горит</button>
                        <button title="Оператор видит на камере: темно" onClick={() => observe(i.incident_id, "dark")} className="rounded-md border border-line px-2 py-0.5 text-xs text-fg2 hover:bg-subtle">Темно</button>
                      </div>
                    )}
                  </td>
                </tr>
                {open === i.incident_id && i.confirmation && (
                  <tr className="bg-subtle"><td colSpan={9} className="px-4 py-3 text-xs">
                    <div className="mb-2 text-fg2">{i.confirmation.note} · в работе: {i.confirmation.plan}</div>
                    <div className="flex flex-wrap gap-2">
                      {i.confirmation.frames.map((f, k) => (
                        <div key={f.frame_id} className={`rounded-md border px-2 py-1 ${f.excluded ? "border-warn-line bg-warn-bg text-warn" : "border-ok-line bg-ok-bg text-ok"}`}>
                          кадр {k + 1}: {f.excluded ? `исключён — ${f.reason}` : "чистый"}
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

      <Spoiler title="Журнал повторных проверок">
        <div className="max-h-56 overflow-y-auto text-xs">
          {d.recheck_log.map((r) => (
            <div key={r.id} className="num flex gap-3 border-b border-line py-1.5 text-muted">
              <span className="w-28 shrink-0 text-fg">{dtRu(r.sim_time)}</span>
              {r.checked ? <span>вечерняя проверка: проверено {r.checked} · темно {r.still_dark} · устранено {r.resolved} · просрочено {r.new_claims} · дублей не отправлено {r.duplicates_suppressed}</span> : <span>день — проверка не выполняется</span>}
            </div>
          ))}
        </div>
      </Spoiler>
    </div>
  );
}
