import { notFound } from "next/navigation";
import { PriceForm } from "@/components/pro/prices/PriceForm";
import { SetPriceForm } from "@/components/pro/prices/SetPriceForm";
import { ProHeader } from "@/components/pro/Shell";
import { Main } from "@/components/site/Frame";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { approvedVendorGate, getMyPriceSet, getMyPricesV3, getMyProfile } from "@/lib/api/vendor";

const TITLE: Record<string, string> = { dobae: "도배 단가", mokgong: "목공 단가", floor: "마루 단가", tile: "타일 단가" };
export async function generateMetadata({ params }: { params: Promise<{ trade: string }> }) {
  return { title: TITLE[(await params).trade] ?? "단가" };
}

// 도배 단가(D02 d_price, 1201~1208) · 목공 단가(#290, 표준견적서 시장 단가 품목 줄)는 PriceForm. 마루 · 타일은 기존 단가 묶음(SetPriceForm). 승인된 업체만.
export default async function VendorPricesPage({ params }: { params: Promise<{ trade: string }> }) {
  const { trade } = await params;
  if (trade !== "dobae" && trade !== "mokgong" && trade !== "floor" && trade !== "tile") notFound();
  const me = await approvedVendorGate(`/vendor/prices/${trade}`);
  const header = <ProHeader me={me} phone={{ title: TITLE[trade], back: "/vendor/profile" }} />;
  if (trade === "floor" || trade === "tile") {
    const set = await getMyPriceSet(trade).catch(() => null);
    const word = trade === "floor" ? "마루" : "타일";
    return (
      <>
        {header}
        {set ? <SetPriceForm trade={trade} initial={set} /> : (
          <Main narrow>
            <EmptyState icon="doc" as="h1" title={`${word} 단가표를 불러오지 못했어요`} action={<Button variant="text" arrow href="/vendor/profile">업체 정보</Button>}>업체 정보에서 하는 공사에 {word}{trade === "floor" ? "를" : "을"} 넣었는지 봐 주세요.</EmptyState>
          </Main>
        )}
      </>
    );
  }
  const [prices, profile] = await Promise.all([getMyPricesV3(trade), getMyProfile().catch(() => null)]);
  if (!prices) {
    return (
      <>
        {header}
        <Main narrow>
          <EmptyState icon="doc" as="h1" title="단가표를 불러오지 못했어요" action={<Button variant="text" arrow href="/vendor/profile">업체 정보</Button>}>잠시 뒤 다시 열어 주세요.</EmptyState>
        </Main>
      </>
    );
  }
  return (
    <>
      {header}
      <PriceForm trade={trade} prices={prices} taxKind={prices.example?.tax_kind ?? profile?.tax_kind ?? "general"} homeLabel={prices.example_home} />
    </>
  );
}
