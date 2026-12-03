// 끝남 탭 커서 따라가기(#268): pnpm test:unit
import assert from "node:assert/strict";
import { test } from "node:test";
import { followCursor } from "./cursor.ts";

type Row = { id: string; at: number };
/** 끝난 때 최근 순 n줄을 limit씩 주는 가짜 API(before = 그 때보다 앞선 줄만) */
function api(n: number, limit = 20) {
  const rows: Row[] = Array.from({ length: n }, (_, i) => ({ id: `r${i}`, at: n - i }));
  const calls: (string | null)[] = [];
  const get = async (before: string | null) => {
    calls.push(before);
    const left = before == null ? rows : rows.filter((r) => r.at < Number(before));
    const items = left.slice(0, limit);
    return { items, next_before: items.length === limit ? String(items[items.length - 1].at) : null };
  };
  return { rows, calls, get };
}
const key = (r: Row) => r.id;

for (const n of [0, 19, 20, 21, 40, 41, 95]) {
  test(`${n}줄: 빠짐 · 겹침 없이 순서 그대로 끝까지`, async () => {
    const a = api(n);
    const got = await followCursor(a.get, key);
    assert.deepEqual(got.map(key), a.rows.map(key));
    assert.equal(a.calls.length, Math.floor(n / 20) + 1);
    assert.equal(a.calls[0], null);
  });
}

test("같은 줄이 다시 와도 한 번만", async () => {
  const pages = [
    { items: [{ id: "a", at: 3 }, { id: "b", at: 2 }], next_before: "2" },
    { items: [{ id: "b", at: 2 }, { id: "c", at: 1 }], next_before: null },
  ];
  let i = 0;
  const got = await followCursor(async () => pages[i++], key);
  assert.deepEqual(got.map(key), ["a", "b", "c"]);
});

test("커서가 그대로면 멈추고, 끝없이 주면 maxCalls에서 멈춰요", async () => {
  let n = 0;
  await followCursor(async () => { n += 1; return { items: [], next_before: "x" }; }, key);
  assert.equal(n, 2);
  n = 0;
  await followCursor(async () => { n += 1; return { items: [{ id: `r${n}`, at: 0 }], next_before: `c${n}` }; }, key, 5);
  assert.equal(n, 5);
});

test("불러오지 못하면 그때까지 모은 줄만", async () => {
  let i = 0;
  const got = await followCursor(async () => (i++ === 0 ? { items: [{ id: "a", at: 1 }], next_before: "1" } : null), key);
  assert.deepEqual(got.map(key), ["a"]);
});
