import { useEffect, useState } from "react";
import { api } from "./lib/api";
import Overview from "./tabs/Overview";
import Incidents from "./tabs/Incidents";
import Lifecycle from "./tabs/Lifecycle";
import Tz from "./tabs/Tz";
import Photo from "./tabs/Photo";
import Economics from "./tabs/Economics";
import Acts from "./tabs/Acts";

const TABS = [
  ["overview", "Обзор"],
  ["incidents", "Инциденты"],
  ["lifecycle", "Жизненный цикл"],
  ["tz", "ТЗ контракта"],
  ["photo", "Проверка фото"],
  ["economics", "Экономика"],
  ["acts", "Претензионный отчёт"],
] as const;
type Tab = (typeof TABS)[number][0];

export default function App() {
  const [tab, setTab] = useState<Tab>(() => (location.hash.slice(1) as Tab) || "overview");
  const [health, setHealth] = useState<{ ai_available: boolean; gigachat_available: boolean } | null>(null);
  useEffect(() => { api<typeof health>("/health").then(setHealth).catch(() => setHealth(null)); }, []);
  useEffect(() => { location.hash = tab; }, [tab]);

  return (
    <div className="min-h-screen text-slate-200">
      <header className="sticky top-0 z-40 border-b border-slate-800 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-4 px-4 py-3">
          <div className="flex items-center gap-2">
            <div className="h-7 w-7 rounded-full bg-amber-400 shadow-[0_0_20px_4px_rgba(251,191,36,.45)]" />
            <div>
              <div className="text-lg font-bold leading-none">Светоконтроль</div>
              <div className="text-[11px] text-slate-400">контроль наружного освещения по камерам «Безопасного города»</div>
            </div>
          </div>
          <nav className="flex flex-wrap gap-1">
            {TABS.map(([id, label]) => (
              <button key={id} onClick={() => setTab(id)}
                className={`rounded-lg px-3 py-1.5 text-sm ${tab === id ? "bg-amber-400 font-semibold text-slate-950" : "text-slate-300 hover:bg-slate-800"}`}>
                {label}
              </button>
            ))}
          </nav>
          <div className="ml-auto flex gap-2 text-[11px]">
            <span className={`rounded px-2 py-1 ${health?.ai_available ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-800 text-slate-400"}`}>
              4 нейросети: {health?.ai_available ? "локально" : "нет"}
            </span>
            <span className={`rounded px-2 py-1 ${health?.gigachat_available ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-800 text-slate-400"}`}>
              GigaChat: {health?.gigachat_available ? "подключён" : "fallback"}
            </span>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-4 py-6">
        {tab === "overview" && <Overview go={setTab} />}
        {tab === "incidents" && <Incidents />}
        {tab === "lifecycle" && <Lifecycle />}
        {tab === "tz" && <Tz />}
        {tab === "photo" && <Photo />}
        {tab === "economics" && <Economics />}
        {tab === "acts" && <Acts />}
      </main>
      <footer className="mx-auto max-w-7xl px-4 pb-8 text-[11px] text-slate-500">
        Пилот на архиве АПК «Безопасный город» (разовый снимок 562 камер). Ход устранения инцидентов моделируется демо-часами;
        lamp_outage — «подозрение на отказ» по одному кадру. КантКод 2026 · трек 02.
      </footer>
    </div>
  );
}
