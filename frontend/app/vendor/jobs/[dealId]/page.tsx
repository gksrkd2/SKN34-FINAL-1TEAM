import { notFound, redirect } from "next/navigation";
import { approvedVendorGate, getVendorJob } from "@/lib/api/vendor";

export const metadata = { title: "공사 한 건" };

const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);

// 공사 한 건(알림 link: /vendor/jobs/{did})은 요청 한 건 페이지의 7단계 '공사'에서 관리해요.
// 예전 주소 · 알림 링크는 그 요청 페이지로 넘기고, ?step=extra(추가 금액) · ?step=done(공사 끝)은 그대로 이어 줘요. 남의 공사면 404.
export default async function VendorJobPage({ params, searchParams }: { params: Promise<{ dealId: string }>; searchParams: Promise<{ step?: string | string[] }> }) {
  const { dealId } = await params;
  const step = one((await searchParams).step);
  await approvedVendorGate(`/vendor/jobs/${encodeURIComponent(dealId)}`);
  const job = await getVendorJob(dealId);
  if (!job) notFound();
  const to = `/vendor/requests/${encodeURIComponent(job.visit.id)}`;
  redirect(step === "extra" || step === "done" || step === "final" ? `${to}?step=${step}` : to);
}
