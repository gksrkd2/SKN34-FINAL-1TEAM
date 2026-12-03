// 작업함(V03 v_inbox 폰 카드 · D04 d_inbox 웹 표 + 옆 자세히). 9판 N4 C: 상태는 작은 아이콘 + 글자, 색은 아이콘에만.
// 탭: 고객 요청 · 대기 · 실측 일정 · 확정 공사 · 끝난 일(+ 웹 '전체'). 일정 탭은 반나절 목록(V08, Schedule)이에요.
// 웹 표의 줄을 누르면 ?sel=로 오른쪽 자세히가 바뀌어요(서버가 다시 그려요). 폰은 카드의 단추로 요청 화면에 가요.
import Link from "next/link";
import type { ReactNode } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Icon, type IconName } from "@/components/ui/Icon";
import { Menu } from "@/components/ui/Menu";
import { StateTag } from "@/components/ui/StateTag";
import type { InboxRowV3, InboxSort, InboxTab, VendorInboxPage, VendorInboxSummary, VendorSchedule, VendorVisitV3 } from "@/lib/api/vendor";
import { dateShort, listStamp, rangeText, timeSeoul, won } from "@/lib/format";
import { gradeLabel } from "@/lib/labels";
import { VisitPhotos } from "../visit/facts";
import { Schedule } from "./Schedule";
import * as R from "./rows";
import s from "./inbox.module.css";

const TABS: { key: InboxTab; text: string }[] = [
  { key: "all", text: "전체" },
  { key: "todo", text: "고객 요청" },
  { key: "waiting", text: "대기" },
  { key: "sched", text: "실측 일정" },
  { key: "jobs", text: "확정 공사" },
  { key: "done", text: "끝난 일" },
];
/** 밑줄 탭(시안 11-30): 고객 요청 · 대기 · 확정 공사. 실측 일정은 머리 메뉴(/vendor/schedule) */
const MAIN_TABS: { key: InboxTab; text: string }[] = [
  { key: "todo", text: "고객 요청" },
  { key: "waiting", text: "대기" },
  { key: "jobs", text: "확정 공사" },
];
const EMPTY: Record<InboxTab, { t: string; d: string }> = {
  all: { t: "받은 일이 아직 없어요", d: "고객이 실측을 요청하면 여기에 쌓여요." },
  todo: { t: "지금 답할 고객 요청이 없어요", d: "새 실측 요청이 오면 알림으로 알려 드려요." },
  waiting: { t: "대기 중인 요청이 없어요", d: "기간이나 견적서를 보낸 요청이 고객 답을 기다리는 동안 여기에 모여요." },
  sched: { t: "확정된 실측이 없어요", d: "" },
  jobs: { t: "확정된 공사가 없어요", d: "고객이 실측 견적서를 확정하면 여기에 생겨요." },
  done: { t: "끝난 일이 없어요", d: "" },
};
const SORT_TEXT: Record<InboxSort, string> = { due: "기한 가까운 순", new: "받은 순" };
/** '강서구 화곡동 · 공급 59.9㎡' → ['강서구 화곡동', '공급 59.9㎡'] (글 모양만 나눠요) */
const splitTitle = (t: string): [string, string] => {
  const i = t.lastIndexOf(" · ");
  return i < 0 ? [t, ""] : [t.slice(0, i), t.slice(i + 3)];
};

export type InboxPager = { page: number; pages: number; total: number; per: number };

function qs(p: { tab?: string; sort?: string; sel?: string; from?: string; view?: string; page?: string }) {
  const q = new URLSearchParams();
  const sched = p.tab === "sched";
  for (const [k, v] of Object.entries(p)) if (v && !(sched && k === "tab")) q.set(k, v);
  const t = q.toString();
  return `${sched ? "/vendor/schedule" : "/vendor"}${t ? `?${t}` : ""}`;
}

/** 빈 작업함에서 미리 해 둘 일(시안 '기다리는 동안 해 두면 좋아요'). 마친 일은 빼요 */
export type InboxSetup = { prices: boolean; profile: boolean };

export function Inbox({ tab, sort, summary, page, selRow, sel, now, schedule, setup, from = null, view = "month", pager }: {
  tab: InboxTab;
  /** 기본은 기한 가까운 순(D04) */
  sort: InboxSort;
  summary: VendorInboxSummary | null;
  page: VendorInboxPage;
  /** 웹 옆 자세히로 연 줄(없으면 첫 줄) */
  selRow: InboxRowV3 | null;
  sel: VendorVisitV3 | null;
  now: string;
  schedule: VendorSchedule | null;
  /** 할 일이 비었을 때만 넘겨요 */
  setup?: InboxSetup | null;
  /** 일정 탭: 달력 시작 날(?from=) · 월간 | 목록(?view=) */
  from?: string | null;
  view?: "month" | "list";
  /** 표 쪽 나누기(없으면 한 쪽) */
  pager?: InboxPager;
}) {
  const n = summary ? { all: summary.todo + summary.waiting + summary.sched + summary.jobs + summary.done, todo: summary.todo, waiting: summary.waiting, sched: summary.sched, jobs: summary.jobs, done: summary.done } : null;
  const sortQ = sort === "due" ? undefined : sort;
  const hrefOf = (k: InboxTab) => qs({ tab: k === "todo" ? undefined : k, sort: sortQ });
  const rows = page.items;
  const tabQ = tab === "todo" ? undefined : tab;
  const pg = pager ?? { page: 1, pages: 1, total: rows.length, per: rows.length || 1 };
  const pageHref = (p: number) => qs({ tab: tabQ, sort: sortQ, page: p > 1 ? String(p) : undefined });
  const pagerEl = pg.total > 0 ? <Pager pg={pg} href={pageHref} /> : null;

  return (
    <div className={s.wrap}>
      <div className={s.pageHead}>
        <div className={s.pageTx}>
          <h1 className={s.pageT}>{tab === "sched" ? "실측 일정" : "업체 업무 관리"}</h1>
        </div>
        {tab === "sched" ? <Button href="/vendor/open-days" icon="plus">일정 등록</Button> : null}
      </div>
      {tab === "sched" ? null : (
        <div className={s.tabBar}>
          <nav className={s.uTabs} aria-label="작업함 탭">
            {MAIN_TABS.map((x) => (
              <Link key={x.key} href={hrefOf(x.key)} className={s.uTab} aria-current={tab === x.key ? "page" : undefined} scroll={false}>
                {x.text} <span className="mj-num">{n ? n[x.key] : "—"}</span>
              </Link>
            ))}
          </nav>
          <div className={s.more}>
            {(["done", "all"] as InboxTab[]).map((k) => (
              <Link key={k} href={hrefOf(k)} className={`${s.moreA} ${k === "all" ? s.webOnlyA : ""}`} aria-current={tab === k ? "page" : undefined} scroll={false}>
                {k === "done" ? "끝난 일" : "전체"} <span className="mj-num">{n?.[k] ?? 0}</span>
              </Link>
            ))}
            <div className={s.sort}>
              <Menu
                label="줄 순서"
                text={SORT_TEXT[sort]}
                items={(["due", "new"] as InboxSort[]).map((k) => ({ label: SORT_TEXT[k], href: qs({ tab: tab === "todo" ? undefined : tab, sort: k === "due" ? undefined : k }) }))}
              />
            </div>
          </div>
        </div>
      )}

      {tab === "sched" ? (
        <Schedule
          data={schedule}
          now={now}
          view={view}
          hrefFor={(p) => qs({ tab: "sched", from: p.from === undefined ? from ?? undefined : p.from ?? undefined, view: (p.view ?? view) === "list" ? "list" : undefined })}
          more={(["done", "all"] as InboxTab[]).map((k) => ({ label: k === "done" ? "끝난 일" : "전체", n: n?.[k] ?? 0, href: hrefOf(k) }))}
        />
      ) : rows.length === 0 ? (
        <div className={s.emptyBox}>
          <EmptyState icon="box" title={EMPTY[tab].t}>{EMPTY[tab].d || null}</EmptyState>
          {tab === "todo" ? <Prep setup={setup ?? null} sched={n?.sched ?? 0} /> : null}
        </div>
      ) : (
        <>
          {/* 폰 · 태블릿: 카드(V03) */}
          <ul className={s.cards} aria-label={`${TABS.find((t) => t.key === tab)?.text ?? ""} 목록`}>
            {rows.map((r) => <Card key={r.id + (r.deal_id ?? "")} r={r} now={now} />)}
          </ul>
          <div className={s.cardsPager}>{pagerEl}</div>
          {/* 웹: 표 + 옆 자세히(D04) */}
          <div className={s.desk}>
            <div className={s.tableBox}>
              <table className={s.table}>
                <caption className="mj-sr">받은 요청 · 공사. 줄을 고르면 오른쪽에 자세히가 열려요</caption>
                <colgroup><col className={s.cWhen} /><col /><col className={s.cState} /><col className={s.cNext} /><col className={s.cDue} /></colgroup>
                <thead><tr><th scope="col">받은 때</th><th scope="col">집</th><th scope="col">상태</th><th scope="col">다음 할 일</th><th scope="col">기한</th></tr></thead>
                <tbody>
                  {rows.map((r) => {
                    const on = selRow ? selRow.id === r.id && selRow.deal_id === r.deal_id : false;
                    const [place, area] = splitTitle(R.rowTitle(r));
                    const [md, hm] = listStamp(r.received_at).split(" ");
                    const tone = R.rowTone(r);
                    return (
                      <tr key={r.id + (r.deal_id ?? "")} className={on ? s.sel : undefined}>
                        <td className={`${s.when} mj-num`}><span>{md}</span><small>{hm}</small></td>
                        <td className={s.home}>
                          <Link href={qs({ tab: tabQ, sort: sortQ, page: pg.page > 1 ? String(pg.page) : undefined, sel: r.deal_id ?? r.id })} aria-current={on ? "true" : undefined} scroll={false}>
                            <b>{place}</b>
                            {area ? <small className="mj-num">{area}</small> : null}
                          </Link>
                        </td>
                        <td>
                          <span className={`${s.pill} ${s[`p_${tone}`]}`}>{R.rowLabel(r)}</span>
                          {R.isHold(r) ? <small className={s.holdT}>잡아 둠</small> : null}
                        </td>
                        <td className={`${s.next} ${tone === "todo" ? s.nextTodo : ""}`} title={r.next?.label ?? undefined}>{r.next?.label ?? "—"}</td>
                        <td className={`mj-num ${r.next?.overdue ? s.late : ""}`}>{R.rowDue(r)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {pagerEl}
            </div>
            {selRow ? <Side r={selRow} v={sel} /> : null}
          </div>
        </>
      )}

    </div>
  );
}

function Card({ r, now }: { r: InboxRowV3; now: string }) {
  const tone = R.rowTone(r);
  const act = R.rowAction(r);
  const late = !!r.next?.overdue;
  // 단추 이름과 같은 '다음 할 일'은 되풀이하지 않고 기한만 보여요
  const sameAsButton = !!act && r.next?.label === act.label;
  const next = sameAsButton ? R.rowDueText(r, now) : R.rowNext(r, now);
  return (
    <li className={`${s.card} ${late ? s.cardLate : tone === "todo" ? s.cardTodo : ""}`}>
      <div className={s.ch}>
        <StateTag tone={tone}>{R.rowLabel(r)}</StateTag>
        {R.isHold(r) ? <Badge tone="mute">잡아 둠</Badge> : null}
        <span className={`${s.time} mj-num`}>{listStamp(r.received_at)}</span>
      </div>
      <h3 className={s.ct}><Link href={R.rowHref(r)}>{R.rowTitle(r)}<span className="mj-sr"> · {R.rowLabel(r)}{R.isHold(r) ? " · 잡아 둠" : ""}</span></Link></h3>
      {(R.isJob(r) || r.status === "expired") && R.rowHome(r) ? <p className={`${s.cs} mj-num`}>{R.rowHome(r)}</p> : null}
      {R.rowFacts(r) ? <p className={`${s.cf} mj-num`}>{R.rowFacts(r)}</p> : null}
      {next ? <p className={`${s.cn} ${late && act ? s.cnLate : ""} mj-num`}><b>{sameAsButton ? "기한" : "다음 할 일"}</b>{next}</p> : null}
      {act ? <Button block variant={act.variant} href={act.href}>{act.label}</Button> : null}
    </li>
  );
}

/** 할 일이 비었을 때: 기다리는 동안 해 두면 좋은 일(시안). 단가 · 업체 정보는 마친 뒤에는 빼요 */
function Prep({ setup, sched }: { setup: InboxSetup | null; sched: number }) {
  const items: { href: string; icon: IconName; t: string; d: string }[] = [];
  if (sched > 0) items.push({ href: qs({ tab: "sched" }), icon: "clock", t: `잡힌 실측 ${sched}건 보기`, d: "다가오는 실측 날을 미리 확인해요" });
  items.push({ href: "/vendor/open-days", icon: "calendar", t: "영업일 열어 두기", d: "고객은 열어 둔 요일 · 날에만 실측을 고를 수 있어요" });
  if (setup && !setup.prices) items.push({ href: "/vendor/prices/dobae", icon: "doc", t: "도배 단가 확인하기", d: "확인한 단가로만 고객에게 가견적이 보여요" });
  if (setup && !setup.profile) items.push({ href: "/vendor/profile?tab=basic", icon: "store", t: "업체 정보 · 시공 사례 채우기", d: "고객이 업체를 고를 때 봐요" });
  return (
    <section className={s.prep} aria-labelledby="prep-t">
      <h3 id="prep-t" className={s.prepT}>기다리는 동안 해 두면 좋아요</h3>
      <ul className={s.prepL}>
        {items.map((x) => (
          <li key={x.href}>
            <Link href={x.href} className={s.prepA}>
              <span className={s.prepIc} aria-hidden="true"><Icon name={x.icon} size={20} /></span>
              <span className={s.prepTx}><b>{x.t}</b><span>{x.d}</span></span>
              <Icon name="chevron-right" size={18} className={s.prepCh} />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** 표 아래 쪽 나누기: '1–7 / 10건' + 쪽 단추 + 다음 */
function Pager({ pg, href }: { pg: InboxPager; href: (p: number) => string }) {
  const a = (pg.page - 1) * pg.per + 1;
  const b = Math.min(pg.total, pg.page * pg.per);
  return (
    <div className={s.pager}>
      <span className={`${s.pagerT} mj-num`}>{a}–{b} / {pg.total}건</span>
      {pg.pages > 1 ? (
        <nav className={s.pagerN} aria-label="쪽">
          {Array.from({ length: pg.pages }, (_, i) => i + 1).map((p) => (
            <Link key={p} href={href(p)} className={`${s.pgBtn} mj-num`} aria-current={p === pg.page ? "page" : undefined} scroll={false}>{p}</Link>
          ))}
          {pg.page < pg.pages ? (
            <Link href={href(pg.page + 1)} className={s.pgBtn} aria-label="다음 쪽" scroll={false}><Icon name="chevron-right" size={16} /></Link>
          ) : null}
        </nav>
      ) : null}
    </div>
  );
}

/** 옆 자세히의 한 칸: 작은 이름 위 · 값 아래 */
function Fact({ label, children, big, side }: { label: string; children: ReactNode; big?: boolean; side?: string | null }) {
  return (
    <div className={s.fact}>
      <span className={s.factL}>{label}</span>
      <span className={s.factV}>
        <b className={`${big ? s.factBig : ""} mj-num`}>{children}</b>
        {side ? <small>{side}</small> : null}
      </span>
    </div>
  );
}

/** 웹 옆 자세히(D04 k-aside): '선택한 업무' — 상태 · 집 · 희망 · 가견적 · 받은 때 · 기한 · 사진 + 다음 단추 */
function Side({ r, v }: { r: InboxRowV3; v: VendorVisitV3 | null }) {
  const act = R.rowAction(r);
  const due = r.next?.due_at;
  const tone = R.rowTone(r);
  const [place, area] = splitTitle(R.rowTitle(r));
  return (
    <aside className={s.aside} aria-label="선택한 업무">
      <span className={s.asideL}>선택한 업무</span>
      <div className={s.ah}>
        <span className={`${s.pill} ${s[`p_${tone}`]}`}>{R.rowLabel(r)}</span>
        {R.isHold(r) ? <small className={s.holdT}>잡아 둠</small> : null}
      </div>
      <div>
        <h2 className={s.at}>{place}</h2>
        {area ? <p className={`${s.aSub} mj-num`}>{area}</p> : null}
      </div>
      <div className={s.facts}>
        {R.isJob(r) && R.jobDays(r) ? <Fact label="공사 날짜">{R.jobDays(r)}</Fact> : null}
        {!R.isJob(r) && r.wish_start && r.wish_end ? <Fact label="희망 기간">{rangeText(r.wish_start, r.wish_end, { weekday: true })}</Fact> : null}
        {!R.isJob(r) && r.work_wish_on ? <Fact label="공사 시작 희망">{dateShort(r.work_wish_on)}</Fact> : null}
        {!R.isJob(r) && r.budget_won != null ? <Fact label="예산" side="고객이 넣었어요">{won(r.budget_won)}</Fact> : null}
        <Fact label="받은 때">{`${dateShort(r.received_at)} ${timeSeoul(r.received_at)}`}</Fact>
        {due ? <Fact label={r.status === "requested" ? "답 기한" : "기한"}>{`${dateShort(due)} ${timeSeoul(due)}`}</Fact> : null}
      </div>
      {v ? <VisitPhotos v={v} /> : null}
      <div className={s.money}>
        {R.isJob(r) && r.deal_total != null ? <Fact label="확정 금액" big side="부가세 포함">{won(r.deal_total)}</Fact> : null}
        {!R.isJob(r) && r.estimate_total != null ? <Fact label="가견적" big side={gradeLabel(r.grade)}>{won(r.estimate_total)}</Fact> : null}
      </div>
      {r.status === "requested" ? (
        <div className={s.acts}>
          <Button variant="secondary" href={`${R.rowHref(r)}?decline=1`}>못 받아요</Button>
          <Button href={R.rowHref(r)}>기간 답하기</Button>
        </div>
      ) : act ? (
        <div className={s.acts}><Button variant={act.variant} href={act.href}>{act.label}</Button></div>
      ) : null}
    </aside>
  );
}
