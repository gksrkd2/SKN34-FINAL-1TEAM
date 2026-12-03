// 요청 한 건 페이지의 [가운데 지금 할 일 | 오른쪽 확인 칸](시안 11-30). 가운데 머리: (지금은 … 띠) · STEP n · 단계 이름 · (완료) · (오른쪽 끝 도구)
import type { ReactNode } from "react";
import s from "./flow.module.css";

export function FlowCols({ step, title, extra, right, rightLabel = "확인", top, badge, children }: {
  step: number;
  title: string;
  /** 가운데 머리 오른쪽(범례 · 쓰는 방법 · 상태 배지) */
  extra?: ReactNode;
  right?: ReactNode;
  rightLabel?: string;
  /** 지난 단계 보기: 맨 위 '지금은 … · 지금 단계로' 띠 */
  top?: ReactNode;
  /** 제목 옆 작은 배지(완료) */
  badge?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={`${s.cols} ${right ? "" : s.one}`}>
      <section className={s.center} aria-labelledby="stage-t">
        {top}
        <div className={s.stageHead}>
          <span className={`${s.stepNo} mj-num`}>STEP {step}</span>
          <h2 id="stage-t" className={s.stageT}>{title}</h2>
          {badge}
          {extra ? <div className={s.stageX}>{extra}</div> : null}
        </div>
        {children}
      </section>
      {right ? <aside className={s.right} aria-label={rightLabel}>{right}</aside> : null}
    </div>
  );
}
