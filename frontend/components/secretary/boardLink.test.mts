// 재재 대화 → 보드 연동 시험(#197): pnpm test:unit
import assert from "node:assert/strict";
import { test } from "node:test";
import { autoDone, boardStateFor, myVendorRows, boardTarget, clampTarget, stdSource, tradeQuery, withQuery, withTrade, cameFrom, CAME_KEYS, reviewState, vendorView, shortlistBody, compareBasis, scheduleState, quotesTarget, followNow, quoteAction, isWaiting, fitTrade, fitVendorOpen, scheduleRedirect, vendorWorkPath, pickRule, pickStateOf, requestSaid, tabVendors, threadOf, pickedOf, stuckSaid, stuckWhy, sendable, requestButton, type BoardAnswer } from "./boardLink.ts";

const A = (over: Partial<BoardAnswer> = {}): BoardAnswer => ({ notice: "", sections: [], cards: [], ...over });
const V = [
  { vendor_id: "d1", name: "마루와벽", trade: "dobae" as const },
  { vendor_id: "d2", name: "결 도배", trade: "dobae" as const },
  { vendor_id: "m1", name: "나무손", trade: "mokgong" as const },
  // 도배 · 목공을 둘 다 하는 업체
  { vendor_id: "b1", name: "솜씨공방", trade: "dobae" as const },
  { vendor_id: "b1", name: "솜씨공방", trade: "mokgong" as const },
];
const st = { quoted: false, deal: false };
// 도배 견적서가 온 공사: 마루와벽은 견적서를 보냈고, 결도배는 실측 진행 중, 솜씨공방(도배)은 아직 없음
const Q = V.map((v) => (v.vendor_id === "d1" ? { ...v, stage: "quoted" as const } : v.vendor_id === "d2" ? { ...v, stage: "visit" as const } : v));
const sq = { quoted: true, deal: false, chosen: true };

test("답 글 · 표에 나온 업체를 강조하고 업체 칸으로", () => {
  const a = A({ sections: [{ title: "", sentences: ["마루와벽은 후기가 많아요."], caution: "", tip: "" }], cards: [{ title: "비교", text: "", table: { cols: ["업체"], rows: [{ cells: ["결도배"] }] } }] });
  assert.deepEqual(boardTarget("어디가 나아요?", a, V, st), { tab: 2, hi: ["d1", "d2"], trade: "dobae" }); // 띄어쓰기는 달라도 같은 이름
});

test("마루 업체만 나오면 마루 업체 칸", () => {
  const F = [{ vendor_id: "f1", name: "한결마루", trade: "floor" as const }];
  const a = A({ cards: [{ title: "", text: "", draft: { vendors: ["한결마루"] } }] });
  assert.deepEqual(boardTarget("초안", a, F, st), { tab: 2, hi: ["f1"], trade: "floor" });
});

test("타일 업체만 나오면 타일 업체 칸", () => {
  const T = [{ vendor_id: "t1", name: "반듯타일", trade: "tile" as const }];
  const a = A({ cards: [{ title: "", text: "", draft: { vendors: ["반듯타일"] } }] });
  assert.deepEqual(boardTarget("초안", a, T, st), { tab: 2, hi: ["t1"], trade: "tile" });
  assert.equal(cameFrom({ vendor: "00000000-0000-4000-8000-000000000001", trade: "tile" }).openVendor?.trade, "tile");
  assert.deepEqual(quotesTarget(["mokgong", "tile"], "tile"), { trade: "tile", step: 4 }); // 타일도 그 공정 비교 칸(#206)
  assert.equal(vendorView({ estimate: { total: 1 } }, "tile").state, "ok"); // 타일은 기존 가견적(estimate)
});

test("장판은 뺀 공정이라 주소에 와도 도배로 읽어요", () => {
  assert.equal(cameFrom({ vendor: "00000000-0000-4000-8000-000000000001", trade: "jangpan" }).openVendor?.trade, "dobae");
  assert.deepEqual(quotesTarget(["dobae", "floor"], "tile"), { trade: "dobae", step: 4 }); // 이 공사에 없는 공정이면 첫 공정
  assert.equal(vendorView({ estimate: null }, "floor").state, "no_estimate"); // 마루는 기존 가견적(estimate)
});

test("목공 업체만 나오면 목공 탭", () => {
  const a = A({ cards: [{ title: "", text: "", draft: { vendors: ["나무손"] } }] });
  assert.deepEqual(boardTarget("초안", a, V, st)?.trade, "mokgong");
});

test("도배 업체는 그 업체 상태대로: 견적서 보냄 → 비교 칸, 실측 진행 중 → 실측 칸", () => {
  assert.deepEqual(boardTarget("왜 비싸요?", A({ lead: "마루와벽 견적서가 표준견적서보다 높아요" }), Q, sq), { tab: 4, hi: ["d1"], trade: "dobae" });
  // 리뷰(#220): 견적서를 안 보낸 업체를 비교 칸으로 보내 안 보이던 것
  assert.deepEqual(boardTarget("결도배 견적서 어때요?", A({ notice: "도배 부자재 줄은 합계에 들어가요." }), Q, sq), { tab: 3, hi: ["d2"], trade: "dobae" });
});

test("도배 견적서가 와도 목공 업체를 물으면 업체 칸 목공 탭", () => {
  assert.deepEqual(boardTarget("나무손은 어때요?", A(), Q, sq), { tab: 2, hi: ["m1"], trade: "mokgong" });
  // 답이 도배 업체를 같이 말해도 물은 목공 업체로
  assert.deepEqual(boardTarget("나무손 가견적 봐 줘", A({ lead: "마루와벽 견적서도 왔어요" }), Q, sq), { tab: 2, hi: ["m1"], trade: "mokgong" });
});

test("목공 업체도 그 업체 상태대로: 견적서 보냄 → 비교 칸, 실측 진행 중 → 실측 칸(#249 리뷰)", () => {
  const M = [
    { vendor_id: "m1", name: "나무손", trade: "mokgong" as const, stage: "quoted" as const },
    { vendor_id: "m2", name: "한뼘목공", trade: "mokgong" as const, stage: "visit" as const },
    { vendor_id: "m3", name: "결목수", trade: "mokgong" as const },
  ];
  const ms = { quoted: true, deal: false, chosen: true };
  assert.deepEqual(boardTarget("나무손 견적서 어때요?", A(), M, ms), { tab: 4, hi: ["m1"], trade: "mokgong" });
  assert.deepEqual(boardTarget("한뼘목공은 언제 와요?", A(), M, ms), { tab: 3, hi: ["m2"], trade: "mokgong" });
  assert.deepEqual(boardTarget("결목수는 어때요?", A(), M, ms), { tab: 2, hi: ["m3"], trade: "mokgong" });
  // 목공 업체를 확정했으면 업체 칸
  assert.deepEqual(boardTarget("나무손 견적서 어때요?", A(), M, { ...ms, deal: true }), { tab: 2, hi: ["m1"], trade: "mokgong" });
});

test("도배 · 목공을 둘 다 하는 업체: 물은 공종이 먼저", () => {
  // 리뷰(#220): '도배'라고 물었는데 목공 탭으로 가던 것 → 도배 업체 칸(아직 실측 · 견적서 없음)
  assert.deepEqual(boardTarget("솜씨공방 도배 가견적은요?", A(), Q, sq), { tab: 2, hi: ["b1"], trade: "dobae" });
  assert.deepEqual(boardTarget("솜씨공방 목공 가견적은요?", A(), V, st), { tab: 2, hi: ["b1"], trade: "mokgong" });
  // 공종을 안 말하면: 도배 업체를 이미 골랐으면 목공, 아니면 도배
  assert.deepEqual(boardTarget("솜씨공방은 어때요?", A(), Q, sq), { tab: 2, hi: ["b1"], trade: "mokgong" });
  assert.deepEqual(boardTarget("솜씨공방은 어때요?", A(), V, st), { tab: 2, hi: ["b1"], trade: "dobae" });
  // 둘 다 하는 업체가 도배 견적서를 보냈으면 공종을 안 말해도 비교 칸
  const sent = V.map((v) => (v.vendor_id === "b1" && v.trade === "dobae" ? { ...v, stage: "quoted" as const } : v));
  assert.deepEqual(boardTarget("솜씨공방은 어때요?", A(), sent, sq), { tab: 4, hi: ["b1"], trade: "dobae" });
});

test("업체 이름 속 공종 낱말은 묻는 공종으로 보지 않아요", () => {
  const both = [...V, { vendor_id: "x1", name: "한빛도배", trade: "mokgong" as const }, { vendor_id: "x1", name: "한빛도배", trade: "dobae" as const }];
  assert.equal(boardTarget("한빛도배는 어때요?", A(), both, sq)?.trade, "mokgong");
});

test("이름이 없으면 물은 말로: 일정은 실측(확정 뒤면 일정) 칸, 업체 말은 업체 칸", () => {
  assert.equal(boardTarget("실측 날짜는 언제 정해요?", A(), V, st)?.tab, 3);
  assert.equal(boardTarget("공사 날짜 언제 잡혀요?", A(), V, { quoted: false, deal: true })?.tab, 5);
  assert.equal(boardTarget("이 동네 도배 업체 추천해 줘", A({ lead: "특정 업체는 추천하지 않아요." }), V, st)?.tab, 2);
  assert.equal(boardTarget("초배가 뭐예요?", A(), V, st), null);
});

test("한 글자 이름은 맞추지 않아요(아무 글에나 걸리지 않게)", () => {
  assert.equal(boardTarget("뭐예요?", A({ lead: "벽은 이렇게 해요" }), [{ vendor_id: "x", name: "벽", trade: "dobae" }], st), null);
});

// 담기 · 빼기 단추(#220 리뷰): 업체 표시 · 강조와 따로, 서버가 받는 상태에서만 열어요
const R = (shortlisted = false) => ({ vendor_id: "d1", shortlisted });
const open = { locked: false, left: 2, live: new Set<string>() };

test("담기: 칸이 남으면 열고, 서버 남은 칸이 0이면 막아요", () => {
  assert.deepEqual(pickRule(R(), open), { add: true, remove: false });
  assert.deepEqual(pickRule(R(), { ...open, left: 0 }), { add: false, remove: false });
  assert.deepEqual(pickRule(R(true), open), { add: false, remove: true });
});

test("도배 업체를 확정하면 다른 업체 담기 · 빼기를 막아요", () => {
  const locked = { ...open, locked: true, left: 2 };
  assert.deepEqual(pickRule(R(), locked), { add: false, remove: false });
  assert.deepEqual(pickRule(R(true), locked), { add: false, remove: false });
});

test("실측을 요청한 업체는 담기 · 빼기를 막아요(요청 취소부터)", () => {
  const live = { ...open, live: new Set(["d1"]) };
  assert.deepEqual(pickRule(R(true), live), { add: false, remove: false });
  assert.deepEqual(pickRule(R(false), live), { add: false, remove: false });
});

test("실측 요청 안내: 실제로 보낸 업체만(일부 실패면 실패한 업체는 빼요)", () => {
  const picked = [{ vendor_id: "d1", text: "마루와벽 12.1(월) 오전" }, { vendor_id: "d2", text: "정담도배 12.2(화) 오후" }];
  assert.equal(requestSaid(picked, [{ vendor_id: "d1" }, { vendor_id: "d2" }]), "실측을 요청했어요 · 마루와벽 12.1(월) 오전 · 정담도배 12.2(화) 오후");
  assert.equal(requestSaid(picked, [{ vendor_id: "d2" }]), "실측을 요청했어요 · 정담도배 12.2(화) 오후");
  assert.equal(requestSaid(picked, []), null);
  assert.equal(requestSaid(picked, [{ vendor_id: null }]), null);
});

test("담기 상태: 공정별로 확정 · 진행 중 실측 · 남은 칸을 봐요(보드 · 업체 창 · 전체 상세 화면 같이)", () => {
  const visits = [
    { trade: "mokgong", status: "requested", vendor_id: "m1" },
    { trade: "mokgong", status: "declined", vendor_id: "m2" },
    { trade: "dobae", status: "chosen", vendor_id: "d1" },
  ];
  const mok = pickStateOf("mokgong", [], visits, 1);
  assert.equal(mok.locked, false);
  assert.deepEqual([...mok.live], ["m1"]); // 거절된 실측 업체는 다시 담기 · 빼기 가능
  assert.deepEqual(pickRule({ vendor_id: "m1", shortlisted: true }, mok), { add: false, remove: false });
  assert.deepEqual(pickRule({ vendor_id: "m2", shortlisted: true }, mok), { add: false, remove: true });
  assert.deepEqual(pickRule({ vendor_id: "m3", shortlisted: false }, pickStateOf("mokgong", [], visits, 0)), { add: false, remove: false });
  assert.equal(pickStateOf("dobae", [], visits, 2).locked, true); // 실측에서 고른 공정
  assert.equal(pickStateOf("mokgong", ["mokgong"], [], 2).locked, true); // 공사 일정에 계약
});

test("업체 채팅 창: 상호명이 아니라 실측 · 채팅 ID로 대화를 골라요(이름이 같은 다른 업체 대화를 열지 않아요)", () => {
  const heads = [
    { thread_id: "t1", project_id: "p1", visit_id: "v1", title: "정담도배" },
    { thread_id: "t2", project_id: "p1", visit_id: "v2", title: "정담도배 상계점" },
    { thread_id: "t3", project_id: "p2", visit_id: "v9", title: "정담도배" },
  ];
  assert.equal(threadOf(heads, "p1", { visitId: "v2", threadId: null })?.thread_id, "t2");
  assert.equal(threadOf(heads, "p1", { visitId: null, threadId: "t1" })?.thread_id, "t1");
  assert.equal(threadOf(heads, "p1", { visitId: "v9", threadId: null }), null); // 다른 공사 실측
  assert.equal(threadOf(heads, "p1", { visitId: null, threadId: "t3" }), null); // 다른 공사 대화
  assert.equal(threadOf(heads, "p1", { visitId: null, threadId: null }), null);
});

// 공정 탭(#234 리뷰): 보드 업체 칸은 늘 고른 탭 공정이에요
test("공정이 둘이면 재재 답 업체도 고른 탭 공정 업체만 맞춰 봐요", () => {
  const mok = tabVendors(V, true, "mokgong");
  assert.deepEqual(mok.map((v) => v.vendor_id), ["m1", "b1"]);
  assert.ok(mok.every((v) => v.trade === "mokgong"));
  // 목공 탭에서 도배 업체 이름을 물어도 보드를 도배로 바꾸지 않아요
  assert.equal(boardTarget("마루와벽 어때요?", A(), mok, st), null);
  // 둘 다 하는 업체는 그 탭 공정으로
  assert.equal(boardTarget("솜씨공방 도배는요?", A(), mok, st)?.trade, "mokgong");
  // 공정이 하나면 그대로
  assert.equal(tabVendors(V, false, "dobae").length, V.length);
});

// 기다림 카드(#234 리뷰): 다른 공정의 견적서 · 확정으로 사라지지 않아요
test("기다림 카드는 그 공정의 확정 · 견적서 · 고를 날만 봐요", () => {
  const req = [{ status: "requested" }];
  assert.equal(isWaiting(req, { deal: false, quoted: 0, toPick: 0 }), true);
  assert.equal(isWaiting(req, { deal: true, quoted: 0, toPick: 0 }), false);
  assert.equal(isWaiting(req, { deal: false, quoted: 1, toPick: 0 }), false);
  assert.equal(isWaiting(req, { deal: false, quoted: 0, toPick: 1 }), false);
  assert.equal(isWaiting([{ status: "offered" }], { deal: false, quoted: 0, toPick: 0 }), false);
  assert.equal(isWaiting([], { deal: false, quoted: 0, toPick: 0 }), false);
});

test("보드 이동은 고른 공정 탭 상태로(#234 리뷰): 목공 탭은 도배 견적서 · 확정을 보지 않고 실측 칸까지만", () => {
  const dobae = { quoted: true, deal: true, chosen: true };
  const mok = { quoted: false, deal: false, chosen: false };
  const mokSt = boardStateFor(true, dobae, mok);
  // 도배가 견적서를 받고 확정했어도 목공 탭 질문은 목공 기준
  assert.equal(clampTarget(boardTarget("업체 추천해 줘", A(), [], mokSt), mokSt.maxTab)?.tab, 2);
  assert.equal(clampTarget(boardTarget("실측 날짜는 언제 잡아요?", A(), [], mokSt), mokSt.maxTab)?.tab, 3);
  // 목공도 견적서를 받으면 비교 칸, 확정하면 일정 칸(#206)
  const mokQuoted = boardStateFor(true, dobae, { quoted: true, deal: false, chosen: true });
  assert.equal(clampTarget(boardTarget("업체 추천해 줘", A(), [], mokQuoted), mokQuoted.maxTab)?.tab, 4);
  const mokDeal = boardStateFor(true, dobae, { quoted: true, deal: true, chosen: true });
  assert.equal(clampTarget(boardTarget("공사 일정 알려 줘", A(), [], mokDeal), mokDeal.maxTab)?.tab, 5);
  // 도배 탭은 그대로 도배 기준(견적서 받으면 비교 칸, 확정이면 공정표)
  const dob = boardStateFor(false, { quoted: true, deal: false, chosen: true }, mok);
  assert.equal(clampTarget(boardTarget("업체 추천해 줘", A(), [], dob), dob.maxTab)?.tab, 4);
  const dobDeal = boardStateFor(false, dobae, mok);
  assert.equal(clampTarget(boardTarget("공사 일정 알려 줘", A(), [], dobDeal), dobDeal.maxTab)?.tab, 5);
  assert.equal(clampTarget(null, 3), null);
});

test("공정이 주소에서 재재 화면까지 이어져요(#234 리뷰: 목공 할 일 링크가 도배 보드로 가지 않게)", () => {
  assert.equal(tradeQuery("mokgong"), "&trade=mokgong");
  assert.equal(tradeQuery(["dobae", "mokgong"]), "&trade=dobae");
  assert.equal(tradeQuery("floor"), "&trade=floor"); // 새 공정(마루)도 목록을 고치지 않고 넘겨요
  for (const bad of ["", "Dobae", "a&b=1", "../x", "dobae mokgong"]) assert.equal(tradeQuery(bad), ""); // 공정 키 모양이 아니면 버려요
  assert.equal(tradeQuery(undefined), "");
  assert.equal(withTrade("/projects/p1/visits/v1", "mokgong"), "/projects/p1/visits/v1?trade=mokgong");
  assert.equal(withTrade("/projects/p1/vendors?trade=mokgong", "dobae"), "/projects/p1/vendors?trade=mokgong"); // 서버가 붙인 공정은 그대로
  assert.equal(withTrade("/projects/p1/schedule?view=dates", "mokgong"), "/projects/p1/schedule?view=dates&trade=mokgong");
  assert.equal(withTrade("/projects/p1/plan", null), "/projects/p1/plan");
});

test("표준견적서 금액 출처(#234 리뷰): 공정별 금액 · 전체 금액이 늘 같은 기준", () => {
  const pub = { total: 1_200_000, sum: { total: 2_000_000 }, parts: [{ trade: "mokgong", total: 800_000 }] }; // 공공 기준: 도배 본문 + 목공 줄
  const mq = { total: 6_754_000 }; // 전체 시장 단가
  const pq = { total: 6_633_000, parts: [{ trade: "dobae", quote: { total: 4_928_000 } }, { trade: "mokgong", quote: { total: 1_705_000 } }] }; // 공정별 시장 단가
  // 공정 둘 · 공정별 시장 단가 다 옴 → 시장 단가(전체 시장 단가가 실패해도 같음)
  for (const market of [mq, null]) {
    const x = stdSource({ view: pub, market, parts: pq });
    assert.deepEqual([x.src, x.total, x.per], ["parts", 6_633_000, { dobae: 4_928_000, mokgong: 1_705_000 }]);
  }
  // 공정 둘 · 공정별 시장 단가 실패(전체 시장 단가만 옴) → 공정별 · 전체 모두 공공 기준(섞지 않아요)
  const y = stdSource({ view: pub, market: mq, parts: null });
  assert.deepEqual([y.src, y.total, y.per], ["public", 2_000_000, { dobae: 1_200_000, mokgong: 800_000 }]);
  // 공정별 시장 단가가 한 공정만 옴 → 공공 기준
  const z = stdSource({ view: pub, market: mq, parts: { total: 4_928_000, parts: [pq.parts[0]] } });
  assert.equal(z.src, "public");
  assert.equal(z.total, 2_000_000);
  // 부분 도배 + 목공(시장 단가 없음) → 공공 기준 공정별
  assert.deepEqual(stdSource({ view: pub, market: null, parts: null }).per, { dobae: 1_200_000, mokgong: 800_000 });
  // 공정 하나: 시장 단가가 있으면 그 값, 없으면 공공 기준. 공정별 금액은 없어요
  assert.deepEqual(stdSource({ view: { total: 1_000_000 }, market: { total: 1_100_000 } }), { src: "market", total: 1_100_000, per: null });
  assert.deepEqual(stdSource({ view: { total: 1_000_000 }, market: null }), { src: "public", total: 1_000_000, per: null });
  // 각 공정 금액의 합 = 전체 금액(공공 기준)
  const per = stdSource({ view: pub, market: null }).per!;
  assert.equal(per.dobae + per.mokgong, 2_000_000);
});

test("도배를 안 고른 공사도 공정별 시장 단가(공종 7가지 조합)", () => {
  // 목공 · 마루: 본표가 목공이라 도배 없이도 공정별 시장 단가를 써요
  const view = { trade: "mokgong", total: 900_000, sum: { total: 1_500_000 }, parts: [{ trade: "floor", total: 600_000 }] };
  const parts = { total: 9_000_000, parts: [{ trade: "mokgong", quote: { total: 5_104_000 } }, { trade: "floor", quote: { total: 3_896_000 } }] };
  const x = stdSource({ view, market: null, parts });
  assert.deepEqual([x.src, x.total, x.per], ["parts", 9_000_000, { mokgong: 5_104_000, floor: 3_896_000 }]);
  // 공정별 시장 단가가 없으면 공공 기준도 목공 · 마루로
  assert.deepEqual(stdSource({ view, market: null, parts: null }).per, { mokgong: 900_000, floor: 600_000 });
  // 마루만: 서버 시장 단가 견적(market-quote)이 마루 견적이에요
  assert.deepEqual(stdSource({ view: { trade: "floor", total: 3_047_550 }, market: { total: 3_896_000 } }), { src: "market", total: 3_896_000, per: null });
});

test("재재가 챙긴 일(#234 리뷰): 고른 공정 상태로만, 그 공정 보드에 없는 칸은 비워요", () => {
  // 목공 탭: 도배 실측 · 견적서 · 확정이 있어도 목공 실측을 안 했으면 업체 칸에 완료 없음
  const mok = autoDone({ asked: false, quoted: false, deal: false, maxTab: 3 });
  assert.deepEqual(mok[2], []);
  assert.equal(mok[4], undefined);
  assert.equal(mok[5], undefined);
  // 목공을 확정해도 목공 보드는 실측 칸까지라 공정표 칸 완료는 없어요
  assert.equal(autoDone({ asked: true, quoted: false, deal: true, maxTab: 3 })[5], undefined);
  assert.deepEqual(autoDone({ asked: true, quoted: false, deal: false, maxTab: 3 })[2], ["업체에 실측 날짜 물어보기"]);
  // 도배 탭은 예전 그대로
  const dob = autoDone({ asked: true, quoted: true, deal: true, maxTab: 7 });
  assert.deepEqual([dob[2], dob[4], dob[5]], [["업체에 실측 날짜 물어보기"], ["견적서를 표준견적서와 비교"], ["확정 공정표 만들기"]]);
});

// 내 공사 목록 업체 줄(#234 리뷰): 도배 + 목공 공사에서 두 업체가 다 나오고, 링크는 그 업체 공정 탭으로
const MV = [
  { visit_id: "vm", vendor_name: "한뼘목공", trade: "mokgong" },
  { visit_id: "vd", vendor_name: "마루와벽", trade: "dobae" },
];
const B = "/projects/p1";
test("내 공사 목록: 상태판 줄이 다 오면 두 업체 · 각 공정 탭 링크", () => {
  const rows = [{ visit_id: "vd", status: "offered" }, { visit_id: "vm", status: "requested" }];
  assert.deepEqual(myVendorRows(B, MV, rows).map((x) => [x.vendor.vendor_name, x.row?.status ?? null, x.href]), [
    ["한뼘목공", "requested", "/projects/p1/visits?trade=mokgong"],
    ["마루와벽", "offered", "/projects/p1/visits/vd?trade=dobae"],
  ]);
});
test("내 공사 목록: 상태판에 한 공정만 와도 다른 공정 업체를 빼지 않아요", () => {
  const got = myVendorRows(B, MV, [{ visit_id: "vm", status: "proposed" }]);
  assert.deepEqual(got.map((x) => [x.vendor.vendor_name, x.row?.status ?? null, x.href]), [
    ["한뼘목공", "proposed", "/projects/p1/visits/vm?trade=mokgong"],
    ["마루와벽", null, "/projects/p1/visits?trade=dobae"],
  ]);
});
test("내 공사 목록: 상태판이 없으면 담은 업체 그대로 · 이 공사 밖 줄은 안 그려요", () => {
  assert.deepEqual(myVendorRows(B, MV, null).map((x) => [x.vendor.visit_id, x.row, x.href]), [
    ["vm", null, "/projects/p1/visits?trade=mokgong"],
    ["vd", null, "/projects/p1/visits?trade=dobae"],
  ]);
  assert.equal(myVendorRows(B, MV, [{ visit_id: "other", status: "booked" }]).some((x) => x.row), false);
});

test("공정 탭을 바꿔도 화면의 다른 주소 값은 그대로(#234 리뷰)", () => {
  // 공사 기록 · 일정 · 업체 리뷰 화면
  assert.equal(withQuery("/projects/p1", "?tab=log", { trade: "mokgong" }), "/projects/p1?tab=log&trade=mokgong");
  assert.equal(withQuery("/projects/p1/schedule", "?view=done", { trade: "mokgong" }), "/projects/p1/schedule?view=done&trade=mokgong");
  assert.equal(withQuery("/projects/p1/vendors/v1/reviews", "?sort=low&trade=mokgong", { trade: "dobae" }), "/projects/p1/vendors/v1/reviews?sort=low&trade=dobae");
  assert.equal(withQuery("/projects/p1/assistant", "", { trade: "dobae" }), "/projects/p1/assistant?trade=dobae");
  // 재재 화면 주소 정리: 넘어온 칸 · 창 값만 지우고 공정은 남겨요
  assert.equal(withQuery("/projects/p1/assistant", "?step=3&open=standard&trade=mokgong", { step: null, open: null }), "/projects/p1/assistant?trade=mokgong");
  assert.equal(withQuery("/projects/p1/assistant", "?step=3", { step: null, open: null, trade: null }), "/projects/p1/assistant");
});

test("옛 화면에서 넘어온 재재 화면 주소: 읽는 값과 정리할 값이 같아요(#237)", () => {
  const V = "01a2155a-0987-7356-9f26-e16437c75c8c";
  // 옛 화면 넘기기가 만드는 주소 → 열 창 · 칸
  const cases: [string, ReturnType<typeof cameFrom>][] = [
    ["?open=log&trade=mokgong", { step: null, openWin: "log", scheduleView: null, openVendor: null, openStd: false, focusVisit: null }],
    ["?open=schedule&view=done&trade=mokgong", { step: null, openWin: "schedule", scheduleView: "done", openVendor: null, openStd: false, focusVisit: null }],
    ["?open=plan", { step: null, openWin: "plan", scheduleView: null, openVendor: null, openStd: false, focusVisit: null }],
    [`?step=2&vendor=${V}&trade=mokgong`, { step: 2, openWin: null, scheduleView: null, openVendor: { vendorId: V, trade: "mokgong", grade: null, photo: null, sort: null }, openStd: false, focusVisit: null }],
    [`?step=2&vendor=${V}`, { step: 2, openWin: null, scheduleView: null, openVendor: { vendorId: V, trade: "dobae", grade: null, photo: null, sort: null }, openStd: false, focusVisit: null }],
    ["?step=4", { step: 4, openWin: null, scheduleView: null, openVendor: null, openStd: false, focusVisit: null }],
    ["?open=standard", { step: null, openWin: null, scheduleView: null, openVendor: null, openStd: true, focusVisit: null }],
    // 옛 업체 화면의 벽지 · 사진(#237 리뷰). 벽지는 도배만
    [`?step=2&vendor=${V}&grade=economy&photo=3`, { step: 2, openWin: null, scheduleView: null, openVendor: { vendorId: V, trade: "dobae", grade: "economy", photo: 3, sort: null }, openStd: false, focusVisit: null }],
    [`?step=2&vendor=${V}&trade=mokgong&grade=economy&photo=0`, { step: 2, openWin: null, scheduleView: null, openVendor: { vendorId: V, trade: "mokgong", grade: null, photo: null, sort: null }, openStd: false, focusVisit: null }],
    // 옛 업체 리뷰 화면의 정렬(?sort=low)
    [`?step=2&vendor=${V}&sort=low`, { step: 2, openWin: null, scheduleView: null, openVendor: { vendorId: V, trade: "dobae", grade: null, photo: null, sort: "low" }, openStd: false, focusVisit: null }],
    // 옛 업체 확정 주소의 견적서(#237)
    [`?step=4&visit=${V}`, { step: 4, openWin: null, scheduleView: null, openVendor: null, openStd: false, focusVisit: V }],
    [`?step=4&visit=x`, { step: 4, openWin: null, scheduleView: null, openVendor: null, openStd: false, focusVisit: null }],
    // 모르는 값은 무시
    ["?open=admin&step=9&view=x&vendor=../x", { step: null, openWin: null, scheduleView: null, openVendor: null, openStd: false, focusVisit: null }],
  ];
  for (const [q, want] of cases) {
    assert.deepEqual(cameFrom(Object.fromEntries(new URLSearchParams(q))), want, q);
    // 정리하면 넘어온 값은 모두 지워지고 공정만 남아요(새로고침 · 뒤로 가기에 창이 다시 열리지 않게)
    const left = new URLSearchParams(withQuery("/a", q, Object.fromEntries(CAME_KEYS.map((k) => [k, null]))).split("?")[1] ?? "");
    assert.deepEqual([...left.keys()].filter((k) => k !== "trade"), [], q);
  }
});

test("리뷰 창은 공사 끝 확인 뒤에만 쓰고, 썼으면 쓴 안내(#237 리뷰)", () => {
  assert.equal(reviewState(null), "wait"); // 확정 업체 없음
  assert.equal(reviewState({ review_open: false, review_id: null }), "wait"); // 공사 끝 확인 전
  assert.equal(reviewState({ review_open: true, review_id: null }), "form");
  assert.equal(reviewState({ review_open: false, review_id: "r1" }), "done"); // 이미 씀
});

test("업체 창 가견적 상태는 옛 업체 화면과 같은 규칙(#237 리뷰)", () => {
  const v3 = (paper_ok: boolean) => ({ paper_ok });
  // 공사 벽지(실크)는 하지만 미리 본 합지를 안 하는 업체: 서버 state는 ok여도 '이 벽지는 안 해요', 담기 막음
  assert.deepEqual(vendorView({ state: "ok", estimate_v3: v3(false) }, "dobae"), { state: "paper_unsupported", canAdd: false, showGrade: true });
  assert.deepEqual(vendorView({ state: "ok", estimate_v3: v3(true) }, "dobae"), { state: "ok", canAdd: true, showGrade: true });
  // 가견적이 없으면 벽지 칸도 숨겨요
  assert.deepEqual(vendorView({ state: "no_estimate", estimate_v3: null }, "dobae"), { state: "no_estimate", canAdd: false, showGrade: false });
  assert.deepEqual(vendorView({ state: null, estimate_v3: null }, "dobae"), { state: "no_estimate", canAdd: false, showGrade: false });
  // 목공 v3(#290): 고른 일을 업체가 안 하면(paper_ok false) 담기 막음, 벽지 칸은 없어요
  assert.deepEqual(vendorView({ state: "paper_unsupported", estimate_v3: v3(false), estimate: null }, "mokgong"), { state: "paper_unsupported", canAdd: false, showGrade: false });
  assert.deepEqual(vendorView({ state: "ok", estimate_v3: v3(true), estimate: null }, "mokgong"), { state: "ok", canAdd: true, showGrade: false });
  // v3 단가가 없는 목공 업체는 기존 가견적(estimate)만 봐요
  assert.deepEqual(vendorView({ state: "ok", estimate_v3: null, estimate: {} }, "mokgong"), { state: "ok", canAdd: true, showGrade: false });
  assert.deepEqual(vendorView({ state: "ok", estimate: null }, "mokgong"), { state: "no_estimate", canAdd: false, showGrade: false });
});

test("서버가 blocked_retry면 가견적이 있어도 담기를 막아요(#247)", () => {
  // 목공: 가견적이 있어도 서버 상태가 먼저
  assert.deepEqual(vendorView({ state: "blocked_retry", estimate: {} }, "mokgong"), { state: "blocked_retry", canAdd: false, showGrade: false });
  // 도배: 고른 벽지를 안 하는 것보다 서버 상태가 먼저
  assert.deepEqual(vendorView({ state: "blocked_retry", estimate_v3: { paper_ok: false } }, "dobae"), { state: "blocked_retry", canAdd: false, showGrade: true });
  assert.deepEqual(vendorView({ state: "blocked_retry", estimate_v3: { paper_ok: true } }, "dobae"), { state: "blocked_retry", canAdd: false, showGrade: true });
});

test("업체 창에서 담을 때 고른 벽지로 담아요(도배만, #237 리뷰)", () => {
  assert.deepEqual(shortlistBody("dobae", "v1", "economy"), { trade: "dobae", vendor_id: "v1", grade: "economy" });
  assert.deepEqual(shortlistBody("dobae", "v1", null), { trade: "dobae", vendor_id: "v1" });
  assert.deepEqual(shortlistBody("mokgong", "v1", "economy"), { trade: "mokgong", vendor_id: "v1" });
});

test("업체 창 비교 기준 금액은 비교율과 같은 벽지일 때만(#237 리뷰)", () => {
  // 공사 벽지(실크) 기준 시장 단가 407만 원
  assert.equal(compareBasis("basic", "basic", 4_070_000), 4_070_000);
  // 합지로 미리 보면 %는 합지 기준인데 서버 standard_total은 실크 기준이라 금액을 숨겨요
  assert.equal(compareBasis("economy", "basic", 4_070_000), null);
  // 공사 벽지를 모르면(옛 주소 ?grade=로 바로 열림) 숨겨요
  assert.equal(compareBasis("economy", null, 4_070_000), null);
  assert.equal(compareBasis(null, null, 4_070_000), null);
});

test("공사 일정 창 상태: 조회 실패와 업체 미확정을 나눠요(#237 리뷰)", () => {
  assert.equal(scheduleState(null, true), "failed");
  assert.equal(scheduleState({ trades: [{}] }, true), "failed");
  assert.equal(scheduleState(null, false), "no_deal");
  assert.equal(scheduleState({ trades: [] }, false), "no_deal");
  assert.equal(scheduleState({ trades: [{}] }, false), "ok");
});

test("실측 견적서 보기: 지금 공정 탭의 비교 칸(#206 · #249 리뷰)", () => {
  assert.deepEqual(quotesTarget(["dobae"], "dobae"), { trade: "dobae", step: 4 });
  // 도배 · 목공 공사의 목공 일정 창이면 목공 비교 칸(도배 비교 칸으로 가던 것)
  assert.deepEqual(quotesTarget(["dobae", "mokgong"], "mokgong"), { trade: "mokgong", step: 4 });
  assert.deepEqual(quotesTarget(["dobae", "mokgong"], "dobae"), { trade: "dobae", step: 4 });
  assert.deepEqual(quotesTarget(["mokgong"], "mokgong"), { trade: "mokgong", step: 4 });
  // 공사에 없는 공정 탭이면 그 공사의 첫 공정
  assert.deepEqual(quotesTarget(["mokgong"], "dobae"), { trade: "mokgong", step: 4 });
});

test("공정을 바꾸며 고른 보드 칸은 지금 단계로 덮지 않아요(#237 리뷰)", () => {
  // 목공 탭(업체 2) → 실측 견적서 보기: 도배 탭으로 바뀌어 now가 3이 돼도 고른 4칸을 지켜요
  assert.equal(followNow(2, 3, 4), null);
  // 공정이 그대로(now 같음)면 그대로
  assert.equal(followNow(3, 3, null), null);
  // 고른 칸이 없으면 지금 단계로(8칸 보드는 7까지)
  assert.equal(followNow(2, 3, null), 3);
  assert.equal(followNow(5, 9, null), 7);
});

test("비교 칸: 유효기간이 지난 견적서는 확정 대신 다시 요청(#237 리뷰)", () => {
  const r = { visit_id: "v1", seen_ver: 1 };
  assert.equal(quoteAction({ ...r, expired: true }, null), "requote");
  assert.equal(quoteAction({ ...r, expired: true, requote_at: "2026-11-28T10:00:00+09:00" }, null), "requoted");
  assert.equal(quoteAction({ ...r, expired: false }, null), "confirm");
  assert.equal(quoteAction({ ...r, seen_ver: null }, null), "wait");
  // 확정한 뒤에는 만료여도 확정 · 닫힘만
  assert.equal(quoteAction({ ...r, expired: true }, "v1"), "done");
  assert.equal(quoteAction({ ...r }, "v2"), "closed");
});

test("이 공사에 없는 공정은 쓰지 않아요: 목공만 하는 공사(#249 리뷰)", () => {
  const mok = ["mokgong"] as const;
  const both = ["dobae", "mokgong"] as const;
  // 이 기기에 공정 표시가 없는 옛 대화 · 다른 기기: 목공만 하는 공사는 목공 탭으로(도배로 숨지 않게)
  assert.equal(fitTrade(null, mok, mok[0]), "mokgong");
  assert.equal(fitTrade("dobae", mok, "mokgong"), "mokgong");
  assert.equal(fitTrade("mokgong", mok, "mokgong"), "mokgong");
  // 둘 다 하는 공사는 그대로, 모르는 값은 첫 공정(도배)
  assert.equal(fitTrade("mokgong", both, "dobae"), "mokgong");
  assert.equal(fitTrade("xx", both, "dobae"), "dobae");
  assert.equal(fitTrade(undefined, both, "dobae"), "dobae");
});

test("주소로 연 업체 창: 공정이 없으면 이 공사 공정으로, 벽지는 도배만(#249 리뷰)", () => {
  const V = "0193b9a0-0000-7000-8000-000000000001";
  // 목공만 하는 공사에 ?vendor=만 오면 cameFrom은 도배라서(→ 서버 422) 목공으로 맞춰요
  const came = cameFrom({ vendor: V, grade: "economy" }).openVendor;
  assert.equal(came?.trade, "dobae");
  assert.deepEqual(fitVendorOpen(came, ["mokgong"], "mokgong"), { vendorId: V, trade: "mokgong", grade: null, photo: null, sort: null });
  // 도배 공사는 그대로(벽지도 남아요)
  assert.deepEqual(fitVendorOpen(came, ["dobae", "mokgong"], "dobae"), came);
  assert.equal(fitVendorOpen(null, ["dobae"], "dobae"), null);
});

test("일정 알림 · 할 일 링크는 그 일을 처리하는 일정 창 화면 · 그 공정으로 열려요(#249 리뷰)", () => {
  // 서버 알림 링크(notify/catalog.py) → /schedule 페이지 넘김 → 재재 화면이 읽는 값
  const land = (link: string) => {
    const u = new URL(link, "https://x");
    const [, , id] = u.pathname.split("/");
    const to = new URL(scheduleRedirect(id, u.searchParams.get("view"), u.searchParams.get("trade")), "https://x");
    const q = Object.fromEntries(to.searchParams);
    const c = cameFrom(q);
    return { path: to.pathname, win: c.openWin, view: c.scheduleView, trade: q.trade ?? null };
  };
  const cases: [string, "dates" | "extra" | "done"][] = [
    ["/projects/p1/schedule?view=dates&trade=mokgong", "dates"], // 공사 날짜 · 새 날짜 · 바꾸자고 함 · 날짜 기한
    ["/projects/p1/schedule?view=extra&trade=mokgong", "extra"], // 추가 금액
    ["/projects/p1/schedule?view=done&trade=mokgong", "done"], // 공사 끝 · 끝 안내 · 할 일 '확인하기'
  ];
  for (const [link, view] of cases) {
    assert.deepEqual(land(link), { path: "/projects/p1/assistant", win: "schedule", view, trade: "mokgong" }, link);
  }
  // 보기가 없거나 모르는 값이면 보기 없이(창이 가장 급한 것을 골라요), 공정은 그대로
  assert.deepEqual(land("/projects/p1/schedule?trade=dobae"), { path: "/projects/p1/assistant", win: "schedule", view: null, trade: "dobae" });
  assert.deepEqual(land("/projects/p1/schedule?view=plan&trade=dobae"), { path: "/projects/p1/assistant", win: "schedule", view: null, trade: "dobae" });
  assert.equal(scheduleRedirect("p 1", ["extra", "done"], undefined), "/projects/p%201/assistant?open=schedule&view=extra");
});

test("내 공사 목록: 업체 상태의 일을 하는 화면으로 가요(#252 리뷰: 견적서가 와도 실측 칸으로 가던 것)", () => {
  // 상태판 줄 상태 → 그 일 화면 · 그 업체 공정 탭
  const cases: [string, string][] = [
    ["requested", "/projects/p1/visits?trade=mokgong"], // 업체 답 기다림 · 실측 칸
    ["offered", "/projects/p1/visits/vm?trade=mokgong"], // 날짜 고르기
    ["proposed", "/projects/p1/visits/vm?trade=mokgong"], // 제안한 날 고르기
    ["booked", "/projects/p1/visits?trade=mokgong"], // 실측 받았는지 알려 주기 · 실측 칸
    ["visited", "/projects/p1/visits?trade=mokgong"], // 견적서 기다림 · 실측 칸
    ["quoted", "/projects/p1/quotes?trade=mokgong"], // 견적서 보고 확정하기 · 비교 칸
    ["chosen", "/projects/p1/schedule?trade=mokgong"], // 확정 뒤 · 공사 일정 창
  ];
  for (const [status, href] of cases) {
    assert.equal(myVendorRows(B, [MV[0]], [{ visit_id: "vm", status }])[0].href, href, status);
  }
  // 상태판 줄이 없으면 업체 상태로(내 공사 목록 API 값)
  assert.equal(myVendorRows(B, [{ ...MV[1], status: "quoted" }], null)[0].href, "/projects/p1/quotes?trade=dobae");
  assert.equal(myVendorRows(B, [{ ...MV[1], status: "quoted" }], [{ visit_id: "vd", status: "chosen" }])[0].href, "/projects/p1/schedule?trade=dobae"); // 상태판이 먼저
  assert.equal(vendorWorkPath(B, "a b", "offered"), "/projects/p1/visits/a%20b");
  assert.equal(vendorWorkPath(B, "v", null), "/projects/p1/visits");
});

test("담은 업체가 단가를 바꿔 '안 해요'가 돼도 담은 곳으로 세고, 대화는 '담아 주세요' 대신 빼라고 해요(#291 리뷰)", () => {
  for (const trade of ["mokgong", "dobae"] as const) {
    const list = [
      { vendor_id: "a", name: "한값목공", state: "paper_unsupported", shortlisted: true },
      { vendor_id: "b", name: "바른목공", state: "ok", shortlisted: false },
    ];
    const one = pickedOf(list);
    assert.deepEqual([one.all.length, one.ok.length, one.stuck.length], [1, 0, 1]); // 탭 숫자(1)와 같은 셈
    const only = stuckSaid(one.stuck, trade, one.ok.length === 0)!;
    const word = trade === "dobae" ? "이 벽지는 안 해요" : "이 일은 안 해요";
    assert.equal(only, `담은 업체 중 1곳은 지금 실측을 요청할 수 없어요: 한값목공(${word}). 업체 칸에서 빼고 다른 업체를 담아 주세요.`);
    // 요청할 수 있는 곳도 있으면 빼라고만 해요
    const two = pickedOf([...list.slice(0, 1), { ...list[1], shortlisted: true }]);
    assert.deepEqual([two.all.length, two.ok.length], [2, 1]);
    assert.equal(stuckSaid(two.stuck, trade, false), `담은 업체 중 1곳은 지금 실측을 요청할 수 없어요: 한값목공(${word}). 업체 칸에서 빼 주세요.`);
    assert.equal(stuckSaid(pickedOf([{ ...list[1], shortlisted: true }]).stuck, trade, false), null);
  }
});

test("담은 업체의 못 하는 까닭 · 실측 칸에 보낼 곳", () => {
  assert.equal(stuckWhy("ok", "mokgong"), null);
  assert.equal(stuckWhy("paper_unsupported", "tile"), "이 일은 안 해요");
  assert.equal(stuckWhy("no_estimate", "mokgong"), "가견적 준비 중"); // 포함 대상이 빠진 업체(#291)
  assert.equal(stuckWhy("blocked_retry", "dobae"), "두 번 답이 없어 더 요청할 수 없어요");
  const draft = [{ vendor_id: "a", name: "한값목공" }, { vendor_id: "b", name: "바른목공" }];
  assert.deepEqual(sendable(draft, [{ vendor_id: "a" }]).map((v) => v.vendor_id), ["b"]);
  assert.deepEqual(sendable(null, []), []);
});

test("실측 칸 단추: 요청할 수 있는 업체가 없으면 단추 대신 안내(#292)", () => {
  // 담은 업체가 모두 지금 요청할 수 없음(안 해요 · 가견적 준비 중 · 두 번 답 없음): 날짜 칸이 없으니 '반나절을 골라 주세요' 대신 안내
  for (const word of ["도배", "목공"]) {
    const none = requestButton(0, 0, word);
    assert.equal(none.show, false);
    assert.ok(!none.show && none.note.includes("요청할 수 있는 업체가 없어요"));
  }
  // 요청할 수 있는 업체가 섞여 있으면 기존 동작: 고르기 전 · 고른 뒤
  assert.deepEqual(requestButton(2, 0, "목공"), { show: true, label: "반나절을 골라 주세요" });
  assert.deepEqual(requestButton(2, 1, "목공"), { show: true, label: "목공 1곳에 실측 요청 보내기" });
  // 보내는 업체는 요청할 수 있는 곳만(sendable)
  assert.deepEqual(sendable([{ vendor_id: "a" }, { vendor_id: "b" }], [{ vendor_id: "a" }]), [{ vendor_id: "b" }]);
});
