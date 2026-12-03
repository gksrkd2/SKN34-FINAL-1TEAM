// 공사 날짜 한 번에 보기(12/2 시안 18): 공정마다 업체가 낸 공사 날짜를 한 축에 막대로 보고, 겹치지 않으면 'n곳 수락'.
// 날짜 · 겹침은 서버 값 그대로: 막대 칸은 proposal_days(수락 전, 계산 엔진이 펼친 날) · 공정표 days(수락한 공정),
// 겹침은 fit_pending(다른 공정이 낸 날짜까지 본 겹침), 할 수 있는 날은 fit_pending.start_from · end_by.
// 화면은 날짜를 계산하지 않고, 받은 날짜 글을 순서대로 놓기만 해요.
import type { ApiPlan } from "@/lib/api/project";
import type { ApiSchedule } from "@/lib/api/schedule";
import { dateShort } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import { Button } from "@/components/ui/Button";
import { gwaWa, iGa } from "@/components/vendors/text";
import o from "./OrderCard.module.css";
import s from "./DatesCard.module.css";

const TONE: Record<string, string> = { mokgong: o.mok, tile: o.tile, floor: o.floor, dobae: o.dobae };

export function DatesCard({ trades, schedule, plan, busy, onAccept, onOther }: {
  trades: string[]; schedule: ApiSchedule; plan: ApiPlan | null; busy: boolean;
  /** 수락 기다리는 날짜들(공정 순서). 버전을 이어 받으며 하나씩 수락해요 */
  onAccept: (items: { dealId: string; proposalId: string }[]) => void;
  /** 겹친 공정: 다른 날 요청 창으로 */
  onOther: (trade: string) => void;
}) {
  const rows = trades.map((t) => {
    const dl = schedule.trades.find((x) => x.deal.trade === t) ?? null;
    const wait = dl?.dates_state === "proposed" && dl.proposal ? dl.proposal : null;
    const days = wait ? dl!.proposal_days ?? [] : dl?.dates_state === "scheduled" ? (plan?.days ?? []).filter((d) => d.trade === t).map((d) => d.day) : [];
    return { t, dl, wait, days, hit: wait ? dl?.fit_pending?.conflicts ?? [] : [] };
  });
  const pending = rows.filter((r) => r.wait);
  // 겹치거나 순서가 어긋나면(서버 fit) 뒤 공정이 날을 옮겨요: 앞 공정 · 이미 수락한 공정과 안 맞는 줄만 빨갛게
  const moves = (r: (typeof rows)[number]) => r.hit.filter((c) => trades.indexOf(c.trade) < trades.indexOf(r.t) || !pending.some((p) => p.t === c.trade));
  const marked = rows.map((r) => ({ ...r, bad: moves(r) }));
  if (!pending.length) return null;
  const axis = [...new Set(rows.flatMap((r) => r.days))].sort();
  const n = Math.max(axis.length, 1);
  const bad = marked.find((r) => r.bad.length);
  return (
    <div className={o.card}>
      <p className={o.head}><b>공사 날짜 · {trades.map(tradeLabel).join(" → ")}</b><small>업체가 낸 날짜</small></p>
      <div className={o.grid} style={{ ["--n" as string]: n }} role="table" aria-label="공정별 공사 날짜">
        <div className={o.row} role="row">
          <span role="columnheader"><span className="mj-sr">공사</span></span>
          <span className={o.axis} role="columnheader">{axis.map((d) => <i key={d}>{Number(d.slice(8, 10))}</i>)}</span>
          <span role="columnheader"><span className="mj-sr">확인</span></span>
        </div>
        {marked.map((r, j) => {
          const idx = r.days.map((d) => axis.indexOf(d));
          const from = idx.length ? Math.min(...idx) : -1;
          const to = idx.length ? Math.max(...idx) : -1;
          const label = !r.dl ? "업체 확정 전" : !r.days.length ? "날짜 기다림" : r.bad.length ? `✕ ${gwaWa(r.bad.map((c) => tradeLabel(c.trade)).join(" · "))} 안 맞음` : !r.wait ? "✓ 수락함" : j === 0 ? "✓ 첫 공정" : "✓ 안 겹침";
          return (
            <div key={r.t} className={o.row} role="row">
              <span role="cell" className={o.name}><b>{tradeLabel(r.t)}</b><small>{r.dl?.deal.vendor_name ?? ""}</small></span>
              <span role="cell" className={o.axis}>
                {from >= 0 ? <em className={`${o.bar} ${r.bad.length ? s.bad : TONE[r.t] ?? ""}`} style={{ gridColumn: `${from + 1} / ${to + 2}` }} aria-label={`${dateShort(r.days[0])} ~ ${dateShort(r.days[r.days.length - 1])}`} /> : null}
              </span>
              <span role="cell" className={r.bad.length ? s.no : s.ok}>{label}</span>
            </div>
          );
        })}
      </div>
      {bad?.dl ? (
        <div className={s.alt}>
          <span>{iGa(bad.dl.deal.vendor_name)} 낸 날</span>
          {bad.wait ? <span className={`${s.chip} ${s.chipBad}`}>{dateShort(bad.wait.start)} ~ {dateShort(bad.wait.end)}<small>✕ {gwaWa(tradeLabel(bad.bad[0].trade))} 겹치거나 앞서요</small></span> : null}
          <button type="button" className={s.chip} onClick={() => onOther(bad.t)}>다른 날 요청 ›<small>{fitText(bad.dl.fit_pending)}</small></button>
        </div>
      ) : null}
      {trades.includes("floor") ? <p className={o.foot}>마루는 다른 공사와 같은 날 하지 않아요 · 바닥에 다른 업체가 다니지 않게</p> : null}
      <div className={s.nav}>
        <span className={bad ? s.no : s.ok}>{bad ? `✕ ${tradeLabel(bad.t)} 날짜가 다른 공정과 안 맞아요 · 다른 날을 요청해요` : trades.length > 1 ? "겹치는 날 없음" : "날짜 확인"}</span>
        <Button size="sm" busy={busy} disabled={!!bad} onClick={() => onAccept(pending.map((r) => ({ dealId: r.dl!.deal.id, proposalId: r.wait!.id })))}>공사 날짜 {pending.length}곳 수락</Button>
      </div>
    </div>
  );
}

/** 겹치지 않게 할 수 있는 날(서버 fit_pending 그대로) */
function fitText(f: { start_from: string | null; end_by: string | null } | null | undefined): string {
  if (f?.start_from && f.end_by) return `${dateShort(f.start_from)} ~ ${dateShort(f.end_by)} 사이면 안 겹쳐요`;
  if (f?.start_from) return `${dateShort(f.start_from)}부터면 안 겹쳐요`;
  if (f?.end_by) return `${dateShort(f.end_by)}까지 끝나면 안 겹쳐요`;
  return "업체에 다른 날을 물어봐요";
}
