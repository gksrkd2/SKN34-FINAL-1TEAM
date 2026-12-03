"use client";
// 홈 시작(12/2 시안 H01 · H00): 공사 타일을 여러 개 고르고, '또는 말로' 한 줄을 적으면 재재가 읽은 값을 바로 보여 줘요.
// '시작하기'를 누르면 고른 공사 + 읽은 값을 이 기기 답(mj_guest_v3)에 두고 재재 채팅(/start)으로 가요. 말은 첫 말풍선에만 써요(주소에 넣지 않음).
// 오른쪽 견본은 서버 계산 값 그대로예요(lib/api/guest.getSampleParts). 화면은 더하지 않고, 고른 공사 줄만 진하게 보여요.
import { useState } from "react";
import { useRouter } from "next/navigation";
import { Money } from "@/components/ui/Money";
import { START_INTRO_KEY, readTrades, type TradeKey } from "@/components/start/intro";
import { readLine } from "@/components/start/StartChat";
import type { SampleParts } from "@/lib/api/guest";
import type { Region } from "@/lib/api/project";
import { wonFull } from "@/lib/format";
import { EMPTY_DRAFT, placeText } from "@/lib/guest/info";
import { draftOf, readGuest, writeGuest } from "@/lib/guest/store";
import { tradeLabel } from "@/lib/labels";
import s from "./HomeStart.module.css";

const TILES: { key: TradeKey | null; icon: string; name: string; sub: string }[] = [
  { key: "mokgong", icon: "🪵", name: "목공", sub: "몰딩 · 걸레받이 · 문" },
  { key: "floor", icon: "🟫", name: "마루", sub: "강마루" },
  { key: "dobae", icon: "🧻", name: "도배", sub: "실크 · 합지" },
  { key: null, icon: "🛁", name: "욕실 · 타일", sub: "준비 중" },
];
/** 견본 줄 이름(시안: '목공 - 몰딩 · 걸레받이') */
const SAMPLE_ROW: Record<TradeKey, string> = { mokgong: "목공 - 몰딩 · 걸레받이", floor: "마루 - 강마루", dobae: "도배 - 실크" };
const EXAMPLE = "예: 서대문구 25평 아파트, 살면서 공사해요";

export function HomeStart({ regions, today, sample }: { regions: Region[]; today: string; sample: SampleParts | null }) {
  const router = useRouter();
  const [on, setOn] = useState<TradeKey[]>([]);
  const [text, setText] = useState("");
  const read = text.trim() ? readLine(text, regions, today) : {};
  const saidTrades = readTrades(text);
  const picked = [...new Set([...on, ...saidTrades])];
  // 재재가 읽은 값(지역 · 아파트 · 넓이 · 공사할 때 집 · 공사)
  const got = [
    read.sgg ? placeText(regions, { sido: read.sido ?? "", sgg: read.sgg }).split(" ").at(-1) : "",
    /아파트/.test(text) ? "아파트" : "",
    read.area ? `${read.basis === "exclusive" ? "전용" : "공급"} ${read.area}㎡` : "",
    read.occupied == null ? "" : read.occupied ? "살면서 공사" : "빈 집",
    ...saidTrades.map(tradeLabel),
  ].filter(Boolean);

  function toggle(k: TradeKey) { setOn((x) => (x.includes(k) ? x.filter((y) => y !== k) : [...x, k])); }

  function start() {
    const say = text.trim().slice(0, 300);
    const mok = picked.includes("mokgong");
    const flo = picked.includes("floor");
    // 이 기기에 적어 둔 답 위에 새로 고른 공사 · 읽은 값만 덮어요(아무것도 안 골랐으면 공사는 그대로)
    const saved = readGuest();
    const base = saved ? draftOf(saved) : EMPTY_DRAFT;
    const trades = picked.length ? { mok, flo, floor: flo ? (base.floor ?? "maru") : null, dobae: picked.includes("dobae") } : {};
    writeGuest({ ...base, ...read, ...trades });
    try { window.sessionStorage.setItem(START_INTRO_KEY, JSON.stringify({ trades: picked, say })); } catch { /* 막혀도 노트에서 이어가요 */ }
    router.push("/start");
  }

  const parts = sample?.parts ?? [];
  const pyeong = parts[0]?.quote.pyeong;
  return (
    <div className={s.wrap}>
      <section className={s.left} aria-labelledby="home-t">
        <p className={s.eb}>인테리어가 처음이어도</p>
        <h1 id="home-t" className={s.h}>어떤 공사를 하세요?<br /><span className={s.blue}>재재가 끝까지 챙겨요</span></h1>
        <p className={s.lead}>여러 개 골라도 돼요</p>
        <div className={s.tiles} role="group" aria-label="하고 싶은 공사">
          {TILES.map((t) => {
            const sel = !!t.key && picked.includes(t.key);
            return (
              <button key={t.name} type="button" className={`${s.tile} ${sel ? s.on : ""}`} disabled={!t.key} aria-pressed={t.key ? sel : undefined}
                onClick={() => t.key && toggle(t.key)}>
                <span className={s.bx} aria-hidden="true">✓</span>
                <span className={s.ic} aria-hidden="true">{t.icon}</span>
                <b>{t.name}</b>
                <small>{t.sub}</small>
              </button>
            );
          })}
        </div>
        <p className={s.or}>또는 말로</p>
        <form className={s.ask} onSubmit={(e) => { e.preventDefault(); start(); }}>
          <label htmlFor="home-say" className="mj-sr">어떤 집을 고치려고 하세요?</label>
          <input id="home-say" className={s.askIn} maxLength={300} value={text} placeholder={EXAMPLE} autoComplete="off" onChange={(e) => setText(e.target.value)} />
          <button type="submit" className={s.go}>{picked.length ? `시작하기 · ${picked.length}개` : "시작하기"}</button>
        </form>
        {got.length ? <p className={s.read} role="status">✓ 재재가 읽었어요: {got.join(" · ")}</p> : null}
        <p className={s.trust}><span>가입 없이 1분</span>{parts[0]?.quote.quotes != null ? <span>업체 견적 {parts[0].quote.quotes}건 시장 단가</span> : null}<span>연락처는 동의할 때만</span></p>
      </section>
      <div className={s.right}>
        {sample && parts.length ? (
          <section className={s.sample} aria-labelledby="home-sample">
            <small id="home-sample">이렇게 나와요 · 시장견적서 견본</small>
            <p className={s.cond}>{pyeong ? `${pyeong}평 · ` : ""}{parts.map((p) => tradeLabel(p.trade)).join(" · ")}</p>
            <Money value={sample.total} size="big" className={s.big} />
            <ul className={s.rows}>
              {parts.map((p) => (
                <li key={p.trade} className={picked.length && !picked.includes(p.trade) ? s.dim : undefined}>
                  <span>{SAMPLE_ROW[p.trade]}</span><b className="mj-num">{wonFull(p.quote.total)}</b>
                </li>
              ))}
            </ul>
            <p className={s.s1}>업체 견적이 아니라 믿집 참고 금액이에요 · 부가세 포함</p>
          </section>
        ) : null}
        <ol className={s.how} aria-label="이렇게 진행돼요">
          <li><i>1</i><b>시장견적서</b><small>1분</small></li>
          <li><i>2</i><b>공사별 업체 3곳 비교</b></li>
          <li><i>3</i><b>실측 · 일정은 재재가</b></li>
        </ol>
      </div>
    </div>
  );
}
