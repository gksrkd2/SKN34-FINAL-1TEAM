// 서버 쪽 읽기: 프로젝트(내 공사 목록 · 보기 · 지역 목록) + v3 공사 한 건 머리(공사 띠 · 기본 정보 · 공정표 · 공사 전 할 일).
// 예시(lib/mock/v3a)는 개발에서 NEXT_PUBLIC_MJ_MOCK=1이고 예시 공사 id일 때만 써요. 그 밖에는 모두 실제 API예요.
import { cache } from "react";
import { serverGet, type Schemas } from "@/lib/backend/server";
import type { BandTask } from "@/components/site/ProjectBand";
import { dueText } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import { withTrade } from "@/components/secretary/boardLink";
import { projectName, stepIndex } from "@/lib/guest/info";
import { mockKeyOf } from "@/lib/mock/v3a/mode";
import { MOCK_CHECKS, mockPlan, mockProject } from "@/lib/mock/v3a/project";
import { SIDO } from "@/lib/mock/regions";

export type ApiProject = Schemas["ProjectOut"];
export type ApiProjectItem = Schemas["MyProjectOut"];

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
/** API가 받는 프로젝트 id 모양인지 (아니면 부르지 않고 없는 것으로 본다) */
export const isUuid = (id: string) => UUID.test(id);
const seg = (id: string) => encodeURIComponent(id);

export async function listMyProjects() { return (await serverGet<ApiProjectItem[]>("/projects")) ?? []; }
/** 내 프로젝트(또는 관리자). 없거나 남의 것이면 null. 한 요청 안에서는 한 번만 부른다(레이아웃과 화면이 같이 써도). */
export const getMyProject = cache(async (id: string) => (UUID.test(id) ? serverGet<ApiProject>(`/projects/${seg(id)}`) : null));

/** 견적 받기 지역 고르기: 시 · 도 → 시 · 군 · 구 (GET /regions) */
export type Region = { id: string; name: string; full: string; groups: { label: string; prefix: string; items: string[] }[] };
export async function listRegions() { return (await serverGet<Region[]>("/regions")) ?? []; }

/** 기본 정보(C02) 지역 목록. API가 비었거나 못 읽으면 같은 행정구역 표(backend shared/regions.py와 같은 자료)를 써요 */
export async function getRegions(): Promise<Region[]> {
  const fallback = SIDO.map((s) => ({ ...s, groups: s.groups.map((g) => ({ label: g.label ?? "", prefix: g.prefix, items: g.items })) }));
  try {
    const r = await listRegions();
    return r.length ? r : fallback;
  } catch {
    return fallback;
  }
}

// ───── v3 공사 한 건 머리

export type HomeSaved = Schemas["HomeInfoOut"];
/** 표준견적서 '이 조건으로 계산했어요' 줄에 쓰는 값(v2로 만든 공사는 옛 칸에서 모아요) */
export type Condition = { scope: "full" | "partial"; spaces: string[]; faces: string[]; area_m2: string; area_basis: string; grade: string | null; occupied: boolean };

export type ProjectShell = {
  id: string;
  /** '상계동 아파트 도배' */
  name: string;
  region: string;
  locked: boolean;
  home: HomeSaved | null;
  cond: Condition | null;
  budgetWon: number | null;
  /** 단계 띠 지금 단계(0~7, 지금 할 일이 있는 공정) · 공정마다 지금 칸 · 실측 뒤 작은 단계(8칸이 된 뒤로는 늘 null) */
  current: number;
  tracks: { trade: string; label: string; current: number; todo?: BandTask }[];
  sub: number | null;
  todo: BandTask[];
  waiting: BandTask[];
  /** 공정 이름을 뺀 짧은 이름 '상계동 아파트'(공정 탭이 있는 띠) */
  shortName: string;
  /** 예시 공사(개발 미리 보기) */
  mock: boolean;
};

/** 8단계마다 가는 곳: 재재 화면의 그 보드 칸(?step=0~7) */
export const stepLinks = (id: string) => Array.from({ length: 8 }, (_, i) => `/projects/${id}/assistant?step=${i}`);

/** 사이트 안 경로만 링크로 둬요 */
const safeHref = (v: string | null | undefined) => {
  if (!v || !v.startsWith("/") || v.startsWith("//") || v.includes("\\")) return undefined;
  // 공사 요약(/projects/{id})은 재재 화면으로 넘어가요(#236). 한 번 더 거치지 않게 바로 재재 화면으로
  return /^\/projects\/[^/?#]+$/.test(v) ? `${v}/assistant` : v;
};

/** 업체마다 다음 할 일(고객 차례면 할 일, 업체 차례면 기다림) */
const CUSTOMER_NEXT: Record<string, string> = { pick: "실측 날짜 고르기", proposal: "제안한 날 고르기", change: "일정 바꾸기 답하기", visit: "실측 받았는지 알려 주기", confirm: "견적서 보고 확정" };
const VENDOR_NEXT: Record<string, string> = { reply: "답 기다림", accept: "수락 기다림", change: "일정 바꾸기 답 기다림", quote: "견적서 기다림", visit: "실측 기다림" };

/** 고객이 누를 일이 아닌 할 일 코드(기다림 · 진행 중 · 끝남). 공정 탭에 '할 일 있음' 점을 찍지 않아요 */
const WAIT_CODES = ["before_work", "dates_waiting", "dates_requested", "working", "fixing", "done"];

function bandOf(id: string, item: ApiProjectItem | undefined): Pick<ProjectShell, "current" | "tracks" | "todo" | "waiting"> {
  const todo: BandTask[] = [];
  const waiting: BandTask[] = [];
  for (const v of item?.vendors ?? []) {
    const due = v.next.due_at ? dueText(v.next.due_at) : undefined;
    if (v.next.who === "customer" && CUSTOMER_NEXT[v.next.kind]) {
      const href = v.next.kind === "pick" || v.next.kind === "proposal" ? `/projects/${id}/visits/${seg(v.visit_id)}` : v.next.kind === "confirm" ? `/projects/${id}/quotes` : `/projects/${id}/visits`;
      // 업체 공정을 주소에 붙여 그 공정 탭 보드로 가요(#234 리뷰)
      // 목공 · 마루 · 타일 견적서 확정은 아직 준비 중이라(#206) '확정'을 말하지 않아요
      const what = v.next.kind === "confirm" && (v.trade === "mokgong" || v.trade === "floor" || v.trade === "tile") ? "견적서 도착" : CUSTOMER_NEXT[v.next.kind];
      todo.push({ label: `${v.vendor_name} ${what}`, href: withTrade(href, v.trade), due, trade: v.trade });
    } else if (v.next.who === "vendor" && VENDOR_NEXT[v.next.kind]) {
      waiting.push({ label: `${v.vendor_name} ${VENDOR_NEXT[v.next.kind]}`, due, trade: v.trade });
    }
  }
  const linkOf = (link: string | null | undefined, trade: string | null | undefined) => { const h = safeHref(link); return h ? withTrade(h, trade) : undefined; };
  if (!todo.length && item?.todo) todo.push({ label: item.todo.action || item.todo.text, href: linkOf(item.todo.link, item.todo.trade), trade: item.todo.trade ?? undefined });
  // 공정마다 지금 칸(#203). 목공 → 타일 → 마루 → 도배 공사 순서로
  const order = ["mokgong", "tile", "floor", "dobae"];
  const tracks = [...(item?.trade_steps ?? [])]
    .sort((a, b) => order.indexOf(a.trade) - order.indexOf(b.trade))
    .map((t) => ({
      trade: t.trade, label: tradeLabel(t.trade), current: stepIndex(t.current),
      // 그 공정의 지금 할 일(업체별 할 일이 없을 때 띠에 보여요)
      todo: t.todo && (t.todo.action || t.todo.text) ? { label: t.todo.action || t.todo.text, href: linkOf(t.todo.link, t.trade), trade: t.trade, passive: WAIT_CODES.includes(t.todo.code) } : undefined,
    }));
  return { current: stepIndex(item?.current), tracks, todo, waiting };
}

type Overview = Schemas["OverviewOut"];
const getOverviewOf = cache(async (id: string) => (isUuid(id) ? serverGet<Overview>(`/projects/${seg(id)}/overview`).catch(() => null) : null));

/** 공사 한 건 머리(레이아웃 · 화면이 같이 써요, 한 요청에 한 번). 없거나 남의 공사면 null */
export const getProjectShell = cache(async (id: string): Promise<ProjectShell | null> => {
  const k = mockKeyOf(id);
  if (k) {
    const m = mockProject(k);
    const h = m.home;
    const cond: Condition = { scope: h.scope, spaces: h.spaces, faces: h.faces, area_m2: String(h.area_m2), area_basis: h.area_basis, grade: h.grade, occupied: h.occupied };
    return { id, name: m.name, region: m.region, locked: m.locked, home: h, cond, budgetWon: h.budget_won, current: m.current, tracks: [], sub: m.after ?? null, todo: m.todo, waiting: [], shortName: m.name, mock: true };
  }
  if (!isUuid(id)) return null;
  const [p, list] = await Promise.all([getMyProject(id), listMyProjects().catch(() => [] as ApiProjectItem[])]);
  if (!p) return null;
  const item = list.find((x) => x.id === p.id);
  const trades = (["dobae", "mokgong", "floor", "tile"] as const).filter((t) => p.trades[t]);
  const h = p.home ?? null;
  const cond: Condition | null = h
    ? { scope: h.scope, spaces: h.spaces, faces: h.faces, area_m2: String(h.area_m2), area_basis: h.area_basis, grade: h.grade, occupied: h.occupied }
    : p.size.m2
      ? { scope: "full", spaces: [], faces: ["wall", "ceiling"], area_m2: String(p.size.m2), area_basis: p.size.basis ?? "supply", grade: p.trades.dobae?.grade ?? null, occupied: p.occupied }
      : null;
  const band = bandOf(p.id, item);
  const sub: number | null = null; // 8칸(공사 · 완료 포함)이라 실측 뒤 작은 단계를 따로 그리지 않아요(#203)
  return {
    id: p.id, name: projectName(h?.emd ?? p.emd ?? item?.emd, p.region, trades, h?.title ?? item?.title), region: p.region, locked: p.locked,
    home: h, cond, budgetWon: h?.budget_won ?? p.budget_won ?? null, ...band, sub, mock: false,
    shortName: (h?.title ?? item?.title)?.trim() || `${(h?.emd ?? p.emd ?? item?.emd) || p.region.split(" ").at(-1) || p.region} 아파트`,
  };
});

export type ApiPlan = Schemas["PlanOut"];
/** 공정표(GET /projects/{id}/plan): 수락한 공사 날짜가 있으면 확정, 없으면 예상. 남의 것이면 null */
export async function getPlanView(id: string): Promise<ApiPlan | null> {
  const k = mockKeyOf(id);
  if (k) return mockPlan(k);
  return isUuid(id) ? serverGet<ApiPlan>(`/projects/${seg(id)}/plan`) : null;
}

export type ApiCheck = Schemas["ProjectCheckOut"];
/** 공사 전 할 일(한 공사 화면 API 값) */
export async function getChecks(id: string): Promise<ApiCheck[]> {
  if (mockKeyOf(id)) return MOCK_CHECKS;
  return (await getOverviewOf(id))?.checks ?? [];
}
