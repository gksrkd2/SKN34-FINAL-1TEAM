// 원하는 공사 '하고 싶은 공사' 칩 고르기와 제출할 때 옮겨 갈 오류 칸(#234). 순수 함수라 pnpm test:unit으로 봐요.
// 탭은 없어요(2026-11-30 사용자): 칩으로 공정을 고르면 고른 공정의 자세히 칸이 아래에 공사 순서대로 펼쳐져요.
export type WorkTrade = "mokgong" | "dobae" | "floor";

/** 칩 순서(사용자가 정한 순서) */
export const TRADE_CHIPS: readonly WorkTrade[] = ["mokgong", "dobae", "floor"];

export type Picked = { mok: boolean; dobae: boolean; flo: boolean };
/** 칩에서 고른 값 → 공정 켜기 · 끄기 */
export function pickTrades(next: readonly string[]): Picked {
  return { mok: next.includes("mokgong"), dobae: next.includes("dobae"), flo: next.includes("floor") };
}

/** 오류 칸 id(InfoForm FIELD_ID와 같은 이름). 부분 목공 공간(mokSpaces)도 목공 자세히 칸으로 가요. trades는 '하고 싶은 공사' 칩 줄(도배를 끄면) */
export const ERROR_ID: Record<string, string> = {
  trades: "inf-trades", mokgong: "inf-mokgong", mokSpaces: "inf-mokgong", grade: "inf-grade", spaces: "inf-spaces", faces: "inf-faces", floor: "inf-floor",
};
/** 화면 위에서 아래 순서: 칩 줄 → 목공 → 마루 → 도배(벽지 · 범위) */
const ORDER = ["trades", "mokgong", "mokSpaces", "floor", "grade", "spaces", "faces"];

/** 제출할 때 옮겨 갈 첫 오류 칸 id. 도배를 끄면 칩 줄. 없으면 null */
export function firstErrorId(errorKeys: readonly string[], dobaeOn: boolean): string | null {
  const keys = new Set(errorKeys);
  if (!dobaeOn) keys.add("trades");
  const k = ORDER.find((x) => keys.has(x));
  return k ? ERROR_ID[k] : null;
}

/** 제출해도 되는지(finish 맨 앞). 오류 칸이 없고 도배가 켜져 있어야 해요.
 *  지금은 도배가 꼭 들어가서 toHomeInfo가 늘 도배를 보내요. 버튼 disabled와 따로 finish가 직접 막아요(#278 리뷰) */
export function canSubmit(errorKeys: readonly string[], dobaeOn: boolean): boolean {
  return dobaeOn && errorKeys.length === 0;
}
