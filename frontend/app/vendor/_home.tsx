// 업체 홈(/vendor) · 실측 일정(/vendor/schedule)이 같이 그려요.
import { ApplicationScreen } from "@/components/pro/home/ApplicationHome";
import { FirstDay } from "@/components/pro/home/FirstDay";
import { Inbox } from "@/components/pro/inbox/Inbox";
import { ProHeader, ProTabBar } from "@/components/pro/Shell";
import { Main } from "@/components/site/Frame";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import {
  getMyApplication, getSetupDone, getVendorSchedule, getVendorVisit, getVisitSummary, listVendorVisits, vendorGate, vendorNow,
  type InboxSort, type InboxTab,
} from "@/lib/api/vendor";

const TABS: InboxTab[] = ["all", "todo", "waiting", "sched", "jobs", "done"];
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
export type Search = { tab?: string | string[]; sort?: string | string[]; sel?: string | string[]; mock?: string | string[]; from?: string | string[]; view?: string | string[]; page?: string | string[] };
const PER_PAGE = 7;

/** 작업함 · 실측 일정(/vendor/schedule)이 같이 써요. sched면 일정 달력 */
export async function renderVendorHome(sp: Search, sched: boolean) {
  const mock = one(sp.mock);
  const me = await vendorGate(sched ? "/vendor/schedule" : "/vendor", mock);
  const app = await getMyApplication(mock);
  if (!app) {
    return (
      <>
        <ProHeader me={me} />
        <Main narrow>
          <EmptyState icon="store" as="h1" title="업체 신청을 찾을 수 없어요" action={<Button href="/login">다시 로그인</Button>}>로그인한 계정을 확인해 주세요.</EmptyState>
        </Main>
      </>
    );
  }
  if (app.status !== "approved") {
    return (
      <>
        <ProHeader me={me} />
        <ApplicationScreen app={app} />
      </>
    );
  }

  const summary = await getVisitSummary(mock);
  const total = summary ? summary.todo + summary.waiting + summary.sched + summary.jobs + summary.done : 0;
  if (summary && total === 0) {
    const done = await getSetupDone(mock);
    return (
      <>
        <ProHeader me={me} />
        <Main narrow><FirstDay done={done} /></Main>
        <ProTabBar />
      </>
    );
  }

  const tab: InboxTab = sched ? "sched" : TABS.find((t) => t === one(sp.tab) && t !== "sched") ?? "todo";
  const sort: InboxSort = one(sp.sort) === "new" ? "new" : "due";
  const [all, schedule] = await Promise.all([
    tab === "sched" ? Promise.resolve({ items: [], next_before: null }) : listVendorVisits(tab, sort),
    tab === "sched" ? getVendorSchedule(vendorNow("sched"), one(sp.from)) : Promise.resolve(null),
  ]);
  // 표는 한 쪽에 PER_PAGE줄씩(?page=). 고른 줄(?sel=)은 그 쪽 안에서만 찾고, 없으면 그 쪽 첫 줄
  const pages = Math.max(1, Math.ceil(all.items.length / PER_PAGE));
  const pageNo = Math.min(pages, Math.max(1, Number(one(sp.page)) || 1));
  const page = { ...all, items: all.items.slice((pageNo - 1) * PER_PAGE, pageNo * PER_PAGE) };
  const pager = { page: pageNo, pages, total: all.items.length, per: PER_PAGE };
  const selKey = one(sp.sel);
  const selRow = page.items.find((r) => (r.deal_id ?? r.id) === selKey) ?? page.items[0] ?? null;
  // 할 일이 비면 '해 두면 좋아요'에 아직 안 한 일(단가 · 업체 정보)만 보여요
  const [sel, setup] = await Promise.all([
    selRow && !selRow.deal_id ? getVendorVisit(selRow.id) : Promise.resolve(null),
    tab === "todo" && all.items.length === 0 ? getSetupDone(mock) : Promise.resolve(null),
  ]);

  return (
    <>
      <ProHeader me={me} />
      <Main>
        <Inbox tab={tab} sort={sort} summary={summary} page={page} selRow={selRow} sel={sel} now={vendorNow(tab === "sched" ? "sched" : "inbox")} schedule={schedule} setup={setup} from={one(sp.from) ?? null} view={one(sp.view) === "list" ? "list" : "month"} pager={pager} />
      </Main>
      <ProTabBar />
    </>
  );
}
