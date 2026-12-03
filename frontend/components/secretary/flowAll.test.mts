// 재재 '전체' 탭 흐름 말풍선 시험: pnpm test:unit
import assert from "node:assert/strict";
import { test } from "node:test";
import { checkLeft, finalSum, flowCards, flowGo, sameHalf } from "./flowAll.ts";

const T = ["mokgong", "dobae", "jangpan"];
const L = (t: string) => ({ dobae: "도배", mokgong: "목공", jangpan: "장판", floor: "마루" })[t] ?? t;

test("순서 말은 앞 공정 탭으로, 넘겨주는 말 · 같이 담기는 뒤 공정 탭으로", () => {
  assert.deepEqual(flowGo({ kind: "order", trade: "dobae", prev: "mokgong", on: null, text: "" }, T, L), { trade: "mokgong", label: "목공 먼저 진행하기" });
  assert.deepEqual(flowGo({ kind: "together", trade: "dobae", prev: "mokgong", on: null, text: "" }, T, L), { trade: "dobae", label: "도배 업체 담으러 가기" });
  assert.deepEqual(flowGo({ kind: "handoff_done", trade: "dobae", prev: "mokgong", on: "2026-12-10", text: "" }, T, L), { trade: "dobae", label: "도배 탭으로" });
  assert.deepEqual(flowGo({ kind: "work_done", trade: "mokgong", on: "2026-12-10", text: "" }, T, L), { trade: "mokgong", label: "목공 끝 확인하러 가기" });
  assert.deepEqual(flowGo({ kind: "before_dates", trade: "dobae", prev: "mokgong", on: null, text: "" }, T, L), { trade: "mokgong", label: "목공 날짜 잡으러 가기" });
});

test("지난 일 · 이 공사에 없는 공정은 단추 없음", () => {
  assert.equal(flowGo({ kind: "asked", trade: "dobae", on: "2026-12-02", text: "" }, T, L), null);
  assert.equal(flowGo({ kind: "standard", trade: null, on: "2026-12-01", text: "" }, T, L), null);
  assert.equal(flowGo({ kind: "handoff_done", trade: "floor", prev: "dobae", on: "2026-12-10", text: "" }, T, L), null);
});

test("공정이 늘어도(장판) 같은 규칙: 도배 → 장판 넘겨주기", () => {
  assert.deepEqual(flowGo({ kind: "handoff_dates", trade: "jangpan", prev: "dobae", on: "2026-12-12", text: "" }, T, L), { trade: "jangpan", label: "장판 탭으로" });
});

test("날짜 없는 말 · 넘겨주는 말 · 끝 알림은 먼저 알려 드려요", () => {
  const out = flowCards([
    { kind: "standard", trade: null, on: "2026-12-01", text: "표준견적서를 받았어요" },
    { kind: "handoff_done", trade: "dobae", prev: "mokgong", on: "2026-12-10", text: "목공 공사가 끝났어요. 이제 도배 차례예요" },
    { kind: "together", trade: "dobae", prev: "mokgong", on: null, text: "…" },
  ], T, L);
  assert.deepEqual(out.map((c) => c.alert), [false, true, true]);
  assert.equal(new Set(out.map((c) => c.key)).size, 3);
  assert.equal(out[0].text, "표준견적서를 받았어요");
});

test("업체가 안 옴 · 답 없음(12/2 6B)은 먼저 알리고 그 공정 업체 칸으로", () => {
  const line = { kind: "visit_lost", trade: "dobae", on: "2026-12-06", text: "…", who: "솔로도배" };
  assert.deepEqual(flowGo(line, T, L), { trade: "dobae", label: "도배 업체 다시 고르기", step: 2 });
  const [c] = flowCards([line], T, L);
  assert.equal(c.alert, true);
  assert.equal(c.kind, "visit_lost");
});

test("완료 확인이 남은 공정: 지금 공정 · 완료 · 공사 중은 빼요", () => {
  const deals = [{ trade: "mokgong", status: "done" }, { trade: "floor", status: "checking" }, { trade: "dobae", status: "checking" }, { trade: "tile", status: "scheduled" }];
  assert.deepEqual(checkLeft(deals, "mokgong"), ["floor", "dobae"]);
  assert.deepEqual(checkLeft(deals, "floor"), ["dobae"]);
  assert.deepEqual(checkLeft([{ trade: "dobae", status: "done" }], "mokgong"), []);
  // 고치는 중(fixing)도 끝 확인이 남은 공정(12/3 리뷰)
  assert.deepEqual(checkLeft([{ trade: "floor", status: "fixing" }], "mokgong"), ["floor"]);
});

test("합계 한 줄: 최종견적서가 다 오면 최종 합계, 아니면 확정 합계(12/3 시연 1,067만 → 1,079만)", () => {
  const money = { all_confirmed: true, total: 10_670_000, by_trade: [{ trade: "mokgong", total: 1_950_000 }, { trade: "floor", total: 3_820_000 }, { trade: "dobae", total: 4_900_000 }] };
  const rows = [{ trade: "mokgong", final: { total: 2_010_000 } }, { trade: "floor", final: { total: 3_820_000 } }, { trade: "dobae", final: { total: 4_960_000 } }];
  assert.deepEqual(finalSum({ final_total: 10_790_000, confirmed_total: 10_670_000, rows }, money), { kind: "final", total: 10_790_000, parts: [{ trade: "mokgong", total: 2_010_000 }, { trade: "floor", total: 3_820_000 }, { trade: "dobae", total: 4_960_000 }], confirmed: 10_670_000 });
  // 한 곳이라도 안 왔으면(서버 final_total null) 확정 합계 그대로
  assert.equal(finalSum({ final_total: null, confirmed_total: 10_670_000, rows: [rows[0]] }, money)?.kind, "confirmed");
  assert.equal(finalSum(null, money)?.total, 10_670_000);
  assert.equal(finalSum(null, { ...money, all_confirmed: false }), null);
});

test("실측 날짜 묶음: 같은 날 같은 반나절이 둘이면 겹침(보내기 막음)", () => {
  assert.equal(sameHalf([{ day: "2026-12-08", half: "am" }, { day: "2026-12-08", half: "pm" }]), false);
  assert.equal(sameHalf([{ day: "2026-12-08", half: "am" }, { day: "2026-12-09", half: "am" }]), false);
  assert.equal(sameHalf([{ day: "2026-12-08", half: "am" }, { day: "2026-12-08", half: "am" }]), true);
  assert.equal(sameHalf([]), false);
});
