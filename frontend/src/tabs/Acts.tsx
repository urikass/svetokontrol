import { useEffect, useState } from "react";
import { api, download, post, rub } from "../lib/api";
import type { ActSummary, PhotoIncidentsResponse } from "../types/api";
import { Btn, Card, inputCls, Note, useErr } from "../components/ui";

const savings = (a: ActSummary) => a.potential_savings_ref_rub ?? (a.total_underpayment_rub || 0) + (a.total_penalty_rub || 0);

export default function Acts() {
  const now = new Date();
  const first = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const last = new Date(now.getFullYear(), now.getMonth(), 0);
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const [ps, setPs] = useState(iso(first));
  const [pe, setPe] = useState(iso(last));
  const [dark, setDark] = useState(true);
  const [list, setList] = useState<ActSummary[]>([]);
  const [photo, setPhoto] = useState<PhotoIncidentsResponse | null>(null);
  const [maintTotal, setMaintTotal] = useState<number>(0);
  const [busy, setBusy] = useState(false);
  const onErr = useErr();
  const load = () => {
    api<ActSummary[]>("/acts").then(setList);
    api<PhotoIncidentsResponse>("/photo-incidents").then(setPhoto).catch(() => {});
    api<{ total: number }>("/camera-maintenance").then((r) => setMaintTotal(r.total)).catch(() => {});
  };
  useEffect(() => { load(); }, []);
  const gen = async () => {
    setBusy(true);
    try { await post("/acts/generate", { period_start: ps, period_end: pe, jurisdiction: "municipal", include_chronic_dark: dark }); load(); }
    catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const dl = (url: string | null, name: string) => url && download(url, name).catch(onErr);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-fg">Отчёты</h1>
        <p className="text-sm text-muted">Ежемесячный отчёт о фактах исполнения работ для МКУ «Калининградская служба заказчика».</p>
      </div>

      <Card title="Сформировать отчёт о фактах работ">
        <p className="mb-4 text-sm text-fg2">По каждому инциденту: камера, адрес, время фиксации и уведомления подрядчика, предельный срок по ТЗ, время устранения, просрочка в часах и сутках, статус работ, фото. Только муниципальные зоны.</p>
        <div className="flex flex-wrap items-end gap-3 text-sm">
          <label className="text-fg2">Период с<input type="date" value={ps} onChange={(e) => setPs(e.target.value)} className={`${inputCls} mt-1 block`} /></label>
          <label className="text-fg2">по<input type="date" value={pe} onChange={(e) => setPe(e.target.value)} className={`${inputCls} mt-1 block`} /></label>
          <label className="flex items-center gap-2 pb-2 text-fg2"><input type="checkbox" checked={dark} onChange={(e) => setDark(e.target.checked)} />приложение: тёмные зоны (план доосвещения)</label>
          <Btn onClick={gen} disabled={busy}>{busy ? "Формирую…" : "Сформировать"}</Btn>
        </div>
        <div className="mt-4"><Note>Отчёт отражает текущее состояние «Контроля сроков»: прокрутите демо-часы на несколько суток, чтобы появились выполненные и просроченные работы.</Note></div>
      </Card>

      <Card title="Сформированные отчёты" pad={false}>
        {list.length === 0 ? <div className="px-5 pb-5 text-sm text-muted">Пока нет</div> : (
          <div className="divide-y divide-line border-t border-line">
            {list.map((a) => (
              <div key={a.id} className="px-5 py-3.5 text-sm">
                <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                  <div className="font-semibold text-fg">№ {a.act_number}</div>
                  <div className="num text-muted">{a.period_start} — {a.period_end}</div>
                  <div className="text-fg2">инцидентов: <b className="num text-fg">{a.incidents_count}</b></div>
                  <div className="ml-auto flex flex-wrap gap-2">
                    <Btn size="sm" tone="ghost" onClick={() => dl(a.docx_url, `${a.act_number}.docx`)}>Скачать отчёт о фактах работ (DOCX)</Btn>
                    <Btn size="sm" tone="ghost" onClick={() => dl(a.xlsx_url, `${a.act_number}.xlsx`)}>XLSX</Btn>
                  </div>
                </div>
                <div className="mt-1.5 text-xs text-muted">
                  Возможная экономия при подтверждении комиссией: <b className="num text-fg2">{rub(savings(a))}</b> (справочно, программа не начисляет штрафы и пени)
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card title="Ведомость фактов по проверенным фото">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm text-fg2">
          <div>записей: <b className="num text-fg">{photo?.total ?? 0}</b></div>
          {photo && <>
            <div className="text-ok">в срок: <b className="num">{photo.summary.resolved_on_time}</b></div>
            <div className="text-warn">с просрочкой: <b className="num">{photo.summary.resolved_overdue}</b></div>
            <div className="text-bad">просрочено: <b className="num">{photo.summary.overdue_open}</b></div>
          </>}
          <div className="ml-auto flex gap-2">
            <Btn size="sm" tone="ghost" onClick={() => dl("/api/v1/photo-incidents/export?format=docx", "vedomost_faktov.docx")}>Выгрузить ведомость фактов (DOCX)</Btn>
            <Btn size="sm" tone="ghost" onClick={() => dl("/api/v1/photo-incidents/export?format=xlsx", "vedomost_faktov.xlsx")}>XLSX</Btn>
          </div>
        </div>
      </Card>

      <Card title="Ведомость ТО камер для АПК «Безопасный город»">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm text-fg2">
          <div>камер, требующих очистки/опиловки: <b className="num text-fg">{maintTotal}</b></div>
          <span className="text-xs text-muted">исключены из контроля освещения до устранения перекрытия объектива</span>
          <div className="ml-auto flex gap-2">
            <Btn size="sm" tone="ghost" onClick={() => dl("/api/v1/camera-maintenance/export?format=docx", "to_kamer_apk_bg.docx")}>Скачать ведомость ТО камер (DOCX)</Btn>
            <Btn size="sm" tone="ghost" onClick={() => dl("/api/v1/camera-maintenance/export?format=xlsx", "to_kamer_apk_bg.xlsx")}>XLSX</Btn>
          </div>
        </div>
      </Card>
    </div>
  );
}
