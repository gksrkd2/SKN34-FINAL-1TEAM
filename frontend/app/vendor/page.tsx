import { redirect } from "next/navigation";
import { renderVendorHome, type Search } from "./_home";

export const metadata = { title: "작업함" };

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

// 업체 홈(/vendor). 승인 전: 심사 기다림 · 보완 요청(V14) · 거절(V22). 승인 뒤 받은 요청이 아직 없으면 처음 할 일(V02),
// 있으면 작업함(V03 폰 · D04 웹, ?tab= · ?sort= · ?sel=). 예시 데이터 모드에서는 ?mock=pending|needs_info|rejected|first로 모습을 바꿔 봐요.
export default async function VendorHome({ searchParams }: { searchParams: Promise<Search> }) {
  const sp = await searchParams;
  // 실측 일정은 머리 메뉴 주소(/vendor/schedule)로 모아요(예전 링크 ?tab=sched 그대로 이어 줘요)
  if (one(sp.tab) === "sched") {
    const q = new URLSearchParams();
    for (const k of ["from", "view", "mock"] as const) { const x = one(sp[k]); if (x) q.set(k, x); }
    redirect(`/vendor/schedule${q.size ? `?${q.toString()}` : ""}`);
  }
  return renderVendorHome(sp, false);
}
