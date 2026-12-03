"use client";
// 날짜 수락 단계(시안 11-30): 가운데 = 그 달 달력(날마다 오전 · 오후 칸) — 고객이 고른 반나절 · 보낸 기간 · 잡힌 일정 · 쉬는 날,
// 오른쪽 = 현장 정보 · 고른 날 · 수락 단추. 수락 · 다른 날 제안은 잡아 둔 요청(picked)에서만 서버가 받아요(POST /accept · /propose, 멱등 키).
// 다른 날 제안은 달력에서 서버가 준 고를 거리(propose_options) 칸만 눌러 골라요. 못 받아요는 기간 답하기와 같은 창.
// kind="booked"(실측 예정): 같은 자리에서 고객의 일정 바꾸기 요청을 받거나(POST /changes/{id}/accept) 달력 빈칸으로 다른 날을 내요(/changes/{id}/propose). 서버가 다시 봐요(409).
// 달력 칸은 서버가 준 실측 일정(/vendor/schedule) · 영업일(/vendor/open-days)을 그대로 놓아요. 화면은 날짜를 새로 정하지 않아요.
import { useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { useToast } from "@/components/ui/Toast";
import type { VendorSchedule, VendorVisitV3 } from "@/lib/api/vendor";
import { errorText, type Schemas } from "@/lib/backend/client";
import { dateSeoul, dateShort, dueText, halfDayText } from "@/lib/format";
import { enc, newKey, send } from "../send";
import { PROPOSE_REASONS } from "../text";
import { DeclineSheet } from "../visit/PeriodForm";
import { FlowCols } from "./FlowCols";
import fs from "./flow.module.css";
import s from "./pick.module.css";

type Half = "am" | "pm";
type Item = VendorSchedule["items"][number];
const WD = ["일", "월", "화", "수", "목", "금", "토"];
const HALF = { am: "오전", pm: "오후" } as const;
const YN: Record<string, string> = { yes: "돼요", no: "안 돼요", unknown: "몰라요" };

const toDate = (d: string) => new Date(`${d}T00:00:00Z`);
const toKey = (d: Date) => d.toISOString().slice(0, 10);
/** 칸 이름: '마포구 망원동 · 공급 79.3㎡' → '망원동' */
const dong = (t: string) => (t.split(" · ")[0] ?? t).split(" ").pop() ?? t;

export function PickPanel({ v, now, items, openDays, kind = "pick", back = null }: { v: VendorVisitV3; now: string; items: Item[]; openDays: Schemas["OpenDaysOut"] | null; /** 가운데 머리 오른쪽 끝(지금 단계로) */ back?: ReactNode; kind?: "pick" | "booked" | "view" }) {
  const booked = kind === "booked";
  // view: 지난 단계 보기(왼쪽 단계를 눌러 열어요). 달력 · 고른 날만, 단추는 없어요
  const viewOnly = kind === "view";
  const change = booked && v.change && (v.change.status === "open" || v.change.status === "countered") ? v.change : null;
  const today = dateSeoul(now);
  const router = useRouter();
  const toast = useToast();
  const b = v.booked!;
  const [mode, setMode] = useState<"view" | "propose">("view");
  const [reason, setReason] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [idem, setIdem] = useState(newKey);
  const [decline, setDecline] = useState(false);

  // 그 달 달력(일요일부터). 달 밖 칸은 비워요
  const bd = toDate(b.day);
  const first = new Date(Date.UTC(bd.getUTCFullYear(), bd.getUTCMonth(), 1));
  const last = new Date(Date.UTC(bd.getUTCFullYear(), bd.getUTCMonth() + 1, 0));
  const cells: (string | null)[] = [...Array.from({ length: first.getUTCDay() }, () => null), ...Array.from({ length: last.getUTCDate() }, (_, i) => toKey(new Date(first.getTime() + i * 86_400_000)))];
  while (cells.length % 7) cells.push(null);

  const off = new Set(openDays?.off_days ?? []);
  const open = new Set((openDays?.open_weekdays ?? [0, 1, 2, 3, 4, 5]).map(Number));
  const win = v.window;
  const inWin = (d: string) => !!win && d >= win.start && d <= win.end && !win.excluded.includes(d);
  const at = (d: string, h: Half) => items.find((x) => x.day === d && x.half === h && x.visit_id !== v.id);
  const options = new Set(v.propose_options.map((o) => `${o.day}|${o.half}`));

  async function post(path: string, body?: unknown, done?: string) {
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await send("POST", `/vendor/visits/${enc(v.id)}/${path}`, body, { idem });
      if (done) toast.show(done);
      router.refresh();
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
      setIdem(newKey());
    }
  }
  const slotsOf = () => picked.map((k) => { const [d, h] = k.split("|"); return { day: d, half: h }; });
  function propose() {
    if (!reason) return setErr("이유를 골라 주세요.");
    if (reason === "other" && !note.trim()) return setErr("이유를 한 줄로 적어 주세요.");
    if (!picked.length) return setErr("반나절을 1개 이상 골라 주세요.");
    void post("propose", { reason_code: reason, note: reason === "other" ? note.trim() : null, slots: slotsOf() }, "다른 날을 제안했어요.");
  }
  function counter() {
    if (!change) return;
    if (!picked.length) return setErr("반나절을 1개 이상 골라 주세요.");
    void post(`changes/${enc(change.id)}/propose`, { slots: slotsOf() }, "다른 날을 제안했어요.");
  }
  const toggle = (k: string) => { setPicked(picked.includes(k) ? picked.filter((x) => x !== k) : picked.length >= 3 ? picked : [...picked, k]); setErr(null); };
  const choosing = mode === "propose";
  // 고를 수 있는 칸: 수락 단계는 서버가 준 고를 거리, 실측 예정(바꾸기 요청)은 오늘 뒤 빈칸
  const canPick = (d: string, h: Half) => choosing && (booked ? d > today : options.has(`${d}|${h}`));

  async function ask(text: string) {
    if (!v.thread_id) return;
    try {
      await send("POST", `/threads/${enc(v.thread_id)}/messages`, { client_key: crypto.randomUUID(), kind: "text", body: text });
      toast.show("채팅으로 물어봤어요.");
    } catch (e) {
      setErr(errorText(e));
    }
  }

  const site = v.site;
  const siteRows: [string, string][] = site ? [
    ...(site.parking ? [["주차", YN[site.parking] ?? site.parking] as [string, string]] : []),
    ...(site.elevator ? [["엘리베이터", YN[site.elevator] ?? site.elevator] as [string, string]] : []),
    ...(site.entry_note ? [["출입", site.entry_note] as [string, string]] : []),
  ] : [];
  const slotText = `${bd.getUTCMonth() + 1}.${bd.getUTCDate()}(${WD[bd.getUTCDay()]}) ${HALF[b.half as Half]}`;
  const otherHalf: Half = b.half === "am" ? "pm" : "am";
  const other = at(b.day, otherHalf);
  const nearText = other ? `같은 날 ${HALF[otherHalf]}에 ${other.area_label.split(" · ")[0] ?? ""} ${other.kind === "hold" ? "잡아 둔 일정" : "실측"}` : null;

  function slot(d: string, h: Half) {
    const x = at(d, h);
    const k = `${d}|${h}`;
    const w = toDate(d).getUTCDay();
    if (d === b.day && h === b.half) return <span key={h} className={`${s.cs} ${s.mine}`}>{dong(v.area_label ?? "")} · {booked ? "실측" : "고름"}</span>;
    if (change && change.to_day === d && change.to_half === h) return <span key={h} className={`${s.cs} ${s.ask2}`}>바꾸기 요청</span>;
    if (x) return <span key={h} className={`${s.cs} ${x.kind === "hold" ? s.hold : s.busy}`}>{dong(x.area_label)} {x.kind === "hold" ? "잡아 둠" : "실측"}</span>;
    if (off.has(d)) return <span key={h} className={`${s.cs} ${s.off}`}>쉬는 날</span>;
    if (!open.has((w + 6) % 7)) return <span key={h} className={`${s.cs} ${s.closed}`}>휴무</span>;
    if (canPick(d, h)) {
      const on = picked.includes(k);
      return <button key={h} type="button" className={`${s.cs} ${s.pickable}`} aria-pressed={on} onClick={() => toggle(k)} aria-label={`${halfDayText(d, h)} ${on ? "빼기" : "고르기"}`}>{on ? `제안 ${picked.indexOf(k) + 1}` : HALF[h]}</button>;
    }
    return <span key={h} className={`${s.cs} ${s.empty}`}>{HALF[h]}</span>;
  }

  const legend = (
    <ul className={s.legend}>
      <li><i className={s.lgMine} />{booked ? "실측" : "고객이 고름"}</li>
      {win ? <li><i className={s.lgWin} />보낸 기간</li> : null}
      <li><i className={s.lgBusy} />잡힌 일정</li>
      <li><i className={s.lgOff} />쉬는 날</li>
    </ul>
  );

  const right = (
    <>
      <div className={s.cardH}>
        <h3 className={s.cardT}>현장 정보</h3>
        {siteRows.length ? null : <span className={s.notYetT}>아직 안 적었어요</span>}
      </div>
      {siteRows.length ? <dl className={s.kv}>{siteRows.map(([k, val]) => <div key={k}><dt>{k}</dt><dd>{val}</dd></div>)}</dl> : null}
      {v.thread_id ? (
        <div className={s.asks2}>
          <button type="button" className={s.ask} onClick={() => void ask("주차 되나요?")}>주차 물어보기</button>
          <button type="button" className={s.ask} onClick={() => void ask("엘리베이터 있나요?")}>엘리베이터 물어보기</button>
        </div>
      ) : null}

      <div className={s.answer}>
        <div className={s.chosenBox}>
          <p className={s.chosenTop}><span>{booked ? "실측 날" : "고객이 고른 날"}</span>{!booked && !viewOnly && b.hold_until ? <b className="mj-num">{dueText(b.hold_until, { now, relative: true })}</b> : null}</p>
          <b className={`${s.chosenBig} mj-num`}>{slotText}</b>
          {nearText ? <small className="mj-num">{nearText}</small> : null}
        </div>

        {viewOnly ? null : choosing ? (
          <>
            {!booked ? (
              <fieldset className={s.set}>
                <legend>이유</legend>
                <div className={s.chips}>
                  {PROPOSE_REASONS.map((r) => <button key={r.key} type="button" className={s.chip} aria-pressed={reason === r.key} onClick={() => { setReason(r.key); setErr(null); }}>{r.label}</button>)}
                </div>
                {reason === "other" ? <input className={s.in} value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} aria-label="그 밖 이유" /> : null}
              </fieldset>
            ) : null}
            <p className={s.sumRow}><span>제안할 반나절</span><b className="mj-num">{picked.length ? picked.map((k) => { const [d, h] = k.split("|"); return halfDayText(d, h as Half); }).join(", ") : "0개"}</b></p>
            <button type="button" className={s.pri} disabled={busy || !picked.length} onClick={booked ? counter : propose}>{busy ? "보내는 중" : picked.length ? `${picked.length}개 제안 보내기` : "제안 보내기"}</button>
            <button type="button" className={s.sec} disabled={busy} onClick={() => { setMode("view"); setPicked([]); setErr(null); }}>뒤로</button>
          </>
        ) : booked ? (
          change ? (
            change.status === "countered" ? (
              <p className={s.sumRow}><span>바꾸기 요청에 다른 날 제안함</span><b className={`${s.dueT} mj-num`}>{dueText(change.due_at, { now, relative: true })}</b></p>
            ) : (
              <>
                <p className={s.sumRow}><span>바꾸기 요청 <b className="mj-num">{halfDayText(change.from_day, change.from_half)} → {halfDayText(change.to_day, change.to_half)}</b></span><b className={`${s.dueT} mj-num`}>{dueText(change.due_at, { now, relative: true })}</b></p>
                <button type="button" className={s.pri} disabled={busy} onClick={() => void post(`changes/${enc(change.id)}/accept`, undefined, "실측 일정을 바꿨어요.")}>{busy ? "보내는 중" : `${halfDayText(change.to_day, change.to_half)}로 바꾸기`}</button>
                <button type="button" className={s.sec} disabled={busy} onClick={() => { setMode("propose"); setPicked([]); setErr(null); }}>다른 날은 달력에서 골라요</button>
              </>
            )
          ) : (
            <button type="button" className={s.pri} disabled>{`견적서 쓰기 · ${dateShort(b.day)}부터`}</button>
          )
        ) : (
          <>
            <button type="button" className={s.pri} disabled={busy} onClick={() => void post("accept", undefined, "수락했어요. 실측이 정해졌어요.")}>{busy ? "보내는 중" : "이 날 수락"}</button>
            <div className={s.subActs}>
              <button type="button" className={s.sec} disabled={busy || !v.propose_options.length} onClick={() => { setMode("propose"); setPicked([]); setErr(null); }}>다른 날은 달력에서 골라요</button>
              <button type="button" className={s.txt} disabled={busy} onClick={() => setDecline(true)}>못 받아요</button>
            </div>
          </>
        )}
        {err ? <p className={s.err} role="alert">{err}</p> : null}
      </div>
    </>
  );

  return (
    <>
      <FlowCols step={booked ? 4 : 3} title={booked ? "실측" : "고객 날짜 고름"} top={back} badge={viewOnly ? <span className={fs.doneTag}>완료</span> : null} extra={legend} right={right} rightLabel="현장 정보와 답하기">
        <section className={s.monthCard} aria-label={`${bd.getUTCFullYear()}년 ${bd.getUTCMonth() + 1}월 일정`}>
          <h3 className={`${s.monthT} mj-num`}>{bd.getUTCFullYear()}년 {bd.getUTCMonth() + 1}월</h3>
          <div className={s.month}>
            {WD.map((w, i) => <span key={w} className={`${s.mwd} ${i === 0 ? s.sun : i === 6 ? s.sat : ""}`}>{w}</span>)}
            {cells.map((d, i) => d ? (
              <div key={d} className={`${s.mday} ${inWin(d) ? s.inWin : ""} ${d === b.day ? s.dayOn : ""}`}>
                <span className={`${s.mnum} ${i % 7 === 0 || off.has(d) ? s.sun : i % 7 === 6 ? s.sat : ""} mj-num`}>{toDate(d).getUTCDate()}</span>
                {slot(d, "am")}
                {slot(d, "pm")}
              </div>
            ) : <span key={`x${i}`} className={s.mblank} />)}
          </div>
        </section>
      </FlowCols>
      <DeclineSheet open={decline} onClose={() => setDecline(false)} visitId={v.id} />
    </>
  );
}
