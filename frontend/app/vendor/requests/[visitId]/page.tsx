import { notFound } from "next/navigation";
import { RequestFlow, type FlowJob } from "@/components/pro/flow/RequestFlow";
import { ProHeader } from "@/components/pro/Shell";
import { MarkSeen } from "@/components/pro/visit/MarkSeen";
import { approvedVendorGate, getMyProfile, getQuoteBoard, getVendorJob, getVendorJobLog, getVendorSchedule, getVendorVisit, listVendorVisits, vendorNow } from "@/lib/api/vendor";
import { getThread } from "@/lib/api/thread";
import { serverGet, type Schemas } from "@/lib/backend/server";

export const metadata = { title: "실측 요청" };

/** 폰 머리 제목(무엇을 하는 단계인지 바로 알게) */
const PHONE_TITLE: Record<string, string> = {
  requested: "기간 답하기",
  offered: "고객이 고르는 중",
  picked: "날짜 수락",
  proposed: "제안한 날 기다림",
  booked: "실측",
  visited: "견적서 보내기",
  quoted: "견적서 보냄",
  chosen: "확정된 요청",
  declined: "못 받은 요청",
  expired: "기한 지난 요청",
  cancelled: "취소된 요청",
  closed: "닫힌 요청",
};
/** 견적서 칸이 필요한 상태(실측 확정 · 실측함 · 견적서 보냄 · 확정) */
const QUOTE_STATES = new Set(["booked", "visited", "quoted", "chosen"]);

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

// 받은 실측 요청 하나(알림 · 작업함 · 실측 일정 · 채팅이 모두 이 주소로 와요). 요청 한 건을 한 페이지에서 끝까지:
// 진행 띠(요청 받음 → 기간 답하기 → 고객 날짜 고름 → 실측 → 견적서 → 고객 확정 → 공사) + 지금 할 일 칸(RequestFlow).
// ?decline=1이면 기간 답하기의 '못 받아요' 창을 바로 열어요. 남의 요청이면 404(있는지도 알리지 않아요).
export default async function VendorRequestPage({ params, searchParams }: { params: Promise<{ visitId: string }>; searchParams: Promise<{ step?: string | string[]; decline?: string | string[]; view?: string | string[] }> }) {
  const { visitId } = await params;
  const sp = await searchParams;
  const me = await approvedVendorGate(`/vendor/requests/${encodeURIComponent(visitId)}`);
  const v = await getVendorVisit(visitId);
  if (!v) notFound();
  const board = QUOTE_STATES.has(v.status) ? await getQuoteBoard(visitId) : null;
  // 날짜 수락 · 실측 예정: 고른 날이 있는 주(월요일부터)의 내 실측 일정 · 영업일
  let week: { items: NonNullable<Awaited<ReturnType<typeof getVendorSchedule>>>["items"]; openDays: Schemas["OpenDaysOut"] | null } | null = null;
  // 지난 단계 보기(?view=3 · 4)도 그 달 달력을 그려요
  if ((v.status === "picked" || v.status === "booked" || one(sp.view) === "3" || one(sp.view) === "4") && v.booked) {
    const mon = `${v.booked.day.slice(0, 8)}01`; // 그 달 1일부터(달력 한 장)
    const [sch, od] = await Promise.all([getVendorSchedule(vendorNow("sched"), mon), serverGet<Schemas["OpenDaysOut"]>("/vendor/open-days")]);
    week = { items: sch?.items ?? [], openDays: od };
  }
  // 공사(확정 뒤): 작업함 '확정 공사' 줄에서 이 요청의 공사를 찾아 같은 페이지 7단계에서 관리해요
  let job: FlowJob | null = null;
  if (v.status === "chosen") {
    // 이 요청의 채팅방이 공사(deal)를 알아요. 채팅방이 없으면 작업함 '확정 공사' 줄에서 찾아요
    const th = v.thread_id ? await getThread(v.thread_id) : null;
    const dealId = th?.deal_id ?? (await listVendorVisits("jobs")).items.find((r) => r.id === v.id && r.deal_id)?.deal_id ?? null;
    if (dealId) {
      const [j, log, profile] = await Promise.all([getVendorJob(dealId), getVendorJobLog(dealId), getMyProfile().catch(() => null)]);
      if (j) job = { job: j, log, taxKind: profile?.tax_kind ?? "general", step: one(sp.step) ?? null };
    }
  }
  return (
    <>
      <ProHeader me={me} phone={{ title: PHONE_TITLE[v.status] ?? "실측 요청", back: "/vendor" }} />
      {v.new ? <MarkSeen visitId={v.id} /> : null}
      <RequestFlow v={v} board={board} now={vendorNow(v.status === "requested" ? "period" : "quote")} openDecline={one(sp.decline) === "1"} week={week} job={job} view={Number(one(sp.view)) || null} />
    </>
  );
}
