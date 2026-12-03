// /projects/{id}/assistant — 재재 비서 화면(시연 영상 11~48장면): 왼쪽 대화(지금 단계 카드) · 오른쪽 내 도배 플랜.
// 읽기: overview · quotes(비교) · schedule · visits · vendors · visits/draft · 표준견적서(창). 쓰기는 오른쪽 보드 단추가 기존 API를 불러요(ProjectFlow 머리 주석).
// ?open=standard(인테리어 받기에서 만든 바로 뒤)면 표준견적서 창을 열고 시작해요.
import { notFound } from "next/navigation";
import { AppHeader } from "@/components/site/AppHeader";
import { LiveRefresh } from "@/components/schedule/LiveRefresh";
import { cameFrom } from "@/components/secretary/boardLink";
import { ProjectFlow } from "@/components/secretary/ProjectFlow";
import { getChecks, getPlanView, getProjectShell, getRegions } from "@/lib/api/project";
import { fromSaved } from "@/lib/guest/info";
import { getMyMarketQuote, getMyMarketQuotes, getStandardView } from "@/lib/api/quote";
import { getCompare, getFinalQuotes, getOverview, getSchedule } from "@/lib/api/schedule";
import { getVisitDraft, getVisitProject, listProjectVendors, listProjectVisits, visitToday } from "@/lib/api/visit";
import { requireRole } from "@/lib/session";

export const metadata = { title: "재재와 진행하기" };

export default async function SecretaryPage({ params, searchParams }: { params: Promise<{ id: string }>; searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const [{ id }, q] = await Promise.all([params, searchParams]);
  // 옛 화면 · 다른 화면에서 넘어온 보드 칸 · 창 · 업체 창(#236). 읽는 값과 ProjectFlow가 지우는 값은 boardLink.CAME_KEYS 하나예요
  const { step: board, openWin, scheduleView, openVendor, openStd, focusVisit } = cameFrom(q);
  await requireRole("customer", `/projects/${encodeURIComponent(id)}/assistant`);
  const [p, ov] = await Promise.all([getVisitProject(id), getOverview(id)]);
  if (!p || !ov) notFound();
  const safe = <T,>(x: Promise<T>) => x.catch(() => null);
  // 실측은 도배 · 목공 · 마루 · 타일 다 읽어요(팀 피드백 5). 목공 · 마루 · 타일 초안 · 비교는 그 공정을 고른 공사만 있어요(아니면 null)
  const [compare, sched, visits, vendors, draft, shell, market, mokVendors, mokDraft, regions, plan, checks, parts, mokCompare, floorVendors, floorDraft, tileVendors, tileDraft, floorCompare, tileCompare, finalQuotes] = await Promise.all([
    safe(getCompare(p.id)), getSchedule(p.id).catch(() => "failed" as const), safe(listProjectVisits(p.id)), safe(listProjectVendors(p.id, "dobae")), safe(getVisitDraft(p.id, "dobae")),
    safe(getProjectShell(p.id)), safe(getMyMarketQuote(p.id)), safe(listProjectVendors(p.id, "mokgong")), safe(getVisitDraft(p.id, "mokgong")), // 목공을 고르지 않은 공사는 null
    // 재재 화면 창(기본 정보 고치기 · 공정표)에 쓰는 값
    getRegions().catch(() => []), safe(getPlanView(p.id)), getChecks(p.id).catch(() => []),
    safe(getMyMarketQuotes(p.id)), // 공정 탭: 공정마다 따로 계산한 표준견적서와 합계
    safe(getCompare(p.id, "mokgong")), // 목공 실측 견적서 비교(#206). 목공을 고르지 않은 공사는 null
    safe(listProjectVendors(p.id, "floor")), safe(getVisitDraft(p.id, "floor")), // 마루를 고르지 않은 공사는 null
    safe(listProjectVendors(p.id, "tile")), safe(getVisitDraft(p.id, "tile")), // 타일을 고르지 않은 공사는 null
    // 마루 · 타일 실측 견적서 비교(목공과 같은 칸, #206). 그 공정을 고르지 않은 공사는 null
    safe(getCompare(p.id, "floor")), safe(getCompare(p.id, "tile")),
    safe(getFinalQuotes(p.id)), // 최종견적서(12/2 #286). 업체를 확정하기 전이면 rows가 비어요
  ]);
  // 공사 일정 조회 실패는 업체 미확정(null)과 나눠 넘겨요(#237 리뷰)
  const schedule = sched === "failed" ? null : sched;
  // 오늘은 옛 화면처럼 visitToday(시연 모드면 시나리오 날짜, 아니면 서울 오늘)
  const today = await visitToday();
  // 표준견적서 창: 내 공사 표준견적서 화면과 같은 값(모든 공정 시장 단가, 부분 공사는 고른 공간 몫)
  const view = shell ? await safe(getStandardView(shell)) : null;
  // 표준견적서는 업체 견적서 시장 단가(#207). 공정이 둘 이상이면 공정별 시장 단가(parts)예요. 시장 단가가 오지 않을 때만 기존 표준견적서
  const std = view ? { view, market: shell?.mock ? null : market, parts: shell?.mock ? null : parts } : null;
  return (
    <>
      <AppHeader only="phone" phone={{ title: "재재와 진행하기", back: "/my" }} />
      <ProjectFlow data={{ p, ov, compare, mokCompare, floorCompare, tileCompare, finalQuotes, schedule, scheduleFailed: sched === "failed", mock: !!shell?.mock, visits, vendors, mokVendors, draft, mokDraft, floorVendors, floorDraft, tileVendors, tileDraft, today, std, openStd, step: board, openWin, scheduleView, openVendor, focusVisit,
        win: { regions, draft: shell?.home ? fromSaved(shell.home) : null, plan, checks } }} />
      <LiveRefresh projectId={p.id} />
    </>
  );
}
