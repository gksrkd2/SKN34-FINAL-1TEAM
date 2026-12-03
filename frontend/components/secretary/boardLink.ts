// 재재 대화 → 오른쪽 보드 연동(#197): AI 답과 물은 말을 보고 보드 어느 칸을 보여 줄지, 어떤 업체를 강조할지 골라요.
// 화면에서만 써요(API · AI 카드 모양은 그대로). 금액 · 날짜를 만들지 않아요.
// 1) 물은 말(먼저) · 답 글 · 표 · 초안에 이 공사 업체 이름이 나오면 그 업체를 강조하고, 물은 공종 · 업체 상태에 맞는 칸으로
//    (무료 모드 답은 업체 이름을 거의 안 꺼내서 물은 말도 봐요)
// 2) 이름이 없으면 낱말로: 일정 말(실측 날짜 · 반나절 · 공사 날짜 · 공정표 · 일정)이면 일정 칸, 업체 말이면 업체 칸
// 3) 둘 다 없으면 그대로

export type BoardAnswer = {
  lead?: string; notice: string; vendor?: string[];
  sections: { title: string; sentences: string[]; caution: string; tip: string }[];
  cards: { title: string; text: string; draft?: { vendors: string[]; recommend?: { vendor: string } | null } | null; table?: { cols: string[]; rows: { cells: string[] }[] } | null }[];
};
/** stage: 도배 실측 견적서를 보냈어요(quoted · 비교 칸) · 실측 요청이 진행 중이에요(visit · 실측 칸) */
/** 공정 키(도배 · 목공 · 마루 · 타일) */
export type BoardTrade = "dobae" | "mokgong" | "floor" | "tile";
export type BoardVendor = { vendor_id: string; name: string; trade: BoardTrade; stage?: "quoted" | "visit" };
/** 그 공정 기준(boardStateFor): quoted 견적서가 왔어요 · deal 업체를 확정했어요 · chosen 실측을 이미 보냈어요 */
export type BoardState = { quoted: boolean; deal: boolean; chosen?: boolean };
export type BoardTarget = { tab: number; hi: string[]; trade: BoardTrade | null } | null;

export const norm = (x: string) => x.replace(/\s+/g, "").toLowerCase();

export function answerText(a: BoardAnswer): string {
  const parts = [a.lead ?? "", a.notice, ...(a.vendor ?? []), ...a.sections.flatMap((x) => [x.title, ...x.sentences, x.caution, x.tip])];
  for (const c of a.cards) parts.push(c.title, c.text, ...(c.draft?.vendors ?? []), c.draft?.recommend?.vendor ?? "", ...(c.table?.cols ?? []), ...(c.table?.rows.flatMap((r) => r.cells) ?? []));
  return parts.join(" ");
}

const SCHEDULE = /실측\s*(날짜|일정|날)|반나절|공사\s*(날짜|일정)|공정표|일정|언제\s*(와|오|해|시작)/;
const VENDOR = /업체|가견적|담기|담아/;

const MOK_WORD = /목공|몰딩|걸레받이|방문|목수/;
const DOBAE_WORD = /도배|벽지|초배|실크|합지/;

/** 업체 이름이 나오면
 *  1) 공종: 물은 말에 적은 공종(도배 · 목공 하나만)이 먼저. 안 적었으면 그 업체가 하는 공종,
 *     둘 다 하는 업체는 도배 실측 · 견적서가 있으면 도배, 도배 업체를 이미 골랐으면 목공, 아니면 도배
 *  2) 칸: 그 공정 업체 상태대로(견적서 보냄 → 비교 칸, 실측 진행 중 → 실측 칸, 아직 없음 · 확정 뒤 → 업체 칸).
 *     목공도 비교 · 실측 칸이 있어서 도배와 같아요(#249 리뷰) */
export function boardTarget(question: string, a: BoardAnswer, vendors: BoardVendor[], st: BoardState): BoardTarget {
  const pick = (text: string) => vendors.filter((v) => norm(v.name).length >= 2 && text.includes(norm(v.name)));
  // 물은 말에 나온 업체가 먼저예요(답이 다른 공정 업체를 같이 말해도 물은 업체 칸으로)
  const asked = pick(norm(question));
  const hit = asked.length ? asked : pick(norm(answerText(a)));
  if (hit.length) {
    const ids = (xs: BoardVendor[]) => [...new Set(xs.map((v) => v.vendor_id))];
    // 마루 · 타일 업체만 나왔으면 그 공정 업체 칸(공정 탭에서는 그 탭 업체만 맞춰 봐요). 목공처럼 업체 칸까지만 짚어요
    for (const t of ["floor", "tile"] as const) if (hit.every((v) => v.trade === t)) return { tab: 2, hi: ids(hit), trade: t };
    const of = (t: "dobae" | "mokgong") => hit.filter((v) => v.trade === t);
    // 공종 낱말은 업체 이름을 뺀 글에서 찾아요('결도배' · '한뼘목공'처럼 이름에 공종이 들어 있어요)
    const rest = vendors.reduce((q, v) => q.split(v.name).join(" ").split(v.name.replace(/\s+/g, "")).join(" "), question);
    const saysDobae = DOBAE_WORD.test(rest);
    const saysMok = MOK_WORD.test(rest);
    const want = saysDobae !== saysMok ? (saysDobae ? "dobae" : "mokgong") : null;
    let trade: "dobae" | "mokgong";
    if (want && of(want).length) trade = want;
    else if (!of("dobae").length) trade = "mokgong";
    else if (!of("mokgong").length) trade = "dobae";
    else trade = of("dobae").some((v) => v.stage) ? "dobae" : st.chosen || st.quoted || st.deal ? "mokgong" : "dobae";
    const xs = of(trade);
    if (st.deal) return { tab: 2, hi: ids(xs), trade };
    const sent = xs.filter((v) => v.stage === "quoted");
    if (sent.length) return { tab: 4, hi: ids(sent), trade };
    const going = xs.filter((v) => v.stage === "visit");
    if (going.length) return { tab: 3, hi: ids(going), trade };
    return { tab: 2, hi: ids(xs), trade };
  }
  if (SCHEDULE.test(question)) return { tab: st.deal ? 5 : 3, hi: [], trade: null };
  if (VENDOR.test(question)) return { tab: st.quoted && !st.deal ? 4 : 2, hi: [], trade: null };
  return null;
}

/** 담기 · 빼기 단추(#220 리뷰): 업체를 보여 주고 강조하는 것과 따로, 서버가 받는 상태에서만 열어요.
 *  locked: 그 공정 업체를 확정했어요(서버 409 locked) · left: 서버가 준 남은 칸(옛 요청이 쓴 칸까지 세요) ·
 *  live: 실측 요청이 살아 있는 업체(담기 409 already · 빼기 409 locked, 요청 취소부터) */
export type PickState = { locked: boolean; left: number; live: Set<string> };
/** 끝난 실측(이 업체는 다시 담기 · 빼기 가능) */
export const CLOSED_VISITS = ["declined", "expired", "cancelled", "no_show", "closed"];
/** 한 공정의 담기 상태: 그 공정 업체를 확정(공사 일정에 그 공정 계약 · 실측에서 고름)했으면 잠그고, 진행 중 실측 업체는 담기 · 빼기를 막아요 */
export function pickStateOf(trade: string, dealTrades: string[], visits: { trade: string; status: string; vendor_id: string | null }[], left: number): PickState {
  const tv = visits.filter((v) => v.trade === trade && !CLOSED_VISITS.includes(v.status));
  return {
    locked: dealTrades.includes(trade) || tv.some((v) => v.status === "chosen"),
    left,
    live: new Set(tv.flatMap((v) => (v.vendor_id ? [v.vendor_id] : []))),
  };
}
export function pickRule(v: { vendor_id: string; shortlisted: boolean }, st: PickState): { add: boolean; remove: boolean } {
  if (st.locked || st.live.has(v.vendor_id)) return { add: false, remove: false };
  return v.shortlisted ? { add: false, remove: true } : { add: st.left > 0, remove: false };
}

/** 실측 요청 결과 한 줄: 서버가 실제로 만든 요청(created)의 업체만 넣어요. 하나도 못 보냈으면 null(#221 리뷰: 실패한 업체까지 성공 안내에 넣지 않게) */
export function requestSaid(picked: { vendor_id: string; text: string }[], created: { vendor_id: string | null }[]): string | null {
  const ok = new Set(created.map((c) => c.vendor_id));
  const sent = picked.filter((x) => ok.has(x.vendor_id)).map((x) => x.text);
  return sent.length ? `실측을 요청했어요 · ${sent.join(" · ")}` : null;
}

/** 업체 채팅 창이 열 대화: 채팅 ID가 있으면 그 대화, 없으면 이 공사의 그 실측 대화(#222 리뷰: 상호명으로 고르지 않아요). 없으면 null */
export function threadOf<T extends { thread_id: string; project_id: string | null; visit_id: string | null }>(
  heads: T[], projectId: string, want: { visitId: string | null; threadId: string | null },
): T | null {
  if (want.threadId) return heads.find((t) => t.thread_id === want.threadId && (t.project_id == null || t.project_id === projectId)) ?? null;
  if (!want.visitId) return null;
  return heads.find((t) => t.project_id === projectId && t.visit_id === want.visitId) ?? null;
}

/** 공정 탭(#234 리뷰): 공정이 둘 이상이면 재재 답의 업체도 고른 탭 공정 업체만 맞춰 봐요.
 *  보드 업체 칸이 탭과 다른 공정을 보이지 않게 해요(둘 다 하는 업체는 그 탭 공정으로) */
export function tabVendors(vs: BoardVendor[], multi: boolean, active: BoardTrade): BoardVendor[] {
  return multi ? vs.filter((v) => v.trade === active) : vs;
}

/** 기다림 카드(#234 리뷰): 그 공정에 업체 답 · 실측 · 견적서를 기다리는 요청만 있고,
 *  그 공정의 확정 · 온 견적서 · 고를 날이 없을 때. 다른 공정 상태는 넣지 않아요 */
export function isWaiting(visits: { status: string }[], st: { deal: boolean; quoted: number; toPick: number }): boolean {
  if (st.deal || st.quoted || st.toPick) return false;
  return visits.some((v) => ["requested", "picked", "booked", "visited"].includes(v.status));
}

/** 보드 이동을 판단할 공정 상태(#234 리뷰): 목공 · 마루 · 타일 탭이면 그 공정의 견적서 · 확정 · 진행 실측만 봐요(도배 것을 섞지 않아요).
 *  목공 · 마루 · 타일도 비교 · 일정 칸까지 있어요(#206) */
export function boardStateFor(mokTab: boolean, dobae: BoardState, mok: BoardState): BoardState & { maxTab: number } {
  return { ...(mokTab ? mok : dobae), maxTab: 7 };
}
/** 고른 칸을 그 공정 보드에 있는 칸으로 맞춰요 */
export function clampTarget<T extends { tab: number }>(to: T | null, maxTab: number): T | null {
  return to ? { ...to, tab: Math.min(to.tab, maxTab) } : null;
}

/** 주소의 공정(?trade=) 그대로 넘길 꼬리(#234 리뷰: 업체 · 실측 · 견적서 주소에서 재재 화면으로 갈 때 공정이 빠지지 않게).
 *  공정 키 모양(영어 소문자 · 숫자 · _)만 넘겨요. 공정 목록은 여기서 정하지 않고, 그 공사에 없는 공정이면 재재 화면이 기본 탭을 골라요 */
export function tradeQuery(raw: string | string[] | undefined | null, lead: "?" | "&" = "&"): string {
  const t = Array.isArray(raw) ? raw[0] : raw;
  return t && /^[a-z][a-z0-9_]{0,19}$/.test(t) ? `${lead}trade=${t}` : "";
}
/** 사이트 안 주소에 공정을 붙여요(이미 있으면 그대로) */
export function withTrade(href: string, trade: string | null | undefined): string {
  if (!trade || /[?&]trade=/.test(href)) return href;
  return `${href}${tradeQuery(trade, href.includes("?") ? "&" : "?")}`;
}
/** 옛 공사 일정 주소(/projects/{id}/schedule?view=&trade=, 알림 · 할 일 링크) → 재재 화면 일정 창의 그 보기 · 그 공정 */
export function scheduleRedirect(id: string, view: string | string[] | undefined | null, trade: string | string[] | undefined | null): string {
  const v = Array.isArray(view) ? view[0] : view;
  return `/projects/${encodeURIComponent(id)}/assistant?open=schedule${v && (VIEWS as readonly string[]).includes(v) ? `&view=${v}` : ""}${tradeQuery(trade)}`;
}
/** 재재 화면이 한 번만 쓰고 지우는 주소 값(옛 화면 · 다른 화면에서 넘어옴). 읽기(cameFrom)와 지우기(ProjectFlow)가 이 목록 하나를 같이 써요(#237) */
export const CAME_KEYS = ["step", "open", "view", "vendor", "grade", "photo", "sort", "visit"] as const;
const WINS = ["plan", "schedule", "docs", "review", "log"] as const;
const VIEWS = ["dates", "extra", "done"] as const;
type Q = Record<string, string | string[] | undefined>;
/** 넘어온 주소 값 → 처음에 열 보드 칸 · 창 · 업체 창. 모르는 값은 무시해요 */
export function cameFrom(q: Q): {
  step: number | null;
  openWin: (typeof WINS)[number] | null;
  scheduleView: (typeof VIEWS)[number] | null;
  openVendor: { vendorId: string; trade: BoardTrade; grade: "basic" | "economy" | null; photo: number | null; sort: "low" | null } | null;
  openStd: boolean;
  /** 옛 업체 확정 주소(/quotes/{visitId}/confirm)의 견적서: 비교 칸에서 이 견적서를 짚어요 */
  focusVisit: string | null;
} {
  const one = (k: string) => { const v = q[k]; return Array.isArray(v) ? v[0] : v; };
  const step = one("step"), open = one("open"), view = one("view"), vendor = one("vendor"), grade = one("grade"), photo = one("photo"), sort = one("sort"), visit = one("visit");
  const t = one("trade");
  const trade: BoardTrade = t === "mokgong" || t === "floor" || t === "tile" ? t : "dobae";
  return {
    step: step && /^[0-7]$/.test(step) ? Number(step) : null,
    openWin: (WINS as readonly string[]).includes(open ?? "") ? (open as (typeof WINS)[number]) : null,
    scheduleView: (VIEWS as readonly string[]).includes(view ?? "") ? (view as (typeof VIEWS)[number]) : null,
    openVendor: vendor && /^[0-9a-f-]{36}$/i.test(vendor) ? {
      vendorId: vendor,
      trade,
      // 벽지 고르기는 도배만이에요(옛 업체 화면과 같아요)
      grade: trade === "dobae" && (grade === "basic" || grade === "economy") ? grade : null,
      photo: photo && /^[1-9][0-9]?$/.test(photo) ? Number(photo) : null,
      // 옛 리뷰 화면의 낮은 별점부터(최신순이 기본)
      sort: sort === "low" ? "low" : null,
    } : null,
    openStd: open === "standard",
    focusVisit: visit && /^[0-9a-f-]{36}$/i.test(visit) ? visit : null,
  };
}
/** 이 공사에 있는 공정만 써요(#249 리뷰): 주소 · 이 기기 저장값의 공정이 이 공사에 없으면(목공만 하는 공사에 도배) 기본 공정으로 */
export function fitTrade<T extends string>(t: string | null | undefined, keys: readonly T[], fallback: T): T {
  return keys.includes(t as T) ? (t as T) : fallback;
}
/** 주소로 연 업체 창의 공정을 이 공사 공정으로 맞춰요. 벽지(grade)는 도배일 때만 남겨요 */
export function fitVendorOpen<V extends { trade: BoardTrade; grade?: "basic" | "economy" | null }>(
  o: V | null | undefined, keys: readonly BoardTrade[], active: BoardTrade,
): V | null {
  if (!o) return null;
  const trade = fitTrade(o.trade, keys, active);
  return { ...o, trade, grade: trade === "dobae" ? o.grade ?? null : null };
}
/** 리뷰 창: 쓸 수 있으면 "form", 이미 썼으면 "done", 아직이면 "wait"(옛 리뷰 화면과 같은 조건, #237 리뷰) */
export function reviewState(deal: { review_open?: boolean | null; review_id?: string | null } | null): "form" | "done" | "wait" {
  if (deal?.review_open) return "form";
  return deal?.review_id ? "done" : "wait";
}
/** 업체 창 가견적 상태(옛 업체 화면과 같은 규칙, #237 리뷰).
 *  도배: 고른 벽지를 업체가 안 하면(estimate_v3.paper_ok false) 서버 state가 ok여도 paper_unsupported예요(서버 state는 공사 벽지 기준).
 *  목공: v3 가견적(estimate_v3, #290)이 있으면 도배와 같은 규칙(고른 일의 대표 줄을 업체가 '빼기'면 paper_ok false → 담기 막음).
 *  마루 · 타일 · v3 단가가 없는 목공: 기존 가견적(estimate)이 있으면 ok. 벽지 칸은 도배이고 가견적이 있을 때만.
 *  서버가 blocked_retry(두 번 답이 없음)를 주면 공정 · 가견적과 상관없이 담기를 막아요(#247) */
export function vendorView(d: { state?: string | null; estimate_v3?: { paper_ok?: boolean | null } | null; estimate?: unknown }, trade: BoardTrade): {
  state: "ok" | "no_estimate" | "paper_unsupported" | "blocked_retry";
  canAdd: boolean;
  showGrade: boolean;
} {
  if (d.state === "blocked_retry") return { state: "blocked_retry", canAdd: false, showGrade: trade === "dobae" };
  const v3 = d.estimate_v3 ?? null;
  if (trade !== "dobae" && !(trade === "mokgong" && v3)) { const ok = d.estimate != null; return { state: ok ? "ok" : "no_estimate", canAdd: ok, showGrade: false }; }
  const known = ["ok", "no_estimate", "paper_unsupported", "blocked_retry"] as const;
  const state = v3 && v3.paper_ok === false ? "paper_unsupported" : known.find((k) => k === d.state) ?? (v3 ? "ok" : "no_estimate");
  return { state, canAdd: state === "ok", showGrade: trade === "dobae" && state !== "no_estimate" };
}
/** 담기 · 실측 요청을 지금 못 하는 까닭(업체 칸 · 대화 · 실측 칸이 같은 말을 써요, #291 리뷰). ok면 null */
export function stuckWhy(state: string | null | undefined, trade: BoardTrade): string | null {
  if (state === "ok") return null;
  if (state === "paper_unsupported") return trade === "dobae" ? "이 벽지는 안 해요" : "이 일은 안 해요";
  if (state === "blocked_retry") return "두 번 답이 없어 더 요청할 수 없어요";
  return "가견적 준비 중";
}
/** 담은 업체 셈(#291 리뷰): 담은 곳 전부(all) · 지금 실측을 요청할 수 있는 곳(ok) · 담았지만 지금은 못 하는 곳(stuck).
 *  담은 업체가 단가를 바꿔 '안 해요'가 돼도 담은 곳에서 빠지지 않아요(탭 숫자 · 업체 칸 · 대화 안내가 같은 셈) */
export function pickedOf<T extends { state?: string | null; shortlisted: boolean }>(list: T[]): { all: T[]; ok: T[]; stuck: T[] } {
  const all = list.filter((v) => v.shortlisted);
  return { all, ok: all.filter((v) => v.state === "ok"), stuck: all.filter((v) => v.state !== "ok") };
}
/** 담았지만 지금 실측을 요청할 수 없는 업체 안내. 요청할 곳이 하나도 없으면(only) 다른 업체를 담으라고 해요 */
export function stuckSaid(stuck: { name: string; state?: string | null }[], trade: BoardTrade, only: boolean): string | null {
  if (!stuck.length) return null;
  const list = stuck.map((v) => `${v.name}(${stuckWhy(v.state, trade)})`).join(" · ");
  return `담은 업체 중 ${stuck.length}곳은 지금 실측을 요청할 수 없어요: ${list}. 업체 칸에서 빼${only ? "고 다른 업체를 담아" : ""} 주세요.`;
}
/** 실측 칸 '담은 N곳 날짜 고르기' 셈: 요청서 초안 업체 중 지금 요청할 수 있는 곳만(못 하는 곳은 보내도 실패해요) */
export function sendable<T extends { vendor_id: string }>(draft: T[] | null | undefined, stuck: { vendor_id: string }[]): T[] {
  const no = new Set(stuck.map((v) => v.vendor_id));
  return (draft ?? []).filter((v) => !no.has(v.vendor_id));
}
/** 실측 칸 요청 단추(#292): 지금 요청할 수 있는 업체가 없으면 단추 대신 안내(날짜 고르는 칸도 없어서),
 *  있으면 반나절을 고른 수에 맞는 글. 도배 · 목공 · 마루 · 타일 같은 규칙 */
export function requestButton(open: number, picked: number, word: string): { show: false; note: string } | { show: true; label: string } {
  if (open === 0) return { show: false, note: "지금 실측을 요청할 수 있는 업체가 없어요. 업체 칸에서 빼거나 다른 업체를 담아 주세요." };
  return { show: true, label: picked ? `${word} ${picked}곳에 실측 요청 보내기` : "반나절을 골라 주세요" };
}
/** 업체 창 '기준 시장 단가' 금액: 서버 standard_total은 공사 벽지 기준이라, 보여 준 벽지(shown)가 공사 벽지(base)와 같을 때만 써요.
 *  다른 벽지를 미리 보면 %는 그 벽지 기준이라 금액을 숨겨요(#237 리뷰). 공사 벽지를 모르면 숨겨요 */
export function compareBasis(shown: "basic" | "economy" | null, base: "basic" | "economy" | null, standardTotal: number | null): number | null {
  return shown && base && shown === base ? standardTotal : null;
}
/** 업체 담기 요청 몸통: 도배는 고른 벽지로 가견적이 고정돼요(옛 업체 화면 DetailActions와 같아요) */
export function shortlistBody(trade: BoardTrade, vendorId: string, grade: "basic" | "economy" | null) {
  return trade === "dobae" && grade ? { trade, vendor_id: vendorId, grade } : { trade, vendor_id: vendorId };
}
/** 주소의 다른 값은 그대로 두고 준 값만 바꿔요(null이면 지워요). 공정 탭을 바꿔도 화면 상태(?tab · ?view · ?sort)가 남게(#234 리뷰) */
export function withQuery(path: string, search: string, set: Record<string, string | null>): string {
  const q = new URLSearchParams(search);
  for (const [k, v] of Object.entries(set)) {
    if (v == null) q.delete(k);
    else q.set(k, v);
  }
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

/** 표준견적서 금액의 출처를 한 곳에서 정해요(#234 리뷰: 공정별 금액 · 전체 금액 · 창이 같은 기준).
 *  - 공정이 둘 이상(view.parts가 있음): 모든 공정의 공정별 시장 단가가 왔을 때만 시장 단가("parts"), 하나라도 없으면 공공 기준("public").
 *    전체 시장 단가(market)는 쓰지 않아요(공정별 값과 기준이 섞이지 않게)
 *  - 공정이 하나: 시장 단가가 있으면 그 값("market"), 없으면 공공 기준
 *  지금(2026-11-30)은 서버가 부분 공사 · 마루도 시장 단가를 줘요(부분은 고른 공간 몫). 공공 기준은 시장 단가가 오지 않을 때(옛 응답 · 예시)만이에요 */
export type StdSource = { src: "parts" | "market" | "public"; total: number; per: Record<string, number> | null };
export function stdSource(d: {
  view: { trade?: string; total: number; sum?: { total: number }; parts?: { trade: string; total: number }[] };
  market: { total: number } | null;
  parts?: { total: number; parts: { trade: string; quote: { total: number } }[] } | null;
}): StdSource {
  const others = d.view.parts ?? [];
  // 본표 공정: 도배를 안 고른 공사(목공 · 마루 등)는 첫 공정이에요(공종 7가지 조합)
  const main = d.view.trade ?? "dobae";
  if (others.length) {
    const want = [main, ...others.map((x) => x.trade)];
    const got = d.parts?.parts ?? [];
    if (d.parts && want.every((t) => got.some((x) => x.trade === t))) {
      return { src: "parts", total: d.parts.total, per: Object.fromEntries(got.map((x) => [x.trade, x.quote.total])) };
    }
    return { src: "public", total: d.view.sum?.total ?? d.view.total, per: { [main]: d.view.total, ...Object.fromEntries(others.map((x) => [x.trade, x.total])) } };
  }
  return d.market ? { src: "market", total: d.market.total, per: null } : { src: "public", total: d.view.sum?.total ?? d.view.total, per: null };
}

/** 보드 칸마다 '재재가 챙긴 일'(#234 리뷰): 고른 공정 상태로만 채우고, 그 공정 보드에 없는 칸(maxTab 넘음)은 비워요 */
export function autoDone(st: { asked: boolean; quoted: boolean; deal: boolean; maxTab: number }): Record<number, string[]> {
  const all: Record<number, string[]> = {
    0: ["집 정보 정리"], 1: ["표준견적서 계산"],
    2: st.asked ? ["업체에 실측 날짜 물어보기"] : [],
    4: st.quoted ? ["견적서를 표준견적서와 비교"] : [],
    5: st.deal ? ["확정 공정표 만들기"] : [],
  };
  return Object.fromEntries(Object.entries(all).filter(([k]) => Number(k) <= st.maxTab));
}

/** 업체 상태의 일을 하는 화면(#252 리뷰: 견적서가 와도 실측 칸으로 가던 것).
 *  날짜 고르기(기간 옴 · 다른 날 제안) → 그 실측, 견적서 옴 → 비교 칸, 확정 → 공사 일정 창, 나머지 → 실측 칸 */
export function vendorWorkPath(base: string, visitId: string, status: string | null | undefined): string {
  if (status === "offered" || status === "proposed") return `${base}/visits/${encodeURIComponent(visitId)}`;
  if (status === "quoted") return `${base}/quotes`;
  if (status === "chosen") return `${base}/schedule`;
  return `${base}/visits`;
}
/** 내 공사 목록 업체 줄: 담은 업체마다 한 줄, 상태판 줄이 있으면 그 상태(없으면 업체 상태). 링크는 그 상태의 일 화면 · 그 업체 공정 탭으로(#234 · #252 리뷰) */
export function myVendorRows<V extends { visit_id: string; trade: string; status?: string }, R extends { visit_id: string; status: string }>(
  base: string, vendors: readonly V[], rows: readonly R[] | null,
): { vendor: V; row: R | null; href: string }[] {
  const got = new Map((rows ?? []).map((r) => [r.visit_id, r]));
  return vendors.map((v) => {
    const row = got.get(v.visit_id) ?? null;
    return { vendor: v, row, href: withTrade(vendorWorkPath(base, v.visit_id, row?.status ?? v.status), v.trade) };
  });
}

/** 공사 일정 창 상태(#237 리뷰): 조회가 실패하면 "failed", 확정한 업체가 없으면 "no_deal"(옛 화면처럼 실측 견적서로 가는 단추), 아니면 "ok".
 *  실패를 미확정으로 보이지 않게 따로 받아요 */
export function scheduleState(sch: { trades: unknown[] } | null, failed: boolean): "failed" | "no_deal" | "ok" {
  if (failed) return "failed";
  return sch?.trades.length ? "ok" : "no_deal";
}
/** '실측 견적서 보기'가 갈 보드 칸: 지금 공정 탭의 비교 칸(4). 목공 · 마루 · 타일도 비교 칸이 있어요(#206 · #249 리뷰) */
export function quotesTarget(trades: BoardTrade[], active: BoardTrade): { trade: BoardTrade; step: number } {
  const trade = trades.includes(active) ? active : trades[0] ?? "dobae";
  return { trade, step: 4 };
}

/** 지금 단계(now)가 바뀌면 보드가 따라갈 칸(#237 리뷰). 단추가 공정을 바꾸며 칸을 정했으면(pinned) 그 칸을 지켜요.
 *  null이면 칸을 그대로 둬요 */
export function followNow(last: number, now: number, pinned: number | null): number | null {
  if (pinned != null || last === now) return null;
  return Math.min(now, 7);
}
/** 비교 칸 견적서 한 줄에서 할 수 있는 일(옛 실측 견적서 · 업체 확정 화면과 같아요, #237 리뷰).
 *  확정이 있으면 확정 · 닫힘, 유효기간이 지났으면 다시 요청(이미 했으면 한 날), 아니면 확정(본 버전이 있을 때) */
export function quoteAction(r: { visit_id: string; expired?: boolean | null; requote_at?: string | null; seen_ver?: number | null }, dealVisit: string | null):
  "done" | "closed" | "requote" | "requoted" | "confirm" | "wait" {
  if (dealVisit) return dealVisit === r.visit_id ? "done" : "closed";
  if (r.expired) return r.requote_at ? "requoted" : "requote";
  return r.seen_ver != null ? "confirm" : "wait";
}
