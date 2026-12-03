"use client";
// 추가 금액 올리기(V12 v_extra, D23 A): 항목 · 이유 · 금액 · 부가세 · 사진 → POST /vendor/jobs/{did}/extras(client_key + 멱등 키).
// 고객이 승인 · 거절 · 채팅으로 묻기로 답해요. 승인 전에는 합계에 넣지 않아요.
// 공급가 · 부가세 · 합계는 금액 · 부가세를 고르면 GET /vendor/jobs/{did}/extras/preview(저장 안 함)의 엔진 값으로 보여요(9판 '믿집 계산').
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Main, PageHead } from "@/components/site/Frame";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { CalcBox } from "@/components/ui/CalcBox";
import { Field } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { useToast } from "@/components/ui/Toast";
import type { JobV3 } from "@/lib/api/vendor";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { won, wonFull } from "@/lib/format";
import { MOCK } from "@/lib/mock/v3c/mode";
import { enc, newKey, send } from "../send";
import { VAT_MODE_LABEL } from "../text";
import { Group, Lead, Small } from "../ui/parts";
import { Segmented } from "@/components/ui/Segmented";
import { visitTitle } from "../visit/facts";
import { daysText } from "./days";
import { PhotoPick, type PickedPhoto } from "./PhotoPick";
import { AssistBox } from "../assist/AssistBox";
import { SAID_AMOUNT, parseExtra } from "../assist/parse";
import { dateSeoul, eulReul } from "@/lib/format";
import s from "./jobs.module.css";

type Vat = "included" | "excluded" | "exempt";
// 서버 한도(EXTRA_AMOUNT_MAX)와 같아요. 11자리까지 받아서, 넘는 값을 몰래 잘라 다른 금액으로 만들지 않고 막아요
const AMOUNT_MAX = 1_000_000_000;
const OVER = "10억 원까지 넣을 수 있어요.";
const UNREAD = "말씀하신 금액을 읽지 못했어요. 금액을 직접 적어 주세요.";
const digits = (v: string) => v.replace(/\D/g, "").slice(0, 11);

export function ExtraForm({ job, taxKind, embedded = false, base }: { job: JobV3; taxKind: string; /** 요청 흐름 페이지 안에 끼울 때: 머리 · Main 없이 */ embedded?: boolean; /** 이 공사로 돌아올 주소(흐름 페이지) */ base?: string }) {
  const router = useRouter();
  const toast = useToast();
  const v = job.visit;
  const fixed: Vat | null = taxKind === "exempt" ? "exempt" : taxKind === "simplified" ? "included" : null;
  const [title, setTitle] = useState("");
  const [reason, setReason] = useState("");
  const [amount, setAmount] = useState("");
  const [vat, setVat] = useState<Vat | null>(fixed);
  const [photos, setPhotos] = useState<PickedPhoto[]>([]);
  const [uploading, setUploading] = useState(false);
  const [err, setErr] = useState<Record<string, string | undefined>>({});
  const [busy, setBusy] = useState(false);
  // hold: 도우미가 말한 금액을 넣지 못한 까닭(한도 초과 · 못 읽음). 칸에는 옛 금액이 남아 있어서,
  // 업체가 금액 칸을 직접 고치거나 도우미가 맞는 금액을 넣기 전까지 보내기를 막아요
  const [hold, setHold] = useState<string | null>(null);
  const [key] = useState(newKey);
  const refs = { title: useRef<HTMLInputElement>(null), reason: useRef<HTMLInputElement>(null), amount: useRef<HTMLInputElement>(null) };
  const back = base ?? `/vendor/jobs/${enc(job.deal_id)}`;
  const preview = usePreview(job.deal_id, amount, vat);

  async function go() {
    if (busy || uploading) return;
    const e: Record<string, string> = {};
    if (!title.trim()) e.title = "무엇에 드는 돈인지 적어 주세요. 예: 곰팡이 방지 처리";
    if (!reason.trim()) e.reason = "왜 더 드는지 한 줄로 적어 주세요.";
    if (hold) e.amount = hold;
    else if (!amount || Number(amount) <= 0) e.amount = "금액을 원 단위로 넣어 주세요.";
    else if (Number(amount) > AMOUNT_MAX) e.amount = OVER;
    if (!vat) e.vat = "부가세를 어떻게 적었는지 골라 주세요.";
    setErr(e);
    if (e.title) { refs.title.current?.focus(); return; }
    if (e.reason) { refs.reason.current?.focus(); return; }
    if (e.amount) { refs.amount.current?.focus(); return; }
    if (e.vat) return;
    setBusy(true);
    try {
      await send("POST", `/vendor/jobs/${enc(job.deal_id)}/extras`, { client_key: key, title: title.trim(), reason: reason.trim(), entered_amount: Number(amount), vat_mode: vat, file_ids: photos.map((p) => p.id) }, { idem: key });
      toast.show("추가 금액을 보냈어요. 고객이 답하면 알림으로 알려 드려요.");
      router.push(back);
    } catch (er) {
      setErr({ form: errorText(er) });
      setBusy(false);
    }
  }

  function assist(text: string): string {
    const got = parseExtra(text, dateSeoul(new Date().toISOString()));
    if (got.title) setTitle(got.title);
    if (got.reason) setReason(got.reason);
    // 한도를 넘는 금액은 잘라 넣지 않고 비워 둬요(10억 → 1억처럼 다른 값이 되지 않게)
    const amountOk = !!got.amount && got.amount <= AMOUNT_MAX;
    if (amountOk) { setAmount(String(got.amount)); setHold(null); }
    if (got.vat && !fixed) setVat(got.vat);
    if (got.amount && !amountOk) setHold(OVER);
    else if (!got.amount && SAID_AMOUNT.test(text)) setHold(UNREAD);
    setErr({});
    const said = [got.title ? `항목 '${got.title}'` : null, amountOk ? `금액 ${wonFull(got.amount!)}` : null, got.vat && !fixed ? `부가세 ${VAT_MODE_LABEL[got.vat]}` : null, got.reason ? "이유" : null].filter(Boolean);
    // 금액을 말했는데 못 넣었으면 알려요(칸에 있던 금액은 그대로라 그 값으로 보내지 않게)
    const miss = got.amount && !amountOk ? " 금액은 10억 원을 넘어 넣지 않았어요." : !got.amount && SAID_AMOUNT.test(text) ? " 금액은 읽지 못했어요. 금액 칸에 직접 적어 주세요." : "";
    return said.length ? `${eulReul(said.join(" · "))} 채웠어요.${miss} 사진을 붙이고 보내기는 직접 눌러 주세요.` : miss ? miss.trim() : "못 읽었어요. 예: 곰팡이 방지 처리 12만 원, 부가세 포함, 벽 안쪽까지 곰팡이가 퍼져서";
  }

  const titleF = <Field ref={refs.title} label="항목" maxLength={60} value={title} error={err.title} onChange={(e) => { setTitle(e.target.value); setErr((x) => ({ ...x, title: undefined })); }} />;
  const reasonF = <Field ref={refs.reason} label="이유" maxLength={200} value={reason} error={err.reason} onChange={(e) => { setReason(e.target.value); setErr((x) => ({ ...x, reason: undefined })); }} />;
  const amountF = <Field ref={refs.amount} label={taxKind === "simplified" ? "받을 금액" : "금액"} unit="원" num inputMode="numeric" value={amount ? Number(amount).toLocaleString("ko-KR") : ""} error={hold ?? err.amount} onChange={(e) => { const n = digits(e.target.value); setAmount(n); setHold(null); setErr((x) => ({ ...x, amount: Number(n) > AMOUNT_MAX ? OVER : undefined })); }} />;
  const vatF = fixed ? (
    <Small>{fixed === "exempt" ? "면세 업체라 부가세가 없어요." : "간이과세라 부가세를 따로 붙이지 않아요. 적은 금액이 고객이 보는 금액이에요."}</Small>
  ) : (
    <>
      {/* CF-64: 칸 이름 '부가세' + 포함 · 빼고 · 면세 */}
      <Segmented legend="부가세" options={(["included", "excluded", "exempt"] as Vat[]).map((m) => ({ value: m, label: VAT_MODE_LABEL[m] }))} value={vat} onChange={(x) => { setVat(x as Vat); setErr((e) => ({ ...e, vat: undefined })); }} />
      {err.vat ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.vat}</p> : null}
    </>
  );
  const calcF = preview ? <CalcBox tone="form" lines={[{ terms: [{ n: preview.supply, unit: "원", label: "공급가" }, "+", { n: preview.vat, unit: "원", label: "부가세" }], result: { n: preview.total, unit: "원" } }]} /> : null;
  const photoF = <PhotoPick kind="work_photo" label="추가 금액 사진" max={5} value={photos} onChange={setPhotos} busy={uploading} setBusy={setUploading} />;
  const formErr = err.form ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.form}</p> : null;
  const sendBtn = (size: "md" | "lg") => <Button size={size} block onClick={go} busy={busy || uploading}>{busy ? "보내는 중" : "고객에게 보내기"}</Button>;

  // 요청 한 건 페이지 안: [말로 채우기 · 항목 · 이유 | 금액 · 부가세 · 계산 · 사진 · 보내기] 두 칸
  if (embedded) {
    return (
      <div className={s.embed}>
        <section className={s.embedCard} aria-label="추가 금액 내용">
          <AssistBox hint="항목 · 금액 · 부가세 · 이유를 말로 적으면 칸을 채워요." examples={["곰팡이 방지 처리 12만 원, 부가세 포함, 벽 안쪽까지 곰팡이가 퍼져서"]} onText={assist} />
          {titleF}
          {reasonF}
        </section>
        <section className={s.embedCard} aria-label="추가 금액 보내기">
          {amountF}
          {vatF}
          {calcF}
          {photoF}
          {formErr}
          <div className={s.embedActs}>
            <Button size="md" variant="secondary" href={back}>닫기</Button>
            {sendBtn("md")}
          </div>
        </section>
      </div>
    );
  }

  return (
    <>
      <Main narrow>
        <PageHead title="추가 금액 올리기" crumbs={[{ label: "작업함", href: "/vendor?tab=jobs" }, { label: visitTitle(v), href: back }, { label: "추가 금액" }]} />
        <Lead title={`${visitTitle(v)} · 공사 중`} sub={[job.work_days.length ? daysText(job.work_days, true) : null, `확정 ${won(job.quote.total)}`].join(" · ")} />
        <AssistBox hint="항목 · 금액 · 부가세 · 이유를 말로 적으면 칸을 채워요." examples={["곰팡이 방지 처리 12만 원, 부가세 포함, 벽 안쪽까지 곰팡이가 퍼져서"]} onText={assist} />
        <Group>
          {/* CF-65: 칸 이름 '무엇' → '항목' */}
          {titleF}
          {reasonF}
          {amountF}
          {vatF}
          {calcF ?? <Small>금액과 부가세를 넣으면 믿집이 공급가 · 부가세 · 합계를 계산해서 보여요.</Small>}
          {photoF}
          {formErr}
        </Group>
      </Main>
      <BottomBar note="고객이 승인하기 전에는 합계에 넣지 않아요 · 거절되면 고쳐서 다시 올려요 · 결제는 믿집 밖에서 해요">
        {sendBtn("lg")}
      </BottomBar>
    </>
  );
}

/** 보내기 전 미리 보기(엔진 값, 저장하지 않아요). 예시 모드 · 금액 없음 · 부가세 안 고름이면 null */
function usePreview(dealId: string, amount: string, vat: Vat | null): Schemas["ExtraPreviewOut"] | null {
  const [out, setOut] = useState<Schemas["ExtraPreviewOut"] | null>(null);
  const key = amount && Number(amount) > 0 && vat ? `${amount}|${vat}` : "";
  useEffect(() => {
    if (MOCK || !key) { setOut(null); return; }
    const [entered, mode] = key.split("|");
    let live = true;
    const t = setTimeout(() => {
      const qs = new URLSearchParams({ entered_amount: entered, vat_mode: mode });
      call<Schemas["ExtraPreviewOut"]>("GET", `/vendor/jobs/${enc(dealId)}/extras/preview?${qs.toString()}`)
        .then((x) => { if (live) setOut(x); })
        .catch(() => { if (live) setOut(null); });
    }, 300);
    return () => { live = false; clearTimeout(t); };
  }, [dealId, key]);
  return out;
}
