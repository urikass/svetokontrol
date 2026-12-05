import { useEffect, useState, type FormEvent } from "react";
import { api, post } from "./lib/api";
import type { AuthUser, DemoAccount, LoginResponse } from "./types/api";
import { Btn, Icon, inputCls, Logo } from "./components/ui";

/** Пароли демо-аккаунтов известны только клиенту (API отдаёт список без паролей). */
const DEMO_PASSWORDS: Record<string, string> = { operator: "sveto2026", director: "sveto2026", admin: "admin" };
const DEMO_FALLBACK: DemoAccount[] = [
  { username: "operator", full_name: "Смирнова Е.А.", role: "operator", role_label: "Инженер-оператор МКУ «КСЗ»" },
  { username: "director", full_name: "Петров А.В.", role: "director", role_label: "Руководитель отдела контроля МКУ «КСЗ»" },
  { username: "admin", full_name: "Администратор АПК «БГ»", role: "admin", role_label: "Администратор закрытого контура" },
];

export default function Login({ onLogin, theme, toggleTheme }: { onLogin: (token: string, u: AuthUser) => void; theme: string; toggleTheme: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState<DemoAccount[]>(DEMO_FALLBACK);

  useEffect(() => { api<DemoAccount[]>("/auth/demo-accounts").then((d) => d.length && setDemo(d)).catch(() => {}); }, []);

  const login = async (u: string, p: string) => {
    setBusy(true); setErr("");
    try {
      const r = await post<LoginResponse>("/auth/login", { username: u, password: p });
      onLogin(r.token, r.user);
    } catch (e) {
      setErr(e instanceof Error && e.message !== "401" ? e.message : "Неверный логин или пароль");
    } finally { setBusy(false); }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); login(username.trim(), password); };

  return (
    <div className="relative flex min-h-screen items-center justify-center px-4 py-10">
      <button onClick={toggleTheme} aria-label="Сменить тему" className="absolute right-4 top-4 rounded-md p-2 text-muted hover:bg-subtle hover:text-fg">
        {theme === "light" ? Icon.moon : Icon.sun}
      </button>
      <div className="w-full max-w-[400px]">
        <div className="mb-6 flex flex-col items-center text-center">
          <Logo size={76} />
          <h1 className="mt-4 text-2xl font-semibold text-fg">Светоконтроль</h1>
          <p className="mt-1 text-sm text-muted">Контроль наружного освещения по камерам «Безопасного города»</p>
        </div>
        <form onSubmit={submit} className="space-y-4 rounded-xl border border-line bg-panel p-6 shadow-[var(--shadow)]">
          <label className="block text-sm font-medium text-fg">Логин
            <input autoFocus value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" className={`${inputCls} mt-1.5 block w-full`} />
          </label>
          <label className="block text-sm font-medium text-fg">Пароль
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" className={`${inputCls} mt-1.5 block w-full`} />
          </label>
          {err && <div className="rounded-lg border border-bad-line bg-bad-bg px-3 py-2 text-[13px] text-bad">{err}</div>}
          <div className="[&>button]:w-full [&>button]:justify-center">
            <Btn type="submit" disabled={busy || !username || !password}>{busy ? "Вход…" : "Войти"}</Btn>
          </div>
          <div className="flex items-center justify-center gap-1.5 text-xs text-muted">{Icon.lock} Закрытый контур · локальный ИИ, без внешних сетей</div>
        </form>
        <div className="mt-5 rounded-xl border border-line bg-panel p-4">
          <div className="mb-2 text-xs font-medium uppercase tracking-wide text-faint">Быстрый демо-вход</div>
          <div className="space-y-1.5">
            {demo.map((a) => (
              <button key={a.username} disabled={busy} onClick={() => { setUsername(a.username); setPassword(DEMO_PASSWORDS[a.username] ?? ""); login(a.username, DEMO_PASSWORDS[a.username] ?? ""); }}
                className="flex w-full items-center justify-between rounded-lg border border-line px-3 py-2 text-left transition hover:bg-subtle disabled:opacity-50">
                <span><span className="block text-sm font-medium text-fg">{a.full_name}</span><span className="block text-xs text-muted">{a.role_label}</span></span>
                <span className="text-xs text-faint">{a.username}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
