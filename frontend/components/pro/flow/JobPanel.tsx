// 공사 단계(요청 한 건 페이지 7단계, 시안 11-30): 가운데 = 공사 날짜 · 인원 · 금액 + '지금 할 일' 띠 + 진행 사진 · 추가 금액 · 고객 준비,
// 오른쪽 = 기록. 값은 모두 API(JobV3 · 기록) 그대로예요. 추가 금액 · 공사 끝은 ?step=extra · ?step=done으로 같은 페이지 안에서 열려요.
import { Badge, type BadgeTone } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import type { JobV3, VendorJobLog } from "@/lib/api/vendor";
import { dateSeoul, dateShort, listStamp, won } from "@/lib/format";
import { daysText } from "../jobs/days";
import { ProgressBox } from "../jobs/ProgressBox";
import { enc } from "../send";
import { logText } from "../text";
import { FlowCols } from "./FlowCols";
import s from "./job.module.css";

const ANSWER: Record<string, string> = { pending: "고객 답 기다림", approved: "승인", rejected: "거절", asked: "채팅으로 물어봐요" };

function jobState(j: JobV3): { tone: BadgeTone; label: string } {
  if (j.status === "done" || j.status === "closed") return { tone: "mute", label: "공사 끝" };
  if (j.status === "fixing") return { tone: "now", label: "남은 일 하기" };
  if (j.done_posted_at || j.work_done_on) return { tone: "wait", label: "고객 확인 기다림" };
  if (j.dates_state === "proposed" || j.dates_state === "change_proposed") return { tone: "wait", label: "날짜 수락 기다림" };
  if (j.dates_state === "scheduled") return { tone: "ok", label: "공사 중" };
  return { tone: "now", label: "공사 날짜 올리기" };
}

export function JobPanel({ job, log, now, base }: { job: JobV3; log: VendorJobLog; now: string; base: string }) {
  const st = jobState(job);
  const days = [...(job.work_days.length ? job.work_days : job.proposal?.days ?? [])].sort();
  const crew = job.accepted_crew ?? job.proposal?.crew ?? null;
  const items = job.extras.items.filter((x) => !x.superseded);
  const working = job.status === "fixing" || (job.dates_state === "scheduled" && !job.done_posted_at && !job.work_done_on && job.status !== "done");
  const canProgress = (job.status === "scheduled" || job.status === "fixing") && !!job.start_date && dateSeoul(now) >= job.start_date && !(job.status === "scheduled" && job.done_posted_at);
  const posted = job.status !== "fixing" && !!(job.done_posted_at || job.work_done_on);
  const ended = job.status === "done" || job.status === "closed";
  const chat = job.thread_id ? `/chat/${enc(job.thread_id)}` : null;
  const checks = job.checks ?? [];
  const range = days.length ? (days.length > 1 ? `${dateShort(days[0])} – ${dateShort(days[days.length - 1])}` : dateShort(days[0])) : "—";

  // 지금 할 일 띠: 상태마다 제목 · 한 줄 · 단추
  const todo = ended
    ? { t: "공사가 끝났어요", d: job.work_done_on ? `${dateShort(job.work_done_on)}에 끝냄` : null, acts: null }
    : posted
      ? { t: "고객이 공사 끝을 확인하면 끝나요", d: job.auto_done_at ? `확인이 없으면 ${dateShort(job.auto_done_at)}에 저절로 끝나요` : null, acts: null }
      : working
        ? {
            t: job.status === "fixing" ? "남은 일을 마치고 다시 알려요" : `공사 중${job.day_no ? ` · ${job.day_no}일째` : ""}`,
            d: job.status === "fixing" ? job.fixing_note ?? null : !job.can_finish && days.length ? `공사 끝은 ${dateShort(days[days.length - 1])}부터 알릴 수 있어요` : null,
            acts: (
              <>
                <Button size="md" variant="secondary" href={`${base}?step=extra`}>추가 금액 올리기</Button>
                <Button size="md" href={`${base}?step=done`} disabled={!job.can_finish}>공사 끝 알리기</Button>
              </>
            ),
          }
        : { t: "고객이 날짜를 수락하면 공사가 확정돼요", d: job.proposal?.days?.length ? `${daysText(job.proposal.days, true)} 제안함` : null, acts: chat ? <Button size="md" href={chat}>채팅 열기</Button> : null };

  return (
    <FlowCols
      step={7}
      title="공사"
      extra={<Badge tone={st.tone}>{st.label}</Badge>}
      rightLabel="기록"
      right={
        <>
          <h3 className={s.rightT}>기록</h3>
          <ol className={s.timeline}>
            {log.length ? [...log].reverse().map((l, i) => (
              <li key={`${l.at}-${i}`} className={i === 0 ? s.latest : undefined}>
                <small className="mj-num">{listStamp(l.at)}</small>
                <span>{logText(l.code)}</span>
              </li>
            )) : <li><span>—</span></li>}
          </ol>
        </>
      }
    >
      <section className={s.dateCard} aria-label="공사 날짜">
        <span className={s.lab}>공사 날짜</span>
        <b className={`${s.range} mj-num`}>{range}</b>
        <div className={s.stats}>
          <div><span>공사 기간 · 인원</span><b className="mj-num">{[job.quote.days ? `${job.quote.days}일` : null, crew ? `${crew}명` : null].filter(Boolean).join(" · ") || "—"}</b></div>
          <div><span>견적서</span><b className="mj-num">{won(job.quote.total)}</b></div>
          <div><span>추가 금액 승인</span><b className="mj-num">{job.extras.ok.total ? won(job.extras.ok.total) : "없음"}</b></div>
        </div>
        {chat ? <p className={s.note}>동 · 호수 · 연락처는 <a href={chat}>채팅에서</a></p> : null}
      </section>

      <section className={s.todo} aria-label="지금 할 일">
        <div className={s.todoTx}>
          <span>지금 할 일</span>
          <b>{todo.t}</b>
          {todo.d ? <small className="mj-num">{todo.d}</small> : null}
        </div>
        {todo.acts ? <div className={s.todoActs}>{todo.acts}</div> : null}
      </section>

      {items.length ? (
        <section className={s.card} aria-label="추가 금액">
          <h3 className={s.cardT}>추가 금액</h3>
          <ul className={s.list}>
            {items.map((x) => <li key={x.id}><span>{x.title}<small>{ANSWER[x.answer] ?? "고객 답 기다림"} · {dateShort(x.created_at)}</small></span><b className="mj-num">{won(x.total)}</b></li>)}
          </ul>
        </section>
      ) : null}

      {canProgress || (job.progress ?? []).length ? <div className={s.card}><ProgressBox job={job} open={canProgress} /></div> : null}

      {(working || job.dates_state === "scheduled") && checks.length ? (
        <section className={s.card} aria-label="고객 준비">
          <h3 className={s.cardT}>고객 준비</h3>
          <ul className={s.list}>
            {checks.map((c) => <li key={c.key}><span>{c.label}</span><b className={c.done ? s.ok : s.no}>{c.done ? "했어요" : "아직"}</b></li>)}
          </ul>
        </section>
      ) : null}
    </FlowCols>
  );
}
