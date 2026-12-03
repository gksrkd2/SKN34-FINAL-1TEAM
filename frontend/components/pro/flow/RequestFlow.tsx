// 실측 요청 한 건 = 한 페이지(업체 흐름, 시안 11-30): [왼쪽 요청 정보 · 세로 7단계 · 채팅 | 가운데 지금 할 일 | 오른쪽 확인 칸].
// 지금 할 일은 상태에 맞는 기존 폼을 그대로 끼워요: 새 요청 = 기간 답하기, 잡아 둠 = 수락 · 제안, 실측 날 이후 = 견적서 보내기.
// 단계 · 요약은 API 값(상태 · 보낸 기간 · 실측 반나절 · 보낸 견적서)을 모양만 바꿔요. 화면은 날짜 · 금액을 새로 만들지 않아요.
import Link from "next/link";
import { Icon } from "@/components/ui/Icon";
import type { VendorQuoteBoard, VendorVisitV3 } from "@/lib/api/vendor";
import { dateSeoul, dateShort, dueText, halfDayText, rangeText, timeSeoul, won } from "@/lib/format";
import { DECLINE_LABEL, visitState, type StateTone } from "@/lib/labels";
import { enc } from "../send";
import { PeriodForm } from "../visit/PeriodForm";
import { VisitPanel } from "../visit/VisitPanel";
import { FlowCols } from "./FlowCols";
import { StepView } from "./StepView";
import { occ, visitTitle } from "../visit/facts";
import { FlowSteps, type FlowStep } from "./FlowSteps";
import { PickPanel } from "./PickPanel";
import { DatesForm } from "../jobs/DatesForm";
import { DoneForm } from "../jobs/DoneForm";
import { FinalQuoteForm } from "../jobs/FinalQuoteForm";
import { ExtraForm } from "../jobs/ExtraForm";
import { JobPanel } from "./JobPanel";
import type { JobV3, VendorJobLog } from "@/lib/api/vendor";
import { QuoteAgain } from "./QuoteAgain";
import type { Schemas } from "@/lib/backend/client";
import type { VendorSchedule } from "@/lib/api/vendor";

export type FlowJob = { job: JobV3; log: VendorJobLog; taxKind: string; step: string | null };
export type FlowWeek = { items: VendorSchedule["items"]; openDays: Schemas["OpenDaysOut"] | null };
import s from "./flow.module.css";

const STEPS = ["요청 받음", "기간 답하기", "고객 날짜 고름", "실측", "견적서", "고객 확정", "공사"] as const;
const ENDED = new Set(["declined", "expired", "cancelled", "closed"]);

/** 지금 단계(0부터). 끝난 요청은 멈춘 단계 */
function stepOf(v: VendorVisitV3, today: string): number {
  switch (v.status) {
    case "requested": return 1;
    case "offered": case "picked": case "proposed": return 2;
    case "booked": return v.booked && v.booked.day <= today ? 4 : 3;
    case "visited": return 4;
    case "quoted": return 5;
    case "chosen": return 6;
    default: return v.booked ? 3 : v.window ? 2 : 1;
  }
}

export function RequestFlow({ v, board, now, openDecline, week = null, job = null, view = null }: { v: VendorVisitV3; board: VendorQuoteBoard | null; now: string; openDecline?: boolean; week?: FlowWeek | null; job?: FlowJob | null; /** 왼쪽 단계를 눌러 연 지난 단계(?view=1~7) */ view?: number | null }) {
  const today = dateSeoul(now);
  const cur = stepOf(v, today);
  const ended = ENDED.has(v.status);
  const st = v.state ? { tone: v.state.icon as StateTone, label: v.state.label } : visitState(v.status, "vendor");
  const b = v.booked;
  const lastSent = board?.sent[0] ?? null;
  const due = v.status === "requested" ? v.reply_due_at : v.next?.due_at;
  const chatHref = v.thread_id ? `/chat/${enc(v.thread_id)}` : null;
  // 경로 끝 말: 지금 할 일
  const ACTION: Record<string, string> = { requested: "실측 기간 답하기", offered: "고객이 날짜 고르는 중", picked: "날짜 수락", proposed: "제안한 날 기다림", visited: "실측 견적서 보내기", quoted: "견적서 보냄", chosen: "확정된 요청" };
  const action = v.status === "booked" ? (cur >= 4 ? "실측 견적서 보내기" : "실측 예정") : ACTION[v.status] ?? st.label;
  const full = visitTitle(v);
  const cut = full.lastIndexOf(" · ");
  const place = cut < 0 ? full : full.slice(0, cut);
  const area = cut < 0 ? null : full.slice(cut + 3);

  // 단계마다 한 줄 요약(지난 단계 · 지금 단계)
  const sub: (string | null)[] = [
    dateShort(v.received_at),
    v.window ? `${rangeText(v.window.start, v.window.end)} 보냄` : null,
    b ? `${halfDayText(b.day, b.half as "am" | "pm")}${v.status === "picked" ? " · 잡아 둠" : ""}` : v.status === "proposed" ? "다른 날 제안함" : null,
    b && cur >= 3 ? halfDayText(b.day, b.half as "am" | "pm") : null,
    lastSent?.total != null ? `${won(lastSent.total)} 보냄` : null,
    v.status === "chosen" ? "확정" : null,
    job ? (job.job.work_done_on ? `${dateShort(job.job.work_done_on)} 끝남` : job.job.start_date ? `${dateShort(job.job.start_date)}부터` : job.job.proposal?.days?.length ? `${dateShort(job.job.proposal.days[0])}부터 · 수락 기다림` : "공사 날짜 올릴 차례") : null,
  ];
  // 단계마다 펼쳐 볼 줄(서버 값 그대로)
  const YN: Record<string, string> = { yes: "돼요", no: "안 돼요", unknown: "몰라요" };
  const H = (d: string, h: string) => halfDayText(d, h as "am" | "pm");
  const detail: [string, string][][] = [
    [
      ["받은 때", `${dateShort(v.received_at)} ${timeSeoul(v.received_at)}`],
      ["고객 희망 기간", v.wish_start && v.wish_end ? rangeText(v.wish_start, v.wish_end, { weekday: true }) : "—"],
      ["공사 시작 희망", v.work_wish_on ? dateShort(v.work_wish_on) : "—"],
      ...(v.message ? [["고객 메모", v.message] as [string, string]] : []),
      ...(v.photos.length ? [["사진", `${v.photos.length}장`] as [string, string]] : []),
    ],
    v.window ? [
      ["보낸 기간", rangeText(v.window.start, v.window.end, { weekday: true })],
      ["빼는 날", v.window.excluded.length ? v.window.excluded.map((d) => dateShort(d)).join(", ") : "없음"],
      ["바로 확정", v.window.instant ? "켬" : "끔"],
      ["고객이 고르는 기한", `${dateShort(v.window.pick_due_at)} ${timeSeoul(v.window.pick_due_at)}`],
    ] : [],
    [
      ...(b ? [["고객이 고른 날", `${H(b.day, b.half)}${v.status === "picked" ? " · 잡아 둠" : ""}`] as [string, string]] : []),
      ...(b?.hold_until && v.status === "picked" ? [["수락 기한", `${dateShort(b.hold_until)} ${timeSeoul(b.hold_until)}`] as [string, string]] : []),
      ...(v.proposal ? [["제안한 반나절", v.proposal.slots.map((x) => H(x.day, x.half)).join(", ")] as [string, string]] : []),
      ...(v.change ? [["일정 바꾸기 요청", `${H(v.change.from_day, v.change.from_half)} → ${H(v.change.to_day, v.change.to_half)}`] as [string, string]] : []),
    ],
    [
      ...(b && cur >= 3 ? [["실측", H(b.day, b.half)] as [string, string]] : []),
      ...(v.site?.parking ? [["주차", YN[v.site.parking] ?? v.site.parking] as [string, string]] : []),
      ...(v.site?.elevator ? [["엘리베이터", YN[v.site.elevator] ?? v.site.elevator] as [string, string]] : []),
      ...(v.site?.entry_note ? [["출입", v.site.entry_note] as [string, string]] : []),
    ],
    (board?.sent ?? []).map((q, i, all) => [
      `${all.length - i}번째 견적서${q.sent_at ? ` · ${dateShort(q.sent_at)}` : ""}`,
      [q.total != null ? won(q.total) : "—", q.days ? `공사 ${q.days}일` : null, q.valid_until ? `${dateShort(q.valid_until)}까지 유효` : null].filter(Boolean).join(" · "),
    ] as [string, string]),
    v.status === "chosen" ? [["고객 확정", lastSent?.total != null ? `${won(lastSent.total)}으로 확정` : "확정"]] : [],
    job ? [
      ["공사 날짜", job.job.start_date && job.job.end_date ? rangeText(job.job.start_date, job.job.end_date, { weekday: true }) : "아직 안 올림"],
      ...(job.job.accepted_crew ? [["인원", `${job.job.accepted_crew}명`] as [string, string]] : []),
      ...(job.job.grand_total != null ? [["공사 금액", won(job.job.grand_total)] as [string, string]] : []),
      ...(job.job.work_done_on ? [["끝낸 날", dateShort(job.job.work_done_on)] as [string, string]] : []),
    ] : [],
  ];
  const base = `/vendor/requests/${enc(v.id)}`;
  // 가운데에 열 단계: 기록이 있는 지난 단계만 ?view=로 열고, 아니면 지금 할 일
  const viewIdx = view != null && view >= 1 && view <= STEPS.length && view - 1 !== cur && detail[view - 1].length ? view - 1 : null;
  const steps: FlowStep[] = STEPS.map((name, i) => ({
    name,
    state: ended && i >= cur ? "off" : i < cur ? "done" : i === cur ? "now" : "todo",
    sub: sub[i],
    due: i === cur && due && !ended ? dueText(due, { now, relative: true }) : null,
    rows: detail[i],
    // 지난 단계 = 그 단계 기록(?view=n), 지금 단계 = 지금 할 일(주소 그대로)
    href: i === cur && !ended ? base : (i < cur || (ended && i <= cur)) && detail[i].length ? `${base}?view=${i + 1}` : null,
  }));

  return (
    <main id="main" className={s.shell}>
      <aside className={s.side} aria-label="이 요청">
        <div className={s.sideHead}>
          <nav className={s.crumbs} aria-label="이동 경로"><Link href="/vendor">작업함</Link><span aria-hidden="true">›</span><b>{action}</b></nav>
          <div className={s.titleRow}>
            <h1 className={s.title}>{place}</h1>
            <span className={s.occTag}>{occ(v)}</span>
          </div>
          {/* 가견적은 시안대로 '만'까지만 보여요(전체 금액은 title · 화면 읽기 글). 사용자 결정 11-30 */}
          <dl className={s.stats3}>
            <div><dt>면적</dt><dd className="mj-num">{area ? area.split(" ").slice(1).join(" ") || area : "—"}</dd></div>
            <div><dt>시작 희망</dt><dd className="mj-num">{v.work_wish_on ? dateShort(v.work_wish_on) : "—"}</dd></div>
            <div><dt>가견적</dt><dd className="mj-num" title={v.estimate_total != null ? won(v.estimate_total) : undefined}>{v.estimate_total != null ? won(v.estimate_total).split(" ")[0] : "—"}{v.estimate_total != null ? <span className="mj-sr">{` (${won(v.estimate_total)})`}</span> : null}</dd></div>
          </dl>
        </div>
        <FlowSteps steps={steps} viewing={viewIdx ?? cur} />
        {chatHref ? <Link href={chatHref} className={s.chatBtn}><Icon name="chat" size={16} />채팅 열기</Link> : null}
      </aside>
      <div className={s.stage}>
        {viewIdx != null ? (
          <StepView i={viewIdx} name={STEPS[viewIdx]} rows={detail[viewIdx]} v={v} board={board} now={now} week={week} base={base} top={
            <div className={s.nowBar}>
              {ended ? <span>끝난 요청</span> : (
                <span className="mj-num">지금은 <b>{cur + 1} {STEPS[cur]}</b> {steps[cur].due ? <em className={s.nowDue}>{steps[cur].due}</em> : steps[cur].sub ?? ""}</span>
              )}
              {ended ? null : <Link href={base} className={s.backNow} scroll={false}>지금 단계로 <Icon name="chevron-right" size={14} /></Link>}
            </div>
          } />
        ) : (
          <Panel v={v} board={board} now={now} today={today} openDecline={openDecline} week={week} job={job} />
        )}
      </div>
    </main>
  );
}

/** '지금 할 일' 칸: 상태마다 하나 */
function Panel({ v, board, now, today, openDecline, week, job }: { v: VendorVisitV3; board: VendorQuoteBoard | null; now: string; today: string; openDecline?: boolean; week: FlowWeek | null; job: FlowJob | null }) {
  const b = v.booked;
  switch (v.status) {
    case "requested":
      return <PeriodForm v={v} now={now} openDecline={openDecline} embedded />;
    case "picked":
      if (v.booked) return <PickPanel v={v} now={now} items={week?.items ?? []} openDays={week?.openDays ?? null} />;
      return (
        <FlowCols step={3} title="날짜 수락">
          <section className={`${s.card} ${s.wait}`} aria-label="날짜 수락">
            <VisitPanel visitId={v.id} area={v.area_label} initial={v} now={now} inChat />
          </section>
        </FlowCols>
      );
    case "offered":
      return (
        <Wait step={3} stage="고객 날짜 고름" title="고객이 날짜를 고르는 중" rows={[
          ["보낸 기간", v.window ? rangeText(v.window.start, v.window.end, { weekday: true }) : "—"],
          ["빼는 날", v.window?.excluded.length ? v.window.excluded.map((d) => dateShort(d)).join(", ") : "없음"],
          ["고객이 고르는 기한", v.window ? dueText(v.window.pick_due_at, { now }) : "—"],
          ["바로 확정", v.window?.instant ? "켬" : "끔"],
        ]} />
      );
    case "proposed":
      return (
        <Wait step={3} stage="고객 날짜 고름" title="고객이 제안한 날을 고르는 중" rows={[
          ["제안한 반나절", v.proposal ? v.proposal.slots.map((x) => halfDayText(x.day, x.half as "am" | "pm")).join(", ") : "—"],
          ["고객이 고르는 기한", v.proposal ? dueText(v.proposal.due_at, { now }) : "—"],
        ]} />
      );
    case "booked":
      if (b && b.day > today && week) return <PickPanel v={v} now={now} items={week.items} openDays={week.openDays} kind="booked" />;
      if (b && b.day > today) {
        return (
          <Wait step={4} stage="실측" title="실측 날이 잡혔어요" big={halfDayText(b.day, b.half as "am" | "pm", true)} rows={[
            ...(v.change && v.change.status === "open"
              ? [["일정 바꾸기 요청", `${halfDayText(v.change.from_day, v.change.from_half as "am" | "pm")} → ${halfDayText(v.change.to_day, v.change.to_half as "am" | "pm")} · ${dueText(v.change.due_at, { now })}`] as [string, string]]
              : []),
            ["견적서 올리기", `${dateShort(b.day)}부터`],
          ]} />
        );
      }
      return board ? <QuoteAgain v={v} board={board} now={now} /> : null;
    case "visited":
      return board ? <QuoteAgain v={v} board={board} now={now} /> : null;
    case "quoted": {
      const q = board?.sent[0];
      if (!board) return null;
      return (
        <QuoteAgain v={v} board={board} now={now} summary={
          <div className={`${s.card} ${s.wait}`}>
            <h3 className={s.waitT}>고객이 견적서를 보는 중</h3>
            {q?.total != null ? <b className={`${s.big} mj-num`}>{won(q.total)}</b> : null}
            <dl className={s.rows}>
              <div><dt>보낸 날</dt><dd className="mj-num">{q?.sent_at ? dateShort(q.sent_at) : "—"}</dd></div>
              <div><dt>공사 기간</dt><dd className="mj-num">{q?.days ? `${q.days}일` : "—"}</dd></div>
              <div><dt>유효기간</dt><dd className="mj-num">{q?.valid_until ? `${dateShort(q.valid_until)}까지` : "—"}</dd></div>
            </dl>
          </div>
        } />
      );
    }
    case "chosen":
      if (job) return <JobStep v={v} f={job} now={now} />;
      return <Wait step={7} stage="공사" title="고객이 이 견적서로 확정했어요" rows={[]} />;
    case "declined":
      return <Wait step={2} stage="끝난 요청" title="못 받는다고 알린 요청" rows={[["이유", v.decline_code ? DECLINE_LABEL[v.decline_code as keyof typeof DECLINE_LABEL] ?? "그 밖" : "—"]]} />;
    case "expired":
      return <Wait step={2} stage="끝난 요청" title="답 기한이 지난 요청" rows={[]} />;
    default:
      return <Wait step={1} stage="끝난 요청" title="끝난 요청" rows={[]} />;
  }
}

const NEED_DATES = ["waiting", "requested", "change_requested"];
/** 7단계 공사: 날짜 올리기 · 공사 한 건 · 추가 금액(?step=extra) · 공사 끝(?step=done). 예전 공사 화면 폼을 그대로 끼워요 */
function JobStep({ v, f, now }: { v: VendorVisitV3; f: FlowJob; now: string }) {
  const { job, log, taxKind, step } = f;
  const base = `/vendor/requests/${enc(v.id)}`;
  const working = job.status === "fixing" || (job.dates_state === "scheduled" && !job.done_posted_at && !job.work_done_on && job.status !== "done");
  if (step === "extra" && working) return <FlowCols step={7} title="추가 금액 올리기"><ExtraForm job={job} taxKind={taxKind} embedded base={base} /></FlowCols>;
  if (step === "done" && working && job.can_finish) return <FlowCols step={7} title="공사 끝 알리기"><DoneForm job={job} embedded base={base} /></FlowCols>;
  // 최종견적서(12/2 #286): 공사 날짜가 정해진 뒤 · 공사 끝을 알렸거나 끝난 건에서 올려요
  if (step === "final" && !NEED_DATES.includes(job.dates_state) && (job.done_posted_at || job.work_done_on || job.status === "done")) return <FlowCols step={7} title="최종견적서 올리기"><FinalQuoteForm job={job} base={base} /></FlowCols>;
  if (NEED_DATES.includes(job.dates_state)) return <FlowCols step={7} title="공사 날짜 올리기"><DatesForm job={job} now={now} embedded /></FlowCols>;
  return <JobPanel job={job} log={log} now={now} base={base} />;
}

/** 기다림 · 끝남 카드: 가운데 칸에 제목 + (큰 값) + 값 줄 */
function Wait({ step, stage, title, big, rows }: { step: number; stage: string; title: string; big?: string; rows: [string, string][] }) {
  return (
    <FlowCols step={step} title={stage}>
      <section className={`${s.card} ${s.wait}`} aria-label={title}>
        <h3 className={s.waitT}>{title}</h3>
        {big ? <b className={`${s.big} mj-num`}>{big}</b> : null}
        {rows.length ? (
          <dl className={s.rows}>
            {rows.map(([k, val]) => <div key={k}><dt>{k}</dt><dd className="mj-num">{val}</dd></div>)}
          </dl>
        ) : null}
      </section>
    </FlowCols>
  );
}
