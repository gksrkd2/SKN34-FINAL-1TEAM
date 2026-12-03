"use client";
// 업체 정보 오른쪽 칸(12/2 시안 10): 웹(1024px 이상)에서 대화의 업체 카드 '자세히 ›'를 누르면 플랜 칸 자리에 업체 정보를 보여요. 보기만 하고 담기는 대화 카드에서.
// 가견적 · 별점 · 리뷰 수는 목록 카드(서버 값) 그대로, 소개 · 리뷰 · 시공 사례 · 자주 묻는 것은 GET /projects/{id}/vendors/{vid}?trade= · /reviews 그대로예요.
// 폰은 지금처럼 큰 창(VendorDialog)으로 열어요.
import { useEffect, useState } from "react";
import { reviewDate } from "@/components/review/tags";
import { FAQ_LABEL } from "@/components/vendors/text";
import { areasText, caseLabel, feeText, replyText } from "@/components/vendors/v3text";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { won } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import type { ProjectVendors } from "@/lib/api/visit";
import s from "./VendorSide.module.css";

type Detail = Schemas["VendorDetailOut"];
type Reviews = Schemas["ReviewPageOut"];
type Card = ProjectVendors["local"][number];
const TABS = [["about", "소개"], ["rv", "리뷰"], ["case", "시공 사례"], ["faq", "자주 묻는 것"]] as const;
type Tab = (typeof TABS)[number][0];

export function VendorSide({ pid, trade, card, back, onBack, onFull }: { pid: string; trade: string; card: Card; back: string; onBack: () => void; onFull: () => void }) {
  const [v, setV] = useState<Detail | null>(null);
  const [rv, setRv] = useState<Reviews | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [rvErr, setRvErr] = useState(false);
  const [tab, setTab] = useState<Tab>("rv");
  const vid = encodeURIComponent(card.vendor_id);
  useEffect(() => {
    let live = true;
    setV(null); setRv(null); setErr(null); setRvErr(false); setTab("rv");
    call<Detail>("GET", `/projects/${pid}/vendors/${vid}?trade=${trade}`).then((x) => { if (live) setV(x); }).catch((e) => { if (live) setErr(errorText(e)); });
    call<Reviews>("GET", `/projects/${pid}/vendors/${vid}/reviews?sort=latest`).then((x) => { if (live) setRv(x); }).catch(() => { if (live) setRvErr(true); });
    return () => { live = false; };
  }, [pid, vid, trade]);
  const photo = (fileId: string) => `/api/projects/${pid}/vendors/${vid}/photos/${encodeURIComponent(fileId)}`;
  const badges = v ? [v.instant_badge ? "바로 확정" : "", v.verified_on ? "사업자 확인함" : "", replyText(v.reply_hours) ?? "", feeText(v.profile.visit_fee) ?? ""].filter(Boolean) : [];
  const faqs = v ? FAQ_LABEL.map((f) => ({ ...f, a: v.profile.faqs.find((x) => x.key === f.key)?.answer })).filter((f) => f.a) : [];
  return (
    <aside className={s.side} aria-label={`${card.name} 업체 정보`}>
      <button type="button" className={s.back} onClick={onBack}>← {back}</button>
      <div className={s.top}>
        <span className={s.ini} aria-hidden="true">{card.name.slice(0, 1)}</span>
        <div>
          <b className={s.name}>{card.name}</b>
          <small>{card.rating ? `★ ${card.rating} · 리뷰 ${card.review_count} · ` : "리뷰 없음 · "}끝낸 공사 {card.done_count}</small>
        </div>
        {card.shortlisted ? <span className={s.tag}>✓ {tradeLabel(trade)}에 담음</span> : null}
      </div>
      <div className={s.price}>
        <span>{tradeLabel(trade)} 가견적 · 부가세 포함</span>
        <b className="mj-num">{card.estimate_total != null ? won(card.estimate_total) : "실측 뒤"}</b>
      </div>
      {badges.length ? <p className={s.badges}>{badges.map((b) => <span key={b}>{b}</span>)}</p> : null}
      <div className={s.tabs} role="tablist" aria-label="업체 정보">
        {TABS.map(([k, l]) => (
          <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? s.on : undefined} onClick={() => setTab(k)}>
            {l}{k === "rv" ? ` ${card.review_count}` : ""}
          </button>
        ))}
      </div>
      <div className={s.body} role="tabpanel">
        {err ? <p className="mj-error" role="alert">{err}</p> : !v ? <p className={s.mute}>불러오는 중이에요</p> : null}
        {v && tab === "about" ? (
          <dl className={s.rows}>
            <div><dt>시공 지역</dt><dd>{areasText(v.profile.areas.map((a) => a.label)) || "—"}</dd></div>
            <div><dt>업력</dt><dd>{v.years_open != null ? `${v.years_open}년째` : "—"}</dd></div>
            <div><dt>실측</dt><dd>{feeText(v.profile.visit_fee) ?? "—"}</dd></div>
            <div><dt>사업자 확인</dt><dd>{v.verified_on ? reviewDate(v.verified_on) : "확인 전"}</dd></div>
            {v.profile.interior_license ? <div><dt>실내건축 등록</dt><dd>{v.profile.interior_license}</dd></div> : null}
          </dl>
        ) : null}
        {v && tab === "rv" ? (
          rv?.items.length ? rv.items.slice(0, 3).map((x) => (
            <div key={x.id} className={s.rv}><i aria-label={`별 ${x.rating}개`}>{"★".repeat(x.rating)}{"☆".repeat(5 - x.rating)}</i><p>{x.body ?? "별점만 남겼어요"}</p><small>{x.context_label}</small></div>
          )) : <p className={s.mute}>{rv ? "아직 리뷰가 없어요" : rvErr ? "리뷰를 불러오지 못했어요" : "불러오는 중이에요"}</p>
        ) : null}
        {v && tab === "case" ? (
          v.profile.portfolio.length ? (
            <ul className={s.pics}>{v.profile.portfolio.slice(0, 6).map((x) => <li key={x.id}><img src={photo(x.file_id)} alt={`${caseLabel(x)} 시공 사진`} loading="lazy" /></li>)}</ul>
          ) : <p className={s.mute}>시공 사례가 아직 없어요</p>
        ) : null}
        {v && tab === "faq" ? (
          faqs.length ? <dl className={s.faq}>{faqs.map((f) => <div key={f.key}><dt>{f.label}</dt><dd>{f.a}</dd></div>)}</dl> : <p className={s.mute}>업체가 아직 적지 않았어요</p>
        ) : null}
        <button type="button" className={s.more} onClick={onFull}>업체 정보 전체 보기 ›</button>
      </div>
      <p className={s.note}>보기만 해요 · 고르기는 대화의 업체 카드에서</p>
    </aside>
  );
}
