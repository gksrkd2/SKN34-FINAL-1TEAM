"use client";
// 지난 단계 보기(왼쪽 단계를 눌러 ?view=n, 시안 11-30): 맨 위 '지금은 … · 지금 단계로' 띠 + STEP n 이름 · 완료 + 그 단계 값 카드.
// 2 기간 답하기 = 보낸 기간을 두 달 달력에, 3 고객 날짜 고름 · 4 실측 = 그 달 달력에 고른 반나절. 값은 모두 API 그대로예요.
import Link from "next/link";
import type { ReactNode } from "react";
import type { VendorQuoteBoard, VendorVisitV3 } from "@/lib/api/vendor";
import { dateSeoul, dateShort, rangeText, timeSeoul, won } from "@/lib/format";
import { PeriodCalendar, PeriodLegend } from "../visit/PeriodCalendar";
import { VisitPhotos } from "../visit/facts";
import { FlowCols } from "./FlowCols";
import { PickPanel } from "./PickPanel";
import type { FlowWeek } from "./RequestFlow";
import vs from "../visit/visit.module.css";
import s from "./flow.module.css";

const noop = () => {};

/** 값 카드: 작은 이름 + 큰 값 (+ 오른쪽 링크) + 작은 칸들 */
function Big({ label, value, link, boxes, children }: { label: string; value: string; link?: { href: string; text: string } | null; boxes?: [string, string][]; children?: ReactNode }) {
  return (
    <section className={s.viewCard}>
      <div className={s.viewTop}>
        <div className={s.viewTx}>
          <span className={`${s.viewL} mj-num`}>{label}</span>
          <b className={`${s.viewBig} mj-num`}>{value}</b>
        </div>
        {link ? <Link href={link.href} className={s.viewLink} scroll={false}>{link.text} ›</Link> : null}
      </div>
      {boxes?.length ? (
        <div className={s.viewBoxes}>
          {boxes.map(([k, v]) => <div key={k}><span>{k}</span><b className="mj-num">{v}</b></div>)}
        </div>
      ) : null}
      {children}
    </section>
  );
}

export function StepView({ i, name, rows, v, board, now, week, base, top }: {
  i: number;
  name: string;
  rows: [string, string][];
  v: VendorVisitV3;
  board: VendorQuoteBoard | null;
  now: string;
  week: FlowWeek | null;
  base: string;
  /** '지금은 … · 지금 단계로' 띠 */
  top: ReactNode;
}) {
  const badge = <span className={s.doneTag}>완료</span>;

  // 2 기간 답하기: 보낸 기간을 그때 달력 모양으로
  if (i === 1 && v.window) {
    const w = v.window;
    return (
      <FlowCols step={2} title={name} top={top} badge={badge} extra={<PeriodLegend />} rightLabel="보낸 기간" right={
        <>
          <div>
            <span className={vs.sideL}>보낸 기간</span>
            <b className={`${vs.sideBig} mj-num`}>{rangeText(w.start, w.end, { weekday: true })}</b>
          </div>
          <dl className={vs.sideRows}>
            <div><dt>빠지는 날</dt><dd className="mj-num">{w.excluded.length ? w.excluded.map((d) => dateShort(d)).join(", ") : "없어요"}</dd></div>
            <div><dt>고객이 고르면 바로 확정</dt><dd>{w.instant ? "켬" : "끔"}</dd></div>
            <div><dt>고객이 고르는 기한</dt><dd className="mj-num">{`${dateShort(w.pick_due_at)} ${timeSeoul(w.pick_due_at)}`}</dd></div>
          </dl>
        </>
      }>
        <section className={vs.pcard} aria-label="보낸 기간 달력">
          <PeriodCalendar label="보낸 기간" value={{ start: w.start, end: w.end, excluded: w.excluded }} onChange={noop} today={dateSeoul(now)} wish={v.wish_start && v.wish_end ? { from: v.wish_start, to: v.wish_end } : null} taken={v.taken} month={w.start} wide months={2} readOnly />
        </section>
      </FlowCols>
    );
  }

  // 3 고객 날짜 고름 · 4 실측: 그 달 달력에 고른 반나절
  if ((i === 2 || i === 3) && v.booked && week) {
    return <PickPanel v={v} now={now} items={week.items} openDays={week.openDays} kind="view" back={top} />;
  }

  // 1 요청 받음: 받은 때 + 희망 기간 · 공사 시작 희망 (+ 메모 · 사진)
  if (i === 0) {
    return (
      <FlowCols step={1} title={name} top={top} badge={badge}>
        <Big
          label="받은 때"
          value={`${dateShort(v.received_at)} ${timeSeoul(v.received_at)}`}
          boxes={[
            ["고객 희망 기간", v.wish_start && v.wish_end ? rangeText(v.wish_start, v.wish_end, { weekday: true }) : "—"],
            ["공사 시작 희망", v.work_wish_on ? dateShort(v.work_wish_on) : "—"],
          ]}
        >
          {v.message ? <p className={s.viewNote}>{v.message}</p> : null}
          <VisitPhotos v={v} />
        </Big>
      </FlowCols>
    );
  }

  // 5 견적서: 보낸 견적서마다 한 장
  if (i === 4 && board?.sent.length) {
    return (
      <FlowCols step={5} title={name} top={top} badge={badge}>
        {board.sent.map((q, j, all) => (
          <Big
            key={q.id}
            label={`${all.length - j}번째 견적서${q.sent_at ? ` · ${dateShort(q.sent_at)} 보냄` : ""}`}
            value={q.total != null ? won(q.total) : "—"}
            boxes={[["공사 기간", q.days ? `${q.days}일` : "—"], ["유효기간", q.valid_until ? `${dateShort(q.valid_until)}까지` : "—"]]}
          />
        ))}
      </FlowCols>
    );
  }

  // 6 고객 확정: 확정 금액 + 견적서 보기
  if (i === 5) {
    const q = board?.sent[0];
    return (
      <FlowCols step={6} title={name} top={top} badge={badge}>
        <Big label="고객 확정" value={q?.total != null ? `${won(q.total)}으로 확정` : "확정"} link={board?.sent.length ? { href: `${base}?view=5`, text: "견적서 보기" } : null} />
      </FlowCols>
    );
  }

  return (
    <FlowCols step={i + 1} title={name} top={top} badge={badge}>
      <section className={s.viewCard} aria-label={`${name} 기록`}>
        <dl className={s.rows}>
          {rows.map(([k, val], j) => <div key={`${k}${j}`}><dt>{k}</dt><dd className="mj-num">{val}</dd></div>)}
        </dl>
      </section>
    </FlowCols>
  );
}
