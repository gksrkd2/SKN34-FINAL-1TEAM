"use client";
// 최종견적서 올리기(12/2 #286): 자기 양식 파일 + 낼 금액 · 부가세 방식 · 끝난 날 → POST /vendor/deals/{id}/final-quotes.
// 공급가 · 부가세 · 합계는 믿집이 계산해요. 올린 버전은 바뀌지 않고, 다시 올리면 다음 버전이 돼요.
import { useState } from "react";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/Button";
import { Field, SelectField, TextArea } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { Segmented } from "@/components/ui/Segmented";
import { useToast } from "@/components/ui/Toast";
import type { JobV3 } from "@/lib/api/vendor";
import { errorText } from "@/lib/backend/client";
import { dateLong } from "@/lib/format";
import { enc, send, upload } from "../send";
import { VAT_MODE_LABEL } from "../text";
import s from "./jobs.module.css";

const DOC_OK = /\.(pdf|xlsx?|jpe?g|png|webp|heic)$/i;
type Doc = { id: string; filename: string };
// 견적서 칸과 같은 규칙: 숫자만 남겨 칸에 그대로 보여요('405만'을 쳐도 보이는 값이 보낼 값이에요)
const amountDigits = (v: string) => v.replace(/\D/g, "").slice(0, 10);

export function FinalQuoteForm({ job, base }: { job: JobV3; base: string }) {
  const router = useRouter();
  const toast = useToast();
  const days = [...job.work_days].sort();
  const [doneOn, setDoneOn] = useState(job.work_done_on ?? days[days.length - 1] ?? "");
  const [files, setFiles] = useState<Doc[]>([]);
  const [amount, setAmount] = useState("");
  const [mode, setMode] = useState<"included" | "excluded" | "exempt">("included");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);

  async function pick(list: File[]) {
    if (uploading) return; // 올리는 중에 또 고르면 10개 한도를 넘어요
    const bad = list.find((f) => !DOC_OK.test(f.name));
    if (bad) { setErr(`${bad.name} · PDF · 엑셀 · 사진만 올릴 수 있어요.`); return; }
    setErr(null);
    setUploading(true);
    try {
      const got: Doc[] = [];
      for (const f of list.slice(0, 10 - files.length)) {
        const o = await upload("quote_doc", f);
        got.push({ id: o.id, filename: o.filename });
      }
      setFiles((x) => [...x, ...got]);
    } catch (e) {
      setErr(errorText(e));
    } finally {
      setUploading(false);
    }
  }

  async function go() {
    if (busy || uploading) return;
    const won = Number(amount);
    if (!files.length) { setErr("최종견적서 파일을 올려 주세요."); return; }
    if (!amount) { setErr("낼 금액을 원 단위 숫자로 적어 주세요. 예: 4050000"); return; }
    if (!doneOn) { setErr("끝난 날을 골라 주세요."); return; }
    setBusy(true);
    setErr(null);
    try {
      await send("POST", `/vendor/deals/${enc(job.deal_id)}/final-quotes`, { file_ids: files.map((f) => f.id), entered_amount: won, vat_mode: mode, done_on: doneOn, note: note.trim() || null });
      toast.show("최종견적서를 보냈어요. 고객 재재 대화에 공정별로 모여요.");
      router.push(base);
    } catch (e) {
      setErr(errorText(e));
      setBusy(false);
    }
  }

  return (
    <div className={s.embed}>
      <section className={s.embedCard} aria-label="최종견적서 파일과 칸">
        <label className={s.fileBtn}>
          <input type="file" multiple accept=".pdf,.xls,.xlsx,image/*" hidden disabled={uploading} onChange={(e) => { void pick([...(e.target.files ?? [])]); e.target.value = ""; }} />
          <Icon name="upload" size={16} />{uploading ? "올리는 중…" : "최종견적서 파일 올리기(업체 양식 그대로)"}
        </label>
        {files.map((f) => <p key={f.id} className={s.fileRow}>{f.filename} <button type="button" onClick={() => setFiles((x) => x.filter((y) => y.id !== f.id))} aria-label={`${f.filename} 빼기`}>빼기</button></p>)}
        <Field label="낼 금액(원)" inputMode="numeric" value={amount} onChange={(e) => setAmount(amountDigits(e.target.value))} placeholder="예: 4050000" />
        <Segmented legend="적은 금액의 부가세" options={(["included", "excluded", "exempt"] as const).map((v) => ({ value: v, label: `부가세 ${VAT_MODE_LABEL[v]}` }))} value={mode} onChange={(v) => setMode(v as typeof mode)} full />
        {days.length ? <SelectField label="끝난 날" options={days.map((d) => ({ value: d, label: dateLong(d) }))} value={doneOn} onChange={(e) => setDoneOn(e.target.value)} /> : null}
        <TextArea label="남길 말" optional rows={2} maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
        <p className={s.note}>공급가 · 부가세 · 합계는 믿집이 계산해 고객에게 보여요. 추가 금액 · 하자는 고객과 직접 이야기해요.</p>
        {err ? <p className={s.err} role="alert"><Icon name="error" size={16} />{err}</p> : null}
        <Button size="lg" block busy={busy} disabled={uploading} onClick={() => void go()}>최종견적서 보내기</Button>
      </section>
    </div>
  );
}
