"use client";
// 실측 일정 칸 하나. 누르면 작은 창에 요청 요약 칸(VisitPanel: 이름 바꾸기 · 요약 · 채팅 열기 · 제안 · 수락)을 열어요.
// 같은 요약 칸이 업체 채팅 오른쪽에도 있어요(ThreadSide). 이름은 이 브라우저에만 저장해요(schedName).
import { useRef, useState } from "react";
import { useSchedName } from "../visit/schedName";
import { VisitPanel } from "../visit/VisitPanel";
import s from "./schedule.module.css";

export function ScheduleChip({ visitId, area, hold, due, slot, now }: {
  visitId: string;
  /** 서버가 준 기본 이름(지역 · 면적) */
  area: string;
  hold: boolean;
  /** 잡아 둠의 수락 기한 글 */
  due: string | null;
  /** 달력 칸에 넣을 때 반나절 이름(오전 · 오후). 있으면 '오전 · 이름' / '면적' 두 줄 상자로 그려요 */
  slot?: string;
  /** 기한 글을 만들 지금 시각(서버 값) */
  now: string;
}) {
  const name = useSchedName(visitId);
  const [open, setOpen] = useState(false);
  const dlg = useRef<HTMLDialogElement>(null);
  const shown = name || area;
  const cut = area.lastIndexOf(" · ");
  const place = name || (cut < 0 ? area : area.slice(0, cut));
  const size = cut < 0 ? "" : area.slice(cut + 3);
  const show = () => { setOpen(true); dlg.current?.showModal(); };
  const close = () => dlg.current?.close();

  return (
    <>
      {slot ? (
        <button type="button" className={`${s.chip} ${s.slotChip} ${hold ? s.hold : s.booked}`} onClick={show} title={[slot, shown, hold ? "잡아 둠" : "확정", due].filter(Boolean).join(" · ")}>
          <span className={s.chipT}><small className={s.slotT}>{slot}</small>{place}</span>
          <span className={`${s.chipS} mj-num`}>{size}</span>
          <span className="mj-sr">{hold ? " · 잡아 둠" : " · 확정"}</span>
        </button>
      ) : (
        <button type="button" className={`${s.chip} ${hold ? s.hold : s.booked}`} onClick={show} title={[shown, hold ? "잡아 둠" : "확정", due].filter(Boolean).join(" · ")}>
          <span className={s.chipT}>{shown}</span>
          {due ? <span className={s.chipS}>{due}</span> : null}
          <span className="mj-sr">{hold ? " · 잡아 둠" : " · 확정"}</span>
        </button>
      )}
      <dialog ref={dlg} className={s.dlg} aria-label={`${shown} 일정`} onClose={() => setOpen(false)} onClick={(e) => { if (e.target === dlg.current) close(); }}>
        <div className={s.dlgBody}>
          {open ? <VisitPanel visitId={visitId} area={area} now={now} onDone={close} onClose={close} /> : null}
        </div>
      </dialog>
    </>
  );
}
