import { useCallback, useEffect, useState } from "react";
import { api, AUTH_EXPIRED, getToken, post, setToken } from "./lib/api";
import type { AuthUser, HealthResponse } from "./types/api";
import { Icon, Logo } from "./components/ui";
import Login from "./Login";
import Overview from "./tabs/Overview";
import Incidents from "./tabs/Incidents";
import Lifecycle from "./tabs/Lifecycle";
import Photo from "./tabs/Photo";
import Economics from "./tabs/Economics";
import Acts from "./tabs/Acts";
import Settings from "./tabs/Settings";

const TABS = [
  ["overview", "Главная"],
  ["incidents", "Инциденты"],
  ["control", "Контроль сроков"],
  ["photo", "Проверка фото"],
  ["acts", "Отчёты"],
  ["economics", "Экономика"],
  ["settings", "Настройки"],
] as const;
export type Tab = (typeof TABS)[number][0];
export type Go = (tab: Tab, params?: Record<string, string>) => void;

/* ---------- маршрут в hash: #incidents?type=lamp_outage ---------- */
function parseHash(): { tab: Tab; params: URLSearchParams } {
  const [t, q] = location.hash.slice(1).split("?");
  const alias: Record<string, Tab> = { lifecycle: "control", tz: "settings" };
  const tab = (alias[t] ?? t) as Tab;
  return { tab: TABS.some(([id]) => id === tab) ? tab : "overview", params: new URLSearchParams(q ?? "") };
}

/** route из API (/incidents?incident_type=lamp_outage, /control?status=claim) → вкладка + фильтр. */
export function routeToTab(route: string): [Tab, Record<string, string>] {
  const [path, q] = route.replace(/^\//, "").split("?");
  const p = Object.fromEntries(new URLSearchParams(q ?? ""));
  if (path.startsWith("incidents")) return ["incidents", { type: p.incident_type ?? "" }];
  if (path.startsWith("control") || path.startsWith("lifecycle")) return ["control", { status: p.status ?? "" }];
  return [(path as Tab) || "overview", p];
}

/* ---------- тема: светлая по умолчанию ---------- */
const THEME_KEY = "sk-theme";
export function useTheme() {
  const [theme, setTheme] = useState<"light" | "dark">(() => (localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light"));
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem(THEME_KEY, theme);
  }, [theme]);
  return [theme, setTheme] as const;
}

export default function App() {
  const [theme, setTheme] = useTheme();
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checking, setChecking] = useState(!!getToken());
  const [route, setRoute] = useState(parseHash);
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    const onHash = () => setRoute(parseHash());
    const onExpired = () => { setToken(null); setUser(null); };
    window.addEventListener("hashchange", onHash);
    window.addEventListener(AUTH_EXPIRED, onExpired);
    return () => { window.removeEventListener("hashchange", onHash); window.removeEventListener(AUTH_EXPIRED, onExpired); };
  }, []);

  useEffect(() => {
    if (!getToken()) return;
    api<{ user: AuthUser }>("/auth/me").then((r) => setUser(r.user)).catch(() => setToken(null)).finally(() => setChecking(false));
  }, []);

  useEffect(() => { if (user) api<HealthResponse>("/health").then(setHealth).catch(() => setHealth(null)); }, [user]);

  const go: Go = useCallback((tab, params) => {
    const q = params ? new URLSearchParams(Object.entries(params).filter(([, v]) => v)).toString() : "";
    location.hash = q ? `${tab}?${q}` : tab;
    window.scrollTo({ top: 0 });
  }, []);

  const logout = async () => {
    try { await post("/auth/logout"); } catch { /* сессия уже недействительна */ }
    setToken(null);
    setUser(null);
  };

  const toggleTheme = () => setTheme(theme === "light" ? "dark" : "light");

  if (checking) return <div className="flex min-h-screen items-center justify-center text-sm text-muted">Проверка сессии…</div>;
  if (!user) return <Login onLogin={(token, u) => { setToken(token); setUser(u); }} theme={theme} toggleTheme={toggleTheme} />;

  const { tab, params } = route;
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-40 border-b border-line bg-panel/95 backdrop-blur">
        <div className="mx-auto flex max-w-7xl items-center gap-4 px-5 pt-2.5 pb-1.5">
          <button onClick={() => go("overview")} className="flex shrink-0 items-center gap-2.5">
            <Logo />
            <span className="text-[17px] font-semibold tracking-tight text-fg">Светоконтроль</span>
          </button>
          <span className="hidden items-center gap-1.5 rounded-md border border-ok-line bg-ok-bg px-2 py-1 text-xs font-medium text-ok sm:inline-flex" title="Все нейросети работают на сервере заказчика, без выхода во внешние сети">
            {Icon.lock}{health?.contour_label ?? "Закрытый контур · локальный ИИ"}
          </span>
          <div className="ml-auto flex shrink-0 items-center gap-3">
            <button onClick={toggleTheme} title={theme === "light" ? "Тёмная тема" : "Светлая тема"} aria-label="Сменить тему"
              className="rounded-md p-1.5 text-muted hover:bg-subtle hover:text-fg">{theme === "light" ? Icon.moon : Icon.sun}</button>
            <div className="hidden text-right leading-tight md:block">
              <div className="text-[13px] font-medium text-fg">{user.full_name}</div>
              <div className="text-[11px] text-muted">{user.role_label}</div>
            </div>
            <button onClick={logout} className="rounded-md border border-line px-2.5 py-1 text-[13px] font-medium text-fg hover:bg-subtle">Выйти</button>
          </div>
        </div>
        <nav className="mx-auto flex max-w-7xl gap-0.5 overflow-x-auto px-4 pb-1.5">
          {TABS.map(([id, label]) => (
            <button key={id} onClick={() => go(id)}
              className={`relative shrink-0 rounded-md px-3 py-1.5 text-sm font-medium transition ${tab === id ? "text-fg after:absolute after:inset-x-3 after:-bottom-1.5 after:h-0.5 after:rounded-full after:bg-fg" : "text-muted hover:bg-subtle hover:text-fg"}`}>
              {label}
            </button>
          ))}
        </nav>
      </header>
      <main className="mx-auto max-w-7xl px-5 py-6">
        {tab === "overview" && <Overview go={go} />}
        {tab === "incidents" && <Incidents key={params.get("type") ?? ""} initialType={params.get("type") ?? "lamp_outage"} />}
        {tab === "control" && <Lifecycle key={params.get("status") ?? ""} initialStatus={params.get("status") ?? ""} />}
        {tab === "photo" && <Photo go={go} />}
        {tab === "acts" && <Acts />}
        {tab === "economics" && <Economics />}
        {tab === "settings" && <Settings theme={theme} setTheme={setTheme} />}
      </main>
      <footer className="mx-auto max-w-7xl px-5 pb-8 text-xs text-faint">
        Пилот на архиве АПК «Безопасный город» (разовый снимок 562 камер). Ход устранения моделируется демо-часами. КантКод 2026 · трек 02.
      </footer>
    </div>
  );
}
