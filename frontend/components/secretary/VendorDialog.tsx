"use client";
// 업체 자세히 창(2026-11-26 사용자): 재재 보드에서 업체 이름을 누르면 화면을 옮기지 않고 재재 화면 위 큰 창으로 봐요(표준견적서 창과 같은 틀).
// 읽기: GET /projects/{id}/vendors/{vid}?trade=(가견적 · 별점 · 시공 사례는 서버 값 그대로, 화면은 더하지 않아요). 남의 공사 · 목록 밖 업체면 404 글.
// 사진 주소는 lib/api/shortlist.photoSrc와 같아요(그 파일은 서버 전용이라 창에서 import하지 않아요).
// 담기 · 빼기는 보드와 같은 act(결과 한 줄이 대화에 붙어요).
// 옛 업체 화면(/vendors/{vid})은 이 창으로 넘어와요(#237). 그래서 옛 화면이 하던 일을 여기서 다 해요: 벽지 고르기 · 이 벽지는 안 해요 ·
// 가견적 줄(표준견적서 안 · 밖, 공급가 · 부가세) · 목공 줄 · 시공 사례 크게 보기 · 리뷰 전체(정렬 · 더 보기) · 외부 리뷰 · 사업자 정보 · 신고.
import { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Lightbox } from "@/components/ui/Lightbox";
import { QuoteLines } from "@/components/ui/QuoteLines";
import { Segmented } from "@/components/ui/Segmented";
import { Stars } from "@/components/ui/Stars";
import { SummaryRows } from "@/components/ui/Summary";
import { useModal } from "@/components/ui/useModal";
import { ReviewFeed } from "@/components/review/ReviewFeed";
import { ReviewRulesLine } from "@/components/review/RulesSheet";
import { reviewDate, topTags } from "@/components/review/tags";
import { ReviewLinks } from "@/components/vendors/ReviewLinks";
import { areasText, caseLabel, compareText, estimateLines, feeText, monthText, replyText, safeLinks } from "@/components/vendors/v3text";
import { VendorMenu } from "@/components/vendors/VendorMenu";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { won, wonDelta } from "@/lib/format";
import { bizNoText } from "@/lib/labels";
import { compareBasis, pickRule, shortlistBody, vendorView, type PickState } from "./boardLink";
import d from "./StandardDialog.module.css";
import s from "./flow.module.css";

type Detail = Schemas["VendorDetailOut"];
type Reviews = Schemas["ReviewPageOut"];
type Act = (key: string, fn: () => Promise<unknown>, said?: string) => Promise<void>;
/** grade: 벽지(도배만, ?grade=) · photo: 처음 크게 볼 시공 사례(1부터, ?photo=). 옛 업체 화면 주소에서 넘어와요(#237 리뷰) */
export type VendorOpen = { vendorId: string; trade: "dobae" | "mokgong" | "floor" | "tile"; grade?: "basic" | "economy" | null; photo?: number | null; sort?: "low" | null } | null;
const TRADE_WORD = { dobae: "도배", mokgong: "목공", floor: "마루", tile: "타일" } as const;

export function VendorDialog({ pid, open, onClose, busy, act, pick }: { pid: string; open: VendorOpen; onClose: () => void; busy: string | null; act: Act; pick: PickState }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const h = useModal(ref, !!open, onClose);
  const [v, setV] = useState<Detail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  /** 담기 · 빼기 결과(대화 줄은 창 뒤라 안 보여요) */
  const [said, setSaid] = useState<string | null>(null);
  const [rv, setRv] = useState<Reviews | null>(null);
  /** 고른 벽지(도배만). 바꾸면 그 벽지 가견적을 서버에서 다시 받아요(화면은 금액을 더하거나 빼지 않아요) */
  const [grade, setGrade] = useState<"basic" | "economy" | null>(null);
  /** 공사 벽지(벽지를 고르지 않고 받은 응답의 grade). 비교 기준 금액이 이 벽지 기준이에요 */
  const [baseGrade, setBaseGrade] = useState<"basic" | "economy" | null>(null);
  /** 크게 보는 시공 사례(0부터) */
  const [at, setAt] = useState<number | null>(null);
  /** 리뷰 순서(옛 리뷰 화면 ?sort=와 같아요) */
  const [sort, setSort] = useState<"latest" | "low">("latest");
  /** 리뷰 전체를 펼쳤나(처음엔 3개만 보여 창이 길어지지 않게) */
  const [allRv, setAllRv] = useState(false);
  // 사진을 크게 본 채 Esc를 누르면 Chrome이 이 창에도 cancel을 보내 같이 닫아요. 그때는 이 창을 다시 열어 사진만 닫히게 해요
  const keep = useRef(false);
  /** 사진 창이 닫힌 때(같은 Esc로 이 창 cancel이 바로 뒤에 와요) */
  const photoShut = useRef(0);
  // 옛 리뷰 주소(?sort=low)로 오면 리뷰를 펼친 채로 열어요
  useEffect(() => { setGrade(open?.grade ?? null); setBaseGrade(null); setAt(null); setSort(open?.sort ?? "latest"); setAllRv(!!open?.sort); }, [open]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setErr(null);
    const g = open.trade === "dobae" && grade ? `&grade=${grade}` : "";
    call<Detail>("GET", `/projects/${pid}/vendors/${encodeURIComponent(open.vendorId)}?trade=${open.trade}${g}`)
      .then((x) => { if (!live) return; setV(x); if (!g) setBaseGrade(x.grade ?? null); })
      .catch((e) => { if (live) setErr(errorText(e)); });
    return () => { live = false; };
  }, [open, pid, grade]);
  // 주소로 고른 사진(?photo=n)은 사진을 읽은 뒤 한 번 크게 열어요
  const photoAsked = open?.photo ?? null;
  const photoCount = v?.profile.portfolio.length ?? 0;
  useEffect(() => { if (photoAsked && photoAsked <= photoCount) setAt(photoAsked - 1); }, [photoAsked, photoCount]);
  useEffect(() => { if (open) { setV(null); setSaid(null); } }, [open]);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setRv(null);
    // 리뷰 첫 쪽(숨긴 리뷰 빠짐). 더 보기는 ReviewFeed가 이어 붙여요. 못 읽어도 창은 그대로
    call<Reviews>("GET", `/projects/${pid}/vendors/${encodeURIComponent(open.vendorId)}/reviews?sort=${sort}`).then((x) => { if (live) setRv(x); }).catch(() => {});
    return () => { live = false; };
  }, [open, pid, sort]);

  const name = v?.profile.biz_name ?? "업체";
  const t = open?.trade ?? "dobae";
  const picked = !!v?.shortlisted;
  // 보드 줄과 같은 규칙(#220 리뷰): 확정 · 실측 요청 · 남은 칸에 따라 담기 · 빼기를 막아요
  const can = open ? pickRule({ vendor_id: open.vendorId, shortlisted: picked }, pick) : { add: false, remove: false };
  const shut = open && pick.live.has(open.vendorId) ? "실측 요청한 업체예요" : pick.locked ? `${TRADE_WORD[t]} 업체를 확정했어요` : !picked && !can.add ? "3곳을 다 담았어요" : null;
  // 도배 · 목공(#290)은 v3 가견적(보드 · 목록과 같은 값). 마루 · 타일 · v3 단가가 없는 목공 업체는 목록과 같은 기존 가견적(estimate)
  const est = t === "dobae" || t === "mokgong" ? v?.estimate_v3 ?? null : null;
  const mok = t !== "dobae" && !est ? v?.estimate ?? null : null;
  const nope = t === "mokgong" ? "이 일은 안 해요" : "이 벽지는 안 해요";
  // 고른 벽지를 업체가 안 하면 금액 · 비교 · 줄을 숨기고 담기를 막아요(옛 업체 화면과 같은 규칙, #237 리뷰)
  const vv = v ? vendorView(v, t) : null;
  const shownGrade = v?.grade ?? grade ?? "basic";
  const lines = est && vv?.state === "ok" ? estimateLines(est.lines, shownGrade, t === "mokgong" ? "mokgong" : "dobae") : null;
  // %는 보여 준 벽지 기준이에요. 기준 금액은 같은 벽지일 때만(서버 standard_total은 공사 벽지 기준), 다르면 어느 벽지로 견줬는지만 알려요
  const basis = est ? (t === "mokgong" ? v?.standard_total ?? null : compareBasis(shownGrade, baseGrade, v?.standard_total ?? null)) : null;
  const cmp = compareText(est?.vs_standard_pct) ?? "";
  const compareLine = basis != null ? `${cmp} · 기준 ${TRADE_WORD[t]} 시장 단가 ${won(basis)}` : cmp.replace("표준견적서", `${shownGrade === "economy" ? "합지" : "실크"} 시장 단가`);
  const pr = v?.profile;
  const biz = pr ? [
    { key: "name", label: "상호 · 대표자", value: [pr.biz_name, pr.owner_name].filter(Boolean).join(" · ") },
    ...(pr.biz_no ? [{ key: "no", label: "사업자등록번호", value: bizNoText(pr.biz_no), num: true }] : []),
    ...(pr.opened_on ? [{ key: "open", label: "개업", value: [monthText(pr.opened_on), v?.years_open != null ? `업력 ${v.years_open}년` : null].filter(Boolean).join(" · ") }] : []),
    ...(pr.address_area ? [{ key: "addr", label: "사업장", value: pr.address_area }] : []),
    ...(v?.verified_on ? [{ key: "ok", label: "믿집 사업자 확인", value: reviewDate(v.verified_on), num: true }] : []),
    ...(pr.interior_license ? [{ key: "lic", label: "실내건축공사업 등록", sub: "업체가 적었어요", value: pr.interior_license }] : []),
    ...(pr.insurance ? [{ key: "ins", label: "보험", sub: "업체가 적었어요", value: pr.insurance }] : []),
  ] : [];
  const tags = topTags(v?.rating?.tags, 2);
  const links = safeLinks(v?.review_links);
  const photoUrl = (fileId: string) => `/api/projects/${pid}/vendors/${encodeURIComponent(v?.profile.vendor_id ?? "")}/photos/${encodeURIComponent(fileId)}`;
  return (
    <dialog ref={ref} className={d.dlg} aria-labelledby={`${id}-t`} onCancel={(e) => { if (at !== null || performance.now() - photoShut.current < 300) { keep.current = true; e.preventDefault(); return; } h.onCancel(e); }} onClose={() => { if (!keep.current) return; keep.current = false; if (open && ref.current && !ref.current.open) ref.current.showModal(); }} onClick={h.onClick}>
      {open ? (
        <div className={d.card}>
          <div className={d.head}>
            <h2 id={`${id}-t`}>업체 자세히{v ? ` · ${name}` : ""}</h2>
            <button type="button" className={d.x} aria-label="닫기" onClick={onClose}><Icon name="close" /></button>
          </div>
          <div className={d.body}>
            {err ? <p className="mj-error" role="alert">{err}</p> : null}
            {!v && !err ? <p className={s.note}>업체 정보를 불러오는 중이에요</p> : null}
            {v ? (
              <>
                <section className={s.card}>
                  <div className={s.vdTop}>
                    <div>
                      <h3 className={s.vdName}>{name} <VendorMenu vendorId={v.profile.vendor_id} name={name} /></h3>
                      <p className={s.note}>{[v.instant_badge ? "바로 확정" : "", v.verified_on ? "사업자 확인함" : "", v.years_open != null ? `${v.years_open}년째` : "", v.in_area ? "" : "출장 여부는 업체가 답해요"].filter(Boolean).join(" · ")}</p>
                    </div>
                    <div className={s.vdPrice}>
                      <span className={s.note}>{TRADE_WORD[t]} 가견적 · 부가세 포함</span>
                      {mok ? <b className="mj-num">{won(mok.total)}</b>
                        : vv?.state === "ok" && est ? <b className="mj-num">{won(est.total)}</b>
                        : <b>{vv?.state === "paper_unsupported" ? nope : "가견적 준비 중"}</b>}
                      {vv?.state === "ok" && est?.vs_standard_pct != null ? <span className={s.note}>{compareLine}</span> : null}
                      {vv?.state === "no_estimate" ? <span className={s.note}>업체 단가로 이 집 가견적을 만들 수 있으면 보여요</span> : null}
                    </div>
                  </div>
                  <dl className={s.vdRows}>
                    <div><dt>별점</dt><dd>{v.rating?.avg ? `${v.rating.avg} · 리뷰 ${v.rating.count}` : "리뷰가 아직 없어요"}</dd></div>
                    <div><dt>믿집 시공</dt><dd>{v.rating?.done_count ?? 0}건</dd></div>
                    <div><dt>답 평균</dt><dd>{replyText(v.reply_hours) ?? "—"}</dd></div>
                    <div><dt>시공 지역</dt><dd>{areasText(v.profile.areas.map((a) => a.label)) || "—"}</dd></div>
                    <div><dt>실측</dt><dd>{feeText(v.profile.visit_fee) ?? "—"}</dd></div>
                  </dl>
                  {vv?.showGrade ? (
                    <>
                      {/* 다른 벽지 차이는 API grade_diff 그대로(가견적이 있을 때만) */}
                      <Segmented legend="벽지" hideLegend value={shownGrade} onChange={(x) => setGrade(x === "economy" ? "economy" : "basic")} options={[
                        { value: "basic", label: "실크", sub: shownGrade !== "basic" && vv.state === "ok" && v.grade_diff != null ? wonDelta(v.grade_diff) : undefined },
                        { value: "economy", label: "합지", sub: shownGrade !== "economy" && vv.state === "ok" && v.grade_diff != null ? wonDelta(v.grade_diff) : undefined },
                      ]} />
                      <p className={s.note}>요청할 때 고른 벽지로 가견적이 고정돼요</p>
                    </>
                  ) : null}
                  {v.not_included.length ? <p className={s.why}>가견적에 없는 것: {v.not_included.join(" · ")}. 실측 때 물어보세요.</p> : null}
                </section>
                {lines && est ? (
                  <details className={s.card}>
                    <summary className={s.site}>가견적 줄 보기 · 업체 단가 × 믿집 수량</summary>
                    {lines.outside.length ? (
                      <>
                        <QuoteLines lines={lines.inside} caption={`${name} 가견적 줄 · 표준견적서와 같은 일`} />
                        {/* 퍼티 · 식대 · 운송비처럼 표준견적서에 없는 줄은 따로. 표준견적서와 견준 %에서는 빠져요(API in_standard) */}
                        <p className={s.note}>표준견적서에 없는 줄 · 표준견적서와 견줄 때는 빼요</p>
                        <QuoteLines lines={lines.outside} totals={{ supply: est.supply, vat: est.vat, total: est.total }} vatSplit caption={`${name} 가견적 줄 · 표준견적서에 없는 일`} />
                      </>
                    ) : (
                      <QuoteLines lines={lines.inside} totals={{ supply: est.supply, vat: est.vat, total: est.total }} vatSplit caption={`${name} 가견적 줄`} />
                    )}
                  </details>
                ) : null}
                {mok ? (
                  <details className={s.card}>
                    <summary className={s.site}>{TRADE_WORD[t]} 가견적 줄 보기 · 업체 단가 × 믿집 수량</summary>
                    <QuoteLines lines={mok.lines.map((l) => ({ key: l.key, name: l.name, note: l.included_in_name ? `${l.included_in_name}에 포함` : undefined, qty: l.qty, unit: l.unit, unitPrice: l.unit_price, amount: l.included_in ? null : l.amount }))}
                      totals={{ supply: mok.supply, vat: mok.vat, total: mok.total }} vatSplit caption={`${name} ${TRADE_WORD[t]} 가견적 줄`} />
                  </details>
                ) : null}
                {v.profile.portfolio.length ? (
                  <section className={s.card}>
                    <h4>시공 사례</h4>
                    <ul className={s.pics} aria-label="시공 사례 사진">
                      {v.profile.portfolio.slice(0, 6).map((x, i) => (
                        <li key={x.id}><button type="button" className={s.pic} onClick={() => setAt(i)} aria-label={`${caseLabel(x)} 크게 보기`}><img src={photoUrl(x.file_id)} alt="" loading="lazy" /></button></li>
                      ))}
                    </ul>
                    <Lightbox open={at !== null} start={at ?? 0} onClose={() => { photoShut.current = performance.now(); setAt(null); }} label="시공 사례"
                      photos={v.profile.portfolio.map((x) => ({ key: x.id, src: photoUrl(x.file_id), alt: `${caseLabel(x)} 시공 사진`, title: caseLabel(x) }))} />
                  </section>
                ) : null}
                <section className={s.card} aria-label={`${name} 리뷰`}>
                  <div className={s.vdHead}>
                    <h4>리뷰 <span className="mj-num">{v.rating?.count ?? 0}</span>{v.rating?.avg ? <> · <Stars value={Number(v.rating.avg)} size="sm" /></> : null}</h4>
                    {/* 다 펼친 뒤에만 순서를 골라요(처음 3개는 최신순) */}
                    {allRv && v.rating?.count ? (
                      <Segmented legend="리뷰 순서" hideLegend value={sort} onChange={(x) => setSort(x === "low" ? "low" : "latest")} options={[{ value: "latest", label: "최신순" }, { value: "low", label: "낮은 별점부터" }]} />
                    ) : null}
                  </div>
                  {tags.length ? <p className={s.vdTags}>{tags.map((x) => <span key={x}>{x}</span>)}</p> : null}
                  {!v.rating?.count ? <p className={s.note}>아직 리뷰가 없어요</p> : null}
                  {/* 처음엔 3개만(더 보기 단추 없이), 모두 보기를 누르면 첫 쪽 전체 + 리뷰 더 보기 */}
                  {rv?.items.length ? (
                    <ReviewFeed key={`${sort}-${allRv}`} projectId={pid} vendorId={v.profile.vendor_id} vendorName={name} sort={sort}
                      first={allRv ? rv : { ...rv, items: rv.items.slice(0, 3), next_before: null }} />
                  ) : null}
                  {!allRv && (v.rating?.count ?? 0) > 3 ? (
                    <Button variant="secondary" onClick={() => setAllRv(true)}>리뷰 {v.rating?.count}개 모두 보기</Button>
                  ) : null}
                  <ReviewLinks vendorId={v.profile.vendor_id} links={links} />
                  <ReviewRulesLine />
                </section>
                <details className={s.card}>
                  <summary className={s.site}>사업자 정보 보기{v.verified_on ? " · 믿집이 사업자를 확인했어요" : ""}</summary>
                  <SummaryRows size="sm" items={biz} />
                </details>
              </>
            ) : null}
          </div>
          <div className={d.actions}>
            {said ? <p className={s.note} role="status">{said}</p> : null}
            {/* 담기는 가견적이 있고 고른 벽지를 하는 업체만(빼기는 늘 돼요). 담을 때 고른 벽지로 가견적이 고정돼요 */}
            {v && vv && (picked || vv.state !== "no_estimate") ? (
              <Button size="lg" variant={picked ? "secondary" : "primary"} disabled={picked ? !can.remove : !(vv.canAdd && can.add)} busy={busy === open.vendorId}
                onClick={() => (picked ? can.remove : vv.canAdd && can.add) && act(open.vendorId, async () => {
                  await (picked ? call("DELETE", `/projects/${pid}/shortlist/${encodeURIComponent(open.vendorId)}?trade=${t}`) : call("POST", `/projects/${pid}/shortlist`, shortlistBody(t, open.vendorId, t === "dobae" ? shownGrade : null)));
                  setV((x) => (x ? { ...x, shortlisted: !picked } : x));
                  setSaid(picked ? "뺐어요." : "담았어요. 창을 닫고 실측 칸에서 날짜를 골라요.");
                }, `${TRADE_WORD[t]} ${name}${picked ? " 뺐어요" : " 담았어요"}`)}>
                {shut ?? (picked ? "빼기" : vv.state === "paper_unsupported" ? nope : vv.state === "blocked_retry" ? "두 번 답이 없어 더 요청할 수 없어요" : "담기")}
              </Button>
            ) : null}
          </div>
        </div>
      ) : null}
    </dialog>
  );
}
