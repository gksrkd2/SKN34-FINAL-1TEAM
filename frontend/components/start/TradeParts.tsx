// 표준견적서 공정별 줄 · 순서 띠(#193): 공사 순서 목공 → (타일) → 마루 → 도배. 타일은 준비 중이라 고른 공사(예전 공사)에만 보여요. 고른 공정만 줄이 와요.
// 금액은 공정마다 계산 엔진 값 그대로예요. 공정 합계를 화면에서 더하지 않아요.
import { QuoteLines } from "@/components/ui/QuoteLines";
import type { StdView } from "@/lib/guest/standard";
import { tradeLabel } from "@/lib/labels";
import s from "./standard.module.css";

const ORDER = [{ key: "mokgong", label: "목공" }, { key: "tile", label: "타일" }, { key: "floor", label: "마루" }, { key: "dobae", label: "도배" }] as const;

export function TradeOrder({ has }: { has: string[] }) {
  return (
    <ol className={s.order} aria-label="공사 순서">
      {ORDER.filter((t) => t.key !== "tile" || has.includes("tile")).map((t, i) => (
        <li key={t.key} className={has.includes(t.key) ? s.orderOn : undefined}>
          <span className="mj-num">{i + 1}</span> {t.label}
        </li>
      ))}
    </ol>
  );
}

export function TradePartSheets({ parts }: { parts: NonNullable<StdView["parts"]> }) {
  return (
    <>
      {parts.map((p) => (
        <section key={p.trade} className={s.group} aria-labelledby={`std-${p.trade}`}>
          <h2 id={`std-${p.trade}`} className={s.eyebrow}>{tradeLabel(p.trade)} 줄 · 이 공정만의 합계예요</h2>
          <QuoteLines lines={p.lines} totals={{ supply: p.supply, vat: p.vat, total: p.total }} vatSplit caption={`${tradeLabel(p.trade)} 표준견적서 줄`} />
        </section>
      ))}
    </>
  );
}
