"use client";
// 기간 답하기(V04 v_period 폰 · D14 d_period 웹) + 못 받아요 · 이유(V05 v_decline).
// 업체가 갈 수 있는 기간(+ 빼는 날)과 '고객이 고르면 바로 확정'을 보내요 → POST /vendor/visits/{vid}/window(멱등 키).
// 고객이 고를 수 있는 반나절 수는 계산 엔진이 세요: 고른 기간이 바뀌면 GET /vendor/visits/{vid}?start=&end=&excluded=의 open_count를 보여요(D14 '… 반나절 8칸').
import { Fragment, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Main } from "@/components/site/Frame";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { OptionRow, Sheet } from "@/components/ui/Sheet";
import { useToast } from "@/components/ui/Toast";
import type { VendorVisitV3 } from "@/lib/api/vendor";
import { call, errorText } from "@/lib/backend/client";
import { dateSeoul, dateShort, dueText, rangeText, won } from "@/lib/format";
import { DECLINE_LABEL, gradeLabel } from "@/lib/labels";
import { MOCK } from "@/lib/mock/v3c/mode";
import { enc, newKey, send } from "../send";
import { AssistBox } from "../assist/AssistBox";
import { parsePeriod } from "../assist/parse";
import { Small } from "../ui/parts";
import { Switch } from "@/components/ui/Switch";
import { occ, visitTitle } from "./facts";
import { PeriodCalendar, PeriodLegend, type Period } from "./PeriodCalendar";
import { FlowCols } from "../flow/FlowCols";
import s from "./visit.module.css";

const HOLD = "말씀하신 기간을 넣지 못했어요. 달력에서 기간을 다시 눌러 주세요.";

export function PeriodForm({ v, now, openDecline, embedded = false }: { v: VendorVisitV3; now: string; openDecline?: boolean; /** 요청 흐름 페이지 안에 끼울 때: 머리 · 정보 띠 · Main 없이 */ embedded?: boolean }) {
  const Wrap = embedded ? Fragment : Main;
  const router = useRouter();
  const toast = useToast();
  const [p, setP] = useState<Period>({ start: v.window?.start ?? null, end: v.window?.end ?? null, excluded: v.window?.excluded ?? [] });
  const [instant, setInstant] = useState(v.window?.instant ?? v.instant_default ?? true);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [idem] = useState(newKey);
  const [decline, setDecline] = useState(false);
  const [assistOpen, setAssistOpen] = useState(false);
  // 도우미가 말한 기간을 넣지 못함. 달력에 남은 옛 기간으로 보내지 않게, 달력을 다시 누르기 전까지 보내기를 막아요
  const [hold, setHold] = useState<string | null>(null);
  // ?decline=1(알림 · 작업함에서 바로 '못 받아요')은 그린 뒤에 열어요(처음 그릴 때 연 창은 개발 모드 두 번 그리기에서 바로 닫혀요)
  useEffect(() => { if (openDecline) setDecline(true); }, [openDecline]);
  const ready = !!(p.start && p.end);
  const exText = p.excluded.length ? `${p.excluded.map((d) => `${Number(d.slice(8, 10))}일`).join(" · ")} 빼고` : null;
  const openCount = useOpenCount(v.id, p);

  async function sendWindow() {
    if (busy) return;
    if (hold) { setErr(hold); return; } // 기간 오류 칸 하나에만 보여요
    if (!ready) { setErr(p.start ? "끝나는 날을 눌러 주세요." : "갈 수 있는 기간의 시작 · 끝을 눌러 주세요."); return; }
    setErr(null);
    setBusy(true);
    try {
      await send("POST", `/vendor/visits/${enc(v.id)}/window`, { start: p.start, end: p.end, excluded: p.excluded, instant }, { idem });
      toast.show("기간을 보냈어요. 고객이 날짜를 고르면 알림으로 알려 드려요.");
      router.push("/vendor?tab=waiting");
    } catch (e) {
      setErr(errorText(e));
      setBusy(false);
    }
  }

  // 업체 도우미: 말로 적은 기간을 달력에 표시만 해요. 보내기는 아래 단추로 직접 눌러요
  function assist(text: string): string {
    const today = dateSeoul(now);
    const got = parsePeriod(text, today, v.wish_start);
    // 날짜를 말했는데 못 넣었으면, 달력에 남은 옛 기간으로 보내지 않게 달력을 다시 누를 때까지 보내기를 막아요
    const saidDay = /\d\s*(?:일|월|\/)|오늘|내일|모레|이번\s*주|다음\s*주|요일/.test(text);
    if (!got || got.start < today) {
      if (saidDay) { setHold(HOLD); setErr(HOLD); }
      return !got ? `되는 기간을 날짜로 말해 주세요. 예: 12/2부터 12/5까지 돼요, 12/4는 안 돼요${saidDay ? ` ${HOLD}` : ""}` : `지난 날은 고를 수 없어요. 오늘 뒤 날짜로 말해 주세요. ${HOLD}`;
    }
    setHold(null);
    setErr(null);
    const day = (d: string) => `${Number(d.slice(8, 10))}일`;
    const ex = got.excluded.length ? `, ${got.excluded.map(day).join(" · ")} 빼고` : "";
    const out = got.outside.length ? ` ${got.outside.map(day).join(" · ")}은 기간 밖이라 넣지 않았어요.` : "";
    setP({ start: got.start, end: got.end, excluded: got.excluded });
    return `달력에 ${rangeText(got.start, got.end, { weekday: true })}${ex}로 표시했어요.${out} 맞으면 '보내기'를 직접 눌러 주세요. 달력을 눌러 고칠 수도 있어요.`;
  }

  const sendBtn = (size: "lg" | "md", block = false) => <Button size={size} block={block} onClick={sendWindow} busy={busy} aria-describedby={err ? "period-err" : undefined}>{busy ? "보내는 중" : "기간 보내기"}</Button>;
  const declineBtn = (size: "lg" | "sm") => <Button size={size} variant="secondary" onClick={() => setDecline(true)} disabled={busy}>못 받아요</Button>;
  const facts: [string, string][] = [
    ["현장", `${visitTitle(v)} · ${occ(v)}`],
    ["고객이 원하는 실측 기간", v.wish_start && v.wish_end ? rangeText(v.wish_start, v.wish_end, { weekday: true }) : "—"],
    ["공사 시작 희망", v.work_wish_on ? dateShort(v.work_wish_on) : "—"],
    [v.grade ? `가견적 · ${gradeLabel(v.grade)}` : "가견적", v.estimate_total != null ? won(v.estimate_total) : "—"],
  ];

  const calendar = (
    <PeriodCalendar
      label="갈 수 있는 기간 고르기"
      value={p}
      onChange={(x) => { setP(x); setHold(null); setErr(null); }}
      today={dateSeoul(now)}
      wish={v.wish_start && v.wish_end ? { from: v.wish_start, to: v.wish_end } : null}
      taken={v.taken}
      month={p.start ?? v.wish_start}
      wide
      months={2}
    />
  );
  const errEl = err ? <p id="period-err" className={s.err} role="alert"><Icon name="error" size={16} />{err}</p> : null;

  // 요청 한 건 페이지(시안 11-30): [가운데 두 달 달력 · 재재 | 오른쪽 보낼 기간 · 바로 확정 · 보내기]
  if (embedded) {
    return (
      <>
        <FlowCols
          step={2}
          title="갈 수 있는 기간"
          extra={<PeriodLegend />}
          rightLabel="보낼 기간"
          right={
            <>
              <div>
                <span className={s.sideL}>보낼 기간</span>
                <b className={`${s.sideBig} mj-num`}>{ready ? rangeText(p.start!, p.end!, { weekday: true }) : p.start ? `${dateShort(p.start)} ~ 끝날을 눌러요` : "시작 날을 눌러요"}</b>
              </div>
              <dl className={s.sideRows}>
                <div><dt>고객이 고를 수 있는 날</dt><dd className="mj-num">{openCount != null ? `반나절 ${openCount}개` : "—"}</dd></div>
                <div><dt>빠지는 날</dt><dd className={`${exText ? s.warnV : ""} mj-num`}>{exText ?? "없어요"}</dd></div>
              </dl>
              <Switch label="고객이 고르면 바로 확정" checked={instant} onChange={setInstant} />
              <div className={s.sideFoot}>
                {v.reply_due_at ? <p className={s.dueLine}><span>답하는 마감</span><b className="mj-num">{dueText(v.reply_due_at, { now, relative: true })}</b></p> : null}
                {sendBtn("md", true)}
                <button type="button" className={s.noBtn} onClick={() => setDecline(true)} disabled={busy}>이 기간엔 못 받아요</button>
              </div>
            </>
          }
        >
          <section className={s.pcard} aria-label="갈 수 있는 기간 달력">
            {calendar}
            {errEl}
          </section>
          <div className={s.jjBar}>
            <AssistBox hint="말로 적으면 달력에 표시해요." examples={["12/28부터 1/8까지, 1/1은 안 돼요"]} onText={assist} />
          </div>
        </FlowCols>
        <div className={s.phoneBar}>
          <BottomBar summary={ready ? { label: exText ?? "빼는 날 없음", value: openCount != null ? `고객이 고를 반나절 ${openCount}칸` : rangeText(p.start!, p.end!, { weekday: true }) } : undefined}>{declineBtn("lg")}{sendBtn("lg")}</BottomBar>
        </div>
        <DeclineSheet open={decline} onClose={() => setDecline(false)} visitId={v.id} />
      </>
    );
  }

  return (
    <>
      <Wrap>
        {embedded ? null : (
          <>
        <nav className={s.crumbs} aria-label="이동 경로">
          <a href="/vendor">작업함</a><span aria-hidden="true">›</span><b>{visitTitle(v)}</b>
        </nav>
        <div className={s.headRow}>
          <h1 className={s.pageT}>실측 기간 답하기</h1>
          {v.reply_due_at ? <span className={`${s.dueB} mj-num`}>{dueText(v.reply_due_at, { now, relative: true })} 답해요</span> : null}
        </div>
        <dl className={s.strip}>
          {facts.map(([k, val]) => <div key={k}><dt>{k}</dt><dd className="mj-num">{val}</dd></div>)}
        </dl>
          </>
        )}

        <div className={s.pgrid}>
          <section className={s.pcard} aria-labelledby="period-cal">
            <div className={s.calHead}>
              <h2 id="period-cal" className={s.calT}>갈 수 있는 기간</h2>
              <PeriodLegend />
            </div>
            <PeriodCalendar
              label="갈 수 있는 기간 고르기"
              value={p}
              onChange={(x) => { setP(x); setHold(null); setErr(null); }}
              today={dateSeoul(now)}
              wish={v.wish_start && v.wish_end ? { from: v.wish_start, to: v.wish_end } : null}
              taken={v.taken}
              month={p.start ?? v.wish_start}
              wide
              months={2}
            />
            {err ? <p id="period-err" className={s.err} role="alert"><Icon name="error" size={16} />{err}</p> : null}
          </section>

          <div className={s.pside}>
            <section className={s.pcard} aria-labelledby="period-send">
              <span id="period-send" className={s.sideL}>보낼 기간</span>
              <b className={`${s.sideBig} mj-num`}>{ready ? rangeText(p.start!, p.end!, { weekday: true }) : p.start ? `${dateShort(p.start)} ~ 끝날을 눌러요` : "시작 날을 눌러요"}</b>
              <dl className={s.sideRows}>
                <div><dt>고객이 고를 수 있는 날</dt><dd className="mj-num">{openCount != null ? `반나절 ${openCount}개` : "—"}</dd></div>
                <div><dt>빠지는 날</dt><dd className={`${exText ? s.warnV : ""} mj-num`}>{exText ?? "없어요"}</dd></div>
              </dl>
              <Switch label="고객이 고르면 바로 확정" checked={instant} onChange={setInstant} />
              {sendBtn("md", true)}
              <button type="button" className={s.noBtn} onClick={() => setDecline(true)} disabled={busy}>이 기간엔 못 받아요</button>
            </section>
            <div className={s.jjBox}>
              <button type="button" className={s.jjBtn} aria-expanded={assistOpen} onClick={() => setAssistOpen((o) => !o)}>
                <span className={s.jjTag}>재재</span>말로 적어 달력에 표시<Icon name={assistOpen ? "chevron-up" : "chevron-down"} size={16} />
              </button>
              {assistOpen ? <AssistBox hint="말로 적으면 달력에 표시해요." examples={["12/28부터 1/8까지, 1/1은 안 돼요"]} onText={assist} /> : null}
            </div>
          </div>
        </div>
      </Wrap>
      <div className={s.phoneBar}>
        {/* 폰은 고른 기간의 빼는 날 · 열리는 반나절 수를 띠 위 한 줄로 보여요 */}
        <BottomBar summary={ready ? { label: exText ?? "빼는 날 없음", value: openCount != null ? `고객이 고를 반나절 ${openCount}칸` : rangeText(p.start!, p.end!, { weekday: true }) } : undefined}>{declineBtn("lg")}{sendBtn("lg")}</BottomBar>
      </div>
      <DeclineSheet open={decline} onClose={() => setDecline(false)} visitId={v.id} />
    </>
  );
}

type Why = keyof typeof DECLINE_LABEL;
/** 못 받아요 · 이유(V05). 이유 3가지는 지금 코드 그대로예요. 되돌릴 수 없어요 */
export function DeclineSheet({ open, onClose, visitId }: { open: boolean; onClose: () => void; visitId: string }) {
  const router = useRouter();
  const toast = useToast();
  const [why, setWhy] = useState<Why | null>(null);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [idem] = useState(newKey);
  async function go() {
    if (busy) return;
    if (!why) { setErr("못 받는 이유를 하나 골라 주세요."); return; }
    if (why === "other" && !note.trim()) { setErr("그 밖이면 이유를 한 줄로 적어 주세요."); return; }
    setBusy(true);
    try {
      await send("POST", `/vendor/visits/${enc(visitId)}/decline`, { code: why, note: why === "other" ? note.trim() : null }, { idem });
      toast.show("못 받는다고 고객에게 알렸어요.");
      onClose();
      router.push("/vendor?tab=done");
    } catch (e) {
      setErr(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Sheet
      open={open}
      onClose={() => !busy && onClose()}
      dismissible={!busy}
      title="이번 요청을 못 받는다고 할까요?"
      actions={<Button size="lg" block onClick={go} busy={busy}>{busy ? "보내는 중" : "못 받는다고 알리기"}</Button>}
    >
      <div role="radiogroup" aria-label="못 받는 이유" className={s.opts}>
        {(Object.keys(DECLINE_LABEL) as Why[]).map((k) => (
          <OptionRow key={k} selected={why === k} onClick={() => { setWhy(k); setErr(null); }}>{DECLINE_LABEL[k]}</OptionRow>
        ))}
      </div>
      {why === "other" ? <Field label="그 밖 이유" placeholder="그 밖이면 한 줄로 적어요" maxLength={200} value={note} onChange={(e) => { setNote(e.target.value); setErr(null); }} /> : null}
      {/* CF-13 */}
      <Small>고객에게 알리고, 고객은 다른 업체를 담을 수 있어요.</Small>
      {err ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err}</p> : null}
    </Sheet>
  );
}

/** 고른 기간으로 엔진이 센 '고객이 고를 수 있는 반나절' 수(저장하지 않는 읽기). 예시 모드 · 기간이 덜 골라졌으면 null */
function useOpenCount(visitId: string, p: Period): number | null {
  const [count, setCount] = useState<number | null>(null);
  // 기간 · 빼는 날을 글 하나로 묶어 바뀔 때만 다시 물어요
  const key = p.start && p.end ? [p.start, p.end, ...p.excluded].join("|") : "";
  useEffect(() => {
    if (MOCK || !key) { setCount(null); return; }
    const [start, end, ...excluded] = key.split("|");
    const qs = new URLSearchParams({ start, end });
    excluded.forEach((d) => qs.append("excluded", d));
    let live = true;
    const t = setTimeout(() => {
      call<VendorVisitV3>("GET", `/vendor/visits/${enc(visitId)}?${qs.toString()}`)
        .then((x) => { if (live) setCount(x.open_count ?? null); })
        .catch(() => { if (live) setCount(null); });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [visitId, key]);
  return count;
}
