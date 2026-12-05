import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, rub } from "../lib/api";
import { Card, inputCls, Kpi, Note } from "../components/ui";

export default function Economics() {
  const [rate, setRate] = useState(16);
  const [days, setDays] = useState(2);
  const [tariff, setTariff] = useState(7.48);
  const [e, setE] = useState<any>(null);
  const [dark, setDark] = useState<any[]>([]);
  useEffect(() => {
    const t = setTimeout(() => api<any>(`/economics?cb_key_rate=${rate / 100}&repair_deadline_days=${days}&tariff_day_rub_kwh=${tariff}&deployment_mode=on_premise`).then(setE), 150);
    return () => clearTimeout(t);
  }, [rate, days, tariff]);
  useEffect(() => { api<any[]>("/economics/dark-priority?limit=15").then(setDark); }, []);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-fg">Экономика</h1>
        <p className="text-sm text-muted">Оценка экономического эффекта для заказчика. Справочно: программа фиксирует факты, решение о санкциях принимает комиссия.</p>
      </div>
      <Card title="Параметры оценки">
        <div className="grid gap-5 md:grid-cols-3">
          <Slider label="Ключевая ставка ЦБ" value={`${rate}%`} min={5} max={25} step={0.25} v={rate} set={setRate} />
          <Slider label="Срок устранения" value={`${days} сут.`} min={1} max={7} step={1} v={days} set={setDays} />
          <Slider label="Тариф" value={`${tariff} ₽/кВт·ч`} min={4} max={12} step={0.01} v={tariff} set={setTariff} />
        </div>
      </Card>
      {e && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Kpi label="Стоимость светоточко-суток" value={rub(e.pocket1_observed.point_day_cost_rub, 2)} hint={`${(e.pocket1_observed.contract_price_rub / 1e6).toFixed(0)} млн ₽ / 40 000 точек / ${e.pocket1_observed.contract_days} дн.`} />
            <Kpi label="Неоказанные услуги: пилот (оценка)" value={rub(e.pocket1_observed.underpayment_rub)} hint={`${e.pocket1_observed.total_overdue_point_days} точко-суток просрочки`} />
            <Kpi label="Неоказанные услуги: город, год (оценка)" value={rub(e.pocket1_extrapolated_annual.underpayment_rub)} tone="ok" hint={`пересчёт × ${e.city_factor} на 5 800 камер`} />
            <Kpi label="Стоимость системы в год" value={rub(e.system_cost.annual_total_cost_rub)} hint={`сервер ${rub(e.system_cost.capex_rub)} / ${e.system_cost.amortization_years} г. + сопровождение ${rub(e.system_cost.opex_rub_year)}`} />
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <Kpi label="Годовой эффект (оценка)" value={rub(e.annual_effect_extrapolated_rub)} tone="ok" />
            <Kpi label="Окупаемость" value={e.payback_months_extrapolated != null ? `${e.payback_months_extrapolated} мес.` : "—"} />
          </div>
          {e.disclaimer && <Note>{e.disclaimer}</Note>}
        </>
      )}
      <Card title="Приоритет доосвещения (индекс риска)">
        <div className="h-72">
          <ResponsiveContainer>
            <BarChart data={dark.map((d) => ({ name: d.site ?? d.camera_id, R: d.risk_score }))} layout="vertical" margin={{ left: 60 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--line)" />
              <XAxis type="number" tick={{ fill: "var(--muted)", fontSize: 11 }} />
              <YAxis type="category" dataKey="name" tick={{ fill: "var(--muted)", fontSize: 10 }} width={140} />
              <Tooltip contentStyle={{ background: "var(--panel)", border: "1px solid var(--line)", color: "var(--fg)" }} />
              <Bar dataKey="R" name="Индекс риска" fill="var(--chart-2)" radius={[0, 4, 4, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Card>
    </div>
  );
}

function Slider({ label, value, min, max, step, v, set }: { label: string; value: string; min: number; max: number; step: number; v: number; set: (n: number) => void }) {
  return (
    <label className="block text-sm text-fg2">
      <span className="flex justify-between"><span>{label}</span><b className="num text-fg">{value}</b></span>
      <input type="range" min={min} max={max} step={step} value={v} onChange={(e) => set(+e.target.value)} className={`${inputCls} mt-2 block w-full border-0 p-0 accent-[var(--primary)]`} />
    </label>
  );
}
