"use client";
// 실측 견적서 올리기(V10 v_quote): 업체 양식 파일(PDF · 엑셀 · 사진) + 칸 4개(견적 금액 · 부가세 · 공사 기간 · 유효기간) + '포함됐나요?' 4가지.
// 공급가 · 부가세 · 합계는 계산 엔진이 만들어요: 임시 저장(PUT …/quote)한 값으로만 '믿집 계산'을 보여요(화면은 더하지 않아요).
// 금액 · 부가세를 바꾸면 잠시 뒤 임시 저장해서 다시 계산해요. 보내기 → PUT 뒤 POST …/quote/send(멱등 키). 확정된 견적서는 바뀌지 않아요.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Main } from "@/components/site/Frame";
import { BottomBar } from "@/components/ui/BottomBar";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { useToast } from "@/components/ui/Toast";
import type { VendorQuoteBoard, VendorVisitV3 } from "@/lib/api/vendor";
import { errorText, type Schemas } from "@/lib/backend/client";
import { dateSeoul, dateShort, dueText, won } from "@/lib/format";
import { AssistBox } from "../assist/AssistBox";
import { DirectDraft } from "./DirectDraft";
import { SAID_AMOUNT, parseQuote } from "../assist/parse";
import { enc, newKey, send, upload } from "../send";
import { VAT_MODE_LABEL } from "../text";
import { Segmented } from "@/components/ui/Segmented";
import { FlowCols } from "../flow/FlowCols";
import s from "./quote.module.css";

type QFile = Schemas["QuoteFileOut"];
type Draft = Schemas["QuoteDraftIn"];
type Vat = "included" | "excluded" | "exempt";
const DOC_OK = /\.(pdf|xlsx?|csv|jpe?g|png|heic|webp)$/i;
const WARRANTY = [{ value: "6", label: "6개월" }, { value: "12", label: "1년" }, { value: "24", label: "2년" }];
/** 부가세 칸 이름 · 순서(시안): 별도 · 포함 · 면세 */
const VAT_SHOW: Record<string, string> = { excluded: "별도", included: "포함", exempt: "면세" };
const VAT_ORDER = ["excluded", "included", "exempt"];
/** 파일 줄 아이콘 글자 */
const extOf = (name: string) => { const m = /\.([a-z0-9]+)$/i.exec(name); const e = (m?.[1] ?? "").toLowerCase(); return e.startsWith("xls") || e === "csv" ? "XLSX" : e === "pdf" ? "PDF" : "IMG"; };
const sizeText = (n: number) => (n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)}MB` : `${Math.max(1, Math.round(n / 1024))}KB`);
const DAY_PICK = [{ value: "1", label: "1일" }, { value: "2", label: "2일" }, { value: "3", label: "3일" }];
const INCL = [{ value: "removal", label: "기존 벽지 철거" }, { value: "waste", label: "폐기물 처리" }, { value: "moving", label: "짐 옮기기" }, { value: "baseboard", label: "걸레받이" }, { value: "spec", label: "벽지 제조사 · 규격" }, { value: "warranty", label: "하자 보수 기간" }];
const digits = (v: string) => v.replace(/\D/g, "").slice(0, 10);
// 서버 한도(quote AMOUNT_MAX)와 같아요. 금액 칸은 11자리까지 받아서, 넘는 값을 몰래 잘라 다른 금액으로 만들지 않고 막아요
const AMOUNT_MAX = 1_000_000_000;
const amountDigits = (v: string) => v.replace(/\D/g, "").slice(0, 11);
const OVER = "10억 원까지 넣을 수 있어요.";
const UNREAD = "말씀하신 금액을 읽지 못했어요. 금액을 직접 적어 주세요.";
const money = (v: string) => (v ? Number(v).toLocaleString("ko-KR") : "");

export function QuoteForm({ v, board, now, embedded = false, headExtra }: { v: VendorVisitV3; board: VendorQuoteBoard; now: string; /** 요청 흐름 페이지 안에 끼울 때: [가운데 폼 | 오른쪽 보내기 전 확인] */ embedded?: boolean; /** 가운데 머리 오른쪽에 더할 단추 */ headExtra?: ReactNode }) {
  const router = useRouter();
  const toast = useToast();
  const d = board.draft;
  const fixedVat = board.vat_modes.length === 1 ? (board.vat_modes[0] as Vat) : null;
  const simplified = board.tax_kind === "simplified";
  const [files, setFiles] = useState<QFile[]>(d?.files ?? []);
  const [amount, setAmount] = useState(d?.entered_amount != null ? String(d.entered_amount) : "");
  const [vat, setVat] = useState<Vat | null>((fixedVat ?? (d?.vat_mode as Vat | null)) ?? null);
  const [days, setDays] = useState(d?.days != null ? String(d.days) : "");
  const [valid, setValid] = useState(d?.valid_until ?? "");
  const [incl, setIncl] = useState<string[]>([d?.incl_removal ? "removal" : "", d?.incl_waste ? "waste" : "", d?.incl_moving ? "moving" : "", d?.incl_baseboard ? "baseboard" : "", d?.paper_spec ? "spec" : "", d?.warranty_months ? "warranty" : ""].filter(Boolean));
  const [spec, setSpec] = useState(d?.paper_spec ?? "");
  const [warranty, setWarranty] = useState(d?.warranty_months ? String(d.warranty_months) : "12");
  const [assistOpen, setAssistOpen] = useState(false);
  const [dragOn, setDragOn] = useState(false);
  const [mode, setMode] = useState<"file" | "direct">("file");
  const [dayOther, setDayOther] = useState(false);
  const [calc, setCalc] = useState<{ amount: number | null; vat: string | null; supply: number | null; vatWon: number | null; total: number | null }>({ amount: d?.entered_amount ?? null, vat: d?.vat_mode ?? null, supply: d?.supply ?? null, vatWon: d?.vat ?? null, total: d?.total ?? null });
  const [err, setErr] = useState<Record<string, string | undefined>>({});
  const [busy, setBusy] = useState<"save" | "send" | null>(null);
  const [uploading, setUploading] = useState(false);
  const [idem] = useState(newKey);
  const amountRef = useRef<HTMLInputElement>(null);
  const daysRef = useRef<HTMLInputElement>(null);
  const validRef = useRef<HTMLInputElement>(null);
  const b = v.booked;
  const today = dateSeoul(now);

  const body = (): Draft => ({
    file_ids: files.map((f) => f.file_id),
    measured_on: b?.day ?? null,
    entered_amount: amount ? Number(amount) : null,
    vat_mode: vat,
    days: days ? Number(days) : null,
    valid_until: valid || null,
    incl_removal: incl.includes("removal") ? true : null,
    incl_waste: incl.includes("waste") ? true : null,
    incl_moving: incl.includes("moving") ? true : null,
    incl_baseboard: incl.includes("baseboard") ? true : null,
    paper_spec: incl.includes("spec") && spec.trim() ? spec.trim() : null,
    warranty_months: incl.includes("warranty") ? Number(warranty) : null,
  });
  async function save(): Promise<boolean> {
    const out = await send<VendorQuoteBoard>("PUT", `/vendor/visits/${enc(v.id)}/quote`, body());
    const dr = out?.draft;
    if (dr) setCalc({ amount: dr.entered_amount, vat: dr.vat_mode, supply: dr.supply, vatWon: dr.vat, total: dr.total });
    return true;
  }

  // 금액 · 부가세가 바뀌면 잠시 뒤 임시 저장 → 계산 엔진 값으로 '믿집 계산'을 바꿔요
  // hold: 도우미가 말한 금액을 넣지 못한 까닭(한도 초과 · 못 읽음). 칸에는 옛 금액이 남아 있어서,
  // 업체가 금액 칸을 직접 고치거나 도우미가 맞는 금액을 넣기 전까지 저장 · 보내기를 모두 막아요(다른 칸을 고치거나 보내기에 실패해도 풀리지 않아요)
  const [hold, setHold] = useState<string | null>(null);
  const over = Number(amount) > AMOUNT_MAX || hold !== null;
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (!amount || !vat || over) return;
    const t = setTimeout(() => { save().catch(() => {}); }, 800);
    return () => clearTimeout(t);
  }, [amount, vat, over]);
  const calcFresh = calc.amount != null && String(calc.amount) === amount && calc.vat === vat && calc.total != null;

  async function pick(list: File[]) {
    const room = board.files_max - files.length;
    if (room <= 0) { setErr((e) => ({ ...e, files: `파일은 ${board.files_max}개까지 올릴 수 있어요.` })); return; }
    const bad = list.find((f) => !DOC_OK.test(f.name));
    if (bad) { setErr((e) => ({ ...e, files: `${bad.name} · PDF · 엑셀 · 사진만 올릴 수 있어요.` })); return; }
    setErr((e) => ({ ...e, files: undefined }));
    setUploading(true);
    try {
      const got: QFile[] = [];
      for (const f of list.slice(0, room)) {
        const o = await upload("quote_doc", f);
        got.push({ file_id: o.id, filename: o.filename, content_type: o.content_type, size: o.size, sort: files.length + got.length });
      }
      setFiles((x) => [...x, ...got]);
    } catch (e) {
      setErr((x) => ({ ...x, files: errorText(e) }));
    } finally {
      setUploading(false);
    }
  }

  function check(): boolean {
    const e: Record<string, string> = {};
    if (!files.length) e.files = "견적서 파일을 올려 주세요.";
    if (hold) e.amount = hold;
    else if (!amount || Number(amount) <= 0) e.amount = "견적 금액을 원 단위로 넣어 주세요.";
    else if (Number(amount) > AMOUNT_MAX) e.amount = OVER;
    if (!vat) e.vat = "부가세를 어떻게 적었는지 골라 주세요.";
    if (!days || Number(days) < 1 || Number(days) > board.days_max) e.days = `공사 기간을 1~${board.days_max}일로 넣어 주세요.`;
    if (!valid) e.valid = "유효기간을 골라 주세요.";
    else if (valid < today) e.valid = "유효기간은 오늘 뒤로 골라 주세요.";
    setErr(e);
    if (e.amount) amountRef.current?.focus();
    else if (e.days) daysRef.current?.focus();
    else if (e.valid) validRef.current?.focus();
    return !Object.keys(e).length;
  }

  async function onSave() {
    if (busy) return;
    if (over) { setErr((x) => ({ ...x, amount: hold ?? OVER })); amountRef.current?.focus(); return; }
    setBusy("save");
    try { await save(); toast.show("임시 저장했어요."); } catch (e) { setErr((x) => ({ ...x, form: errorText(e) })); } finally { setBusy(null); }
  }
  async function onSend() {
    if (busy || uploading || !check()) return;
    setBusy("send");
    try {
      await save();
      await send("POST", `/vendor/visits/${enc(v.id)}/quote/send`, undefined, { idem });
      toast.show("견적서를 보냈어요. 고객이 확정하면 알림으로 알려 드려요.");
      router.push("/vendor?tab=waiting");
    } catch (e) {
      setErr((x) => ({ ...x, form: errorText(e) }));
      setBusy(null);
    }
  }

  // 업체 도우미: 말로 적은 견적 내용을 칸에 옮겨요. 금액은 적은 숫자 그대로이고, 합계는 임시 저장 뒤 계산 엔진이 만들어요
  function assist(text: string): string {
    const got = parseQuote(text, today);
    const done: string[] = [];
    // 한도를 넘는 금액은 잘라 넣지 않고 비워 둬요
    const over = !!got.amount && got.amount > AMOUNT_MAX;
    if (got.amount && got.amount > 0 && !over) { setAmount(String(got.amount)); setHold(null); done.push(`금액 ${got.amount.toLocaleString("ko-KR")}원`); }
    if (got.vat && !fixedVat && (board.vat_modes as string[]).includes(got.vat)) { setVat(got.vat); done.push(`부가세 ${VAT_MODE_LABEL[got.vat]}`); }
    if (got.days && got.days >= 1 && got.days <= board.days_max) { setDays(String(got.days)); done.push(`공사 기간 ${got.days}일`); }
    if (got.valid && got.valid >= today) { setValid(got.valid); done.push(`유효기간 ${dateShort(got.valid)}`); }
    // 금액을 말했는데 못 넣었으면 알리고, 칸을 고칠 때까지 저장을 멈춰요(칸에 있던 옛 금액으로 저장 · 보내지 않게)
    const unread = !got.amount && SAID_AMOUNT.test(text);
    if (over || unread) setHold(over ? OVER : UNREAD);
    setErr({});
    const miss = over ? `금액은 10억 원을 넘어 넣지 않았어요.` : unread ? "금액은 읽지 못했어요. 금액 칸에 직접 적어 주세요." : "";
    if (!done.length) return miss || "금액 · 부가세 · 공사 기간 · 유효기간을 말해 주세요. 예: 견적 455만 원, 부가세 포함, 공사 3일, 12/17까지 유효";
    const filled = done.some((x) => x.startsWith("금액"));
    return `칸을 채웠어요: ${done.join(", ")}.${filled ? " 금액은 말씀하신 숫자 그대로예요." : ""}${miss ? ` ${miss}` : ""} 견적서 파일을 올리고 '고객에게 보내기'를 직접 눌러 주세요.`;
  }

  const due = v.next?.due_at;
  const checks: [string, string, boolean][] = [
    ["견적서 파일", files.length ? `${files.length}개` : "—", files.length > 0],
    ["견적 총액", amount ? won(Number(amount)) : "—", !!amount],
    ["공사 기간", days ? `${days}일` : "—", !!days],
    ["유효기간", valid ? dateShort(valid) : "—", !!valid],
    ["포함 항목", `${incl.length}개`, incl.length > 0],
  ];
  const doneN = checks.filter((c) => c[2]).length;
  // 보내기에 꼭 필요한 칸(서버 · check()와 같아요): 파일 · 총액 · 부가세 · 공사 기간 · 유효기간
  const missing = [files.length > 0, !!amount && !over, !!vat, !!days, !!valid].filter((ok) => !ok).length;
  const sendLabel = busy === "send" ? "보내는 중" : missing ? `${missing}개 더 채우면 보낼 수 있어요` : "고객에게 보내기";
  const sendBtn = (size: "md" | "lg", block = false) => <Button size={size} block={block} onClick={onSend} busy={busy === "send" || uploading} disabled={busy === "save" || missing > 0}>{sendLabel}</Button>;
  const saveBtn = (size: "md" | "lg", block = false) => <Button size={size} block={block} variant="secondary" onClick={onSave} busy={busy === "save"} disabled={busy === "send"}>{busy === "save" ? "저장하는 중" : "임시 저장"}</Button>;
  const dayPicked = DAY_PICK.some((o) => o.value === days);
  const dayMode = dayPicked ? days : days || dayOther ? "other" : null;
  const modes = (
    <div className={s.modes} role="tablist" aria-label="견적서 쓰는 방법">
      <button type="button" role="tab" className={s.mode} aria-selected={mode === "direct"} onClick={() => setMode("direct")}>화면에서 직접 쓰기<small>준비 중</small></button>
      <button type="button" role="tab" className={s.mode} aria-selected={mode !== "direct"} onClick={() => setMode("file")}>엑셀 · 파일로 보내기</button>
    </div>
  );
  const formBody = mode === "direct" ? <DirectDraft /> : (
    <>
      <section className={s.card} aria-labelledby="q-file">
        <h3 id="q-file" className={s.blockT}>견적서 파일<small>엑셀 · PDF · 사진 · 여러 개 올려도 돼요</small></h3>
        {files.map((f) => (
          <div key={f.file_id} className={s.fileRow}>
            <span className={`${s.ext} ${s[`ext${extOf(f.filename)}`] ?? ""}`} aria-hidden="true">{extOf(f.filename)}</span>
            <span className={s.fileTx}><b>{f.filename}</b><small className="mj-num">{sizeText(f.size)} · 업로드 완료</small></span>
            <a className={s.openBtn} href={`/api/files/${enc(f.file_id)}`} target="_blank" rel="noreferrer">열어 보기</a>
            <button type="button" className={s.x} onClick={() => setFiles((x) => x.filter((y) => y.file_id !== f.file_id))} aria-label={`${f.filename} 빼기`}><Icon name="close" size={16} /></button>
          </div>
        ))}
        <label className={`${s.drop} ${dragOn ? s.dropOn : ""}`} onDragOver={(e) => { e.preventDefault(); setDragOn(true); }} onDragLeave={() => setDragOn(false)} onDrop={(e) => { e.preventDefault(); setDragOn(false); const fl = Array.from(e.dataTransfer.files); if (fl.length) void pick(fl); }}>
          <input type="file" multiple className={s.dropIn} onChange={(e) => { const fl = Array.from(e.currentTarget.files ?? []); e.currentTarget.value = ""; if (fl.length) void pick(fl); }} />
          <Icon name="upload" size={18} />
          <span>{uploading ? "올리는 중" : <>파일을 끌어다 놓거나 <b>눌러서 골라요</b></>}</span>
        </label>
        {err.files ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.files}</p> : null}
      </section>

      <section className={s.card} aria-labelledby="q-core">
        <div className={s.cardH}>
          <h3 id="q-core" className={s.blockT}>고객 비교용 핵심 정보</h3>
          <button type="button" className={s.jj} aria-expanded={assistOpen} onClick={() => setAssistOpen((o) => !o)}><span>재재</span>말로 칸 채우기</button>
        </div>
        {assistOpen ? <AssistBox hint="견적 내용을 말로 적으면 칸을 채워요." examples={["견적 455만 원, 부가세 포함, 공사 3일, 12/17까지 유효"]} onText={assist} /> : null}
        <div className={s.two}>
          <Field ref={amountRef} label={simplified ? "받을 금액" : "견적 총액"} unit="원" num inputMode="numeric" placeholder="0" value={money(amount)} error={hold ?? err.amount} onChange={(e) => { const n = amountDigits(e.target.value); setAmount(n); setHold(null); setErr((x) => ({ ...x, amount: Number(n) > AMOUNT_MAX ? OVER : undefined })); }} />
          {fixedVat ? (
            <div className={s.fixed}><span className={s.lab}>부가세</span><b>{VAT_SHOW[fixedVat] ?? VAT_MODE_LABEL[fixedVat]}</b></div>
          ) : (
            <div>
              <Segmented legend="부가세" full options={VAT_ORDER.filter((m) => (board.vat_modes as string[]).includes(m)).map((m) => ({ value: m, label: VAT_SHOW[m] ?? m }))} value={vat} onChange={(x) => { setVat(x as Vat); setErr((e) => ({ ...e, vat: undefined })); }} />
              {err.vat ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.vat}</p> : null}
            </div>
          )}
          <div>
            <Segmented legend="공사 기간" full options={[...DAY_PICK, { value: "other", label: "직접" }]} value={dayMode} onChange={(x) => { if (x === "other") { setDayOther(true); setDays(""); } else { setDayOther(false); setDays(x); } setErr((e) => ({ ...e, days: undefined })); }} />
            {dayMode === "other" ? (
              <div className={s.dayOther}>
                <Field ref={daysRef} label="공사 기간 직접" hideLabel unit="일" num inputMode="numeric" placeholder="며칠" value={days} onChange={(e) => { setDays(digits(e.target.value).slice(0, 3)); setErr((x) => ({ ...x, days: undefined })); }} />
              </div>
            ) : null}
            {err.days ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.days}</p> : null}
          </div>
          <Segmented legend="하자 보수" full options={WARRANTY} value={warranty} onChange={setWarranty} />
          <Field ref={validRef} label="견적 유효기간" type="date" min={today} value={valid} error={err.valid} onChange={(e) => { setValid(e.target.value); setErr((x) => ({ ...x, valid: undefined })); }} />
          <div>
            <span className={s.lab}>포함했나요?</span>
            <div className={s.incl} role="group" aria-label="포함했나요?">
              {INCL.map((o) => {
                const on = incl.includes(o.value);
                return <button key={o.value} type="button" className={s.inc} aria-pressed={on} onClick={() => setIncl(on ? incl.filter((x) => x !== o.value) : [...incl, o.value])}><span className={s.box} aria-hidden="true">{on ? <Icon name="check" size={12} /> : null}</span>{o.label}</button>;
              })}
            </div>
          </div>
        </div>
        {incl.includes("spec") ? <Field label="벽지 제조사 · 규격" maxLength={60} value={spec} onChange={(e) => setSpec(e.target.value)} /> : null}
        {err.form ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err.form}</p> : null}
      </section>
    </>
  );
  const side = (
    <>
      <div className={s.sideHead}><h2 className={s.sideT}>보내기 전 확인</h2><b className={`${s.progN} mj-num`}>{doneN} / {checks.length}</b></div>
      <span className={s.prog} aria-hidden="true"><i style={{ width: `${(doneN / checks.length) * 100}%` }} /></span>
      <ul className={s.checks}>
        {checks.map(([k, val, ok]) => (
          <li key={k} className={ok ? s.ok : undefined}><span className={s.circle} aria-hidden="true">{ok ? <Icon name="check" size={10} /> : null}</span><span>{k}</span><b className="mj-num">{val}</b></li>
        ))}
      </ul>
      <div className={s.payBox}>
        <div className={s.pay}>
          <span className={s.payL}>고객이 낼 금액</span>
          <b className={`${s.payN} mj-num`}>{calcFresh && calc.total != null ? won(calc.total) : "—"}</b>
        </div>
        {calcFresh && calc.supply != null ? <p className={`${s.paySub} mj-num`}><span>공급가 · 부가세</span>{won(calc.supply)} · {won(calc.vatWon ?? 0)}</p> : null}
        {v.estimate_total != null ? <p className={`${s.paySub} mj-num`}><span>가견적</span>{won(v.estimate_total)}</p> : null}
      </div>
      {board.sent.length ? (
        <ul className={s.sent}>
          {board.sent.map((q) => <li key={q.id}><span>{q.sent_at ? `${dateShort(q.sent_at)} 보냄` : "보냄"}</span><b className="mj-num">{q.total != null ? won(q.total) : "—"}</b></li>)}
        </ul>
      ) : null}
      <div className={s.sideFoot}>
        {due ? <p className={s.deadline}><span>보내는 마감</span><b className="mj-num">{dueText(due, { now, relative: true })}</b></p> : null}
        <div className={s.webActs}>
          {sendBtn("md", true)}
          {saveBtn("md", true)}
        </div>
      </div>
    </>
  );
  const phone = (
    <div className={mode === "direct" ? s.hidden : s.phoneBar}>
      <BottomBar>
        {saveBtn("lg")}
        {sendBtn("lg")}
      </BottomBar>
    </div>
  );
  if (embedded) {
    return (
      <>
        <FlowCols step={5} title="견적서" extra={<>{headExtra}{modes}</>} right={side} rightLabel="보내기 전 확인">{formBody}</FlowCols>
        {phone}
      </>
    );
  }
  return (
    <>
      <Main>
        <div className={s.grid}>
          <div className={s.main}>{modes}{formBody}</div>
          <aside className={`${s.card} ${s.sideCard}`} aria-label="보내기 전 확인">{side}</aside>
        </div>
      </Main>
      {phone}
    </>
  );
}
