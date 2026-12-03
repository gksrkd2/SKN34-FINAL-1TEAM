"use client";
// 마루 · 타일 단가(목공처럼 기존 단가 묶음 길). 서버가 준 표준 행(PRICE_ROWS)마다 그 줄 단위당 단가를 넣어요(부가세 빼고).
// '저장하기' → PUT /vendor/prices/{trade}(고치는 중 묶음, 고객에게 안 써요) · '확인하고 쓰기' → POST …/confirm(몸통 없음, 고객 가견적에 써요).
// 아래 예시 금액은 서버 계산 엔진 값(example)만 보여요. 화면에서 곱하거나 부가세를 붙이지 않아요.
// 근거 파일: POST /files(kind=price_doc)로 올린 뒤 POST /vendor/price-files로 이 공정에 붙여요. 파일이 없으면 서버가 확인을 막아요(409 no_file).
import { useState } from "react";
import { Main, PageHead } from "@/components/site/Frame";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { FileDrop } from "@/components/ui/FileDrop";
import { FileRow } from "@/components/ui/FileRow";
import { Notice } from "@/components/ui/Notice";
import { useToast } from "@/components/ui/Toast";
import { errorText, type Schemas } from "@/lib/backend/client";
import { dateShort, won } from "@/lib/format";
import { tradeLabel } from "@/lib/labels";
import { enc, send, upload } from "../send";
import s from "./SetPriceForm.module.css";

type Prices = Schemas["PricesOut"];
type PriceFile = Schemas["PriceFileOut"];
const DOC_ACCEPT = "application/pdf,.xlsx,image/jpeg,image/png,image/heic"; // 서버 price_doc 형식과 같아요
const digits = (v: string) => v.replace(/\D/g, "").slice(0, 8);
const PRICE_MAX = 10_000_000;

/** 고치는 중 묶음(없으면 확인한 묶음) → 칸 값. 비우면 그 줄은 안 해요 */
function valuesOf(p: Prices): Record<string, string> {
  const lines = (p.draft ?? p.confirmed)?.lines ?? [];
  return Object.fromEntries(p.rows.map((r) => {
    const ln = lines.find((x) => x.key === r.key);
    return [r.key, ln?.unit_price != null ? String(ln.unit_price) : ""];
  }));
}

export function SetPriceForm({ trade, initial }: { trade: "floor" | "tile"; initial: Prices }) {
  const toast = useToast();
  const [p, setP] = useState(initial);
  const [vals, setVals] = useState(() => valuesOf(initial));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<"" | "save" | "confirm">("");
  const [err, setErr] = useState<string | null>(null);
  const [fileBusy, setFileBusy] = useState(false);
  const [fileErr, setFileErr] = useState<string | null>(null);
  const word = tradeLabel(trade);
  const over = p.rows.find((r) => vals[r.key] && Number(vals[r.key]) > PRICE_MAX);
  const lines = p.rows.flatMap((r) => (vals[r.key] ? [{ key: r.key, unit_price: Number(vals[r.key]) }] : []));
  const example = p.draft?.example ?? p.confirmed?.example ?? null;

  function apply(out: Prices) { setP(out); setVals(valuesOf(out)); setDirty(false); }

  async function save(): Promise<boolean> {
    if (busy) return false;
    if (over) { setErr(`'${over.name}' 단가는 1,000만 원까지 넣을 수 있어요.`); return false; }
    setBusy("save"); setErr(null);
    try {
      apply(await send<Prices>("PUT", `/vendor/prices/${trade}`, { lines }));
      return true;
    } catch (e) { setErr(errorText(e)); return false; } finally { setBusy(""); }
  }
  async function confirm() {
    if (busy) return;
    if (dirty && !(await save())) return;
    setBusy("confirm"); setErr(null);
    try {
      apply(await send<Prices>("POST", `/vendor/prices/${trade}/confirm`));
      toast.show(`${word} 단가를 고객 가견적에 써요`);
    } catch (e) { setErr(errorText(e)); } finally { setBusy(""); }
  }

  async function addFiles(list: File[]) {
    if (fileBusy) return;
    setFileBusy(true); setFileErr(null);
    try {
      for (const f of list) {
        const up = await upload("price_doc", f);
        const pf = await send<PriceFile>("POST", "/vendor/price-files", { file_id: up.id, trade });
        setP((x) => ({ ...x, files: [...x.files, pf] }));
      }
    } catch (e) { setFileErr(errorText(e)); } finally { setFileBusy(false); }
  }
  async function removeFile(id: string) {
    if (fileBusy) return;
    setFileBusy(true); setFileErr(null);
    try {
      await send("DELETE", `/vendor/price-files/${enc(id)}`);
      setP((x) => ({ ...x, files: x.files.filter((f) => f.file_id !== id) }));
    } catch (e) { setFileErr(errorText(e)); } finally { setFileBusy(false); }
  }
  const noFile = !p.files.length;

  return (
    <Main narrow>
      <PageHead title={`${word} 단가`} crumbs={[{ label: "업체 정보", href: "/vendor/profile" }, { label: `${word} 단가` }]} />
      <Notice tone="gray" title="줄마다 단위당 단가를 넣어요(부가세 빼고)">하지 않는 자재는 비워 두세요. 확인한 단가만 고객 가견적에 써요.</Notice>
      <section className={s.box} aria-label={`${word} 단가 줄`}>
        <ul className={s.rows}>
          {p.rows.map((r) => (
            <li key={r.key} className={s.row}>
              <Field id={`sp-${r.key}`} label={r.name} hint={`${r.unit}당`} num inputMode="numeric" unit="원" value={vals[r.key] ?? ""}
                placeholder="안 해요" onChange={(e) => { setVals((x) => ({ ...x, [r.key]: digits(e.target.value) })); setDirty(true); setErr(null); }} />
            </li>
          ))}
        </ul>
      </section>
      <section className={s.box} aria-labelledby="sp-files">
        <h2 id="sp-files" className={s.h2}>단가 근거 파일</h2>
        <p className={s.state}>예전 견적서 · 단가표를 올려 주세요. 확인하려면 한 개 이상 있어야 해요.</p>
        {p.files.length ? (
          <ul className={s.files}>
            {p.files.map((f) => (
              <li key={f.file_id}>
                <FileRow name={f.filename} size={f.size} note={dateShort(f.created_at)} href={`/api/files/${enc(f.file_id)}`}
                  action={<Button variant="text" gray disabled={fileBusy} onClick={() => { void removeFile(f.file_id); }}>빼기</Button>} />
              </li>
            ))}
          </ul>
        ) : null}
        <FileDrop kind="doc" label={`${word} 단가 근거 파일 올리기`} accept={DOC_ACCEPT} types="PDF · 엑셀 · 사진" busy={fileBusy} error={fileErr} onFiles={(fl) => { void addFiles(fl); }} />
      </section>
      <p className={s.state} role="status">
        {dirty ? "바꾼 단가가 있어요. 저장하거나 확인해 주세요."
          : p.draft ? "고치는 중이에요. 확인해야 고객 가견적에 써요."
          : p.confirmed?.confirmed_at ? `${dateShort(p.confirmed.confirmed_at)}에 확인했어요. 고객 가견적에 보여요.`
          : "아직 확인한 단가가 없어요."}
      </p>
      {example && !dirty ? (
        <p className={s.state}>고객에게 보이는 모습(예시 집) · 가견적 <b className="mj-num">{won(example.total)}</b>(부가세 포함)</p>
      ) : null}
      {err ? <p className="mj-error" role="alert">{err}</p> : null}
      <div className={s.actions}>
        <Button size="lg" variant="secondary" busy={busy === "save"} disabled={!!busy || !dirty} onClick={() => { void save(); }}>저장하기</Button>
        <Button size="lg" busy={busy === "confirm"} disabled={!!busy || fileBusy || noFile || (!dirty && !p.draft) || !lines.length} onClick={() => { void confirm(); }}>확인하고 쓰기</Button>
      </div>
    </Main>
  );
}
