import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, rub, TYPE_RU } from "../lib/api";
import { Card, Kpi, Note } from "../components/ui";

type O = any;

export default function Overview({ go }: { go: (t: any) => void }) {
  const [o, setO] = useState<O | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<O>("/overview").then(setO).catch((e) => setErr(String(e))); }, []);
  if (err) return <Note>Бэкенд недоступен: {err}. Запустите ./start_demo.sh</Note>;
  if (!o) return <div className="text-slate-400">Загрузка…</div>;
  const b = o.benchmark;
  const sites = o.incidents_by_site.map((s: any) => ({ name: s.display_name.replace(/^ул\.\s*/, ""), "Подозрение на отказ": s.lamp_outage, "Тёмный тротуар": s.chronic_dark }));
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Камер в архиве" value={o.cameras_total} hint={`${o.cameras_night} с ночными кадрами`} />
        <Kpi label="Подозрений на отказ светильников" value={o.incidents_open_by_type.lamp_outage ?? 0} tone="red" hint="претензия подрядчику (Карман 1)" />
        <Kpi label="Хронически тёмных зон" value={o.incidents_open_by_type.chronic_dark ?? 0} tone="amber" hint="план доосвещения (Карман 3)" />
        <Kpi label="Доля ИК-режима ночью" value={o.night_ir_share_avg != null ? `${Math.round(o.night_ir_share_avg * 100)}%` : "—"} tone="sky" hint="ИК ≠ нет света — проверяется отдельно" />
      </div>
      <div className="grid gap-5 lg:grid-cols-3">
        <Card title="Инциденты по площадкам" className="lg:col-span-2">
          <div className="h-72">
            <ResponsiveContainer>
              <BarChart data={sites} margin={{ left: -20 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="name" tick={{ fill: "#94a3b8", fontSize: 11 }} interval={0} angle={-20} textAnchor="end" height={60} />
                <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} allowDecimals={false} />
                <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155" }} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="Подозрение на отказ" stackId="a" fill="#f87171" />
                <Bar dataKey="Тёмный тротуар" stackId="a" fill="#fbbf24" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
        <Card title="Производительность (замер)">
          {b ? (
            <dl className="space-y-2 text-sm">
              <Row k="Полный ИИ-аудит (4 нейросети)" v={`${b.ms_per_frame} мс/кадр`} />
              <Row k="Скаут OpenCV" v={b.scout_ms_per_frame ? `${b.scout_ms_per_frame} мс/кадр` : "—"} />
              <Row k="Кадров обработано" v={b.frames_processed.toLocaleString("ru-RU")} />
              <Row k="Устройство" v={b.device.toUpperCase()} />
              <Row k="Весь город (5800 камер × 6 кадров/сутки)" v={`≈ ${b.est_city_daily_minutes} мин/сутки`} />
            </dl>
          ) : "—"}
        </Card>
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <Kpi label="Удержание по наблюдаемым отказам" value={rub(o.economics_observed.underpayment_rub)} hint="ст. 94 44-ФЗ, пилотная выборка" />
        <Kpi label="Годовой эффект (экстраполяция на город)" value={rub(o.economics_extrapolated_annual.annual_effect_rub)} tone="green" hint={`× ${o.economics_extrapolated_annual.city_factor} (5800 / 562 камер)`} />
        <Kpi label="Окупаемость" value={o.economics_extrapolated_annual.payback_months != null ? `${o.economics_extrapolated_annual.payback_months} мес.` : "—"} tone="sky" hint={`стоимость системы ${rub(o.economics_extrapolated_annual.annual_system_cost_rub)}/год`} />
      </div>
      <div className="flex flex-wrap gap-2 text-sm">
        <button onClick={() => go("lifecycle")} className="rounded-lg bg-slate-800 px-3 py-2 hover:bg-slate-700">▶ Демонстрация жизненного цикла</button>
        <button onClick={() => go("photo")} className="rounded-lg bg-slate-800 px-3 py-2 hover:bg-slate-700">📷 Проверить своё фото</button>
        <button onClick={() => go("acts")} className="rounded-lg bg-slate-800 px-3 py-2 hover:bg-slate-700">📄 Сформировать отчёт для МКУ «КСЗ»</button>
      </div>
      <Note tone="sky">Типы инцидентов: {Object.entries(o.incidents_open_by_type).map(([k, v]) => `${TYPE_RU[k] ?? k}: ${v}`).join(" · ")}. Юрисдикции камер: {Object.entries(o.cameras_by_jurisdiction).map(([k, v]) => `${k}: ${v}`).join(", ")}.</Note>
    </div>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between gap-3 border-b border-slate-800 pb-1"><dt className="text-slate-400">{k}</dt><dd className="num font-semibold">{v}</dd></div>;
}
