// AI 답 한 개를 그린다: '자동 답변' · 묶음 문장 · 주의 · 팁 · 출처 · 믿집 계산 상자 · 화면 조각(버튼 · 초안 카드).
// 숫자는 계산 엔진 값(calc)만 상자로 보이고, 이 조각은 계산하지 않아요. 링크는 믿집 화면 주소만 만들어요.
"use client";

import { createContext, useContext, useState } from "react";
import { Button } from "@/components/ui/Button";
import { CalcBox, type CalcLine } from "@/components/ui/CalcBox";
import { md } from "@/lib/format";
import type { AiAnswer as Answer, AiButton, AiCalc, AiCard, AiChoice, AiTable } from "@/lib/api/chat";
import s from "./ai.module.css";

/** 재재 화면처럼 그 자리에서 여는 화면이 있으면 버튼 동작을 넘겨받아요(true면 옮기지 않아요, 2026-11-26) */
export const AiActionContext = createContext<((action: string) => boolean) | null>(null);

const ACTION_PATH: Record<string, (id?: string) => string> = {
  start: () => "/start",
  login: () => "/login",
  standard: (id) => (id ? `/projects/${id}/standard` : "/start/standard"),
  plan: (id) => (id ? `/projects/${id}/plan` : "/start"),
  vendors: (id) => (id ? `/projects/${id}/vendors` : "/start"),
  visits_new: (id) => (id ? `/projects/${id}/visits/new` : "/start"),
  visits: (id) => (id ? `/projects/${id}/visits` : "/start"),
  calendar: (id) => (id ? `/projects/${id}/visits` : "/start"),
  quotes: (id) => (id ? `/projects/${id}/quotes` : "/start"),
};

function calcLine(c: AiCalc): CalcLine | null {
  if (c.amount != null && c.qty != null && c.unit_price != null) {
    return {
      terms: [{ n: c.qty, unit: (c.unit as "㎡") || "" }, "×", { n: c.unit_price, unit: "원" }],
      result: { n: c.amount, unit: "원", paren: !c.in_total },
      note: c.in_total ? c.label : `${c.label} · 합계 밖`,
    };
  }
  if (c.amount != null) return { terms: [], result: { n: c.amount, unit: "원", label: c.label }, note: c.note || undefined };
  return null;
}

function Choices({ choices, projectId, onPick }: { choices: AiChoice[]; projectId?: string; onPick?: (text: string, b?: AiButton) => void }) {
  const handle = useContext(AiActionContext);
  // dry=true면 다룰 수 있는지만 봐요
  const onAction = handle ? (a: string, dry: boolean) => (dry ? handle(`?${a}`) : handle(a)) : null;
  return (
    <div className={s.choices}>
      {choices.map((c, i) => {
        if (c.action && onAction?.(c.action, true)) {
          return <Button key={i} variant="secondary" size="sm" onClick={() => onAction(c.action!, false)}>{c.text}</Button>;
        }
        if (c.action && ACTION_PATH[c.action]) {
          return <Button key={i} variant="secondary" size="sm" href={ACTION_PATH[c.action](projectId)}>{c.text}</Button>;
        }
        return (
          <Button key={i} variant="weak" size="sm" onClick={() => onPick?.(c.text, c.route ? { route: c.route, trade: c.trade, slot: c.slot, value: c.value } : undefined)}>
            {c.text}
          </Button>
        );
      })}
    </div>
  );
}

// 비교표: 폰 너비에서 가로로 넘치지 않게 줄마다 '칸 이름 · 값'으로 쌓아요. 글은 검증된 카드 그대로예요.
function Compare({ title, table }: { title: string; table: AiTable }) {
  const [head, ...rest] = table.cols;
  return (
    <section className={s.compare} aria-label={title || head}>
      {title ? <p className={s.draftTitle}>{title}</p> : null}
      {table.rows.map((r, i) => (
        <div key={i} className={s.compareRow}>
          <p className={s.compareName}>{r.cells[0]}</p>
          <dl>
            {rest.map((c, j) => (
              <div key={c} className={s.compareItem}>
                <dt>{c}</dt>
                <dd>{r.cells[j + 1]}</dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </section>
  );
}

// 업체에 이렇게 요청해 보세요: 고객이 업체 채팅에 그대로 붙여 넣는 부탁 문장(정해 둔 글, 숫자는 계산 값만)
function VendorAsk({ lines }: { lines: string[] }) {
  const [done, setDone] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(lines.join("\n")); setDone(true); } catch { setDone(false); }
  }
  return (
    <section className={s.vendor} aria-label="업체에 이렇게 요청해 보세요">
      <p className={s.draftTitle}>업체에 이렇게 요청해 보세요</p>
      {lines.map((t) => <p key={t}>&ldquo;{t}&rdquo;</p>)}
      <div className={s.choices}><Button variant="weak" size="sm" onClick={() => void copy()}>{done ? "복사했어요" : "문장 복사"}</Button></div>
    </section>
  );
}

function UiCard({ card, projectId, onPick }: { card: AiCard; projectId?: string; onPick?: (text: string, b?: AiButton) => void }) {
  if ((card.kind === "compare" || card.kind === "house") && card.table) return <Compare title={card.title} table={card.table} />;
  if (card.kind === "visit_draft" && card.draft) {
    const d = card.draft;
    return (
      <div className={s.draft}>
        <p className={s.draftTitle}>{card.title || "실측 일정 요청 · 초안"}</p>
        {d.wish_start && d.wish_end ? (
          <p><span className={s.mute}>희망 기간</span> {md(d.wish_start)} ~ {md(d.wish_end)}</p>
        ) : null}
        {d.vendors.length ? <p><span className={s.mute}>업체</span> {d.vendors.join(" · ")}</p> : null}
        <p className={s.mute}>AI는 초안만 만들어요. 보내기는 직접 눌러요.</p>
        <Choices choices={card.choices} projectId={projectId} onPick={onPick} />
      </div>
    );
  }
  return <Choices choices={card.choices} projectId={projectId} onPick={onPick} />;
}

export function AiAnswer({ answer, projectId, onPick }: { answer: Answer; projectId?: string; onPick?: (text: string, b?: AiButton) => void }) {
  const many = answer.sections.length > 1;
  const lines = answer.calc.map(calcLine).filter((x): x is CalcLine => x !== null);
  const notes = answer.calc.filter((c) => calcLine(c) === null && (c.note || c.qty != null));
  // 답마다 모양을 맞추려고, 결론 문장(lead)이 없으면 첫 칸 첫 문장을 결론 자리에 보여요(두 칸 답도 같아요, 글은 그대로)
  const lifted = !answer.lead && (answer.sections[0]?.sentences.length ?? 0) > 1;
  const lead = answer.lead || (lifted ? answer.sections[0].sentences[0] : "");
  return (
    <div className={s.answer}>
      {lead ? <p className={s.lead}>{lead}</p> : null}
      {answer.sections.map((sec, i) => (
        <div key={i} className={s.section}>
          {many && sec.title ? <p className={s.secTitle}><span>{sec.title.replace(/^\[(.+)\]$/, "$1")}</span></p> : null}
          {(lifted && i === 0 ? sec.sentences.slice(1) : sec.sentences).map((t, j) => <p key={j}>{t}</p>)}
          {sec.caution ? <p className={s.caution}><b>주의</b>{sec.caution}</p> : null}
          {sec.tip ? <p className={s.tip}><b>팁</b>{sec.tip}</p> : null}
        </div>
      ))}
      {answer.unknown.map((t, i) => <p key={`u${i}`} className={s.unknown}>{t}</p>)}
      {answer.cards.filter((c) => c.kind === "house").map((c, i) => <UiCard key={`h${i}`} card={c} projectId={projectId} onPick={onPick} />)}
      {lines.length ? <CalcBox lines={lines} /> : null}
      {notes.map((c, i) => (
        <p key={`n${i}`} className={`${s.calcNote} mj-num`}>믿집 계산 · {c.label} {c.qty != null ? `${c.qty}${c.unit} · ` : ""}{c.note}</p>
      ))}
      {answer.ask ? (
        <div className={s.ask}>
          <p>{answer.ask.question}</p>
          <div className={s.choices}>
            {answer.ask.options.map((o) => (
              <Button key={o} variant="weak" size="sm" onClick={() => onPick?.(o, { route: "trade", trade: answer.ask!.trade, slot: answer.ask!.slot, value: o })}>{o}</Button>
            ))}
          </div>
        </div>
      ) : null}
      {answer.vendor?.length ? <VendorAsk lines={answer.vendor} /> : null}
      {answer.cards.filter((c) => c.kind !== "house").map((c, i) => <UiCard key={`c${i}`} card={c} projectId={projectId} onPick={onPick} />)}
      {answer.suggest.length ? (
        <div className={s.choices} aria-label="이어 물을 질문">
          {answer.suggest.map((q) => <Button key={q} variant="text" size="sm" onClick={() => onPick?.(q)}>{q}</Button>)}
        </div>
      ) : null}
    </div>
  );
}
