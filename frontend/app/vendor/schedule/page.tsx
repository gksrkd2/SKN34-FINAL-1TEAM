import { renderVendorHome, type Search } from "../_home";

export const metadata = { title: "실측 일정" };

// 실측 일정(머리 메뉴): 작업함과 같은 화면의 반나절 달력(?from= · ?view=list)
export default async function VendorSchedulePage({ searchParams }: { searchParams: Promise<Search> }) {
  return renderVendorHome(await searchParams, true);
}
