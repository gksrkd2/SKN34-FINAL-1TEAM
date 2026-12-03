"use client";
// 견적서 단계: 아직 안 보냈으면 견적서 폼, 보낸 뒤면 보낸 견적서 요약 + '견적서 다시 보내기'(같은 자리에 폼이 열려요).
import { useState, type ReactNode } from "react";
import type { VendorQuoteBoard, VendorVisitV3 } from "@/lib/api/vendor";
import { QuoteForm } from "../quote/QuoteForm";
import { FlowCols } from "./FlowCols";
import s from "./flow.module.css";

export function QuoteAgain({ v, board, now, summary }: { v: VendorVisitV3; board: VendorQuoteBoard; now: string; summary?: ReactNode }) {
  const [open, setOpen] = useState(false);
  if (!summary) return <QuoteForm v={v} board={board} now={now} embedded />;
  if (open) return <QuoteForm v={v} board={board} now={now} embedded headExtra={<button type="button" className={s.againBtn} onClick={() => setOpen(false)}>보낸 견적서 보기</button>} />;
  return (
    <FlowCols step={6} title="고객 확정" extra={<button type="button" className={s.againBtn} aria-expanded={false} onClick={() => setOpen(true)}>견적서 다시 보내기</button>}>
      {summary}
    </FlowCols>
  );
}
