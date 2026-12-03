"use client";
// 오른쪽 '내 도배 플랜' 8단계(시연 영상): 단계를 누르면 그 단계의 폼 · 할 일 체크 · 재재가 챙긴 일만 보여요.
// 할 일 체크는 이 기기에만 둬요(서버 체크는 공사 전 준비 체크 · PUT /projects/{id}/checks가 따로 있어요).
import { useEffect, useState, type ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import s from "./flow.module.css";

export const PLAN_STEPS = ["집", "견적", "업체", "실측", "비교", "일정", "공사", "완료"] as const;
const TODO: Record<number, string[]> = {
  0: ["벽지를 손으로 만져 보기(실크 · 합지)", "창문 둘레 · 모서리 곰팡이 보기", "도배할 방 사진 찍어 두기"],
  1: ["표준견적서 줄을 한 번 읽어 보기", "직접 할 일(반셀프) 정하기"],
  2: ["가견적만 보지 말고 후기 · 시공 수도 보기", "전체 업체 목록도 한 번 보기"],
  3: ["실측 날 집에 있을 사람 정하기", "업체에 물어볼 것 적어 두기"],
  4: ["철거 · 폐기물이 견적서에 들어 있는지", "하자 보수 기간 보기"],
  5: ["관리사무소에 공사 신고", "엘리베이터 보양 예약"],
  6: ["가구와 짐을 벽에서 떼어 두기", "추가 금액은 사진과 이유를 먼저 받기"],
  7: ["들뜬 곳 · 이음매 · 모서리 확인", "리뷰 남기기"],
};
/** 목공 플랜 할 일(공정 탭) */
export const MOK_TODO: Record<number, string[]> = {
  0: ["몰딩 · 걸레받이 · 문 상태 사진 찍어 두기", "문이 잘 닫히는지 · 문틀이 벌어졌는지 보기"],
  1: ["목공 표준견적서 줄을 한 번 읽어 보기", "바꿀 곳(몰딩 · 걸레받이 · 문)을 다시 정하기"],
  2: ["가견적만 보지 말고 후기 · 시공 수도 보기", "도배도 하면 목공이 먼저예요. 도배 업체 일정과 같이 보기"],
  3: ["실측 날 집에 있을 사람 정하기", "문 · 몰딩 색과 모양을 업체에 물어보기"],
  4: ["철거 · 폐기물이 견적서에 들어 있는지", "자재 이름과 수량이 적혀 있는지"],
  5: ["관리사무소에 공사 신고(소음 나는 날)", "엘리베이터 보양 예약"],
  6: ["가구와 짐을 벽 · 문에서 떼어 두기", "추가 금액은 사진과 이유를 먼저 받기"],
  7: ["이음새 · 모서리 · 문 여닫힘 확인", "리뷰 남기기"],
};
/** 타일 플랜 할 일(공정 탭). 타일은 도배 전에 해요 */
export const TILE_TODO: Record<number, string[]> = {
  0: ["현관 · 베란다 바닥 · 주방 벽 타일 사진 찍어 두기", "깨지거나 들뜬 타일 · 줄눈 곰팡이 보기"],
  1: ["타일 표준견적서 줄을 한 번 읽어 보기", "기존 타일 철거는 실측 뒤에 정해져요"],
  2: ["가견적만 보지 말고 후기 · 시공 수도 보기", "타일은 도배 전에 해요. 도배 업체 일정과 같이 보기"],
  3: ["실측 날 집에 있을 사람 정하기", "타일 크기 · 색 · 줄눈 색을 업체에 물어보기"],
  4: ["철거 · 폐기물이 견적서에 들어 있는지", "줄눈 · 실리콘 마감이 들어 있는지"],
  5: ["관리사무소에 공사 신고(소음 나는 날)", "엘리베이터 보양 예약"],
  6: ["현관 · 베란다 짐을 옮겨 두기", "추가 금액은 사진과 이유를 먼저 받기"],
  7: ["들뜬 타일 · 줄눈 빠진 곳 · 물 고임 확인", "리뷰 남기기"],
};
/** 마루 플랜 할 일(공정 탭) */
export const FLOOR_TODO: Record<number, string[]> = {
  0: ["지금 바닥 사진 찍어 두기", "들뜨거나 꺼진 곳 · 물 자국 보기"],
  1: ["마루 표준견적서 줄을 한 번 읽어 보기", "기존 바닥 철거 · 바닥 고르기는 실측 뒤에 정해져요"],
  2: ["가견적만 보지 말고 후기 · 시공 수도 보기", "마루는 도배 전에 깔아요. 도배 업체 일정과 같이 보기"],
  3: ["실측 날 집에 있을 사람 정하기", "마루 색 · 두께를 업체에 물어보기"],
  4: ["철거 · 폐기물이 견적서에 들어 있는지", "걸레받이 · 문턱 마감이 들어 있는지"],
  5: ["관리사무소에 공사 신고(소음 나는 날)", "엘리베이터 보양 예약"],
  6: ["가구와 짐을 바닥에서 옮겨 두기", "추가 금액은 사진과 이유를 먼저 받기"],
  7: ["들뜬 곳 · 이음새 · 벽 쪽 틈 확인", "리뷰 남기기"],
};
const KEY = (scope: string) => `mj_plan_todo_${scope}`;
/** 플랜 맨 위 '지금 할 일' 띠(12/2 결정 4-C, #286): 지금 단계에서 할 일 하나 */
export const NOW_TASK: Record<number, [string, string]> = {
  0: ["우리 집 정보 적기", "넓이 · 공종별 질문"],
  1: ["시장견적서 보기", "줄별 내역 · 근거"],
  2: ["업체 고르기", "공정마다 3곳까지 · 정렬 · 필터"],
  3: ["실측 날짜 수락", "업체가 된다고 한 날 중에서"],
  4: ["견적서 확인 · 업체 확정", "확인해야 비교에 들어가요"],
  5: ["공사 날짜 수락", "마루는 다른 공사와 같은 날 안 돼요"],
  6: ["공사 전 할 일", "관리사무소 신고 · 이웃 안내"],
  7: ["리뷰 쓰기", "공사한 업체"],
};

export function Plan({ now, scope, open, render, auto, tab: shown, onTab, extra, title = "내 도배 플랜", todo = TODO }: {
  /** 보드 이름(공정 탭이면 '내 목공 플랜') */
  title?: string;
  /** 칸마다 할 일(없으면 도배 할 일) */
  todo?: Record<number, string[]>;
  /** 지금 단계(0~7, 다 끝나면 8) */
  now: number;
  /** 할 일 체크를 이 기기에 둘 이름(공사 id 또는 guest) */
  scope: string;
  open: boolean;
  /** 단계별 폼 · 정보(없으면 할 일만) */
  render?: (step: number) => ReactNode;
  /** 재재가 챙긴 일(단계별) */
  auto?: Record<number, string[]>;
  /** 보이는 단계를 밖에서 정할 때(대화의 '오른쪽에서 보기' · #196) */
  tab?: number;
  onTab?: (step: number) => void;
  /** 제목 옆 작은 링크(결정 기록 · 서류) */
  extra?: ReactNode;
}) {
  const [own, setOwn] = useState(Math.min(now, 7));
  const tab = shown ?? own;
  const setTab = onTab ?? setOwn;
  const [done, setDone] = useState<Record<string, boolean>>({});
  // 저장된 체크는 그린 뒤에 읽어요(서버 그림과 첫 화면을 같게 · hydration 어긋남 막기)
  useEffect(() => {
    try { setDone(JSON.parse(window.localStorage.getItem(KEY(scope)) ?? "{}")); } catch { /* 이 기기에 없으면 빈 체크 */ }
  }, [scope]);
  const toggle = (k: string) => setDone((d) => {
    const n = { ...d, [k]: !d[k] };
    try { window.localStorage.setItem(KEY(scope), JSON.stringify(n)); } catch { /* 이 기기에 못 두면 이번 화면에서만 */ }
    return n;
  });
  const todos = todo[tab] ?? [];
  const left = todos.filter((t) => !done[`${tab}:${t}`]).length;
  return (
    <aside id="jj-board" className={open ? `${s.plan} ${s.planOpen}` : s.plan} aria-label={title}>
      {NOW_TASK[Math.min(now, 7)] ? <div className={s.nowb} role="status"><small>지금 할 일</small><b>{NOW_TASK[Math.min(now, 7)][0]}</b><span>{NOW_TASK[Math.min(now, 7)][1]}</span></div> : null}
      <h2 className={s.planT}>{title} <Badge tone="mute">{Math.min(now + 1, 8)}/8 단계</Badge>{extra ? <span className={s.planExtra}>{extra}</span> : null}</h2>
      <div className={s.tabs} role="tablist" aria-label="플랜 단계">
        {PLAN_STEPS.map((label, i) => (
          <button key={label} type="button" role="tab" aria-selected={tab === i} className={[s.tab, tab === i ? s.tabOn : "", i < now ? s.tabDone : ""].join(" ")} onClick={() => setTab(i)}>
            <span className={s.dot}>{i < now ? "✓" : i + 1}</span>{label}
          </button>
        ))}
      </div>
      <div className={s.panel} role="tabpanel">
        <h3>{tab + 1}. {PLAN_STEPS[tab]} {tab === now ? <Badge tone="now">지금</Badge> : tab < now ? <Badge tone="ok">끝남</Badge> : null}
          {/* 웹: 단계 동그라미 줄은 숨기고(위 공사 띠와 겹쳐요) 앞뒤 칸으로 옮겨요 */}
          <span className={s.stepNav}>
            <button type="button" disabled={tab === 0} onClick={() => setTab(tab - 1)} aria-label={tab > 0 ? `앞 단계 ${PLAN_STEPS[tab - 1]} 보기` : "앞 단계 없음"}>‹</button>
            <button type="button" disabled={tab === 7} onClick={() => setTab(tab + 1)} aria-label={tab < 7 ? `다음 단계 ${PLAN_STEPS[tab + 1]} 보기` : "다음 단계 없음"}>›</button>
          </span>
        </h3>
        {render ? render(tab) : null}
        {auto?.[tab]?.length ? (
          <>
            <p className={s.eb}>재재가 챙긴 일</p>
            <ul className={s.auto}>{auto[tab].map((t) => <li key={t}>✓ {t}</li>)}</ul>
          </>
        ) : null}
        {todos.length ? (
          <>
            <p className={s.eb}>내가 할 일 {left ? `· ${left}개 남음` : "· 다 했어요"}</p>
            {todos.map((t) => (
              <label key={t} className={s.todo}><input type="checkbox" checked={!!done[`${tab}:${t}`]} onChange={() => toggle(`${tab}:${t}`)} />{t}</label>
            ))}
          </>
        ) : null}
      </div>
    </aside>
  );
}
