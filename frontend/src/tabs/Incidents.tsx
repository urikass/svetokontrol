import { useEffect, useState } from "react";
import { api, dtRu, LC_RU, rub, TYPE_RU } from "../lib/api";
import { Badge, Card, Modal, Note } from "../components/ui";

export default function Incidents() {
  const [type, setType] = useState("lamp_outage");
  const [data, setData] = useState<{ total: number; items: any[] } | null>(null);
  const [sel, setSel] = useState<any | null>(null);
  useEffect(() => { api<any>(`/incidents?limit=200${type ? `&incident_type=${type}` : ""}`).then(setData); }, [type]);
  const open = (id: number) => api<any>(`/incidents/${id}`).then(setSel);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {[["lamp_outage", "Подозрения на отказ (подрядчик)"], ["chronic_dark", "Тёмные тротуары (план)"], ["", "Все"]].map(([v, l]) => (
          <button key={v} onClick={() => setType(v)} className={`rounded-lg px-3 py-1.5 text-sm ${type === v ? "bg-slate-200 text-slate-900" : "bg-slate-800 hover:bg-slate-700"}`}>{l}</button>
        ))}
        <span className="ml-auto text-sm text-slate-400">найдено: {data?.total ?? "…"}</span>
      </div>
      {type === "lamp_outage" && <Note>Отказ определён по одному кадру архива (разовый снимок) — это «подозрение». Длительность и ход ремонта в пилоте моделируются, в боевом режиме подтверждаются серией кадров (фильтр фар/вспышек) и повторной проверкой следующим вечером.</Note>}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {data?.items.map((i) => (
          <button key={i.id} onClick={() => open(i.id)} className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900/70 text-left transition hover:border-amber-400/60">
            {i.evidence_after_url ? <img src={i.evidence_after_url} loading="lazy" className="aspect-[16/7] w-full object-cover object-top" /> : <div className="flex aspect-[16/7] items-center justify-center bg-slate-800 text-xs text-slate-500">карточки нет</div>}
            <div className="space-y-1 p-3">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={i.incident_type === "lamp_outage" ? "red" : "amber"}>{TYPE_RU[i.incident_type]}</Badge>
                <Badge tone={i.severity === "critical" ? "red" : i.severity === "high" ? "amber" : "slate"}>{i.severity}</Badge>
                {i.lifecycle && <Badge tone={i.lifecycle.lifecycle_status === "claim" ? "red" : i.lifecycle.lifecycle_status.startsWith("resolved") ? "green" : "sky"}>{LC_RU[i.lifecycle.lifecycle_status]}</Badge>}
              </div>
              <div className="text-sm font-semibold">{i.camera_id} · {i.site_display_name}</div>
              <div className="line-clamp-2 text-xs text-slate-400">{i.summary}</div>
              <div className="num text-xs text-slate-500">R = {i.risk_score?.toFixed(1)} · точек {i.points_affected}</div>
            </div>
          </button>
        ))}
      </div>
      <Modal open={!!sel} onClose={() => setSel(null)} title={sel && `Инцидент #${sel.id} · ${sel.camera_id}`}>
        {sel && (
          <div className="space-y-3 text-sm">
            {sel.evidence_after_url && <img src={sel.evidence_after_url} className="w-full rounded-lg" />}
            <p>{sel.summary}</p>
            {sel.lifecycle && (
              <Card title="Жизненный цикл">
                <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
                  <div>Категория ТЗ: <b>{sel.lifecycle.tz_category}</b></div>
                  <div>Уведомлён: <b>{dtRu(sel.lifecycle.notified_at)}</b></div>
                  <div>Срок: <b>{dtRu(sel.lifecycle.deadline_at)}</b></div>
                  <div>Перепроверок: <b>{sel.lifecycle.rechecks_count}</b></div>
                  <div>Устранён: <b>{dtRu(sel.lifecycle.resolved_at)}</b></div>
                  <div>Просрочка: <b>{sel.lifecycle.overdue_days} дн.</b></div>
                  <div>Удержание: <b>{rub(sel.lifecycle.underpayment_rub, 2)}</b></div>
                  <div>Пени: <b>{rub(sel.lifecycle.penalty_rub, 2)}</b></div>
                </div>
              </Card>
            )}
            {sel.notifications?.length > 0 && (
              <Card title="Отправленные уведомления (без дублей)">
                {sel.notifications.map((n: any) => (
                  <pre key={n.id} className="mb-2 overflow-x-auto rounded bg-slate-950 p-2 text-[11px] text-slate-300">{JSON.stringify(n.payload, null, 2)}</pre>
                ))}
              </Card>
            )}
            <details><summary className="cursor-pointer text-slate-400">Технические детали</summary><pre className="mt-2 overflow-x-auto text-[11px]">{JSON.stringify(sel.details, null, 2)}</pre></details>
          </div>
        )}
      </Modal>
    </div>
  );
}
