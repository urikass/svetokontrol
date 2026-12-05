import { useEffect, useRef, useState } from "react";
import { api, del, download, dtRu, fmtSec, img, LC_TONE, postForm } from "../lib/api";
import type { AppSettings, PhotoCheckResponse, PhotoIncident, PhotoIncidentsResponse } from "../types/api";
import { Badge, Btn, Card, Icon, Modal, Segmented, Spoiler, useErr } from "../components/ui";
import type { Go } from "../App";

const OK_VERDICTS = ["day", "ok_lit", "ir_ok_lights_working", "lawn_skip_need_day_mask"];
const EMPTY: PhotoIncidentsResponse = { total: 0, summary: { resolved_on_time: 0, resolved_overdue: 0, overdue_open: 0, in_progress: 0, ok: 0, total_overdue_seconds: 0 }, items: [] };

export default function Photo({ go }: { go: Go }) {
  const [res, setRes] = useState<PhotoCheckResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"detailed" | "fast">("detailed");
  const [preview, setPreview] = useState<string | null>(null);
  const [drag, setDrag] = useState(false);
  const [journal, setJournal] = useState<PhotoIncidentsResponse>(EMPTY);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [modalItem, setModalItem] = useState<PhotoIncident | null>(null);
  const inp = useRef<HTMLInputElement>(null);
  const onErr = useErr();

  const loadJournal = () => api<PhotoIncidentsResponse>("/photo-incidents").then(setJournal).catch(() => {});
  useEffect(() => {
    loadJournal();
    api<AppSettings>("/settings").then((s) => setMode(s.photo_mode === "fast" ? "fast" : "detailed")).catch(() => {});
  }, []);

  // Живой таймер, пока есть незакрытые записи
  useEffect(() => {
    if (!journal.items.some((x) => x.status === "notified" || x.status === "claim")) return;
    const t = setInterval(() => {
      const now = Date.now();
      setNowMs(now);
      if (journal.items.some((x) => x.status === "notified" && new Date(x.deadline_at).getTime() <= now)) loadJournal();
    }, 1000);
    return () => clearInterval(t);
  }, [journal.items]);

  // Срок, объект (из имени файла) и норматив бэкенд берёт из «Настроек», режим можно переключать прямо здесь
  const run = async (f: File) => {
    setPreview(URL.createObjectURL(f)); setRes(null); setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", f);
      fd.append("mode", mode);
      setRes(await postForm<PhotoCheckResponse>("/check-photo", fd));
      await loadJournal();
    } catch (e) { onErr(e); } finally {
      setBusy(false);
      if (inp.current) inp.current.value = "";
    }
  };

  const clearAll = async () => { if (confirm("Очистить таблицу проверенных фото?")) { try { await del("/photo-incidents"); await loadJournal(); } catch (e) { onErr(e); } } };
  const deleteOne = async (id: number) => { try { await del(`/photo-incidents/${id}`); await loadJournal(); } catch (e) { onErr(e); } };
  const exp = (fmt: "docx" | "xlsx") => download(`/api/v1/photo-incidents/export?format=${fmt}`, `vedomost_faktov.${fmt}`).catch(onErr);

  const isCamFault = res?.verdict_code === "camera_fault";
  const ok = res ? OK_VERDICTS.includes(res.verdict_code) : false;
  const rec = res?.incident_record;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg">Проверка фото</h1>
          <p className="text-sm text-muted">Загрузите ночное фото улицы — система оценит освещение и сама отследит срок устранения.</p>
        </div>
        <div className="flex items-center gap-2 text-sm">
          <span className="text-xs text-muted">Режим анализа:</span>
          <Segmented value={mode} onChange={setMode} options={[["detailed", "Подробный"], ["fast", "Быстрый"]] as const} />
        </div>
      </div>

      <div
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); e.dataTransfer.files[0] && run(e.dataTransfer.files[0]); }}
        onClick={() => !busy && inp.current?.click()}
        className={`flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed bg-panel px-6 py-12 text-center transition ${drag ? "border-info bg-info-bg" : "border-line-strong hover:border-muted"}`}
      >
        <input ref={inp} type="file" accept="image/*" className="hidden" onChange={(e) => e.target.files?.[0] && run(e.target.files[0])} />
        <div className="text-muted">{Icon.upload}</div>
        <div className="mt-3 text-[15px] font-medium text-fg">{busy ? "Анализ фото…" : "Перетащите фото сюда или нажмите, чтобы выбрать"}</div>
        <div className="mt-1 text-xs text-muted">JPG или PNG · название объекта берётся из имени файла</div>
      </div>

      {preview && busy && <img src={preview} className="max-h-72 rounded-xl border border-line opacity-60" />}

      {res && (
        <div className="space-y-4">
          <div className={`rounded-xl border px-5 py-4 ${isCamFault ? "border-warn-line bg-warn-bg" : ok ? "border-ok-line bg-ok-bg" : "border-bad-line bg-bad-bg"}`}>
            <div className={`text-lg font-semibold ${isCamFault ? "text-warn" : ok ? "text-ok" : "text-bad"}`}>{res.verdict_ru}</div>
            {res.incident_action_ru && <div className="mt-1 text-sm text-fg2">{res.incident_action_ru}</div>}
          </div>
          <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
            <img src={img(res.card_url)} className="w-full rounded-xl border border-line" />
            <Card title={res.street_name ?? res.filename}>
              <p className="text-sm text-fg2">{res.explanation_ru}</p>
              <dl className="mt-4 space-y-2 text-sm">
                <Ind k="Светящихся опор в кадре" v={String(res.lamp_blobs)} />
                <Ind k="Тёмных участков" v={`${Math.round(res.dark_share * 100)}%`} />
                <Ind k="Равномерность освещения" v={`${res.u0_img} (норма от ${res.u0_norm})`} />
                <Ind k="Съёмка" v={res.is_ir ? "ночная, ИК-подсветка камеры" : res.regime === "day" ? "дневная" : "ночная, цветная"} />
                {res.osd_time && <Ind k="Время на кадре" v={dtRu(res.osd_time)} />}
              </dl>
              {rec && <div className="mt-4"><Badge tone={LC_TONE[rec.status] ?? "neutral"}>{rec.status_ru}</Badge></div>}
            </Card>
          </div>
        </div>
      )}

      <Card pad={false}
        title={`Проверенные фото (${journal.total})`}
        right={
          <div className="flex flex-wrap gap-2">
            <Btn size="sm" tone="ghost" onClick={() => exp("docx")}>Выгрузить ведомость фактов (DOCX)</Btn>
            <Btn size="sm" tone="ghost" onClick={() => exp("xlsx")}>XLSX</Btn>
            {journal.total > 0 && <Btn size="sm" tone="ghost" onClick={clearAll}>Очистить</Btn>}
          </div>
        }
      >
        {journal.items.length === 0 ? (
          <div className="px-5 pb-6 pt-2 text-sm text-muted">Пока пусто. Загрузите тёмное фото — откроется запись со сроком. Затем загрузите светлое фото с тем же именем файла — запись закроется как «Выполнено в срок» или «Выполнено с просрочкой».</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-y border-line bg-subtle text-xs text-muted">
                <tr>{["Объект", "Статус работ", "Срок", "Реакция / просрочка", "Проверок", "Фото", ""].map((h) => <th key={h} className="px-4 py-2.5 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-line">
                {journal.items.map((it) => {
                  const liveRem = (new Date(it.deadline_at).getTime() - nowMs) / 1000;
                  const active = it.status === "notified" || it.status === "claim";
                  return (
                    <tr key={it.id} className={it.status === "claim" ? "bg-bad-bg" : ""}>
                      <td className="px-4 py-2.5">
                        <div className="font-medium text-fg">{it.street_name}</div>
                        <div className="num text-xs text-muted">обнаружено {it.detected_at.slice(11, 19)}</div>
                      </td>
                      <td className="px-4 py-2.5"><Badge tone={LC_TONE[it.status] ?? "neutral"}>{it.status_ru}</Badge></td>
                      <td className="num px-4 py-2.5 text-xs text-fg2">
                        {it.status === "ok" ? "—" : <>срок {fmtSec(it.deadline_seconds)}
                          {active && <div className={liveRem <= 0 ? "font-semibold text-bad" : "text-info"}>{liveRem > 0 ? `осталось ${fmtSec(liveRem)}` : `просрочка ${fmtSec(-liveRem)}`}</div>}</>}
                      </td>
                      <td className="num px-4 py-2.5 text-xs text-fg2">
                        {it.resolved_at && it.status !== "ok" ? <>за {fmtSec(it.reaction_seconds)}{it.overdue_seconds > 0 && <div className="text-warn">просрочка {fmtSec(it.overdue_seconds)}</div>}</> : <span className="text-muted">{it.status === "ok" ? "нарушений нет" : "не устранено"}</span>}
                      </td>
                      <td className="num px-4 py-2.5 text-xs text-fg2">{it.checks_count}{it.duplicates_suppressed > 0 && <span className="text-muted"> · дублей не отправлено: {it.duplicates_suppressed}</span>}</td>
                      <td className="px-4 py-2.5">
                        <button onClick={() => setModalItem(it)} className="rounded-md border border-line px-2 py-0.5 text-xs text-fg2 hover:bg-subtle">
                          {it.first_card_url && it.last_card_url && it.first_card_url !== it.last_card_url ? "До и после" : "Открыть"}
                        </button>
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <button onClick={() => deleteOne(it.id)} title="Удалить запись" aria-label="Удалить запись" className="rounded px-1.5 text-lg leading-none text-muted hover:text-bad">×</button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="border-t border-line px-5 py-3 text-xs">
          <button onClick={() => go("settings")} className="text-muted hover:text-fg hover:underline">Изменить срок или режим в Настройках →</button>
        </div>
      </Card>

      {res && (
        <Spoiler title="Технические показатели анализа (для администратора)">
          <dl className="grid gap-x-8 gap-y-2 text-sm md:grid-cols-2">
            <Ind k="Режим анализа" v={res.mode_label_ru ?? (res.mode === "ai" ? "Подробный" : "Быстрый")} />
            <Ind k="Режим съёмки" v={res.regime} />
            <Ind k="Дефицит D" v={String(res.d_frame)} />
            <Ind k="Чернота вдали" v={`${Math.round(res.far_black_share * 100)}%`} />
            {res.persons != null && <Ind k="Людей / авто в кадре" v={`${res.persons} / ${res.vehicles}`} />}
            {res.clip_night_prob != null && <Ind k="Вероятность «ночь»" v={`${Math.round(res.clip_night_prob * 100)}%`} />}
            <Ind k="Код вердикта" v={res.verdict_code} />
          </dl>
        </Spoiler>
      )}

      <Modal open={!!modalItem} onClose={() => setModalItem(null)} title={modalItem && `${modalItem.street_name} — ${modalItem.status_ru}`}>
        {modalItem && (
          <div className="space-y-4 text-sm">
            {modalItem.notes && <p className="text-fg2">{modalItem.notes}</p>}
            {modalItem.first_card_url && (
              <div>
                <div className="mb-1 text-xs font-medium text-muted">До: {modalItem.first_verdict_ru}</div>
                <img src={img(modalItem.first_card_url)} className="w-full rounded-lg border border-line" />
              </div>
            )}
            {modalItem.last_card_url && modalItem.last_card_url !== modalItem.first_card_url && (
              <div>
                <div className="mb-1 text-xs font-medium text-ok">После: {modalItem.last_verdict_ru}</div>
                <img src={img(modalItem.last_card_url)} className="w-full rounded-lg border border-ok-line" />
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}

function Ind({ k, v }: { k: string; v: string }) {
  return <div className="flex justify-between gap-3 border-b border-line pb-1.5"><dt className="text-muted">{k}</dt><dd className="num text-right font-medium text-fg">{v}</dd></div>;
}
