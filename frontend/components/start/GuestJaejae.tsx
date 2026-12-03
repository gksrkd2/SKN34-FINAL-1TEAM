"use client";
// 로그인 전 표준견적서 왼쪽 재재 대화(재재 공사 화면과 같은 말풍선 모양). 입력 칸 · 예시 질문 없이 가입 단추만.
// 가입하면 같은 답으로 공사가 만들어지고 재재 화면에서 이어 물어요.
import { Jaejae } from "@/components/secretary/Jaejae";
import { Button } from "@/components/ui/Button";
import f from "@/components/secretary/flow.module.css";
import s from "./standard.module.css";

export function GuestJaejae({ onJoin, ready }: { onJoin: () => void; ready: boolean }) {
  return (
    <section className={s.chat} aria-label="재재와 대화">
      <div className={f.msgs} role="log" aria-live="polite">
        <div className={f.bot}><div className={f.face}><Jaejae mouth="smile" /></div><div className={f.bubble}>
          <p>{ready ? "표준견적서가 나왔어요. 오른쪽에서 합계와 공정마다 앞 줄 2개를 볼 수 있어요. 가입하면 줄마다 다 보여요." : "넣은 기본 정보로 표준견적서를 계산하고 있어요."}</p>
          <p>표준견적서는 믿집이 계산한 <b>참고 금액</b>이에요. 업체 견적이 아니에요.</p>
        </div></div>
        <div className={f.bot}><div className={f.face}><Jaejae mouth="open" /></div><div className={f.bubble}>
          <p><b>가입하면 업체 가견적을 받아 볼 수 있어요.</b></p>
          <p>넣은 답 그대로 내 공사가 만들어지고, 업체 고르기 · 실측 날짜 잡기를 저와 같이 해요.</p>
        </div></div>
      </div>
      <div className={s.chatJoin}><Button size="lg" block onClick={onJoin}>가입하고 재재와 이어 하기</Button></div>
    </section>
  );
}
