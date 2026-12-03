// 끝남 탭 쪽 나누기(#268): API는 before 커서로 limit씩 줘요. next_before를 따라 끝까지 모아요.
// 같은 줄은 한 번만 넣고, 커서가 그대로거나 요청이 maxCalls를 넘으면 멈춰요(무한 호출 막기).
export type CursorPage<T> = { items: T[]; next_before?: string | null };

export async function followCursor<T>(
  get: (before: string | null) => Promise<CursorPage<T> | null>,
  key: (x: T) => string,
  maxCalls = 40,
): Promise<T[]> {
  const out: T[] = [];
  const seen = new Set<string>();
  let before: string | null = null;
  for (let call = 0; call < maxCalls; call += 1) {
    const page = await get(before);
    if (!page) break;
    for (const x of page.items) {
      const k = key(x);
      if (!seen.has(k)) { seen.add(k); out.push(x); }
    }
    const next = page.next_before ?? null;
    if (!next || next === before) break;
    before = next;
  }
  return out;
}
