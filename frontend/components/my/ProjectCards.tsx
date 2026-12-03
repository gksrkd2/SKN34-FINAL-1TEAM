// 내 공사 카드(C42 폰 · D09 웹 2열): 공사 이름 · 작은 줄 · 6단계 · 지금 할 일 · 업체 줄(상태 칩 · 다음 할 일 · 기한).
// 단계 · 할 일 · 기한 · 금액은 API 값 그대로예요. 업체 줄은 실측 일정 상태판 값을 읽어요(없으면 업체 이름 · 상태만).
import Link from "next/link";
import type { ApiMyProject } from "@/lib/api/schedule";
import type { BoardRow } from "@/lib/api/visit";
import { dateSeoul, dateShort, dueText, won } from "@/lib/format";
import { gradeLabel, sizeLabel, TRADE_ORDER, tradeLabel, visitState } from "@/lib/labels";
import { stepIndex } from "@/lib/guest/info";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { StateTag } from "@/components/ui/StateTag";
import { Steps } from "@/components/ui/Steps";
import { Group, Row, Rows, Small } from "@/components/project/Kit";
import { boardState, slotText, windowText } from "@/components/visit/text";
import { myVendorRows, withTrade } from "@/components/secretary/boardLink";
import s from "./cards.module.css";

export type MyCard = { p: ApiMyProject; name: string; rows: BoardRow[] | null };

/** 이 사이트 안 경로만 단추로 이어요(할 일 link는 API 값) */
const inSite = (v: string) => v.startsWith("/") && !v.startsWith("//") && !v.startsWith("/\\");

/** 고객 차례 업체 줄의 큰 단추 말(상태 → 할 일) */
const TURN_WORD: Record<string, string> = { offered: "실측 날짜 고르기", proposed: "제안한 날 고르기", booked: "실측 받았는지 알려 주기", quoted: "견적서 보고 확정하기" };

/** 업체 줄 아래 작은 글: 기간 · 고른 날 · 제안한 날 · 실측 날 · 견적서 금액 + 기한 */
function rowSub(r: BoardRow): string | undefined {
  const due = r.next.due_at ? dueText(r.next.due_at) : null;
  switch (r.status) {
    case "requested": return due ? `업체 답 ${due}` : undefined;
    case "offered": return [r.window ? windowText(r.window) : null, due ? `${due} 골라요` : null].filter(Boolean).join(" · ") || undefined;
    case "picked": return [r.booked ? `${slotText(r.booked)} 보냄` : null, due ? `업체 답 ${due}` : null].filter(Boolean).join(" · ") || undefined;
    case "proposed": return [r.proposal ? r.proposal.slots.map((x) => slotText(x)).join(" · ") : null, due ? `${due} 골라요` : null].filter(Boolean).join(" · ") || undefined;
    case "booked": return r.booked ? `실측 ${slotText(r.booked, true)}` : undefined;
    case "visited": return due ? `실측 견적서 ${due}` : undefined;
    case "quoted": return r.quote ? `실측 견적서 ${won(r.quote.total)}` : undefined;
    case "chosen": return r.quote ? `확정 · ${won(r.quote.total)}` : undefined;
    default: return undefined;
  }
}

function VendorRows({ c, base }: { c: MyCard; base: string }) {
  // 담은 업체마다 한 줄: 상태판 줄이 있으면 그 상태, 없으면 업체 상태. 링크는 그 업체 공정 탭으로(#234 리뷰)
  return (
    <Rows label="담은 업체">
      {myVendorRows(base, c.p.vendors, c.rows).map(({ vendor: v, row: r, href }) => {
        const st = r ? boardState(r) : visitState(v.status, "customer");
        const sub = r ? rowSub(r) : v.next.due_at ? dueText(v.next.due_at) : undefined;
        return <Row key={v.visit_id} list label={r?.vendor_name ?? v.vendor_name} sub={sub} value={<StateTag tone={st.tone}>{st.label}</StateTag>} href={href} />;
      })}
    </Rows>
  );
}

function Card({ c }: { c: MyCard }) {
  const { p } = c;
  const base = `/projects/${encodeURIComponent(p.id)}`;
  // 서버 단계 번호는 1부터, 칸은 0부터(#203). 공정이 둘 이상이면 공정마다 한 줄(목공 → 타일 → 마루 → 도배 순)
  const at = (t: string) => (TRADE_ORDER as readonly string[]).indexOf(t);
  const tracks = [...p.trade_steps].sort((a, b) => at(a.trade) - at(b.trade));
  const small = [sizeLabel(p.size), p.trades.includes("dobae") ? gradeLabel(p.grades.dobae) : null, `마지막 소식 ${dateShort(dateSeoul(p.updated_at))}`].filter(Boolean).join(" · ");
  const todo = p.todo && p.todo.text ? p.todo : null;
  const todoHref = todo && inSite(todo.link) ? withTrade(todo.link, todo.trade) : null;
  const picked = p.vendors.length > 0;
  // 11/29 점검: 고객 차례인 업체 줄이 있으면 큰 단추는 그 일 하나(할 일 줄 단추와 둘이 겹치지 않게)
  const turn = picked ? myVendorRows(base, p.vendors, c.rows).find(({ vendor: v }) => v.next.who === "customer") : undefined;
  const turnLabel = turn ? `${turn.row?.vendor_name ?? turn.vendor.vendor_name} ${TURN_WORD[turn.row?.status ?? turn.vendor.status] ?? "확인하기"}` : null;
  return (
    <li>
      <Group as="article" className={s.card}>
        <div className={s.head}>
          <h2 className={s.title}><Link className={s.name} href={`${base}/assistant`}>{c.name}<Icon name="chevron-right" size={18} /></Link></h2>
          <Small>{small}</Small>
        </div>
        {tracks.length > 1
          ? tracks.map((t) => (
              <div key={t.trade} className={s.track}>
                <span className={s.trackName}>{tradeLabel(t.trade)}</span>
                <Steps current={stepIndex(t.current)} label={`${tradeLabel(t.trade)} 단계`} />
              </div>
            ))
          : <Steps current={stepIndex(p.current)} />}
        {picked ? (
          <>
            {todo ? (
              <div className={s.todo}>
                <p className={s.todoText}>{todo.text}</p>
                {turn && turnLabel ? <div className={s.todoBtn}><Button size="sm" href={turn.href}>{turnLabel}</Button></div>
                  : todo.action && todoHref ? <div className={s.todoBtn}><Button size="sm" href={todoHref}>{todo.action}</Button></div> : null}
              </div>
            ) : null}
            <VendorRows c={c} base={base} />
          </>
        ) : (
          <div className={s.todo}>
            <p className={s.todoText}>{todo?.text || "업체를 담을 차례예요"}</p>
            <div className={s.todoBtn}><Button variant="text" arrow href={todoHref ?? withTrade(`${base}/vendors`, todo?.trade)}>{todo?.action || "업체 보기"}</Button></div>
          </div>
        )}
      </Group>
    </li>
  );
}

export function ProjectCards({ items }: { items: MyCard[] }) {
  return (
    <ul className={s.grid} aria-label="내 공사 목록">
      {items.map((c) => <Card key={c.p.id} c={c} />)}
    </ul>
  );
}
