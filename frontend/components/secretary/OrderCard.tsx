// 가입 뒤 첫 카드(12/2 시안 08): 공사 순서 막대. 일 칸은 서버 예상 공정표(plan.days)의 n번째 공사일, 금액은 서버 overview.money 공정별 표준견적서 그대로
import type { ApiPlan } from "@/lib/api/project";
import { wonFull } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import s from "./OrderCard.module.css";

const WHY: Record<string, string> = { mokgong: "먼지 나는 일 먼저", tile: "물 쓰는 일은 마루 전에", floor: "다른 공사와 안 겹치게", dobae: "마무리" };
const TONE: Record<string, string> = { mokgong: s.mok, tile: s.tile, floor: s.floor, dobae: s.dobae };

export function OrderCard({ plan, trades, std, onStd }: { plan: ApiPlan | null; trades: string[]; std: (t: string) => number | null; onStd?: () => void }) {
  // 공사하는 날만 순서대로 1, 2, 3 … (쉬는 날은 빼요)
  const work = (plan?.days ?? []).filter((d) => d.trade);
  const dayNo = [...new Set(work.map((d) => d.day))];
  const n = dayNo.length;
  const rows = trades.map((t) => {
    const mine = work.filter((d) => d.trade === t).map((d) => dayNo.indexOf(d.day));
    return { t, from: mine.length ? Math.min(...mine) : -1, to: mine.length ? Math.max(...mine) : -1, days: new Set(mine).size };
  });
  return (
    <div className={s.card}>
      <p className={s.head}><b>공사 순서</b><small>표준견적서 기준 · 부가세 포함</small></p>
      <div className={s.grid} style={{ ["--n" as string]: Math.max(n, 1) }} role="table" aria-label="공사 순서와 공사 날짜 순서">
        <div className={s.row} role="row">
          <span role="columnheader"><span className="mj-sr">공사</span></span>
          <span className={s.axis} role="columnheader">{dayNo.map((_, i) => <i key={i}>{i + 1}</i>)}</span>
          <span role="columnheader" className={s.amt}>금액</span>
        </div>
        {rows.map((r, i) => {
          const v = std(r.t);
          return (
            <div key={r.t} className={s.row} role="row">
              <span role="cell" className={s.name}><b>{i + 1} {tradeLabel(r.t)}{r.days ? ` · ${r.days}일` : ""}</b><small>{WHY[r.t] ?? ""}</small></span>
              <span role="cell" className={s.axis}>
                {r.from >= 0 ? <em className={`${s.bar} ${TONE[r.t] ?? ""}`} style={{ gridColumn: `${r.from + 1} / ${r.to + 2}` }} aria-label={`${r.from + 1}일째부터 ${r.to + 1}일째까지`} /> : <small className={s.none}>날짜 계산 전</small>}
              </span>
              <span role="cell" className={`${s.amt} mj-num`}>{v != null ? wonFull(v) : "—"}</span>
            </div>
          );
        })}
      </div>
      <p className={s.foot}>
        <span>일 = 공사 날짜 순서 · 실제 날짜는 업체와 맞춰요</span>
        {onStd ? <button type="button" className={s.link} onClick={onStd}>줄별 내역 · 근거 ›</button> : null}
      </p>
    </div>
  );
}
