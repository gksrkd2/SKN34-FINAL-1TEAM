// 업체 정렬 · 필터(12/2 A안) 시험: pnpm test:unit
import assert from "node:assert/strict";
import { test } from "node:test";
import { checks, tradeChecklist, tradeChecks, viewCards } from "./vendorView.ts";

const A = { name: "바른목공", estimate_total: 1350000, rating: "4.2", review_count: 33, reply_hours: 1, visit_fee: 0 };
const B = { name: "새솜목공", estimate_total: 1282500, rating: "4.8", review_count: 6, reply_hours: 3, visit_fee: 0 };
const C = { name: "품격목공", estimate_total: 1755000, rating: "4.9", review_count: 45, reply_hours: null, visit_fee: 50000 };
const D = { name: "한값목공", estimate_total: 1215000, rating: "3.3", review_count: 34, reply_hours: 18, visit_fee: 0 };
const E = { name: "준비목공", estimate_total: null, rating: null, review_count: 0, reply_hours: null, visit_fee: 0 };
const L = [A, B, C, D, E];
const names = (r: { cards: { name: string }[] }) => r.cards.map((c) => c.name);

test("처음: 가견적 낮은 순 · 필터 없음 · 다 통과", () => {
  const r = viewCards(L, "estimate", []);
  assert.deepEqual(names(r), ["한값목공", "새솜목공", "바른목공", "품격목공", "준비목공"]);
  assert.equal(r.pass, 5);
});

test("정렬은 서버와 같은 순서(빈 값은 뒤 · 같으면 가견적 순)", () => {
  assert.deepEqual(names(viewCards(L, "rating", [])), ["품격목공", "새솜목공", "바른목공", "한값목공", "준비목공"]);
  assert.deepEqual(names(viewCards(L, "reviews", [])), ["품격목공", "한값목공", "바른목공", "새솜목공", "준비목공"]);
  assert.deepEqual(names(viewCards(L, "reply", [])), ["바른목공", "새솜목공", "한값목공", "품격목공", "준비목공"]);
});

test("필터에 걸린 업체는 뒤로(숨기지 않음) · 통과 수", () => {
  const r = viewCards(L, "reviews", ["free"]);
  assert.deepEqual(names(r), ["한값목공", "바른목공", "새솜목공", "준비목공", "품격목공"]);
  assert.equal(r.pass, 4);
});

test("담은 업체는 필터에 걸려도 앞에 그대로", () => {
  const r = viewCards([...L.filter((c) => c !== C), { ...C, shortlisted: true }], "estimate", ["free", "fast"]);
  assert.deepEqual(names(r).slice(0, 2), ["바른목공", "품격목공"]);
  assert.equal(r.pass, 2);
});

test("체크 3가지 기준", () => {
  assert.deepEqual(checks(A), { free: true, fast: true, many: true });
  assert.deepEqual(checks(C), { free: false, fast: false, many: true });
  assert.deepEqual(checks(E), { free: true, fast: false, many: false });
});

test("공정별 체크리스트(3C): 공정마다 3가지 · 맞춘 수", () => {
  assert.deepEqual(tradeChecklist("dobae").items.map((i) => i.key), ["estimate", "near", "many"]);
  assert.deepEqual(tradeChecklist("mokgong").items.map((i) => i.key), ["estimate", "near", "fast"]);
  assert.ok(tradeChecklist("mokgong").why);
  assert.deepEqual(tradeChecklist("floor").items.map((i) => i.key), ["estimate", "near", "free"]);
  // 가견적 있음 · 표준견적서 −8% · 답 1시간 → 목공 3/3
  const a = tradeChecks("mokgong", { ...A, state: "ok", vs_standard_pct: "-8.0" });
  assert.equal(a.n, 3);
  // 가견적 없음(no_estimate) · 차이 모름 · 답 느림 → 0/3
  assert.equal(tradeChecks("mokgong", { ...E, state: "no_estimate", vs_standard_pct: null }).n, 0);
  // ±10% 경계는 안으로, 넘으면 밖
  assert.equal(tradeChecks("dobae", { ...C, state: "ok", vs_standard_pct: "10.0" }).items[1].ok, true);
  assert.equal(tradeChecks("dobae", { ...C, state: "ok", vs_standard_pct: "-10.5" }).items[1].ok, false);
});
