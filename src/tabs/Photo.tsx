import { useRef, useState } from "react";
import type { PhotoCheckResponse } from "../types/api";
import { Badge, Btn, Card, Note, useErr } from "../components/ui";

const GOST = ["ROAD", "P1", "P2", "P3", "P4", "P5", "P6"];

export default function Photo() {
  const [res, setRes] = useState<PhotoCheckResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"ai" | "fast">("ai");
  const [gost, setGost] = useState("P4");
  const [preview, setPreview] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const inp = useRef<HTMLInputElement>(null);
  const onErr = useErr();

  const run = async (f: File) => {
    setPreview(URL.createObjectURL(f)); setRes(null); setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", f); fd.append("gost_class", gost); fd.append("mode", mode); fd.append("use_gigachat", "true");
      const r = await fetch("/api/v1/check-photo", { method: "POST", body: fd });
      if (!r.ok) throw new Error((await r.json()).detail);
      setRes(await r.json());
    } catch (e) { onErr(e); } finally { setBusy(false); }
  };
  const bad = res && !["day", "ok_lit", "ir_ok_lights_working"].includes(res.verdict_code);

  return (
    <div className="space-y-5">
      <Card title="Живая проверка фото">
        <div className="mb-3 flex flex-wrap items-center gap-3 text-sm">
          <label>Режим:&nbsp;
            <select value={mode} onChange={(e) => setMode(e.target.value as any)} className="rounded bg-slate-800 px-2 py-1">
              <option value="ai">4 нейросети (OCR + CLIP + SegFormer + YOLO) + физика ГОСТ</option>
              <option value="fast">Быстрый (OpenCV, ~0,1 с)</option>
            </select>
          </label>
          <label>Класс ГОСТ Р 52766:&nbsp;
            <select value={gost} onChange={(e) => setGost(e.target.value)} className="rounded bg-slate-800 px-2 py-1">{GOST.map((g) => <option key={g}>{g}</option>)}</select>
          </label>
        </div>
        <div onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); e.dataTransfer.files[0] && run(e.dataTransfer.files[0]); }}
          onClick={() => inp.current?.click()}
          className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed p-10 text-center transition ${drag ? "border-amber-400 bg-amber-400/10" : "border-slate-700 hover:border-slate-500"}`}>
          <input ref={inp} type="file" accept="image/*" className="hidden" onChange={(e) => e.target.files?.[0] && run(e.target.files[0])} />
          <div className="text-4xl">📷</div>
          <div className="mt-2 font-semibold">Перетащите ночное фото улицы или нажмите</div>
          <div className="text-xs text-slate-400">кадр камеры, фото с телефона, из группы «Освещение города»</div>
        </div>
        {busy && <div className="mt-3 animate-pulse text-sm text-amber-300">Анализ… (первый запуск нейросетей может занять до минуты)</div>}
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
                <Note tone="sky">{res.gigachat.available ? `GigaChat не ответил (${res.gigachat.error ?? "нет данных"}) — вердикт выдан локальными моделями.` : "Ключ GIGACHAT_CREDENTIALS не задан — работает локальный fallback. Спорные кадры в боевом режиме уходят на второе мнение в GigaChat."}</Note>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
