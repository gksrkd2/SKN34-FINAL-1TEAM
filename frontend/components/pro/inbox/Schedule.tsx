// 작업함 · 일정 탭: GET /vendor/schedule의 반나절을 한 장 달력으로 그려요(팀으로 나누지 않아요).
// 날마다 오전 · 오후 칸에 그 반나절의 실측(booked 확정 | hold 잡아 둠)을 1건 넣고, 더 있으면 '+n'으로 모아 눌러서 봐요. 누르면 이름을 바꿀 수 있어요. 값은 API 그대로예요.
// 달력 칸(주 · 날)과 앞뒤 달 주소는 API가 준 기간(start ~ end)을 보여 주려고 만드는 표시용 날짜예요.
// 보기: 월간(달력) | 목록(일정이 있는 날만). 폰은 늘 목록이에요.
import Link from "next/link";
import { EmptyState } from "@/components/ui/EmptyState";
import { Icon } from "@/components/ui/Icon";
import { ScheduleChip } from "./ScheduleChip";
import { SlotMore } from "./SlotMore";
import { splitSlot } from "./slots";
import type { VendorSchedule } from "@/lib/api/vendor";
import { dateSeoul, dateShort, dueText, rangeText } from "@/lib/format";
import s from "./schedule.module.css";

type Item = VendorSchedule["items"][number];
type Half = "am" | "pm";
type View = "month" | "list";
/** from: undefined = 지금 그대로, null = 오늘부터 */
type HrefFor = (p: { from?: string | null; view?: View }) => string;
const HALVES: { key: Half; text: string }[] = [
  { key: "am", text: "오전" },
  { key: "pm", text: "오후" },
];
const WEEK = ["일", "월", "화", "수", "목", "금", "토"];

/** 'YYYY-MM-DD' ↔ UTC 날짜(표시용 칸 만들기에만 써요) */
const toDate = (d: string) => new Date(`${d}T00:00:00Z`);
const toKey = (d: Date) => d.toISOString().slice(0, 10);
const addDays = (d: Date, n: number) => new Date(d.getTime() + n * 86_400_000);
const monthStart = (y: number, m: number) => toKey(new Date(Date.UTC(y, m, 1)));
/** 칸이 좁아 '노원구 상계동 · 공급 69.4㎡'에서 '공급'만 빼요(글 모양만 바꿔요) */
const shortArea = (t: string) => t.replace(/공급\s*|전용\s*/, "");

function Chip({ x, now, slot }: { x: Item; now: string; slot?: string }) {
  const hold = x.kind === "hold";
  return (
    <ScheduleChip
      slot={slot}
      visitId={x.visit_id}
      area={shortArea(x.area_label)}
      hold={hold}
      due={hold && x.hold_until ? `${dueText(x.hold_until, { now, relative: true })} 수락` : null}
      now={now}
    />
  );
}

export function Schedule({ data, now, view = "month", hrefFor, more = [] }: {
  data: VendorSchedule | null;
  now: string;
  view?: View;
  hrefFor: HrefFor;
  /** 달력 머리 오른쪽 글자 링크: 끝난 일 · 전체 */
  more?: { label: string; n: number; href: string }[];
}) {
  if (!data) return <EmptyState icon="calendar" title="일정을 불러오지 못했어요">잠시 뒤 다시 열어 주세요.</EmptyState>;
  const items = data.items;
  const today = dateSeoul(now);
  const byDay = new Map<string, Item[]>();
  for (const x of items) byDay.set(x.day, [...(byDay.get(x.day) ?? []), x]);
  const at = (day: string, half: Half) => (byDay.get(day) ?? []).filter((x) => x.half === half);

  // 기간을 덮는 주(일 ~ 토)
  const first = toDate(data.start);
  const last = toDate(data.end);
  const from = addDays(first, -first.getUTCDay());
  const to = addDays(last, 6 - last.getUTCDay());
  const weeks: string[][] = [];
  for (let d = from; d <= to; d = addDays(d, 7)) weeks.push(Array.from({ length: 7 }, (_, i) => toKey(addDays(d, i))));

  // 제목 달 = 기간 가운데 날의 달. 앞 · 뒤 달은 그 달 1일부터 봐요
  const mid = addDays(first, Math.floor((last.getTime() - first.getTime()) / 86_400_000 / 2));
  const y = mid.getUTCFullYear();
  const m = mid.getUTCMonth();
  const prev = monthStart(y, m - 1);
  const next = monthStart(y, m + 1);

  const booked = items.filter((x) => x.kind === "booked").length;
  const hold = items.length - booked;
  const label = (day: string) => {
    const d = toDate(day);
    return d.getUTCDate() === 1 || day === weeks[0][0] ? `${d.getUTCMonth() + 1}.${d.getUTCDate()}` : String(d.getUTCDate());
  };
  const busyDays = [...byDay.keys()].sort();

  return (
    <section className={s.box} aria-label="실측 일정">
      <div className={s.head}>
        <div className={s.title}>
          <h3 className={`${s.month} mj-num`}>{m + 1}월</h3>
          <span className={`${s.range} mj-num`}>{rangeText(data.start, data.end, { weekday: true })}</span>
        </div>
        <div className={s.nav}>
          <Link href={hrefFor({ from: prev })} className={s.navBtn} aria-label="이전 달" scroll={false}><Icon name="chevron-left" size={18} /></Link>
          <Link href={hrefFor({ from: next })} className={s.navBtn} aria-label="다음 달" scroll={false}><Icon name="chevron-right" size={18} /></Link>
          <Link href={hrefFor({ from: null })} className={s.todayBtn} scroll={false}>오늘</Link>
        </div>
        <div className={s.right}>
          <ul className={s.legend}>
            <li><span className={`${s.dot} ${s.dotOk}`} aria-hidden="true" />확정 <b className="mj-num">{booked}</b></li>
            <li><span className={`${s.dot} ${s.dotHold}`} aria-hidden="true" />잡아 둠 <b className="mj-num">{hold}</b></li>
          </ul>
          {more.length ? (
            <span className={s.moreL}>
              {more.map((x) => <Link key={x.label} href={x.href} scroll={false}>{x.label} <b className="mj-num">{x.n}</b></Link>)}
            </span>
          ) : null}
          <div className={s.toggle} role="group" aria-label="보기">
            <Link href={hrefFor({ view: "month" })} className={s.tg} aria-current={view === "month" ? "true" : undefined} scroll={false}>월간</Link>
            <Link href={hrefFor({ view: "list" })} className={s.tg} aria-current={view === "list" ? "true" : undefined} scroll={false}>목록</Link>
          </div>
        </div>
      </div>

      {/* 시안 11-30: 달 머리는 바탕 위, 달력 · 목록만 카드 */}
      <div className={s.card}>
      {/* 월간: 한 장 달력(웹 · 태블릿) */}
      {view === "month" ? (
        <table className={s.cal}>
          <caption className="mj-sr">{`${rangeText(data.start, data.end)} 실측 일정. 날마다 오전 · 오후로 나눠 보여요`}</caption>
          <thead>
            <tr>{WEEK.map((w, i) => <th key={w} scope="col" className={i === 0 ? s.sun : i === 6 ? s.sat : undefined}>{w}</th>)}</tr>
          </thead>
          <tbody>
            {weeks.map((wk) => (
              <tr key={wk[0]}>
                {wk.map((day, i) => {
                  const out = day < data.start || day > data.end;
                  const isToday = day === today;
                  return (
                    <td key={day} className={`${s.day} ${out ? s.out : ""}`}>
                      <span className={`${s.num} ${i === 0 ? s.sun : i === 6 ? s.sat : ""} mj-num`}>
                        <span className={isToday ? s.todayNum : undefined}>{label(day)}</span>
                        {isToday ? <span className={s.todayT}>오늘</span> : null}
                      </span>
                      {out ? null : (
                        <div className={s.slots}>
                          {HALVES.map((h) => {
                            // 반나절당 받는 수는 1 ~ 3건: 칸에는 첫 건, 나머지는 '+n'을 눌러 그 반나절 실측을 모두 봐요
                            const xs = at(day, h.key);
                            const { shown, rest } = splitSlot(xs);
                            if (!shown.length) return <div key={h.key} className={s.slotEmpty}>{h.text}</div>;
                            return (
                              <div key={h.key} className={s.slotWrap}>
                                {shown.map((x) => <Chip key={x.visit_id} x={x} now={now} slot={h.text} />)}
                                {rest.length ? (
                                  <SlotMore n={rest.length} title={`${dateShort(day)} ${h.text}`}>
                                    {xs.map((x) => <Chip key={x.visit_id} x={x} now={now} />)}
                                  </SlotMore>
                                ) : null}
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {/* 목록: 일정이 있는 날만 날짜순(폰은 월간에서도 이 목록) */}
      <ol className={`${s.agenda} ${view === "list" ? s.agendaOn : ""}`} aria-label="날짜별 실측 일정">
        {busyDays.length ? busyDays.map((day) => (
          <li key={day} className={s.aDay}>
            <p className={`${s.aDate} mj-num`}>{dateShort(day)}{day === today ? <span className={s.todayT}>오늘</span> : null}</p>
            {HALVES.map((h) => {
              const xs = at(day, h.key);
              return xs.length ? (
                <div key={h.key} className={s.aHalf}>
                  <span className={s.halfT}>{h.text}</span>
                  <div className={s.aChips}>{xs.map((x) => <Chip key={x.visit_id} x={x} now={now} />)}</div>
                </div>
              ) : null;
            })}
          </li>
        )) : <li className={s.aEmpty}>이 기간에 잡힌 실측이 없어요.</li>}
      </ol>
      </div>
    </section>
  );
}
