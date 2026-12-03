// 재재 '전체' 탭(공정이 둘 이상인 공사): 서버 overview.flow 한 줄 → 대화 말풍선 모양. 글 · 날짜는 서버 값 그대로예요(시험: flowAll.test.mts).
// - 날짜 없는 줄은 '지금' 말(순서 · 같이 담기)이라 먼저 알려 드려요 말풍선으로 보여요
// - 공정끼리 넘겨주는 말 · 지금 말에는 그 공정 탭으로 가는 단추를 달아요
// - 공정 이름은 부르는 쪽이 넘겨요(lib/labels tradeLabel). 마루 · 타일처럼 공정이 늘어도 여기는 그대로예요

export type FlowLine = { kind: string; trade: string | null; prev?: string | null; on: string | null; text: string; check?: string | null; who?: string | null };
/** go.step: 그 공정 보드의 칸(3 실측 · 5 공사 날짜). 없으면 공정만 열어요 */
export type FlowCard = { key: string; kind: string; on: string | null; text: string; alert: boolean; go: { trade: string; label: string; step?: number } | null; who: string | null; trade: string | null };

/** 이 줄에서 갈 공정 탭과 단추 글. 순서 말 · 앞 공정 먼저 끝내기는 앞 공정으로, 넘겨주는 말 · 같이 담기는 뒤 공정으로 */
export function flowGo(l: FlowLine, trades: readonly string[], label: (t: string) => string): FlowCard["go"] {
  const front = l.kind === "order" || l.kind === "before_dates";
  const to = front ? l.prev : l.trade;
  if (!to || !trades.includes(to)) return null;
  const w = label(to);
  if (l.kind === "order") return { trade: to, label: `${w} 먼저 진행하기` };
  if (l.kind === "before_dates") return { trade: to, label: `${w} 날짜 잡으러 가기` };
  if (l.kind === "together") return { trade: to, label: `${w} 업체 담으러 가기` };
  if (l.kind === "handoff_done" || l.kind === "handoff_dates") return { trade: to, label: `${w} 탭으로` };
  if (l.kind === "work_done") return { trade: to, label: `${w} 끝 확인하러 가기` };
  // 12/1 재재 먼저 말하기: 업체가 낸 날짜는 그 공정 보드의 날짜 칸으로 바로 가요
  if (l.kind === "visit_offered") return { trade: to, label: `${w} 실측 날짜 고르기`, step: 3 };
  if (l.kind === "dates_proposed") return { trade: to, label: `${w} 공사 날짜 보기`, step: 5 };
  // 12/2 6B: 업체가 안 옴 · 답 없음 · 못 받음 → 그 공정 업체 칸에서 새 업체
  if (l.kind === "visit_lost") return { trade: to, label: `${w} 업체 다시 고르기`, step: 2 };
  return null;
}

export function flowCards(lines: readonly FlowLine[], trades: readonly string[], label: (t: string) => string): FlowCard[] {
  return lines.map((l, i) => ({
    key: `${l.kind}:${l.trade ?? "-"}:${i}`,
    kind: l.kind,
    on: l.on,
    text: l.text,
    alert: l.on == null || l.kind === "work_done" || l.kind.startsWith("handoff") || l.kind === "all_done" || l.kind === "visit_offered" || l.kind === "dates_proposed" || l.kind === "visit_lost" || (l.check != null && l.check !== "ok"),
    go: flowGo(l, trades, label),
    who: l.who ?? null,
    trade: l.trade,
  }));
}

/** 공사 끝 확인이 남은 다른 공정(완료 확인은 공정마다 따로예요). 순서는 받은 그대로 */
export function checkLeft(deals: readonly { trade: string; status: string }[], active: string): string[] {
  // 고칠 곳이 있어 업체가 고치는 중(fixing)인 공정도 끝 확인이 남았어요
  return deals.filter((d) => d.trade !== active && (d.status === "checking" || d.status === "fixing")).map((d) => d.trade);
}

type Money = { all_confirmed: boolean; total: number; by_trade: readonly { trade: string; total: number }[] };
type Finals = { final_total?: number | null; confirmed_total: number; rows: readonly { trade: string; final?: { total: number } | null }[] };
/** 대화 맨 아래 합계 한 줄: 최종견적서가 공정마다 다 오면 그 합계, 아니면 확정 합계(모두 서버 값 그대로) */
export function finalSum(fq: Finals | null | undefined, money: Money): { kind: "final" | "confirmed"; total: number; parts: { trade: string; total: number }[]; confirmed: number } | null {
  if (fq?.final_total != null) return { kind: "final", total: fq.final_total, parts: fq.rows.map((r) => ({ trade: r.trade, total: r.final?.total ?? 0 })), confirmed: fq.confirmed_total };
  if (money.all_confirmed) return { kind: "confirmed", total: money.total, parts: money.by_trade.map((m) => ({ trade: m.trade, total: m.total })), confirmed: money.total };
  return null;
}

/** 묶음으로 보낼 실측 날짜에 같은 날 같은 반나절이 둘 넘나(한 집에 반나절마다 한 업체). 겹치면 보내기를 막아요 */
export function sameHalf(items: readonly { day: string; half: string }[]): boolean {
  return new Set(items.map((x) => `${x.day}/${x.half}`)).size !== items.length;
}
