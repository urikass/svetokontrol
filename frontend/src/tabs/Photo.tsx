import { useEffect, useRef, useState } from "react";
import { api, rub } from "../lib/api";
import { Badge, Btn, Card, Modal, Note, useErr } from "../components/ui";

const GOST = ["ROAD", "P1", "P2", "P3", "P4", "P5", "P6"];

const STATUS_TONE: Record<string, "sky" | "red" | "green" | "amber" | "slate"> = {
  notified: "sky",
  claim: "red",
  resolved_on_time: "green",
  resolved_overdue: "amber",
  ok: "green",
};

function fmtSec(sec: number | null | undefined): string {
  if (sec == null) return "—";
  const s = Math.max(0, sec);
  if (s < 60) return `${s.toFixed(1)} с`;
  if (s < 3600) return `${Math.floor(s / 60)} м ${Math.floor(s % 60)} с`;
  return `${(s / 3600).toFixed(1)} ч`;
}

export default function Photo() {
  const [res, setRes] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"ai" | "fast">("ai");
  const [gost, setGost] = useState("P4");
  const [useGiga, setUseGiga] = useState(true);
  const [dlValue, setDlValue] = useState<number>(10);
  const [dlUnit, setDlUnit] = useState<"sec" | "min" | "hour">("sec");
  const [street, setStreet] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [journal, setJournal] = useState<{ total: number; total_underpayment_rub: number; total_penalty_rub: number; items: any[] }>({
    total: 0, total_underpayment_rub: 0, total_penalty_rub: 0, items: [],
  });
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [modalItem, setModalItem] = useState<any | null>(null);
  const inp = useRef<HTMLInputElement>(null);
  const onErr = useErr();

  const deadlineSeconds = Math.max(1, dlValue * (dlUnit === "sec" ? 1 : dlUnit === "min" ? 60 : 3600));

  const loadJournal = () => api<any>("/photo-incidents").then(setJournal).catch(() => {});

  useEffect(() => { loadJournal(); }, []);

  // Живой тик 1 раз в секунду, пока есть активные таймеры/претензии
  useEffect(() => {
    const hasActive = journal.items.some((x) => x.status === "notified" || x.status === "claim");
    if (!hasActive) return;
    const t = setInterval(() => {
      const now = Date.now();
      setNowMs(now);
      // Если какой-то 'notified' перешагнул дедлайн — подтянем свежий статус 'claim' и штрафы с сервера
      const crossed = journal.items.some((x) => x.status === "notified" && new Date(x.deadline_at).getTime() <= now);
      if (crossed) loadJournal();
    }, 1000);
    return () => clearInterval(t);
  }, [journal.items]);

  const run = async (f: File) => {
    setPreview(URL.createObjectURL(f));
    setRes(null);
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", f);
      fd.append("gost_class", gost);
      fd.append("mode", mode);
      fd.append("use_gigachat", String(useGiga));
      fd.append("deadline_seconds", String(deadlineSeconds));
      if (street.trim()) fd.append("street_name", street.trim());
      const r = await fetch("/api/v1/check-photo", { method: "POST", body: fd });
      if (!r.ok) throw new Error((await r.json()).detail);
      const data = await r.json();
      setRes(data);
      await loadJournal();
    } catch (e) {
      onErr(e);
    } finally {
      setBusy(false);
      if (inp.current) inp.current.value = "";
    }
  };

  const clearAll = async () => {
    try {
      await fetch("/api/v1/photo-incidents", { method: "DELETE" });
      await loadJournal();
    } catch (e) { onErr(e); }
  };

  const deleteOne = async (id: number) => {
    try {
      await fetch(`/api/v1/photo-incidents/${id}`, { method: "DELETE" });
      await loadJournal();
    } catch (e) { onErr(e); }
  };

  const bad = res && !["day", "ok_lit", "ir_ok_lights_working", "lawn_skip_need_day_mask"].includes(res.verdict_code);

  return (
    <div className="space-y-5">
      <Card title="Живая проверка фото + кастомный таймер исправления">
        <div className="mb-3 grid gap-3 text-sm md:grid-cols-2 lg:grid-cols-4">
          <label className="block">
            <span className="text-xs text-slate-400">Режим ИИ</span>
            <select value={mode} onChange={(e) => setMode(e.target.value as any)} className="mt-1 w-full rounded bg-slate-800 px-2 py-1.5">
              <option value="ai">4 нейросети (OCR+CLIP+SegFormer+YOLO)</option>
              <option value="fast">Быстрый OpenCV (~0,1 с)</option>
            </select>
          </label>
          <label className="block">
            <span className="text-xs text-slate-400">Класс ГОСТ Р 52766</span>
            <select value={gost} onChange={(e) => setGost(e.target.value)} className="mt-1 w-full rounded bg-slate-800 px-2 py-1.5">
              {GOST.map((g) => <option key={g}>{g}</option>)}
            </select>
          </label>
          <div className="block">
            <span className="text-xs text-slate-400">Срок исправления (кастомный)</span>
            <div className="mt-1 flex gap-1.5">
              <input
                type="number"
                min={1}
                value={dlValue}
                onChange={(e) => setDlValue(Math.max(1, Number(e.target.value) || 1))}
                className="w-20 rounded bg-slate-800 px-2 py-1.5 text-center font-semibold"
              />
              <select value={dlUnit} onChange={(e) => setDlUnit(e.target.value as any)} className="rounded bg-slate-800 px-2 py-1.5">
                <option value="sec">сек</option>
                <option value="min">мин</option>
                <option value="hour">ч</option>
              </select>
            </div>
            <div className="mt-1 flex flex-wrap gap-1 text-[11px]">
              {[[10, "sec", "10 с"], [30, "sec", "30 с"], [60, "sec", "1 мин"], [24, "hour", "24 ч"]].map(([v, u, l]) => (
                <button
                  key={l as string}
                  type="button"
                  onClick={() => { setDlValue(v as number); setDlUnit(u as any); }}
                  className="rounded bg-slate-800/90 px-1.5 py-0.5 text-slate-300 hover:bg-slate-700"
                >{l as string}</button>
              ))}
            </div>
          </div>
          <label className="block">
            <span className="text-xs text-slate-400">Улица / объект (пусто = из имени файла)</span>
            <input
              type="text"
              value={street}
              onChange={(e) => setStreet(e.target.value)}
              placeholder="напр. ул. Ленина (или имя файла)"
              className="mt-1 w-full rounded bg-slate-800 px-2 py-1.5"
            />
            <label className="mt-1 flex items-center gap-1.5 text-xs text-slate-400">
              <input type="checkbox" checked={useGiga} onChange={(e) => setUseGiga(e.target.checked)} />
              Сверять с GigaChat Vision
            </label>
          </label>
        </div>

        <Note tone="sky">
          <b>Живой тест цикла ДО → ПОСЛЕ:</b> задайте срок (напр. <b>10 сек</b>), загрузите тёмное фото (напр. <code>lenina.jpg</code>) — откроется инцидент в отдельной таблице ниже и пойдёт таймер. Затем загрузите освещённое фото с <b>тем же именем файла</b> <code>lenina.jpg</code> (или тем же названием улицы) — система сама закроет инцидент как «Решён в срок» или «Решён с просрочкой»!
        </Note>

        <div
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); e.dataTransfer.files[0] && run(e.dataTransfer.files[0]); }}
          onClick={() => inp.current?.click()}
          className={`mt-3 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-8 text-center transition ${drag ? "border-amber-400 bg-amber-400/10" : "border-slate-700 hover:border-slate-500"}`}
        >
          <input ref={inp} type="file" accept="image/*" className="hidden" onChange={(e) => e.target.files?.[0] && run(e.target.files[0])} />
          <div className="text-3xl">📷</div>
          <div className="mt-1 font-semibold">Перетащите ночное фото улицы или нажмите</div>
          <div className="text-xs text-slate-400">результат автоматически попадёт в отдельную таблицу проверенных фото ниже (основной архив 562 камер не затрагивается)</div>
        </div>
        {busy && <div className="mt-3 animate-pulse text-sm text-amber-300">Анализ фото…</div>}
      </Card>

      {res?.incident_action_ru && (
        <div className={`rounded-xl border px-4 py-3 text-sm font-semibold ${
          res.incident_record?.status === "resolved_on_time" || res.incident_record?.status === "ok"
            ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
            : res.incident_record?.status === "claim" || res.incident_record?.status === "resolved_overdue"
              ? "border-red-500/50 bg-red-500/15 text-red-200"
              : "border-sky-500/50 bg-sky-500/15 text-sky-200"
        }`}>
          {res.incident_action_ru}
        </div>
      )}

      {/* ОТДЕЛЬНАЯ ТАБЛИЦА ЗАГРУЖЕННЫХ ФОТО СО ШТРАФАМИ И ЭКСПОРТОМ */}
      <Card
        title={`Отдельная таблица проверенных фото (${journal.total}) · санкции: ${rub(journal.total_underpayment_rub + journal.total_penalty_rub, 2)}`}
        right={
          <div className="flex flex-wrap gap-2">
            <a
              href="/api/v1/photo-incidents/export?format=xlsx"
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
            >Скачать со штрафами (XLSX)</a>
            <a
              href="/api/v1/photo-incidents/export?format=docx"
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
            >Акт ДО/ПОСЛЕ (DOCX)</a>
            {journal.total > 0 && (
              <Btn tone="ghost" onClick={clearAll}>Очистить</Btn>
            )}
          </div>
        }
      >
        {journal.items.length === 0 ? (
          <div className="py-4 text-center text-sm text-slate-500">
            Пока пусто — загрузите первое ночное фото выше, и оно появится здесь со своим таймером и экспортом в таблицу штрафов.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-2">Улица / файл</th>
                  <th className="py-2 pr-2">Статус</th>
                  <th className="py-2 pr-2">Срок / Таймер</th>
                  <th className="py-2 pr-2">Реакция / Просрочка</th>
                  <th className="py-2 pr-2">Проверок (дублей)</th>
                  <th className="py-2 pr-2">Штрафы (₽)</th>
                  <th className="py-2 pr-2">Фото ДО / ПОСЛЕ</th>
                  <th className="py-2"></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {journal.items.map((it) => {
                  const dlMs = new Date(it.deadline_at).getTime();
                  const liveRem = (dlMs - nowMs) / 1000;
                  const isActive = it.status === "notified" || it.status === "claim";
                  const fineSum = (it.underpayment_rub || 0) + (it.penalty_rub || 0);
                  return (
                    <tr key={it.id} className={it.status === "claim" ? "bg-red-950/35" : ""}>
                      <td className="py-2 pr-2">
                        <div className="font-semibold text-slate-100">{it.street_name}</div>
                        <div className="text-[11px] text-slate-500">ГОСТ {it.gost_class} · {it.detected_at.slice(11, 19)}</div>
                      </td>
                      <td className="py-2 pr-2">
                        <Badge tone={STATUS_TONE[it.status] || "slate"}>{it.status_ru}</Badge>
                      </td>
                      <td className="num py-2 pr-2">
                        <div>лимит: <b>{fmtSec(it.deadline_seconds)}</b></div>
                        {isActive && (
                          <div className={liveRem <= 0 ? "font-bold text-red-400" : "text-sky-300"}>
                            {liveRem > 0 ? `осталось ${fmtSec(liveRem)}` : `просрочка +${fmtSec(-liveRem)}`}
                          </div>
                        )}
                      </td>
                      <td className="num py-2 pr-2">
                        {it.resolved_at ? (
                          <>
                            <div>реакция: <b>{fmtSec(it.reaction_seconds)}</b></div>
                            {it.overdue_seconds > 0 && <div className="text-amber-300">+{fmtSec(it.overdue_seconds)}</div>}
                          </>
                        ) : (
                          <span className="text-slate-500">не закрыт</span>
                        )}
                      </td>
                      <td className="num py-2 pr-2">
                        {it.checks_count} {it.duplicates_suppressed > 0 && <span className="text-slate-400">(дублей: {it.duplicates_suppressed})</span>}
                      </td>
                      <td className="num py-2 pr-2">
                        <div className={fineSum > 0 ? "font-bold text-amber-300" : "text-slate-400"}>{rub(fineSum, 2)}</div>
                        {fineSum > 0 && <div className="text-[10px] text-slate-500">удерж. {it.underpayment_rub.toFixed(2)} + пени {it.penalty_rub.toFixed(2)}</div>}
                      </td>
                      <td className="py-2 pr-2">
                        <button
                          type="button"
                          onClick={() => setModalItem(it)}
                          className="rounded bg-slate-800 px-2 py-1 text-[11px] text-sky-300 hover:bg-slate-700"
                        >
                          {it.first_card_url && it.last_card_url && it.first_card_url !== it.last_card_url ? "ДО + ПОСЛЕ" : "Карточка"}
                        </button>
                      </td>
                      <td className="py-2 text-right">
                        <button
                          type="button"
                          onClick={() => deleteOne(it.id)}
                          title="Удалить запись"
                          className="rounded px-1.5 py-0.5 text-slate-500 hover:bg-slate-800 hover:text-red-400"
                        >✕</button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {preview && !res && !busy && <img src={preview} className="max-h-80 rounded-lg" />}

      {res && (
        <>
          <div className={`rounded-xl px-4 py-3 text-lg font-bold ${bad ? "bg-red-600/80" : "bg-emerald-600/70"}`}>{res.verdict_ru}</div>
          <img src={res.card_url} className="w-full rounded-xl border border-slate-800" />
          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Показатели">
              <div className="grid grid-cols-2 gap-2 text-sm">
                <div>Режим съёмки: <b>{res.regime}</b> {res.is_ir && <Badge tone="violet">ИК</Badge>}</div>
                <div>Равномерность U0: <b>{res.u0_img}</b> (норма ≥ {res.u0_norm})</div>
                <div>Доля тёмных участков: <b>{Math.round(res.dark_share * 100)}%</b></div>
                <div>Светящихся опор: <b>{res.lamp_blobs}</b></div>
                <div>Дефицит D: <b>{res.d_frame}</b></div>
                <div>Чернота вдали: <b>{Math.round(res.far_black_share * 100)}%</b></div>
                {res.persons != null && <div>Людей (YOLO): <b>{res.persons}</b> · авто: <b>{res.vehicles}</b></div>}
                {res.clip_night_prob != null && <div>CLIP «ночь»: <b>{Math.round(res.clip_night_prob * 100)}%</b></div>}
                {res.osd_time && <div>Время со штампа (OCR): <b>{res.osd_time}</b></div>}
                <div>Режим анализа: <b>{res.mode === "ai" ? "4 нейросети" : "OpenCV"}</b></div>
              </div>
              <p className="mt-3 text-sm text-slate-300">{res.explanation_ru}</p>
            </Card>
            <Card title="2-й уровень: GigaChat Vision">
              {res.gigachat.used && res.gigachat.verdict ? (
                <pre className="overflow-x-auto text-xs">{JSON.stringify(res.gigachat.verdict, null, 2)}</pre>
              ) : (
                <Note tone="sky">{res.gigachat.available ? `GigaChat не ответил (${res.gigachat.error ?? "нет данных"}) — вердикт выдан локальными моделями.` : "Ключ GIGACHAT_CREDENTIALS не задан — работает локальный fallback."}</Note>
              )}
            </Card>
          </div>
        </>
      )}

      <Modal open={!!modalItem} onClose={() => setModalItem(null)} title={modalItem && `${modalItem.street_name} — ${modalItem.status_ru}`}>
        {modalItem && (
          <div className="space-y-4 text-sm">
            <p className="text-slate-300">{modalItem.notes}</p>
            {modalItem.first_card_url && (
              <div>
                <div className="mb-1 text-xs font-semibold text-slate-400">ДО ({modalItem.first_verdict_ru})</div>
                <img src={modalItem.first_card_url} className="w-full rounded-lg border border-slate-800" />
              </div>
            )}
            {modalItem.last_card_url && modalItem.last_card_url !== modalItem.first_card_url && (
              <div>
                <div className="mb-1 text-xs font-semibold text-emerald-400">ПОСЛЕ ({modalItem.last_verdict_ru})</div>
                <img src={modalItem.last_card_url} className="w-full rounded-lg border border-emerald-700/60" />
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
