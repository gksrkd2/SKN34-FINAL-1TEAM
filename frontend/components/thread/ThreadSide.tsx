// 업체 채팅 오른쪽 '이 일' 칸(웹 ≥1024): 작업함 실측 일정 창과 같은 요약 칸(VisitPanel)을 그대로 보여요.
// 이름 바꾸기 · 요약 · 제안 · 수락을 여기서 하고, 아래 '이 일 자세히 보기'로 요청 화면에 가요. 값은 GET /vendor/visits/{id} 그대로예요.
import Link from "next/link";
import { VisitPanel } from "@/components/pro/visit/VisitPanel";
import type { VendorVisitV3 } from "@/lib/api/vendor";
import s from "./thread.module.css";

export function ThreadSide({ v, now }: { v: VendorVisitV3; now: string }) {
  return (
    <aside className={s.side} aria-label="이 일">
      <div className={s.sideCard}>
        <VisitPanel visitId={v.id} area={v.area_label} initial={v} now={now} inChat />
        <Link href={`/vendor/requests/${encodeURIComponent(v.id)}`} className={s.sideBtn}>이 일 자세히 보기</Link>
      </div>
    </aside>
  );
}
