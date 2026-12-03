"use client";
// 실측 영업일 등록(2026-11-25 회의): 업체가 실측 받는 요일과 쉬는 날을 미리 정해 두면, 고객은 이 안의 빈 반나절만 골라 요청해요.
// GET · PUT /vendor/open-days. 반나절마다 받는 수(칸)는 업체 정보의 기존 값을 그대로 써요.
// 웹: [요일 · 빠른 선택 / 쉬는 날 | 큰 칸 달력], 저장은 머리 오른쪽. 폰: 위아래로 쌓고 저장은 아래 띠.
// 달력 칸(주 · 날)은 보여 주려고 만드는 표시용 날짜예요. 지난 날 · 받지 않는 요일은 누를 수 없어요.
// 공휴일은 API(holidays, refprice.holidays) 그대로 날짜 아래 이름으로 보여요. 공휴일도 쉬는 날로 따로 고를 수 있어요.
import { useState } from "react";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { useToast } from "@/components/ui/Toast";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { dateShort } from "@/lib/format";
import s from "./OpenDaysForm.module.css";

type Days = Schemas["OpenDaysOut"];
/** 화면 순서는 일 ~ 토, 값(open_weekdays)은 월 0 ~ 일 6 */
const SHOW = [{ v: "6", t: "일" }, { v: "0", t: "월" }, { v: "1", t: "화" }, { v: "2", t: "수" }, { v: "3", t: "목" }, { v: "4", t: "금" }, { v: "5", t: "토" }];
const HEAD = ["일", "월", "화", "수", "목", "금", "토"];
const PRESETS = [
  { label: "평일만", days: ["0", "1", "2", "3", "4"] },
  { label: "월 ~ 토", days: ["0", "1", "2", "3", "4", "5"] },
  { label: "매일", days: ["0", "1", "2", "3", "4", "5", "6"] },
];
/** 요일 · 쉬는 날을 순서와 상관없이 견줘요 */
const key = (w: string[], off: string[]) => `${[...w].sort().join(",")}|${[...off].sort().join(",")}`;
const toDate = (d: string) => new Date(`${d}T00:00:00Z`);
const toKey = (d: Date) => d.toISOString().slice(0, 10);

export function OpenDaysForm({ initial, today }: { initial: Days; today: string }) {
  const toast = useToast();
  const [week, setWeek] = useState<string[]>(initial.open_weekdays.map(String));
  const [off, setOff] = useState<string[]>(initial.off_days);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [month, setMonth] = useState(() => today.slice(0, 7));
  const holiday = new Map((initial.holidays ?? []).map((h) => [h.day, h.name]));
  // 마지막으로 저장한 값. 바꾸고 저장하지 않으면 저장 단추 옆에 알려요
  const [saved, setSaved] = useState(() => key(initial.open_weekdays.map(String), initial.off_days));
  const dirty = key(week, off) !== saved;

  async function save() {
    if (!week.length) { setErr("실측 받는 요일을 하루 이상 골라 주세요."); return; }
    setBusy(true);
    setErr(null);
    try {
      const out = await call<Days>("PUT", "/vendor/open-days", { open_weekdays: week.map(Number), off_days: off });
      setWeek(out.open_weekdays.map(String));
      setOff(out.off_days);
      setSaved(key(out.open_weekdays.map(String), out.off_days));
      toast.show("영업일을 저장했어요");
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const toggleDay = (v: string) => { setWeek(week.includes(v) ? week.filter((x) => x !== v) : [...week, v]); setErr(null); };
  const toggleOff = (d: string) => setOff(off.includes(d) ? off.filter((x) => x !== d) : [...off, d].sort());

  // 달력: 그 달을 덮는 주(일 ~ 토)
  const [y, m] = month.split("-").map(Number);
  const first = new Date(Date.UTC(y, m - 1, 1));
  const last = new Date(Date.UTC(y, m, 0));
  const start = new Date(first.getTime() - first.getUTCDay() * 86_400_000);
  const cells: (string | null)[] = [];
  for (let d = start; d <= last || cells.length % 7; d = new Date(d.getTime() + 86_400_000)) cells.push(d < first || d > last ? null : toKey(d));
  const moveMonth = (n: number) => { const d = new Date(Date.UTC(y, m - 1 + n, 1)); setMonth(toKey(d).slice(0, 7)); };
  const canPrev = month > today.slice(0, 7);
  const offSorted = [...off].sort();

  const saveBtn = (size: "md" | "lg") => <Button size={size} onClick={save} busy={busy}>{busy ? "저장하는 중" : "영업일 저장"}</Button>;

  return (
    <>
      <div className={s.head}>
        <h1 className={s.title}>실측 영업일</h1>
        <div className={s.headAct}>
          {dirty ? <span className={s.dirty}>저장 안 됨</span> : null}
          {saveBtn("md")}
        </div>
      </div>
      {err ? <p className="mj-error" role="alert">{err}</p> : null}

      <div className={s.cols}>
        <div className={s.left}>
          <section className={s.card} aria-labelledby="od-week">
            <div className={s.cardH}>
              <h2 id="od-week" className={s.h}>실측 받는 요일</h2>
              <span className={`${s.count} mj-num`}>주 {week.length}일</span>
            </div>
            <div className={s.days} role="group" aria-label="실측 받는 요일">
              {SHOW.map((d) => (
                <button key={d.v} type="button" className={s.day} aria-pressed={week.includes(d.v)} onClick={() => toggleDay(d.v)}>{d.t}</button>
              ))}
            </div>
            <p className={s.sub}>빠른 선택</p>
            <div className={s.presets} role="group" aria-label="요일 한 번에 고르기">
              {PRESETS.map((p) => {
                const on = key(week, []) === key(p.days, []);
                return <button key={p.label} type="button" className={s.preset} aria-pressed={on} onClick={() => { setWeek(p.days); setErr(null); }}>{p.label}</button>;
              })}
            </div>
          </section>

          <section className={s.card} aria-labelledby="od-off">
            <div className={s.cardH}>
              <h2 id="od-off" className={s.h}>쉬는 날</h2>
              <span className={`${s.count} mj-num`}>{off.length}일</span>
            </div>
            {offSorted.length ? (
              <ul className={s.offList}>
                {offSorted.map((d) => (
                  <li key={d}>
                    <button type="button" className={`${s.offChip} mj-num`} onClick={() => toggleOff(d)} aria-label={`${dateShort(d)} 쉬는 날 풀기`}>
                      {dateShort(d)}<Icon name="close" size={14} />
                    </button>
                  </li>
                ))}
              </ul>
            ) : <p className={s.none}>없음</p>}
          </section>
        </div>

        <section className={`${s.card} ${s.calCard}`} aria-label="쉬는 날 달력">
          <div className={s.calHead}>
            <h2 className={`${s.calT} mj-num`}>{y}년 {m}월</h2>
            <div className={s.calNav}>
              <button type="button" className={s.navBtn} onClick={() => moveMonth(-1)} disabled={!canPrev} aria-label="이전 달"><Icon name="chevron-left" size={18} /></button>
              <button type="button" className={s.navBtn} onClick={() => moveMonth(1)} aria-label="다음 달"><Icon name="chevron-right" size={18} /></button>
            </div>
          </div>
          <div className={s.grid} role="grid" aria-label={`${y}년 ${m}월`}>
            {HEAD.map((h, i) => <span key={h} className={`${s.wd} ${i === 0 ? s.sun : i === 6 ? s.sat : ""}`} role="columnheader">{h}</span>)}
            {cells.map((d, i) => {
              if (!d) return <span key={`x${i}`} className={s.blank} />;
              const wd = String((toDate(d).getUTCDay() + 6) % 7);
              const past = d < today;
              const closed = !week.includes(wd);
              const isOff = off.includes(d);
              const hol = holiday.get(d);
              const cls = [s.cell, past ? s.past : closed ? s.closed : isOff ? s.off : s.open, hol ? s.hol : "", d === today ? s.today : ""].join(" ");
              return (
                <button key={d} type="button" className={cls} disabled={past || closed} aria-pressed={isOff} onClick={() => toggleOff(d)}
                  aria-label={`${dateShort(d)}${hol ? ` ${hol}` : ""}${past ? " 지난 날" : closed ? " 받지 않는 요일" : isOff ? " 쉬는 날" : " 실측 받아요"}`} title={hol}>
                  <span className={`${hol ? s.holN : ""} mj-num`}>{toDate(d).getUTCDate()}</span>
                  {d === today ? <small>오늘</small> : hol ? <small className={s.holT}>{hol}</small> : isOff && !past ? <small>쉬어요</small> : null}
                </button>
              );
            })}
          </div>
          <ul className={s.legend}>
            <li><span className={`${s.lg} ${s.open}`} />실측 받아요</li>
            <li><span className={`${s.lg} ${s.off}`} />쉬는 날</li>
            <li><span className={`${s.lg} ${s.closed}`} />받지 않는 요일</li>
            <li><span className={`${s.lg} ${s.lgHol}`} />공휴일</li>
          </ul>
        </section>
      </div>

      <div className={s.phoneBar}>
        <BottomBar note={dirty ? "바꾼 내용을 아직 저장하지 않았어요" : undefined}>{saveBtn("lg")}</BottomBar>
      </div>
    </>
  );
}
