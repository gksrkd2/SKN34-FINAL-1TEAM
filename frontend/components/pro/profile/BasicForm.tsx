"use client";
// 업체 정보 · 기본(V15 v_profile): 한 줄 소개 · 다니는 지역 · 실측 출장비 · 연락 방법 · 통화 시간 · 세금 · 바로 확정 기본값 · 반나절당 받는 실측 수 · 등록 · 보험.
// 잠정 결정: 세금에 간이과세(L02) · 반나절당 받는 실측 수 1~3, 기본 2(L03) · 실내건축업 등록을 비우면 고객 화면에 아무것도 안 보여요(L05).
// 저장 → PUT /vendor/profile(updated_at으로 먼저 저장한 곳이 있으면 409). 통화 시작 · 끝은 한 칸에 한 줄씩(8판).
import { useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Main } from "@/components/site/Frame";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { ChoiceChips } from "@/components/ui/ChoiceChip";
import { Field, SelectField } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { Sheet } from "@/components/ui/Sheet";
import { useToast } from "@/components/ui/Toast";
import type { ProfileV3, Region } from "@/lib/api/vendor";
import { errorText } from "@/lib/backend/client";
import { CONTACT_LABEL, type ContactMethod } from "@/lib/labels";
import { send } from "../send";
import { TAX_KINDS } from "../text";
import { Segmented } from "@/components/ui/Segmented";
import { Switch } from "@/components/ui/Switch";
import { profileBody } from "./body";
import s from "./Profile.module.css";

type Area = { sido: string; sgg: string; label: string };
type Tax = "general" | "simplified" | "exempt";
const TIMES = Array.from({ length: 33 }, (_, i) => { const m = 6 * 60 + i * 30; return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`; });
const digits = (v: string) => v.replace(/\D/g, "").slice(0, 7);
const labelOf = (regions: Region[], sido: string, sgg: string) => {
  const r = regions.find((x) => x.id === sido);
  const g = r?.groups.find((x) => x.items.includes(sgg));
  return g?.prefix ? `${g.prefix} ${sgg}` : sgg;
};

export function BasicForm({ profile, regions, tabs }: { profile: ProfileV3; regions: Region[]; tabs: ReactNode }) {
  const router = useRouter();
  const toast = useToast();
  const hasIntro = "intro" in profile;
  const [intro, setIntro] = useState(profile.intro ?? "");
  const [areas, setAreas] = useState<Area[]>(profile.areas.map((a) => ({ sido: a.sido, sgg: a.sgg, label: a.label })));
  const [pickOpen, setPickOpen] = useState(false);
  const [sido, setSido] = useState(profile.areas[0]?.sido ?? regions[0]?.id ?? "seoul");
  const [feeMode, setFeeMode] = useState<"free" | "paid">((profile.visit_fee ?? 0) > 0 ? "paid" : "free");
  const [fee, setFee] = useState(profile.visit_fee ? String(profile.visit_fee) : "");
  const [refund, setRefund] = useState(profile.visit_fee_refund);
  const [contact, setContact] = useState<ContactMethod>((profile.contact_method as ContactMethod) ?? "phone");
  const [contactUrl, setContactUrl] = useState(profile.contact_url ?? "");
  // 서버 시각은 '09:00:00'이라 고르기 칸 값('09:00')에 맞게 앞 5자만 써요
  const [callStart, setCallStart] = useState((profile.call_start ?? "09:00").slice(0, 5));
  const [callEnd, setCallEnd] = useState((profile.call_end ?? "18:00").slice(0, 5));
  const [tax, setTax] = useState<Tax>((profile.tax_kind as Tax) ?? "general");
  const [instant, setInstant] = useState(profile.instant_default ?? true);
  const [cap, setCap] = useState(String(profile.visit_capacity ?? 2));
  const [license, setLicense] = useState(profile.interior_license ?? "");
  const [insurance, setInsurance] = useState(profile.insurance ?? "");
  const [err, setErr] = useState<Record<string, string | undefined>>({});
  const [busy, setBusy] = useState(false);
  const feeRef = useRef<HTMLInputElement>(null);
  const urlRef = useRef<HTMLInputElement>(null);
  const region = regions.find((r) => r.id === sido);
  const needUrl = contact === "kakao" || contact === "web";

  function toggleArea(sd: string, sgg: string, on: boolean) {
    setAreas((xs) => (on ? (xs.some((a) => a.sido === sd && a.sgg === sgg) ? xs : [...xs, { sido: sd, sgg, label: labelOf(regions, sd, sgg) }]) : xs.filter((a) => !(a.sido === sd && a.sgg === sgg))));
    setErr((e) => ({ ...e, areas: undefined }));
  }

  async function save() {
    if (busy) return;
    const e: Record<string, string> = {};
    if (!areas.length) e.areas = "다니는 지역을 하나 이상 골라 주세요.";
    if (feeMode === "paid" && !(Number(fee) > 0)) e.fee = "출장비를 원 단위로 넣어 주세요.";
    if (needUrl && contactUrl.trim() && !/^https?:\/\//i.test(contactUrl.trim())) e.url = "주소를 https://로 시작하게 넣어 주세요.";
    if (callStart >= callEnd) e.call = "통화 끝을 통화 시작보다 늦게 골라 주세요.";
    setErr(e);
    if (e.fee) { feeRef.current?.focus(); return; }
    if (e.url) { urlRef.current?.focus(); return; }
    if (Object.keys(e).length) return;
    setBusy(true);
    try {
      await send("PUT", "/vendor/profile", profileBody(profile, {
        areas: areas.map((a) => ({ sido: a.sido, sgg: a.sgg })),
        visit_fee: feeMode === "paid" ? Number(fee) : 0,
        visit_fee_refund: feeMode === "paid" && refund,
        contact_method: contact,
        contact_url: needUrl ? contactUrl.trim() || null : null,
        call_start: callStart,
        call_end: callEnd,
        tax_kind: tax,
        instant_default: instant,
        visit_capacity: Number(cap),
        interior_license: license.trim() || null,
        insurance: insurance.trim() || null,
        ...(hasIntro ? { intro: intro.trim() || null } : {}),
      }));
      toast.show("저장했어요.");
      router.refresh();
    } catch (er) {
      setErr({ form: errorText(er) });
    } finally {
      setBusy(false);
    }
  }

  const saveBtn = (size: "md" | "lg", block = false) => <Button size={size} block={block} onClick={save} busy={busy}>{busy ? "저장하는 중" : "기본 정보 저장"}</Button>;
  const timeOpts = TIMES.map((x) => ({ value: x, label: x }));
  return (
    <>
      <Main>
        <div className={s.head}>
          <h1 className={s.title}>업체 정보</h1>
          <div className={s.headTabs}>{tabs}</div>
          <div className={s.headAct}>{saveBtn("md")}</div>
        </div>
        {err.form ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.form}</p> : null}
        <div className={s.grid}>
          <div className={s.col}>
            <section className={s.card} aria-labelledby="pf-intro">
              <h2 id="pf-intro" className={s.cardT}>소개와 지역</h2>
              {hasIntro ? (
                <label className={s.lab}>
                  <span>한 줄 소개</span>
                  <textarea className={s.area} maxLength={60} rows={3} value={intro} onChange={(e) => setIntro(e.target.value)} />
                </label>
              ) : null}
              <div className={s.rowH}>
                <span className={s.labT}>다니는 지역</span>
                <span className={`${s.count} mj-num`}>{areas.length}곳</span>
              </div>
              <ul className={s.areaChips}>
                {areas.map((a) => (
                  <li key={`${a.sido}/${a.sgg}`}>
                    <button type="button" className={s.areaChip} onClick={() => toggleArea(a.sido, a.sgg, false)} aria-label={`${a.label} 빼기`}>
                      {a.sgg}<Icon name="close" size={12} />
                    </button>
                  </li>
                ))}
                <li><button type="button" className={s.addChip} onClick={() => setPickOpen(true)}><Icon name="plus" size={14} />더하기</button></li>
              </ul>
              {err.areas ? <p className={s.err} role="alert">{err.areas}</p> : null}
            </section>
          </div>

          <div className={s.col}>
            <section className={s.card} aria-labelledby="pf-fee">
              <h2 id="pf-fee" className={s.cardT}>실측 출장비</h2>
              <div className={s.feeRow}>
                <Segmented legend="실측 출장비" hideLegend full options={[{ value: "free", label: "무료" }, { value: "paid", label: "받아요" }]} value={feeMode} onChange={(x) => { setFeeMode(x as "free" | "paid"); setErr((e) => ({ ...e, fee: undefined })); }} />
                <label className={s.money}>
                  <span className="mj-sr">출장비</span>
                  <input ref={feeRef} className="mj-num" inputMode="numeric" disabled={feeMode !== "paid"} value={feeMode === "paid" && fee ? Number(fee).toLocaleString("ko-KR") : ""} placeholder="0" onChange={(e) => setFee(digits(e.target.value))} />
                  <span>원</span>
                </label>
              </div>
              {err.fee ? <p className={s.err} role="alert">{err.fee}</p> : null}
              <Switch label="계약하면 출장비를 빼 줘요" checked={feeMode === "paid" && refund} onChange={setRefund} disabled={feeMode !== "paid"} />
            </section>
            <section className={s.card} aria-labelledby="pf-tax">
              <h2 id="pf-tax" className={s.cardT}>세금과 자격</h2>
              <Segmented legend="세금" hideLegend full options={TAX_KINDS as { value: Tax; label: string }[]} value={tax} onChange={(x) => setTax(x as Tax)} />
              <Field label="실내건축업 등록" optional maxLength={60} value={license} onChange={(e) => setLicense(e.target.value)} />
              <Field label="보험" optional maxLength={60} value={insurance} onChange={(e) => setInsurance(e.target.value)} />
            </section>
          </div>

          <div className={s.col}>
            <section className={s.card} aria-labelledby="pf-contact">
              <h2 id="pf-contact" className={s.cardT}>연락 방법</h2>
              <div className={s.contacts} role="group" aria-label="연락 방법">
                {(Object.keys(CONTACT_LABEL) as ContactMethod[]).map((k) => (
                  <button key={k} type="button" className={s.cBtn} aria-pressed={contact === k} onClick={() => setContact(k)}>{CONTACT_LABEL[k]}</button>
                ))}
              </div>
              {needUrl ? <Field ref={urlRef} label={contact === "kakao" ? "카카오톡 채널 주소" : "홈페이지 상담 주소"} optional type="url" inputMode="url" maxLength={300} value={contactUrl} error={err.url} onChange={(e) => setContactUrl(e.target.value)} /> : null}
              <div>
                <span className={s.labT}>통화 가능 시간</span>
                <div className={s.times}>
                  <SelectField label="통화 시작" hideLabel options={timeOpts} value={callStart} onChange={(e) => { setCallStart(e.target.value); setErr((x) => ({ ...x, call: undefined })); }} />
                  <span aria-hidden="true">~</span>
                  <SelectField label="통화 끝" hideLabel options={timeOpts} value={callEnd} onChange={(e) => { setCallEnd(e.target.value); setErr((x) => ({ ...x, call: undefined })); }} />
                </div>
                {err.call ? <p className={s.err} role="alert">{err.call}</p> : null}
              </div>
            </section>
            <section className={s.card} aria-label="실측 받기">
              <Switch label="고객이 고르면 바로 확정" checked={instant} onChange={setInstant} />
              <Segmented legend="한 반나절에 받을 실측 수" full options={[{ value: "1", label: "1건" }, { value: "2", label: "2건" }, { value: "3", label: "3건" }]} value={cap} onChange={setCap} />
            </section>
          </div>
        </div>
      </Main>
      <div className={s.phoneBar}>
        <BottomBar>{saveBtn("lg", true)}</BottomBar>
      </div>

      <Sheet open={pickOpen} onClose={() => setPickOpen(false)} title="다니는 지역 더하기">
        <SelectField label="시 · 도" options={regions.map((r) => ({ value: r.id, label: r.name }))} value={sido} onChange={(e) => setSido(e.target.value)} />
        {region?.groups.map((g) => (
          <ChoiceChips
            key={g.label || g.prefix}
            multiple
            legend={g.label || `${region.name} 시 · 군 · 구`}
            options={g.items.map((it) => ({ value: it, label: it }))}
            value={areas.filter((a) => a.sido === sido && g.items.includes(a.sgg)).map((a) => a.sgg)}
            onChange={(next) => g.items.forEach((it) => toggleArea(sido, it, next.includes(it)))}
          />
        ))}
        <p className={s.picked}>고른 지역 {areas.length}곳</p>
      </Sheet>
    </>
  );
}
