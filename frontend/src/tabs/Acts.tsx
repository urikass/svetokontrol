import { useEffect, useState } from "react";
import { api, post, rub } from "../lib/api";
import { Btn, Card, Note, useErr } from "../components/ui";

export default function Acts() {
  const now = new Date();
  const first = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const last = new Date(now.getFullYear(), now.getMonth(), 0);
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const [ps, setPs] = useState(iso(first));
  const [pe, setPe] = useState(iso(last));
  const [dark, setDark] = useState(true);
  const [list, setList] = useState<any[]>([]);
  const [photoStats, setPhotoStats] = useState<{ total: number; total_underpayment_rub: number; total_penalty_rub: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const onErr = useErr();
  const load = () => {
    api<any[]>("/acts").then(setList);
    api<any>("/photo-incidents").then(setPhotoStats).catch(() => {});
  };
  useEffect(() => { load(); }, []);
  const gen = async () => {
    setBusy(true);
    try { await post("/acts/generate", { period_start: ps, period_end: pe, jurisdiction: "municipal", include_chronic_dark: dark }); await load(); }
    catch (e) { onErr(e); } finally { setBusy(false); }
  };
  return (
    <div className="space-y-5">
      <Card title="Ежемесячный претензионный отчёт для МКУ «КСЗ»">
        <p className="mb-3 text-sm text-slate-300">Не логи, а юридически значимые поля: камера, адрес, тип, начало (уведомление подрядчика), предельный срок по ТЗ, дата устранения, дни просрочки, статус, удержание и пени, фото. В отчёт попадают только муниципальные зоны.</p>
        <div className="flex flex-wrap items-end gap-3 text-sm">
          <label>Период с<input type="date" value={ps} onChange={(e) => setPs(e.target.value)} className="mt-1 block rounded bg-slate-800 px-2 py-1" /></label>
          <label>по<input type="date" value={pe} onChange={(e) => setPe(e.target.value)} className="mt-1 block rounded bg-slate-800 px-2 py-1" /></label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={dark} onChange={(e) => setDark(e.target.checked)} />приложение: тёмные зоны (Карман 3)</label>
          <Btn onClick={gen} disabled={busy}>{busy ? "Формирую…" : "Сформировать DOCX + XLSX"}</Btn>
        </div>
        <div className="mt-3"><Note>Содержимое отражает текущее состояние вкладки «Жизненный цикл»: прокрутите демо-часы на несколько суток, чтобы появились устранённые и просроченные инциденты.</Note></div>
      </Card>
      <Card title="Сформированные отчёты">
        {list.length === 0 && <div className="text-sm text-slate-500">Пока нет</div>}
        <div className="space-y-2">
          {list.map((a) => (
            <div key={a.id} className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-800 p-3 text-sm">
              <div className="font-semibold">№ {a.act_number}</div>
              <div className="text-slate-400">{a.period_start} — {a.period_end}</div>
              <div>инцидентов: <b>{a.incidents_count}</b></div>
              <div>удержание: <b>{rub(a.total_underpayment_rub, 2)}</b></div>
              <div>пени: <b>{rub(a.total_penalty_rub, 2)}</b></div>
              <div className="ml-auto flex gap-2">
                <a href={a.docx_url} className="rounded bg-sky-600 px-3 py-1 font-semibold text-white hover:bg-sky-500">DOCX</a>
                <a href={a.xlsx_url} className="rounded bg-emerald-600 px-3 py-1 font-semibold text-white hover:bg-emerald-500">XLSX</a>
              </div>
            </div>
          ))}
        </div>
      </Card>
      <Card title="Отдельный экспорт по загруженным фото (живая проверка)">
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <div>Объектов в отдельном журнале: <b>{photoStats?.total ?? 0}</b></div>
          <div>Удержание: <b>{rub(photoStats?.total_underpayment_rub ?? 0, 2)}</b></div>
          <div>Пени: <b>{rub(photoStats?.total_penalty_rub ?? 0, 2)}</b></div>
          <div className="ml-auto flex gap-2">
            <a href="/api/v1/photo-incidents/export?format=docx" className="rounded bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-500">DOCX (с фото ДО/ПОСЛЕ)</a>
            <a href="/api/v1/photo-incidents/export?format=xlsx" className="rounded bg-emerald-600 px-3 py-1.5 font-semibold text-white hover:bg-emerald-500">XLSX (таблица штрафов)</a>
          </div>
        </div>
      </Card>
    </div>
  );
}
