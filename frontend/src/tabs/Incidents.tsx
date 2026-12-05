import { useEffect, useState } from "react";
import { api, categoryRu, download, dtRu, fmtOverdue, img, LC_RU, LC_TONE, SEVERITY_RU, TYPE_RU } from "../lib/api";
import { Badge, Btn, Card, Modal, Note, Segmented } from "../components/ui";

const FILTERS = [["lamp_outage", "Подозрения на отказ"], ["chronic_dark", "Тёмные тротуары"], ["camera_fault", "Камеры на ТО"], ["", "Все"]] as const;
type F = (typeof FILTERS)[number][0];

export default function Incidents({ initialType = "lamp_outage" }: { initialType?: string }) {
  const [type, setType] = useState<F>((FILTERS.some(([v]) => v === initialType) ? initialType : "lamp_outage") as F);
  const [data, setData] = useState<{ total: number; items: any[] } | null>(null);
  const [sel, setSel] = useState<any | null>(null);
  useEffect(() => { setData(null); api<any>(`/incidents?limit=200${type ? `&incident_type=${type}` : ""}`).then(setData); }, [type]);
  const open = (id: number) => api<any>(`/incidents/${id}`).then(setSel);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-2 text-xl font-semibold text-fg">Инциденты</h1>
        <Segmented value={type} onChange={setType} options={FILTERS} />
        <span className="ml-auto text-sm text-muted">найдено: <b className="num text-fg">{data?.total ?? "…"}</b></span>
      </div>
      {type === "lamp_outage" && <Note>Отказ определён по кадрам архива — это «подозрение». В работе подтверждается серией кадров (фары и вспышки отбрасываются) и повторной проверкой следующим вечером.</Note>}
      {type === "chronic_dark" && <Note tone="info">Тёмные тротуары — не нарушение подрядчика, а кандидаты в план доосвещения.</Note>}
      {type === "camera_fault" && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-warn-line bg-warn-bg px-4 py-3 text-sm text-fg2">
          <span>Загрязнение/запотевание купола, паутина в ИК или ветки перед объективом. Исключены из оценки света — передаются службе ТО камер АПК «Безопасный город».</span>
          <div className="flex gap-2">
            <Btn size="sm" tone="ghost" onClick={() => download("/api/v1/camera-maintenance/export?format=docx", "to_kamer_apk_bg.docx")}>Ведомость ТО (DOCX)</Btn>
            <Btn size="sm" tone="ghost" onClick={() => download("/api/v1/camera-maintenance/export?format=xlsx", "to_kamer_apk_bg.xlsx")}>XLSX</Btn>
          </div>
        </div>
      )}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {data?.items.map((i) => (
          <button key={i.id} onClick={() => open(i.id)} className="overflow-hidden rounded-xl border border-line bg-panel text-left shadow-[var(--shadow)] transition hover:border-line-strong">
            {i.evidence_after_url ? <img src={img(i.evidence_after_url)} loading="lazy" className="aspect-[16/7] w-full object-cover object-top" /> : <div className="flex aspect-[16/7] items-center justify-center bg-subtle text-xs text-muted">нет карточки</div>}
            <div className="space-y-1.5 p-3.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone={i.incident_type === "lamp_outage" ? "bad" : i.incident_type === "camera_fault" ? "info" : "warn"}>{TYPE_RU[i.incident_type] ?? i.incident_type}</Badge>
                {i.severity && <Badge tone={i.severity === "critical" ? "bad" : "neutral"}>{SEVERITY_RU[i.severity] ?? i.severity}</Badge>}
                {i.lifecycle && <Badge tone={LC_TONE[i.lifecycle.lifecycle_status]}>{LC_RU[i.lifecycle.lifecycle_status]}</Badge>}
              </div>
              <div className="text-sm font-semibold text-fg">{i.site_display_name}</div>
              <div className="text-xs text-muted">камера {i.camera_id}</div>
              <div className="line-clamp-2 text-xs text-fg2">{i.summary}</div>
            </div>
          </button>
        ))}
      </div>
      <Modal open={!!sel} onClose={() => setSel(null)} title={sel && `${sel.site_display_name ?? ""} · камера ${sel.camera_id}`}>
        {sel && (
          <div className="space-y-4 text-sm">
            {sel.evidence_after_url && <img src={img(sel.evidence_after_url)} className="w-full rounded-lg border border-line" />}
            <p className="text-fg2">{sel.summary}</p>
            {sel.lifecycle && (
              <Card title="Ход устранения">
                <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Field k="Статус" v={LC_RU[sel.lifecycle.lifecycle_status] ?? sel.lifecycle.lifecycle_status} />
                  <Field k="Срок по ТЗ" v={`${sel.lifecycle.deadline_hours ?? "—"} ч`} />
                  <Field k="Фиксация (уведомление)" v={dtRu(sel.lifecycle.notified_at)} />
                  <Field k="Предельный срок" v={dtRu(sel.lifecycle.deadline_at)} />
                  <Field k="Устранено" v={dtRu(sel.lifecycle.resolved_at)} />
                  <Field k="Просрочка" v={fmtOverdue(sel.lifecycle.overdue_days)} />
                  <Field k="Повторных проверок" v={String(sel.lifecycle.rechecks_count)} />
                  <Field k="Категория объекта" v={categoryRu(sel.gost_class ?? sel.default_gost_class) !== "—" ? categoryRu(sel.gost_class ?? sel.default_gost_class) : sel.lifecycle.tz_category} />
                </div>
              </Card>
            )}
            {sel.notifications?.length > 0 && (
              <details className="rounded-lg border border-line p-3">
                <summary className="cursor-pointer text-muted">Отправленные уведомления ({sel.notifications.length}, без дублей)</summary>
                {sel.notifications.map((n: any) => (
                  <pre key={n.id} className="mt-2 overflow-x-auto rounded bg-subtle p-2 text-[11px] text-fg2">{JSON.stringify(n.payload, null, 2)}</pre>
                ))}
              </details>
            )}
            <details className="rounded-lg border border-line p-3">
              <summary className="cursor-pointer text-muted">Технические детали (для администратора)</summary>
              <pre className="mt-2 overflow-x-auto text-[11px] text-fg2">{JSON.stringify(sel.details, null, 2)}</pre>
            </details>
          </div>
        )}
      </Modal>
    </div>
  );
}

function Field({ k, v }: { k: string; v: string }) {
  return <div><div className="text-xs text-muted">{k}</div><div className="num font-medium text-fg">{v}</div></div>;
}
