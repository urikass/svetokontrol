import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, rub } from "../lib/api";
import { Card, Kpi, Note } from "../components/ui";

export default function Economics() {
  const [rate, setRate] = useState(16);
  const [days, setDays] = useState(2);
  const [tariff, setTariff] = useState(7.48);
  const [mode, setMode] = useState("on_premise");
  const [e, setE] = useState<any>(null);
  const [dark, setDark] = useState<any[]>([]);
  useEffect(() => {
    const t = setTimeout(() => api<any>(`/economics?cb_key_rate=${rate / 100}&repair_deadline_days=${days}&tariff_day_rub_kwh=${tariff}&deployment_mode=${mode}`).then(setE), 150);
    return () => clearTimeout(t);
  }, [rate, days, tariff, mode]);
  useEffect(() => { api<any[]>("/economics/dark-priority?limit=15").then(setDark); }, []);

  return (
    <div className="space-y-5">
      <Card title="Параметры расчёта">
        <div className="grid gap-4 md:grid-cols-4">
          <Slider label={`Ключевая ставка ЦБ: ${rate}%`} min={5} max={25} step={0.25} v={rate} set={setRate} />
          <Slider label={`Срок устранения: ${days} сут.`} min={1} max={7} step={1} v={days} set={setDays} />
          <Slider label={`Тариф: ${tariff} ₽/кВт·ч`} min={4} max={12} step={0.01} v={tariff} set={setTariff} />
          <label className="text-sm">Размещение
            <select value={mode} onChange={(x) => setMode(x.target.value)} className="mt-1 block w-full rounded bg-slate-800 px-2 py-1">
              <option value="on_premise">Сервер мэрии (on-premise)</option><option value="cloud">Облако</option>
            </select>
          </label>
        </div>
      </Card>
      {e && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Kpi label="Стоимость светоточко-суток" value={rub(e.pocket1_observed.point_day_cost_rub, 2)} hint={`${(e.pocket1_observed.contract_price_rub / 1e6).toFixed(0)} млн ₽ / 40 000 точек / ${e.pocket1_observed.contract_days} дн.`} />
            <Kpi label="Удержание: пилот (562 камеры)" value={rub(e.pocket1_observed.underpayment_rub)} hint={`${e.pocket1_observed.total_overdue_point_days} точко-суток просрочки`} />
            <Kpi label="Удержание: город, год" value={rub(e.pocket1_extrapolated_annual.underpayment_rub)} tone="green" hint={`× ${e.city_factor}`} />
            <Kpi label="Пени 44-ФЗ: город, год" value={rub(e.pocket1_extrapolated_annual.penalty_44fz_rub)} hint="1/300 ключевой ставки × сумма неисполненного" />
          </div>
          <div className="grid gap-3 md:grid-cols-3">
            <Kpi label="Стоимость системы в год" value={rub(e.system_cost.annual_total_cost_rub)} hint={`CAPEX ${rub(e.system_cost.capex_rub)} / ${e.system_cost.amortization_years} г. + OPEX ${rub(e.system_cost.opex_rub_year)}`} />
            <Kpi label="Годовой эффект (экстраполяция)" value={rub(e.annual_effect_extrapolated_rub)} tone="green" />
            <Kpi label="Окупаемость" value={e.payback_months_extrapolated != null ? `${e.payback_months_extrapolated} мес.` : "—"} tone="sky" hint={`справочно ПП 1042 (этап): ${rub(e.pocket1_observed.pp1042_stage_potential_rub)}`} />
          </div>
          <Note>{e.disclaimer}</Note>
        </>
      )}
      <Card title="Карман 3 — приоритет доосвещения (индекс риска R)">
        <div className="h-72">
          <ResponsiveContainer>
            <BarChart data={dark.map((d) => ({ name: d.camera_id, R: d.risk_score }))} layout="vertical" margin={{ left: 60 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis type="number" tick={{ fill: "#94a3b8", fontSize: 11 }} />
              <YAxis type="category" dataKey="name" tick={{ fill: "#94a3b8", fontSize: 10 }} width={120} />
              <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155" }} />
              <Bar dataKey="R" fill="#fbbf24" radius={[0, 4, 4, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>
    </div>
  );
}

function Slider({ label, min, max, step, v, set }: { label: string; min: number; max: number; step: number; v: number; set: (n: number) => void }) {
  return <label className="text-sm">{label}<input type="range" min={min} max={max} step={step} value={v} onChange={(e) => set(+e.target.value)} className="mt-2 block w-full accent-amber-400" /></label>;
}
