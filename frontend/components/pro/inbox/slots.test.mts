// 실측 일정 반나절 칸(#267): pnpm test:unit
import assert from "node:assert/strict";
import { test } from "node:test";
import { splitSlot } from "./slots.ts";

test("반나절 0 · 1 · 2 · 3건: 칸 1건 + 나머지는 모두 '+n'으로", () => {
  assert.deepEqual(splitSlot([]), { shown: [], rest: [] });
  assert.deepEqual(splitSlot(["a"]), { shown: ["a"], rest: [] });
  assert.deepEqual(splitSlot(["a", "b"]), { shown: ["a"], rest: ["b"] });
  assert.deepEqual(splitSlot(["a", "b", "c"]), { shown: ["a"], rest: ["b", "c"] });
});

test("어느 줄도 빠지거나 겹치지 않아요", () => {
  for (const n of [1, 2, 3]) {
    const xs = Array.from({ length: n }, (_, i) => `v${i}`);
    const { shown, rest } = splitSlot(xs);
    assert.deepEqual([...shown, ...rest], xs);
  }
});

test("cap이 0 이하면 1로 봐요", () => {
  assert.deepEqual(splitSlot(["a", "b"], 0), { shown: ["a"], rest: ["b"] });
});
