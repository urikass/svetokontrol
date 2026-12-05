import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, rub, TYPE_RU } from "../lib/api";
import type { KpiTrigger, OverviewManagementFields } from "../types/api";
import { Btn, Card, Kpi, Loading, Note, Spoiler, type Tone } from "../components/ui";
import { routeToTab, type Go } from "../App";

type O = OverviewManagementFields & Record<string, any>;

const SEV_TONE: Record<KpiTrigger["severity"], Tone> = { critical: "bad", warning: "warn", ok: "ok", info: "info" };

export default function Overview({ go }: { go: Go }) {
  const [o, setO] = useState<O | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { api<O>("/overview").then(setO).catch((e) => setErr(String(e.message ?? e))); }, []);
  if (err) return <Note tone="bad">Сервер недоступен: {err}. Запустите start_demo.</Note>;
  if (!o) return <Loading />;
  const m = o.management;
  const pc = m?.period_comparison;
  const sa = m?.system_activity;
  const wf = m?.work_facts;
  const b = o.benchmark;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg">Главная</h1>
          <p className="text-sm text-muted">{pc?.current_period_label ?? "Текущий период"} · камер на контроле: {sa?.cameras_monitored ?? o.cameras_total}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Btn tone="ghost" onClick={() => go("photo")}>Проверить фото</Btn>
          <Btn onClick={() => go("acts")}>Сформировать отчёт</Btn>
        </div>
      </div>

      {/* KPI-триггеры: клик — сразу в отфильтрованный список */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {(m?.kpi_triggers ?? []).map((k) => (
          <Kpi key={k.key} label={k.label} value={k.count} tone={k.count > 0 ? SEV_TONE[k.severity] : "neutral"}
            onClick={() => { const [t, p] = routeToTab(k.route); go(t, p); }} />
        ))}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        {pc && (
          <Card title="Сравнение с прошлым периодом" right={pc.is_previous_simulated && <span className="text-xs text-muted">прошлый период — ориентир / моделирование</span>}>
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-muted">
                  <th className="pb-2 font-medium">Показатель</th>
                  <th className="pb-2 text-right font-medium">Сейчас</th>
                  <th className="pb-2 text-right font-medium">Прошлый{pc.is_previous_simulated ? "*" : ""}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                <Row k="Отказы освещения" now={pc.outages_current} prev={pc.outages_previous_ref} lowerIsBetter />
                <Row k="Доля горящих светильников" now={`${pc.burning_share_current_pct}%`} prev={`норма ${pc.burning_norm_pct}%`} />
                <Row k="Выполнено в срок / с просрочкой" now={`${pc.resolved_on_time_current} / ${pc.resolved_overdue_current}`} prev="—" />
                <Row k="Просрочено (на комиссию)" now={pc.overdue_open_current} prev="—" />
                <Row k="Среднее время устранения" now={pc.mttr_hours_current != null ? `${pc.mttr_hours_current} ч` : "—"} prev="—" />
              </tbody>
            </table>
            {pc.is_previous_simulated && <p className="mt-3 text-xs text-muted">* {pc.previous_period_label}: значения смоделированы для демонстрации, в работе берутся из архива системы.</p>}
          </Card>
        )}

        {sa && (
          <Card title="Активность и загрузка системы">
            <div className="grid grid-cols-2 gap-4">
              <div>
                <div className="text-[13px] text-muted">Сотрудников онлайн</div>
                <div className="num mt-1 text-[28px] font-semibold text-fg">{sa.active_users_online}</div>
              </div>
              <div>
                <div className="text-[13px] text-muted">Загрузка модуля ИИ</div>
                <div className="num mt-1 text-[28px] font-semibold text-fg">{sa.ai_load_percent}%</div>
              </div>
            </div>
            <div className="mt-3 h-2 overflow-hidden rounded-full bg-subtle">
              <div className={`h-full rounded-full ${sa.ai_load_percent >= 75 ? "bg-warn" : "bg-ok"}`} style={{ width: `${Math.min(100, sa.ai_load_percent)}%` }} />
            </div>
            <div className="mt-3 space-y-1 text-sm">
              <div className="text-fg">{sa.ai_status_ru}{sa.queue_pending ? ` · в очереди: ${sa.queue_pending}` : ""}</div>
              <div className="text-muted">{sa.capacity_recommendation_ru}</div>
            </div>
          </Card>
        )}
      </div>

      {wf && (
        <Card>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
            <span className="font-medium text-fg">Факты работ:</span>
            <span>на контроле <b className="num">{wf.on_control}</b></span>
            <span>в работе <b className="num">{wf.in_progress}</b></span>
            <span className="text-ok">выполнено в срок <b className="num">{wf.resolved_on_time}</b></span>
            <span className="text-warn">с просрочкой <b className="num">{wf.resolved_overdue}</b></span>
            <span className="text-bad">просрочено <b className="num">{wf.overdue_open}</b></span>
          </div>
          <div className="mt-2 text-[13px] text-muted">
            Возможная экономия при подтверждении комиссией: <b className="num text-fg">{rub(wf.potential_savings_ref_rub)}</b> (справочно, программа не начисляет штрафы и пени)
          </div>
        </Card>
      )}

      <Spoiler title="Инциденты по площадкам">
        <div className="h-64">
          <ResponsiveContainer>
            <BarChart data={o.incidents_by_site.map((s: any) => ({ name: s.display_name.replace(/^ул\.\s*/, ""), "Подозрение на отказ": s.lamp_outage, "Тёмный тротуар": s.chronic_dark }))} margin={{ left: -20 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--line)" />
              <XAxis dataKey="name" tick={{ fill: "var(--muted)", fontSize: 11 }} interval={0} angle={-20} textAnchor="end" height={60} />
              <YAxis tick={{ fill: "var(--muted)", fontSize: 11 }} allowDecimals={false} />
              <Tooltip contentStyle={{ background: "var(--panel)", border: "1px solid var(--line)", color: "var(--fg)" }} />
              <Legend wrapperStyle={{ fontSize: 12 }} />
              <Bar dataKey="Подозрение на отказ" stackId="a" fill="var(--chart-1)" />
              <Bar dataKey="Тёмный тротуар" stackId="a" fill="var(--chart-2)" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </Spoiler>

      <Spoiler title="Техническая информация (для администратора)">
        <dl className="grid gap-x-8 gap-y-2 text-sm md:grid-cols-2">
          {b && <>
            <Tech k="Полный анализ (4 нейросети)" v={`${b.ms_per_frame} мс/кадр`} />
            <Tech k="Быстрый режим (OpenCV)" v={b.scout_ms_per_frame ? `${b.scout_ms_per_frame} мс/кадр` : "—"} />
            <Tech k="Кадров обработано" v={Number(b.frames_processed).toLocaleString("ru-RU")} />
            <Tech k="Устройство" v={String(b.device).toUpperCase()} />
            <Tech k="Весь город (5 800 камер × 6 кадров/сутки)" v={`≈ ${b.est_city_daily_minutes} мин/сутки`} />
          </>}
          <Tech k="Камер в архиве / с ночными кадрами" v={`${o.cameras_total} / ${o.cameras_night}`} />
          <Tech k="Доля ИК-режима ночью" v={o.night_ir_share_avg != null ? `${Math.round(o.night_ir_share_avg * 100)}%` : "—"} />
          <Tech k="Нейросети" v={o.ai_available ? "CLIP, SegFormer, YOLO11, OCR — локально" : "недоступны (быстрый режим)"} />
          <Tech k="Инциденты по типам" v={Object.entries(o.incidents_open_by_type).map(([k, v]) => `${TYPE_RU[k] ?? k}: ${v}`).join(" · ")} />
        </dl>
      </Spoiler>
    </div>
  );
}

function Row({ k, now, prev, lowerIsBetter }: { k: string; now: string | number; prev: string | number; lowerIsBetter?: boolean }) {
  let delta: string | null = null;
  let tone = "text-muted";
  if (typeof now === "number" && typeof prev === "number" && prev !== 0) {
    const d = now - prev;
    delta = `${d > 0 ? "+" : ""}${d}`;
    tone = (lowerIsBetter ? d < 0 : d > 0) ? "text-ok" : d === 0 ? "text-muted" : "text-bad";
  }
  return (
    <tr>
      <td className="py-2 text-fg2">{k}</td>
      <td className="num py-2 text-right font-semibold text-fg">{now}{delta && <span className={`ml-2 text-xs font-medium ${tone}`}>{delta}</span>}</td>
      <td className="num py-2 text-right text-muted">{prev}</td>
    </tr>
  );
}

function Tech({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between gap-3 border-b border-line pb-1.5"><dt className="text-muted">{k}</dt><dd className="num text-right font-medium text-fg">{v}</dd></div>;
}
