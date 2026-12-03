"use client";
// 실측 견적서 '화면에서 직접 쓰기'(시안 2026-11-29 · 준비 중): 공간별 시공 범위 · 견적 항목 · 공사 조건 · 현장 메모 · 파일 첨부 모양만 보여요.
// 칸은 적을 수 있지만 저장 · 보내기는 하지 않아요. 금액(줄 금액 · 합계 · 부가세)은 계산 엔진이 만들어야 해서 '—'로 둬요(화면은 더하지 않아요).
// 실측 견적서는 지금 '파일 + 칸'으로만 보내요(팀 규칙: 업체 실측 견적서는 줄로 바꾸지 않는다). 쓰려면 서버 계산 · 저장을 먼저 정해야 해요.
import { useState } from "react";
import { Icon } from "@/components/ui/Icon";
import { Segmented } from "@/components/ui/Segmented";
import { Switch } from "@/components/ui/Switch";
import s from "./direct.module.css";

const ROOMS = ["거실", "안방", "작은방1", "작은방2", "주방", "현관 · 복도"];
const GROUPS: { key: string; title: string; rows: { name: string; spec: string; unit: string }[] }[] = [
  { key: "material", title: "자재비", rows: [{ name: "실크 벽지 (벽)", spec: "제조사 · 규격", unit: "롤" }, { name: "합지 벽지 (천장)", spec: "제조사 · 규격", unit: "롤" }, { name: "소폭지 · 풀 · 부자재", spec: "", unit: "식" }] },
  { key: "labor", title: "인건비", rows: [{ name: "도배사", spec: "인원 × 일", unit: "품" }] },
  { key: "etc", title: "기타", rows: [{ name: "기존 벽지 철거", spec: "", unit: "식" }, { name: "폐기물 처리", spec: "", unit: "식" }] },
];
const TAGS = ["곰팡이", "균열", "들뜸", "걸레받이 교체", "몰딩 · 문틀 마감", "콘센트 · 스위치 커버", "가구 이동"];

export function DirectDraft() {
  const [rooms, setRooms] = useState(() => ROOMS.map((n) => ({ name: n, wall: true, ceil: n !== "주방", memo: "" })));
  const [groups, setGroups] = useState(() => GROUPS.map((g) => ({ ...g, rows: g.rows.map((r) => ({ ...r, qty: "", price: "" })) })));
  const [feeOff, setFeeOff] = useState(true);
  const [days, setDays] = useState("2");
  const [crew, setCrew] = useState("2");
  const [warranty, setWarranty] = useState("12");
  const [deposit, setDeposit] = useState("30");
  const [tags, setTags] = useState<string[]>([]);
  const [memo, setMemo] = useState("");

  const setRoom = (i: number, k: "wall" | "ceil" | "memo", v: boolean | string) => setRooms((xs) => xs.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  const setRow = (gi: number, ri: number, k: "name" | "spec" | "qty" | "unit" | "price", v: string) =>
    setGroups((gs) => gs.map((g, a) => (a === gi ? { ...g, rows: g.rows.map((r, b) => (b === ri ? { ...r, [k]: v } : r)) } : g)));
  const addRow = (gi: number) => setGroups((gs) => gs.map((g, a) => (a === gi ? { ...g, rows: [...g.rows, { name: "", spec: "", unit: "식", qty: "", price: "" }] } : g)));
  const num = (v: string) => v.replace(/\D/g, "").slice(0, 10);
  const money = (v: string) => (v ? Number(v).toLocaleString("ko-KR") : "");

  return (
    <div className={s.grid}>
      <div className={s.scroll}>
        <section className={s.card} aria-labelledby="d-room">
          <h2 id="d-room" className={s.cardT}><span className={s.no}>1</span>공간별 시공 범위</h2>
          <table className={s.rooms}>
            <thead><tr><th scope="col">공간</th><th scope="col">벽</th><th scope="col">천장</th><th scope="col">메모</th></tr></thead>
            <tbody>
              {rooms.map((r, i) => (
                <tr key={r.name}>
                  <th scope="row">{r.name}</th>
                  <td><input type="checkbox" className={s.cb} checked={r.wall} onChange={(e) => setRoom(i, "wall", e.target.checked)} aria-label={`${r.name} 벽`} /></td>
                  <td><input type="checkbox" className={s.cb} checked={r.ceil} onChange={(e) => setRoom(i, "ceil", e.target.checked)} aria-label={`${r.name} 천장`} /></td>
                  <td><input className={s.in} value={r.memo} maxLength={60} onChange={(e) => setRoom(i, "memo", e.target.value)} aria-label={`${r.name} 메모`} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className={s.card} aria-labelledby="d-items">
          <h2 id="d-items" className={s.cardT}><span className={s.no}>2</span>견적 항목</h2>
          {groups.map((g, gi) => (
            <div key={g.key} className={s.group}>
              <div className={s.groupH}><b>{g.title}</b><span className="mj-num">—</span></div>
              <div className={s.itemHead}><span>항목</span><span>규격 · 메모</span><span>수량</span><span>단위</span><span>단가</span><span>금액</span></div>
              {g.rows.map((r, ri) => (
                <div key={ri} className={s.item}>
                  <input className={s.in} value={r.name} placeholder="항목" onChange={(e) => setRow(gi, ri, "name", e.target.value)} aria-label="항목" />
                  <input className={s.in} value={r.spec} placeholder="규격 · 메모" onChange={(e) => setRow(gi, ri, "spec", e.target.value)} aria-label="규격 · 메모" />
                  <input className={`${s.in} ${s.r} mj-num`} value={r.qty} inputMode="numeric" onChange={(e) => setRow(gi, ri, "qty", num(e.target.value))} aria-label="수량" />
                  <input className={s.in} value={r.unit} onChange={(e) => setRow(gi, ri, "unit", e.target.value)} aria-label="단위" />
                  <input className={`${s.in} ${s.r} mj-num`} value={money(r.price)} inputMode="numeric" onChange={(e) => setRow(gi, ri, "price", num(e.target.value))} aria-label="단가" />
                  <span className={`${s.amt} mj-num`}>—</span>
                </div>
              ))}
              <button type="button" className={s.add} onClick={() => addRow(gi)}><Icon name="plus" size={14} />{g.title} 항목</button>
            </div>
          ))}
          <div className={s.feeBox}><Switch label="실측 출장비 빼 주기" checked={feeOff} onChange={setFeeOff} /></div>
        </section>

        <section className={s.card} aria-labelledby="d-cond">
          <h2 id="d-cond" className={s.cardT}><span className={s.no}>3</span>공사 조건</h2>
          <div className={s.two}>
            <Segmented legend="공사 기간" full options={[{ value: "1", label: "1일" }, { value: "2", label: "2일" }, { value: "3", label: "3일" }]} value={days} onChange={setDays} />
            <Segmented legend="투입 인원" full options={[{ value: "1", label: "1명" }, { value: "2", label: "2명" }, { value: "3", label: "3명" }]} value={crew} onChange={setCrew} />
            <Segmented legend="하자 보수" full options={[{ value: "6", label: "6개월" }, { value: "12", label: "1년" }, { value: "24", label: "2년" }]} value={warranty} onChange={setWarranty} />
            <Segmented legend="계약금" full options={[{ value: "0", label: "없음" }, { value: "10", label: "10%" }, { value: "30", label: "30%" }, { value: "50", label: "50%" }]} value={deposit} onChange={setDeposit} />
            <label className={s.lab}><span>견적 유효기간</span><input type="date" className={s.in} /></label>
            <label className={s.lab}><span>가능한 공사 시작일</span><input className={s.in} placeholder="예: 12월 둘째 주" /></label>
          </div>
        </section>

        <section className={s.card} aria-labelledby="d-memo">
          <h2 id="d-memo" className={s.cardT}><span className={s.no}>4</span>현장 메모 · 사진</h2>
          <div className={s.tags}>
            {TAGS.map((t) => {
              const on = tags.includes(t);
              return <button key={t} type="button" className={s.tag} aria-pressed={on} onClick={() => setTags(on ? tags.filter((x) => x !== t) : [...tags, t])}>{t}</button>;
            })}
          </div>
          <textarea className={s.area} rows={3} maxLength={500} value={memo} onChange={(e) => setMemo(e.target.value)} aria-label="현장 메모" />
          <div className={s.photos}>
            <span className={s.ph} />
            <span className={s.ph} />
            <span className={s.phAdd}><Icon name="plus" size={18} />사진</span>
          </div>
        </section>

        <section className={s.card} aria-labelledby="d-file">
          <div className={s.fileH}>
            <h2 id="d-file" className={s.cardT}><span className={s.no}>5</span>업체 견적서 파일 첨부<small>선택</small></h2>
            <span className={s.soon}>준비 중</span>
          </div>
        </section>
      </div>

      <aside className={s.side} aria-label="견적 합계">
        <div className={s.sideCard}>
          <div className={s.sideH}><b>견적 합계</b><span className={s.soon}>준비 중</span></div>
          <dl className={s.sum}>
            {["자재비", "인건비", "기타", "출장비 차감", "부가세"].map((k) => <div key={k}><dt>{k}</dt><dd className="mj-num">—</dd></div>)}
          </dl>
          <div className={s.total}><span>고객이 낼 금액</span><b className="mj-num">—</b></div>
          <button type="button" className={s.sendOff} disabled>고객에게 보내기</button>
          <div className={s.two}>
            <button type="button" className={s.btnOff} disabled>고객 화면 미리보기</button>
            <button type="button" className={s.btnOff} disabled>임시 저장</button>
          </div>
        </div>
      </aside>
    </div>
  );
}
