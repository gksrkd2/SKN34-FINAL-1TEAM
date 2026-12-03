"use client";
// 실측 요청 한 건 요약 칸: 이름 바꾸기 · 요약(실측 · 집 · 조건 · 가견적 · 공사 시작 · 고객 메모 · 받은 때) · 채팅 열기 · 제안 · 수락.
// 작업함 실측 일정 칸의 창(ScheduleChip)과 업체 채팅 오른쪽 칸(ThreadSide)이 같이 써요. 값은 GET /vendor/visits/{id} 그대로예요.
// 수락 · 제안은 고객이 고른 반나절을 잡아 둔 요청(picked)에서만 서버가 받아요(POST /accept · /propose, 멱등 키).
// 제안 후보 반나절은 서버가 고른 것(propose_options)만 보여요.
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import type { VendorVisitV3 } from "@/lib/api/vendor";
import { call, errorText } from "@/lib/backend/client";
import { dateShort, dueText, halfDayText, timeSeoul, won } from "@/lib/format";
import { gradeLabel } from "@/lib/labels";
import { enc, newKey, send } from "../send";
import { PROPOSE_REASONS } from "../text";
import { useSchedName, writeName } from "./schedName";
import s from "./VisitPanel.module.css";

type Half = "am" | "pm";
const HALF = { am: "오전", pm: "오후" } as const;
const slotKey = (d: string, h: string) => `${d}|${h}`;

export function VisitPanel({ visitId, area, initial = null, now, inChat = false, onDone, onClose }: {
  visitId: string;
  /** 기본 이름(지역 · 면적). 없으면 요약의 집 줄로 써요 */
  area?: string | null;
  /** 이미 읽은 요약(없으면 처음 그릴 때 읽어요) */
  initial?: VendorVisitV3 | null;
  /** 기한 글을 만들 지금 시각(서버 값) */
  now: string;
  /** 채팅 옆 칸: '채팅 열기' 대신 상태 태그만 */
  inChat?: boolean;
  /** 수락 · 제안을 보낸 뒤 */
  onDone?: () => void;
  /** 창 닫기(창 안에서 쓸 때만) */
  onClose?: () => void;
}) {
  const router = useRouter();
  const name = useSchedName(visitId);
  const [info, setInfo] = useState<VendorVisitV3 | null>(initial);
  const [loadErr, setLoadErr] = useState(false);
  const [draft, setDraft] = useState("");
  const [mode, setMode] = useState<"view" | "propose">("view");
  const [reason, setReason] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [idem, setIdem] = useState(newKey);

  const load = () => {
    setLoadErr(false);
    call<VendorVisitV3>("GET", `/vendor/visits/${enc(visitId)}`).then(setInfo).catch(() => setLoadErr(true));
  };
  useEffect(() => { if (!initial) load(); }, [visitId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (initial) setInfo(initial); }, [initial]);

  const base = (area ?? info?.area_label ?? "").replace(/공급\s*|전용\s*/, "");
  const shown = name || base;
  useEffect(() => { setDraft(shown); }, [shown]);

  const b = info?.booked ?? null;
  const hold = info?.status === "picked";
  const due = hold && b?.hold_until ? `${dueText(b.hold_until, { now, relative: true })} 수락` : null;
  const thread = info?.thread_id ?? null;

  const saveName = (v: string | null) => {
    const t = v?.trim() ?? "";
    writeName(visitId, t && t !== base ? t : null);
    setDraft(t || base);
  };

  async function post(path: string, body?: unknown) {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await send("POST", `/vendor/visits/${enc(visitId)}/${path}`, body, { idem });
      onDone?.();
      setMode("view");
      router.refresh();
      load();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
      setIdem(newKey());
    }
  }
  function propose() {
    if (!reason) return setErr("이유를 골라 주세요.");
    if (reason === "other" && !note.trim()) return setErr("이유를 한 줄로 적어 주세요.");
    if (!picked.length) return setErr("반나절을 1개 이상 골라 주세요.");
    const slots = picked.map((k) => { const [d, h] = k.split("|"); return { day: d, half: h }; });
    void post("propose", { reason_code: reason, note: reason === "other" ? note.trim() : null, slots });
  }

  const rows: [string, string | null][] = [
    ["실측", b ? `${dateShort(b.day)} ${HALF[b.half as Half] ?? ""}${hold ? " · 잡아 둠" : ""}${due ? ` · ${due}` : ""}` : "—"],
    ["집", info?.area_label ?? (area || null)],
    ["조건", info ? info.home_text ?? info.home ?? null : null],
    ["가견적", info?.estimate_total != null ? `${won(info.estimate_total)}${info.grade ? ` · ${gradeLabel(info.grade)}` : ""}` : null],
    ["공사 시작", info?.work_wish_on ? dateShort(info.work_wish_on) : null],
    ["고객 메모", info?.message ?? null],
    ["받은 때", info ? `${dateShort(info.received_at)} ${timeSeoul(info.received_at)}` : null],
  ];
  const options = info?.propose_options ?? [];
  const tone = (info?.state?.icon as string | undefined) ?? (hold ? "wait" : "ok");

  return (
    <div className={s.panel}>
      <div className={s.head}>
        <span className={`${s.tag} ${s[`t_${tone}`] ?? ""}`}>{info?.state?.label ?? (hold ? "날짜 수락" : "실측")}</span>
        {onClose ? <button type="button" className={s.x} onClick={onClose} aria-label="닫기">×</button> : null}
      </div>
      <form className={s.name} onSubmit={(e) => { e.preventDefault(); saveName(draft); }}>
        <input className={s.input} value={draft} maxLength={30} onChange={(e) => setDraft(e.target.value)} aria-label="일정 이름" />
        {name ? <button type="button" className={s.btn} onClick={() => saveName(null)}>원래 이름</button> : null}
        <button type="submit" className={`${s.btn} ${s.pri}`} disabled={(draft.trim() || base) === shown}>저장</button>
      </form>

      {mode === "view" ? (
        <dl className={s.rows}>
          {rows.filter(([, v]) => v).map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="mj-num">{v}</dd></div>)}
        </dl>
      ) : (
        <div className={s.prop}>
          <fieldset className={s.set}>
            <legend>이유</legend>
            <div className={s.chips}>
              {PROPOSE_REASONS.map((r) => (
                <button key={r.key} type="button" className={s.chip} aria-pressed={reason === r.key} onClick={() => { setReason(r.key); setErr(null); }}>{r.label}</button>
              ))}
            </div>
            {reason === "other" ? <input className={s.input} value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} aria-label="그 밖 이유" /> : null}
          </fieldset>
          <fieldset className={s.set}>
            <legend>제안할 반나절 · 3개까지</legend>
            <div className={s.chips}>
              {options.length ? options.map((o) => {
                const k = slotKey(o.day, o.half);
                const on = picked.includes(k);
                return (
                  <button key={k} type="button" className={`${s.chip} mj-num`} aria-pressed={on} disabled={!on && picked.length >= 3}
                    onClick={() => { setPicked(on ? picked.filter((x) => x !== k) : [...picked, k]); setErr(null); }}>
                    {halfDayText(o.day, o.half as Half)}
                  </button>
                );
              }) : <span className={s.muted}>고를 수 있는 반나절이 없어요.</span>}
            </div>
          </fieldset>
        </div>
      )}

      {loadErr ? <p className={s.err}>내용을 불러오지 못했어요. <button type="button" className={s.link} onClick={load}>다시</button></p> : null}
      {err ? <p className={s.err} role="alert">{err}</p> : null}

      <div className={inChat ? `${s.acts} ${s.acts2}` : s.acts}>
        {mode === "view" ? (
          <>
            {inChat ? null : <button type="button" className={s.btn} disabled={!thread} onClick={() => thread && router.push(`/chat/${enc(thread)}`)}>채팅 열기</button>}
            <button type="button" className={s.btn} disabled={!hold || busy} onClick={() => { setMode("propose"); setErr(null); }}>제안</button>
            <button type="button" className={`${s.btn} ${s.pri}`} disabled={!hold || busy} onClick={() => void post("accept")}>{busy ? "보내는 중" : "수락"}</button>
          </>
        ) : (
          <>
            <button type="button" className={s.btn} disabled={busy} onClick={() => { setMode("view"); setErr(null); }}>뒤로</button>
            <button type="button" className={`${s.btn} ${s.pri} ${inChat ? "" : s.span2}`} disabled={busy} onClick={propose}>{busy ? "보내는 중" : picked.length ? `${picked.length}개 제안 보내기` : "제안 보내기"}</button>
          </>
        )}
      </div>
    </div>
  );
}
