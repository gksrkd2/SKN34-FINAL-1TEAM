import { redirect } from "next/navigation";

export const metadata = { title: "실측 견적서 보내기" };

// 실측 견적서는 요청 한 건 페이지의 '견적서' 단계에서 보내요(예전 주소 · 알림 링크는 그 페이지로 넘겨요)
export default async function VendorQuotePage({ params }: { params: Promise<{ visitId: string }> }) {
  const { visitId } = await params;
  redirect(`/vendor/requests/${encodeURIComponent(visitId)}`);
}
