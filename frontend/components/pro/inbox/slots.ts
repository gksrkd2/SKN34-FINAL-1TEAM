// 실측 일정 월간 달력(#267): 반나절 칸에는 앞의 cap건만 칸으로 보이고, 나머지는 '+n'으로 모아 눌러서 봐요.
// 업체 반나절당 받는 수는 1 ~ 3건이라 줄을 버리지 않아요.
export function splitSlot<T>(xs: T[], cap = 1): { shown: T[]; rest: T[] } {
  const n = Math.max(1, cap);
  return { shown: xs.slice(0, n), rest: xs.slice(n) };
}
