// 세로 단계(왼쪽 칸): 지난 단계를 누르면 가운데에 그 단계 기록(?view=n)이, 지금 단계를 누르면 지금 할 일이 열려요.
import Link from "next/link";
import { Icon } from "@/components/ui/Icon";
import s from "./flow.module.css";

export type FlowStep = {
  name: string;
  state: "done" | "now" | "todo" | "off";
  sub: string | null;
  /** 지금 단계 기한(빨강) */
  due?: string | null;
  /** 가운데에 보일 그 단계 기록(값이 없으면 누를 수 없어요) */
  rows: [string, string][];
  /** 누르면 갈 주소(없으면 누를 수 없어요) */
  href?: string | null;
};

export function FlowSteps({ steps, viewing }: { steps: FlowStep[]; /** 가운데에 열려 있는 단계 */ viewing: number }) {
  return (
    <ol className={s.steps} aria-label="진행 단계">
      {steps.map((st, i) => {
        const body = (
          <>
            <span className={`${s.dot} mj-num`} aria-hidden="true">{st.state === "done" ? <Icon name="check" size={12} strokeWidth={3} /> : i + 1}</span>
            <span className={s.stepT}>
              <b>{st.name}{st.state === "done" ? <span className="mj-sr"> · 마쳤어요</span> : null}</b>
              {st.due ? <small className={`${s.stepDue} mj-num`}>{st.due}</small> : st.sub && (st.state === "done" || st.state === "now") ? <small className="mj-num">{st.sub}</small> : null}
            </span>
          </>
        );
        const on = viewing === i;
        return (
          <li key={st.name} className={`${s[st.state]} ${on && st.state !== "now" ? s.picked : ""}`} aria-current={st.state === "now" ? "step" : undefined}>
            {st.href ? (
              <Link href={st.href} className={s.stepBtn} aria-current={on ? "page" : undefined} scroll={false}>{body}</Link>
            ) : <span className={s.stepBtn}>{body}</span>}
          </li>
        );
      })}
    </ol>
  );
}
