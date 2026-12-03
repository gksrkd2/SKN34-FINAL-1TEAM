// / 홈(C01 로그인 전 · C40 로그인 뒤 · C41 이어 하기 · D10 웹).
// - 견본 숫자는 서버 계산 엔진 값이에요(lib/api/guest.ts, 1시간 둠). 못 받으면 견본 칸을 숨겨요.
// - 로그인한 고객은 맨 위 '진행 중' 띠(누르면 그 일로)와 아래 탭 바가 붙고, '표준견적서 받기'는 이어 하기 / 새 집을 먼저 물어요.
//   로그인 뒤 기기 답 + 진행 중 공사면 /?resume=1로 와서 그 창이 바로 열려요(C41).
import { AppHeader } from "@/components/site/AppHeader";
import { Main } from "@/components/site/Frame";
import { TabBar } from "@/components/site/TabBar";
import { HomeLinks, HowItWorks, ResumeStrip } from "@/components/home/HomeParts";
import { StartCta } from "@/components/home/StartCta";
import { Button } from "@/components/ui/Button";
import { HomeStart } from "@/components/home/HomeStart";
import { getSampleParts } from "@/lib/api/guest";
import type { Ongoing } from "@/lib/guest/api";
import { getRegions, listMyProjects, type ApiProjectItem } from "@/lib/api/project";
import { todaySeoul } from "@/lib/format";
import { projectName, stepName } from "@/lib/guest/info";
import { visitState } from "@/lib/labels";
import { MOCK_V3A } from "@/lib/mock/v3a/mode";
import { MOCK_ONGOING } from "@/lib/mock/v3a/project";
import { getSession } from "@/lib/session";
import s from "@/components/home/home.module.css";

/** 진행 중 공사 하나(가장 최근에 바뀐 것): 누르면 그 공사의 재재 화면으로 가요(#176 흐름) */
function ongoingOf(list: ApiProjectItem[]): (Ongoing & { status: string; href: string }) | null {
  const p = list.find((x) => x.phase !== "done");
  if (!p) return null;
  const mine = p.vendors.find((v) => v.next.who === "customer") ?? p.vendors[0];
  const status = mine ? `${mine.vendor_name} ${visitState(mine.status, "customer").label}` : p.todo?.text ?? stepName(p.current);
  const href = `/projects/${encodeURIComponent(p.id)}/assistant`;
  return { id: p.id, name: projectName(p.emd, p.region, p.trades, p.title), step: stepName(p.current), status, href };
}

export default async function Home({ searchParams }: { searchParams: Promise<{ bye?: string; mock?: string; resume?: string }> }) {
  const { bye, mock, resume } = await searchParams;
  const session = await getSession();
  const member = session?.role === "customer";
  // 개발 예시: /?mock=member로 로그인 뒤 홈(C40 · C41) 모양을 미리 봐요(운영에서는 꺼져요)
  const preview = MOCK_V3A && mock === "member";
  const ongoing = preview ? MOCK_ONGOING : member ? ongoingOf(await listMyProjects().catch(() => [])) : null;

  // 12/2 시안(H01 · H00): 진행 중 공사가 없으면 공사 타일 + '또는 말로' + 견본(공정별 시장 단가) + 3단계
  if (!ongoing) {
    const [regions, sample] = await Promise.all([getRegions().catch(() => []), getSampleParts()]);
    return (
      <>
        <AppHeader />
        <Main>
          {bye ? <p className={s.bye} role="status">탈퇴했어요.</p> : null}
          <HomeStart regions={regions} today={todaySeoul()} sample={sample} />
          <HomeLinks guest={!session && !preview} />
        </Main>
        <TabBar />
      </>
    );
  }

  return (
    <>
      <AppHeader />
      <Main>
        {bye ? <p className={s.bye} role="status">탈퇴했어요.</p> : null}
        <ResumeStrip name={ongoing.name} status={ongoing.status} href={ongoing.href} />
        <div className={s.hero}>
          <section className={`${s.group} ${s.heroText}`} aria-labelledby="hero-t">
            <p className={s.eb}>인테리어가 처음이어도</p>
            <h1 id="hero-t" className={s.h}>말 한 줄이면<br />재재가 끝까지 챙겨요</h1>
            <div className={s.cta}>
              <StartCta ongoing={ongoing} autoOpen={resume === "1"} />
              <p className={s.note}>1분이면 나와요</p>
            </div>
          </section>
          {/* 11/29 점검: 진행 중 공사가 있으면 견본 금액 대신 내 표준견적서로 가는 칸(견본 숫자와 내 금액이 나란히 헷갈려요) */}
          <section className={s.group} aria-labelledby="mine-t">
              <p className={s.eb}>내 표준견적서</p>
              <h2 id="mine-t" className={s.mineT}>{ongoing.name}</h2>
              <p className={s.note}>우리 집 조건으로 계산한 금액이에요. 업체 견적은 실측 뒤에 받아요.</p>
              <Button variant="secondary" href={`${ongoing.href}?open=standard`}>표준견적서 보기</Button>
          </section>
        </div>
        <div className={s.webBlock}><HowItWorks /></div>
        <HomeLinks guest={!session && !preview} />
      </Main>
      <TabBar />
    </>
  );
}
