"use client";
// 실측 일정 월간 달력(#267): 같은 반나절의 나머지 실측을 '+n'으로 모아요. 누르면 그 반나절 실측을 모두 보여 주고,
// 칸마다 ScheduleChip이라 눌러서 그 요청의 요약 · 수락 · 제안을 그대로 해요.
import { useRef, type ReactNode } from "react";
import s from "./schedule.module.css";

export function SlotMore({ n, title, children }: { n: number; title: string; children: ReactNode }) {
  const dlg = useRef<HTMLDialogElement>(null);
  const close = () => dlg.current?.close();
  return (
    <>
      <button type="button" className={`${s.more} mj-num`} onClick={() => dlg.current?.showModal()} aria-label={`${title} 실측 ${n}건 더 보기`}>+{n}</button>
      <dialog ref={dlg} className={s.dlg} aria-label={`${title} 실측`} onClick={(e) => { if (e.target === dlg.current) close(); }}>
        <div className={s.dlgBody}>
          <div className={s.moreHead}>
            <b>{title}</b>
            <button type="button" className={s.moreX} onClick={close}>닫기</button>
          </div>
          <div className={s.aChips}>{children}</div>
        </div>
      </dialog>
    </>
  );
}
