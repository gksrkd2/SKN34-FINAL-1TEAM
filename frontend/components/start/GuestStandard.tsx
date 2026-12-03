"use client";
// 로그인 전 표준견적서(C57 · D12 · N1 A). 이 기기에 둔 답(mj_guest_v3)을 읽어 서버 계산 엔진에 물어요(POST /guest/standard, 저장 안 함).
// - 줄은 모두 가입 없이 봐요. '업체 보기' · '예상 공정표' · AI 칸 '가입 · 로그인'을 누르면 그 자리에 가입 카드가 떠요(C59 · D13).
// - 웹 ≥1024: 왼쪽 재재 대화(자주 묻는 질문 칩만) · 오른쪽 표준견적서. 폰: 견적서 아래 대화, 머리 'AI에게 묻기' → 아래 시트(C58).
// - 금액은 서버가 다시 센 값이에요. 화면이 보낸 숫자를 믿지 않고, 화면도 더하지 않아요.
import { useCallback, useEffect, useState } from "react";
import { JoinDialog } from "@/components/auth/JoinDialog";
import { Main, PageHead } from "@/components/site/Frame";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Badge } from "@/components/ui/Badge";
import { BigFigure } from "@/components/ui/Money";
import { MarketSheet, MarketTrust } from "@/components/v2/market/MarketQuote";
import { errorText, type Schemas } from "@/lib/backend/client";
import { won } from "@/lib/format";
import { calcGuest } from "@/lib/guest/api";
import { checkDraft, conditionText, toHomeInfo } from "@/lib/guest/info";
import { budgetText, daysCaption, toQuoteLines, type StdView } from "@/lib/guest/standard";
import { tradeLabel } from "@/lib/labels";
import { draftOf, readGuest } from "@/lib/guest/store";
import { GUEST_ASK_EVENT, GuestAskSheet } from "./GuestAside";
import { GuestJaejae } from "./GuestJaejae";
import { StandardSheet, StandardSkeleton } from "./StandardSheet";
import { TradeOrder, TradePartSheets } from "./TradeParts";
import s from "./standard.module.css";

// 표준견적서는 모든 경우 시장 단가예요(2026-11-30 사용자, B안): /guest/standard 응답의 market(공정별 시장 단가 견적 + 합계,
// 가입 뒤 /v2/projects/{id}/market-quotes와 같은 계산)을 보여요. 부분 공사는 집 전체 시장 견적 × 고른 공간 몫이에요.
// market이 없는 응답(옛 응답 · 개발 예시)만 공공 기준 표준견적서(공정별 줄 + 서버 합계)로 보여요.
type MarketParts = Schemas["V2MqPartsOut"];
type Market = { m: MarketParts; partial: boolean; days: string | null; budget: string | null; condition: string };
type State = { kind: "loading" } | { kind: "none" } | { kind: "error"; msg: string } | { kind: "ok"; view: StdView } | { kind: "market"; v: Market };

export function GuestStandard({ mock }: { mock: boolean }) {
  const [st, setSt] = useState<State>({ kind: "loading" });
  const [join, setJoin] = useState(false);
  const [ask, setAsk] = useState(false);
  /** 도배 밖에 고른 공정(공사 순서 띠). 목공은 시장 단가 표준견적서에도 같이 세요(#207) */
  const [extra, setExtra] = useState<("dobae" | "mokgong" | "floor")[]>([]);

  const load = useCallback(async () => {
    const g = readGuest();
    const d = g ? draftOf(g) : null;
    if (!d || Object.keys(checkDraft(d)).length) { setSt({ kind: "none" }); return; }
    setExtra([...(d.dobae ? ["dobae" as const] : []), ...(d.mok && d.mokgong.length ? ["mokgong" as const] : []), ...(d.flo && d.floor ? ["floor" as const] : [])]);
    setSt({ kind: "loading" });
    const info = toHomeInfo(d);
    try {
      const r = await calcGuest(info, mock);
      const budget = budgetText(r.budget_fit, info.budget_won);
      const condition = conditionText({ ...info, grade: info.grade ?? null, area_m2: r.area_m2, area_basis: r.area_basis });
      if (r.market?.parts.length) {
        setSt({ kind: "market", v: { m: r.market, partial: info.scope === "partial" || info.mokgong_scope === "partial", days: r.days, budget, condition } });
        return;
      }
      const parts = r.parts.map((x) => ({ trade: x.trade, lines: toQuoteLines(x.lines, "full"), supply: x.supply, vat: x.vat, total: x.total }));
      setSt({
        kind: "ok",
        view: {
          scope: r.scope, lines: toQuoteLines(r.lines, r.scope), supply: r.supply, vat: r.vat, total: r.total, days: r.days,
          budget, condition,
          parts, sum: r.sum ?? undefined,
        },
      });
    } catch (e) {
      setSt({ kind: "error", msg: errorText(e) });
    }
  }, [mock]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const on = () => setAsk(true);
    window.addEventListener(GUEST_ASK_EVENT, on);
    return () => window.removeEventListener(GUEST_ASK_EVENT, on);
  }, []);

  // 시트 위에 창을 겹치지 않아요: 시트를 닫고 가입 카드를 열어요
  const openJoin = () => { setAsk(false); setJoin(true); };
  const ok = st.kind === "ok" ? st.view : null;
  const shown = ok != null || st.kind === "market";

  return (
    <>
      <Main>
        <PageHead title="표준견적서" crumbs={[{ label: "인테리어 받기", href: "/start" }, { label: "표준견적서" }]} />
        {/* 재재 공사 화면과 같은 모양: 왼쪽 재재 대화 · 오른쪽 표준견적서(웹 ≥1024). 폰은 견적서 먼저, 대화는 아래 */}
        <div className={s.split}>
        <GuestJaejae onJoin={openJoin} ready={shown} />
        <div className={s.sheetCol}>
          {st.kind === "loading" ? <StandardSkeleton /> : null}
          {st.kind === "none" ? (
            <EmptyState icon="doc" title="넣은 답이 없어요" action={<Button href="/start">기본 정보 넣기</Button>}>
              기본 정보를 넣으면 가입 없이 표준견적서가 나와요. 답은 이 기기에 저장돼요.
            </EmptyState>
          ) : null}
          {st.kind === "error" ? (
            <div className={s.alert} role="alert">
              <p>표준견적서를 계산하지 못했어요</p>
              <p>{st.msg}</p>
              <div className={s.alertBtns}>
                <Button onClick={() => void load()}>다시 계산하기</Button>
                <Button variant="secondary" href="/start">기본 정보 보기</Button>
              </div>
            </div>
          ) : null}
          {extra.length > 1 ? <TradeOrder has={extra} /> : null}
          {/* 12/1: 도배를 안 고르면 도배 줄이 없어 공정별 줄만 보여요 */}
          {ok && ok.lines.length ? <StandardSheet view={ok} changeHref="/start" /> : null}
          {ok?.parts?.length ? <TradePartSheets parts={ok.parts} /> : null}
          {st.kind === "market" ? <MarketParts v={st.v} /> : null}
        </div>
        </div>
      </Main>
      {shown ? (
        <BottomBar>
          {ok?.scope === "partial" || (st.kind === "market" && st.v.partial) ? null : <Button variant="secondary" size="lg" onClick={() => setJoin(true)}>예상 공정표</Button>}
          <Button size="lg" onClick={() => setJoin(true)}>업체 보기</Button>
        </BottomBar>
      ) : null}
      <GuestAskSheet open={ask} onClose={() => setAsk(false)} onJoin={openJoin} />
      <JoinDialog open={join} onClose={() => setJoin(false)} />
    </>
  );
}

/** 가입 전에 공정마다 열어 두는 줄 수(12/2 결정 2B: 합계 + 앞 1~2줄, 나머지는 흐리게) */
const GUEST_PEEK = 2;

/** 공정별 시장 단가 표준견적서(가입 뒤 표준견적서 창 공정별 모양과 같아요). 큰 금액은 서버 합계(market.total) 그대로예요 */
function MarketParts({ v }: { v: Market }) {
  const { m } = v;
  const many = m.parts.length > 1;
  const words = m.parts.map((x) => `${tradeLabel(x.trade)} ${won(x.quote.total)}`).join(" + ");
  return (
    <>
      <section className={s.group} aria-label="표준견적서 합계">
        {v.partial ? <Badge tone="wait" className={s.badge}>부분 · 실측 후 확정</Badge> : null}
        <div className={s.totalRow}>
          <BigFigure value={m.total}
            caption={["부가세 포함", many ? `${m.parts.map((x) => tradeLabel(x.trade)).join(" + ")} 합계` : "", daysCaption(v.days)].filter(Boolean).join(" · ")}
            sub={v.budget ?? undefined} />
          <Button variant="text" href="/start" aria-label={`조건 바꾸기 · 지금 조건: ${v.condition}`}>조건 바꾸기</Button>
        </div>
        {many ? <p className={s.sheetSub}>전체 표준견적서 <b className="mj-num">{won(m.total)}</b>은 공종별 금액을 합친 금액이에요({words}).</p> : null}
      </section>
      {v.partial ? <p className={s.info}>부분 공사는 집 전체 시장 견적을 고른 공간 몫으로 어림했어요. 실측 때 다시 재요.</p> : null}
      {m.parts.map((x) => <MarketSheet key={x.trade} q={x.quote} peek={GUEST_PEEK} title={many ? `${tradeLabel(x.trade)} 표준견적서 줄` : "표준견적서 줄"} />)}
      <MarketTrust qs={m.parts.map((x) => x.quote)} />
    </>
  );
}
