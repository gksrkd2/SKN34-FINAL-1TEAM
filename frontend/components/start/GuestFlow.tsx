"use client";
// 인테리어 시작(12/2 시안 H05 · H03 · H07 · H08 · H06 · H04): 재재 채팅 틀에서 카드로 하나씩 묻고, 답은 오른쪽 '재재 노트'에 쌓여요.
// - 순서: (공사를 안 골랐으면) 원하는 공사 → (말에서 못 읽었으면) 지역 · 공사할 때 집 → 공사 이름 → 넓이 → 공종 카드(탭, 아무 순서) → 시작 희망 → 시장견적서.
// - 노트 줄을 누르면 그 카드로 돌아가 고쳐요. 질문 옆 '!'는 쉬운 말, '그림으로 보기'는 오른쪽 칸에 백과 그림 한 장.
// - 손님은 서버 AI를 부르지 않아요. 아래 입력 칸 말은 규칙(readLine)으로 값만 읽어요. 금액은 POST /guest/standard(계산 엔진) 값 그대로예요.
// - 손님: 답은 이 기기에만(mj_guest_v3). 시장견적서는 줄 2개만 열고 나머지는 흐리게 → '가입하고 업체 보기'(가입하면 같은 답으로 내 공사).
//   로그인한 고객: 같은 카드, 마지막 단추가 '이대로 내 공사 만들기'(POST /projects) → 재재 화면.
import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { JoinDialog } from "@/components/auth/JoinDialog";
import { Jaejae } from "@/components/secretary/Jaejae";
import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { Money } from "@/components/ui/Money";
import { Segmented } from "@/components/ui/Segmented";
import type { Region } from "@/lib/api/project";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { dateLong, numText, wonFull } from "@/lib/format";
import { calcGuest } from "@/lib/guest/api";
import { EMPTY_DRAFT, FACES, PYEONG_M2, checkDraft, placeText, pyeongToM2, toHomeInfo, type Face, type InfoDraft, type InfoErrors, type MokItem } from "@/lib/guest/info";
import { tradeLines } from "@/lib/guest/market";
import { draftOf, readGuest, writeGuest } from "@/lib/guest/store";
import { termByName, termHref, type Term } from "@/lib/guide";
import { tradeLabel } from "@/lib/labels";
import { DateSheet } from "./DateSheet";
import { RegionSheet } from "./RegionSheet";
import { RoomPick } from "./RoomPick";
import { readLine } from "./StartChat";
import { TRADE_ORDER, readTrades, takeIntro, type StartIntro, type TradeKey } from "./intro";
import s from "./GuestFlow.module.css";

type Stage = "trades" | "home" | "name" | "area" | "work" | "start" | "quote";
const STAGES: Stage[] = ["trades", "home", "name", "area", "work", "start", "quote"];
const DEFAULT_TITLE = "내 집 공사";
type Opt = { key: string; label: string; sub: string; soon?: boolean };
type Q = { id: string; title: string; sub?: string; terms?: string[]; note?: string };
type Market = Schemas["V2MqPartsOut"];
type QuoteState = { kind: "loading" } | { kind: "error"; msg: string } | { kind: "ok"; m: Market; partial: boolean };

const picked = (d: InfoDraft): TradeKey[] => TRADE_ORDER.filter((k) => (k === "mokgong" ? d.mok : k === "floor" ? d.flo : !!d.dobae));
const withTrades = (d: InfoDraft, ks: TradeKey[]): InfoDraft => {
  const flo = ks.includes("floor");
  return { ...d, mok: ks.includes("mokgong"), flo, floor: flo ? d.floor ?? "maru" : d.floor, dobae: ks.includes("dobae") };
};
/** 공종 카드에서 그 공정이 다 찼는지(그 공정 칸 오류만) */
const TRADE_KEYS: Record<TradeKey, (keyof InfoErrors)[]> = { mokgong: ["mokgong", "mokSpaces"], floor: ["floor"], dobae: ["grade", "spaces", "faces"] };
const tradeErrors = (d: InfoDraft, k: TradeKey) => { const e = checkDraft(d); return TRADE_KEYS[k].map((x) => e[x]).filter((x): x is string => !!x); };
const pyText = (m2: string) => { const n = Number(m2); return m2.trim() && Number.isFinite(n) && n > 0 ? (Math.round((n / PYEONG_M2) * 10) / 10).toFixed(1) : null; };
const MOK_OPTS: Opt[] = [
  { key: "molding", label: "몰딩", sub: "천장과 벽이 만나는 띠" }, { key: "base", label: "걸레받이", sub: "바닥과 벽이 만나는 띠" },
  { key: "door", label: "문 · 문틀", sub: "방문과 문틀을 새로" }, { key: "flatten", label: "벽 평탄화", sub: "울퉁불퉁한 벽을 고르게" },
];
const MOK_WORD: Record<string, string> = { molding: "몰딩", base: "걸레받이", door: "문 · 문틀", flatten: "벽 평탄화" };
const KIND_WORD: Record<string, string> = { dobae: "도배", mokgong: "목공", common: "공통", oos: "그 밖의 공사" };

/** 노트 · 말풍선에 쓰는 공정별 답 한 줄 */
function tradeAnswer(d: InfoDraft, k: TradeKey): string {
  if (k === "mokgong") return [d.mokgong.map((x) => MOK_WORD[x]).join(" · "), d.mokScope === "partial" ? "부분" : "전체"].filter(Boolean).join(" · ");
  if (k === "floor") return d.floor === "maru" ? "강마루" : "";
  return [d.grade === "economy" ? "합지" : d.grade === "basic" ? "실크" : "", d.scope === "partial" ? "부분" : "전체"].filter(Boolean).join(" · ");
}

export function GuestFlow({ regions, today, member, mock }: { regions: Region[]; today: string; member: boolean; mock: boolean }) {
  const router = useRouter();
  const [d, setD] = useState<InfoDraft>(EMPTY_DRAFT);
  const [intro, setIntro] = useState<StartIntro | null>(null);
  const [ready, setReady] = useState(false);
  /** 물을 카드(처음에 정해요): 홈에서 공사를 골랐으면 '원하는 공사', 말에서 지역 · 집을 읽었으면 '지역 · 집'은 건너뛰어요 */
  const [order, setOrder] = useState<Stage[]>(STAGES);
  /** 답한 카드(말풍선 순서) */
  const [done, setDone] = useState<Stage[]>([]);
  /** 지금 고치는 카드(노트를 눌렀을 때). 없으면 아직 안 답한 첫 카드 */
  const [edit, setEdit] = useState<Stage | null>(null);
  const [tab, setTab] = useState<TradeKey>("mokgong");
  const [tdone, setTdone] = useState<TradeKey[]>([]);
  const [tips, setTips] = useState<string[]>([]);
  const [term, setTerm] = useState<Term | null>(null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [sheet, setSheet] = useState<null | "region" | "date">(null);
  const [unit, setUnit] = useState<"m2" | "py">("m2");
  const [py, setPy] = useState("");
  const [tried, setTried] = useState(false);
  const [quote, setQuote] = useState<QuoteState>({ kind: "loading" });
  const [qTry, setQTry] = useState(0);
  const [join, setJoin] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [said, setSaid] = useState<{ me: string; bot: string }[]>([]);

  // 처음 한 번: 홈에서 고른 공사 · 한 줄(있으면) + 이 기기에 둔 답
  useEffect(() => {
    const g = readGuest();
    const base = g ? draftOf(g) : EMPTY_DRAFT;
    const it = takeIntro();
    setIntro(it);
    setD(base);
    setOrder(STAGES.filter((x) => (x === "trades" ? !picked(base).length : x === "home" ? !base.sgg || base.occupied == null : true)));
    const first = picked(base)[0];
    if (first) setTab(first);
    setReady(true);
  }, []);

  const set = (p: Partial<InfoDraft>) => setD((x) => { const n = { ...x, ...p }; writeGuest(n); return n; });
  const ks = picked(d);
  const stage: Stage = edit ?? order.find((x) => !done.includes(x)) ?? "quote";
  const place = placeText(regions, d);

  // 대화 칸 안에서만 옮겨요(scrollIntoView는 화면 전체까지 밀어 폰에서 틀이 어긋나요)
  const logRef = useRef<HTMLDivElement>(null);
  useEffect(() => { const el = logRef.current; el?.scrollTo({ top: el.scrollHeight, behavior: "smooth" }); }, [stage, done.length, said.length, tab]);
  // 시장견적서가 오면 카드 머리(합계)가 보이게(카드가 길어 끝으로 내리면 합계가 가려요)
  const quoteTop = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = logRef.current, card = quoteTop.current;
    if (quote.kind === "ok" && el && card) el.scrollTo({ top: card.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 12, behavior: "smooth" });
  }, [quote.kind]);
  // 시장견적서 카드에 오면 계산 엔진에 물어요
  const quoteKey = stage === "quote" ? JSON.stringify(toHomeInfo(d)) : "";
  useEffect(() => {
    if (!quoteKey) return;
    let live = true;
    setQuote({ kind: "loading" });
    const info = JSON.parse(quoteKey) as ReturnType<typeof toHomeInfo>;
    calcGuest(info, mock)
      .then((r) => { if (live) setQuote(r.market?.parts.length ? { kind: "ok", m: r.market, partial: info.scope === "partial" || info.mokgong_scope === "partial" } : { kind: "error", msg: "시장견적서를 만들지 못했어요." }); })
      .catch((e) => { if (live) setQuote({ kind: "error", msg: errorText(e) }); });
    return () => { live = false; };
  }, [quoteKey, mock, qTry]);

  /** 카드 다 적음 → 다음 카드 */
  function finish(st: Stage) {
    setTried(false);
    setTips([]);
    setDone((x) => (x.includes(st) ? x : [...x, st]));
    setEdit(null);
  }
  /** 노트 줄 → 그 카드로(고치기) */
  function goEdit(st: Stage, t?: TradeKey) {
    setEdit(st);
    if (t) setTab(t);
    setTerm(null);
    setNoteOpen(false);
  }

  // ── 노트(오른쪽) ──
  const rows: { k: string; v: string; st: Stage; t?: TradeKey }[] = [
    { k: "원하는 공사", v: ks.map(tradeLabel).join(" · "), st: "trades" },
    { k: "지역", v: place.split(" ").at(-1) ?? "", st: "home" },
    { k: "공사할 때 집", v: d.occupied == null ? "" : d.occupied ? "살면서 공사" : "빈 집", st: "home" },
    { k: "공사 이름", v: done.includes("name") ? d.title || DEFAULT_TITLE : "", st: "name" },
    { k: "넓이", v: done.includes("area") && d.area ? `${d.basis === "exclusive" ? "전용" : "공급"} ${d.area}㎡${pyText(d.area) ? ` · ${pyText(d.area)}평` : ""}` : "", st: "area" },
    ...ks.map((t) => ({ k: tradeLabel(t), v: tdone.includes(t) ? tradeAnswer(d, t) : "", st: "work" as Stage, t })),
    { k: "시작 희망", v: done.includes("start") ? (d.start ? dateLong(d.start, today) : "아직 몰라요") : "", st: "start" },
  ];
  const asking = (r: (typeof rows)[number]) => r.st === stage && (stage !== "work" || r.t === tab) && (stage !== "home" || !r.v);
  const filled = rows.filter((r) => r.v).length;
  const phase = stage === "trades" ? 0 : stage === "quote" ? 2 : 1;
  const note = (
    <div className={s.note}>
      <h2 className={s.noteT}>재재 노트</h2>
      <p className={s.sd}>{["원하는 공사", "우리 집", "시장견적서"].map((t, i) => <span key={t}>{i ? " → " : ""}{i === phase ? <b>{i + 1} {t}</b> : `${i + 1} ${t}`}</span>)}</p>
      <div className={s.qp} aria-hidden="true"><i style={{ width: `${Math.round((filled / rows.length) * 100)}%` }} /></div>
      <ul className={s.nt}>
        {rows.map((r) => {
          const now = asking(r);
          return (
            <li key={r.k}>
              <button type="button" className={now ? s.now : r.v ? undefined : s.todo} onClick={() => goEdit(r.st, r.t)} aria-label={`${r.k} ${now ? "묻는 중" : r.v || "아직"} · 고치기`}>
                <span>{r.k}</span><b>{now ? "묻는 중…" : r.v || "—"}</b>
              </button>
            </li>
          );
        })}
      </ul>
      <p className={s.sd}>{stage === "quote" ? "✓ 다 적었어요 · 가입하면 이 노트가 '내 공사'로 저장돼요" : ks.length > 1 ? `항목을 누르면 고칠 수 있어요 · ${ks.map(tradeLabel).join(" · ")}는 아무 순서로` : "항목을 누르면 고칠 수 있어요"}</p>
    </div>
  );
  const termView = term ? (
    <div className={s.tpn}>
      <button type="button" className={s.back} onClick={() => setTerm(null)}>← 재재 노트로</button>
      <small>백과 · {KIND_WORD[term.trade] ?? "공통"}</small>
      <h2>{term.term}</h2>
      <p className={s.e}>{term.easy}</p>
      {term.images[0] ? <img src={term.images[0].src} alt={`${term.term} ${term.images[0].kind}`} width={400} height={300} /> : null}
      <p className={s.k}>고를 때</p>
      <p>{term.tip}</p>
      <a className={s.more} href={termHref(term)} target="_blank" rel="noopener noreferrer">백과에서 더 보기 ↗</a>
    </div>
  ) : null;

  // ── '!' 쉬운 말 ──
  function tipBox(q: Q) {
    if (!tips.includes(q.id)) return null;
    const list = (q.terms ?? []).map((n) => termByName(n)).filter((t): t is Term => !!t);
    return (
      <div className={s.tip2} id={`tip-${q.id}`}>
        {list.map((t) => <p key={t.id}><b>{t.term}</b> {t.easy}{t.images.length ? <button type="button" className={s.mo} onClick={() => { setTerm(t); setNoteOpen(true); }}>그림으로 보기 ›</button> : null}</p>)}
        {q.note ? <p>{q.note}</p> : null}
      </div>
    );
  }
  function qHead(q: Q) {
    const has = !!(q.terms?.length || q.note);
    const on = tips.includes(q.id);
    return (
      <>
        <h3 className={s.hq}>{q.title}{has ? <button type="button" className={s.tipi} aria-expanded={on} aria-controls={`tip-${q.id}`} aria-label={`${q.title} 쉬운 말`} onClick={() => setTips((x) => (on ? x.filter((y) => y !== q.id) : [...x, q.id]))}>!</button> : null}</h3>
        {q.sub ? <p className={s.qs}>{q.sub}</p> : null}
        {tipBox(q)}
      </>
    );
  }
  function opts(list: Opt[], value: string[], onPick: (k: string) => void, one: boolean, label: string) {
    return (
      <div className={s.ck} role="group" aria-label={label}>
        {list.map((o) => {
          const on = value.includes(o.key);
          return (
            <button key={o.key} type="button" className={`${s.cko} ${one ? s.rd : ""} ${on ? s.on : ""}`} aria-pressed={on} disabled={o.soon} onClick={() => onPick(o.key)}>
              <span className={s.bx} aria-hidden="true">✓</span><span><b>{o.label}</b><small>{o.sub}</small></span>
            </button>
          );
        })}
      </div>
    );
  }
  const errLine = (m?: string | null) => (m ? <p className={s.fieldErr} role="alert"><Icon name="error" size={16} />{m}</p> : null);

  // ── 카드 ──
  const e = checkDraft(d);
  function card(st: Stage): ReactNode {
    if (st === "trades") {
      return (
        <div className={s.card}>
          <div className={s.ch}><span className={s.chip}>원하는 공사</span></div>
          {qHead({ id: "trades", title: "어떤 공사를 하세요?", sub: "여러 개 골라도 돼요 · 욕실 · 타일은 준비 중이에요" })}
          {opts([{ key: "mokgong", label: "목공", sub: "몰딩 · 걸레받이 · 문" }, { key: "floor", label: "마루", sub: "강마루" }, { key: "dobae", label: "도배", sub: "실크 · 합지" }], ks,
            (k) => set(withTrades(d, ks.includes(k as TradeKey) ? ks.filter((x) => x !== k) : [...ks, k as TradeKey])), false, "원하는 공사")}
          {tried && !ks.length ? errLine("하고 싶은 공사를 하나 이상 골라 주세요.") : null}
          <div className={s.nav}><span className={s.cnt}>{ks.length ? `${ks.length}개 골랐어요` : ""}</span>
            <Button onClick={() => { if (!ks.length) { setTried(true); return; } setTab(ks.includes(tab) ? tab : ks[0]);
              const keep = tdone.filter((y) => ks.includes(y));
              setTdone(keep);
              // 새로 고른 공사가 있으면 공종 카드를 다시 물어요
              if (ks.some((y) => !keep.includes(y))) setDone((x) => x.filter((y) => y !== "work"));
              finish("trades"); }}>다음</Button></div>
        </div>
      );
    }
    if (st === "home") {
      return (
        <div className={s.card}>
          <div className={s.ch}><span className={s.chip}>우리 집</span></div>
          {qHead({ id: "region", title: "어느 지역 집이에요?", sub: "시 · 군 · 구까지만 받아요" })}
          <button type="button" className={`${s.fin} ${tried && e.region ? s.bad : ""}`} onClick={() => setSheet("region")}><span className={place ? undefined : s.ph}>{place || "지역 고르기"}</span><Icon name="chevron-down" size={18} /></button>
          {tried ? errLine(e.region) : null}
          <div className={s.qq}>
            {qHead({ id: "occupied", title: "공사할 때 집에 사세요?", note: "빈 집은 짐이 없어 바로 시작해요. 살면서 공사하면 짐을 방마다 옮기며 나눠 해서 기간이 늘 수 있어요." })}
            {opts([{ key: "yes", label: "살면서 공사", sub: "짐을 옮기며 나눠 해요" }, { key: "no", label: "빈 집", sub: "짐 없이 바로 해요" }], d.occupied == null ? [] : [d.occupied ? "yes" : "no"], (k) => set({ occupied: k === "yes" }), true, "공사할 때 집")}
            {tried ? errLine(e.occupied) : null}
          </div>
          <div className={s.nav}><span className={s.cnt} /><Button onClick={() => { if (e.region || e.occupied) { setTried(true); return; } finish("home"); }}>다음</Button></div>
        </div>
      );
    }
    if (st === "name") {
      const nameDone = () => { if (!d.title?.trim()) set({ title: DEFAULT_TITLE }); finish("name"); };
      return (
        <div className={s.card}>
          <div className={s.ch}><span className={s.chip}>우리 집</span></div>
          {qHead({ id: "name", title: "공사 이름을 정해 주세요", sub: `비워 두면 '${DEFAULT_TITLE}'로 저장돼요 · 나중에 바꿀 수 있어요` })}
          <label htmlFor="gf-title" className="mj-sr">공사 이름</label>
          <input id="gf-title" className={s.fin} maxLength={20} value={d.title ?? ""} placeholder={DEFAULT_TITLE} autoComplete="off"
            onChange={(ev) => set({ title: ev.target.value })} onKeyDown={(ev) => { if (ev.key === "Enter" && !ev.nativeEvent.isComposing) { ev.preventDefault(); nameDone(); } }} />
          <div className={s.nav}><span className={s.cnt} /><Button onClick={nameDone}>다음</Button></div>
        </div>
      );
    }
    if (st === "area") {
      const areaM2 = unit === "py" ? pyeongToM2(py) : null;
      const pt = pyText(d.area);
      return (
        <div className={s.card}>
          <div className={s.ch}><span className={s.chip}>우리 집</span></div>
          {qHead({ id: "area", title: "집 넓이가 얼마예요?", sub: "관리비 고지서나 계약서에 있어요", terms: ["공급면적", "전용면적"] })}
          <Segmented legend="면적 기준" hideLegend full value={d.basis} onChange={(v) => set({ basis: v === "exclusive" ? "exclusive" : "supply" })}
            options={[{ value: "supply", label: "공급면적" }, { value: "exclusive", label: "전용면적" }]} />
          <div className={s.arow}>
            <label htmlFor="gf-area" className="mj-sr">{`${d.basis === "exclusive" ? "전용" : "공급"}면적(${unit === "py" ? "평" : "㎡"})`}</label>
            <input id="gf-area" className={`${s.fin} ${tried && e.area ? s.bad : ""}`} inputMode="decimal" maxLength={8} value={unit === "py" ? py : d.area}
              onChange={(ev) => { const v = ev.target.value; if (unit === "m2") set({ area: v }); else { setPy(v); set({ area: pyeongToM2(v) ?? "" }); } }} />
            <Segmented legend="면적 단위" hideLegend value={unit} onChange={(v) => {
              const next = v === "py" ? "py" : "m2";
              if (next === "py") setPy(pt ?? "");
              setUnit(next);
            }} options={[{ value: "m2", label: "㎡" }, { value: "py", label: "평" }]} />
          </div>
          <p className={s.fnote}>{areaM2 && d.area ? `${py.trim()}평 × ${PYEONG_M2} ≈ ${d.area}㎡` : pt ? `약 ${pt}평이에요 · ${d.basis === "exclusive" ? "전용" : "공급"} 기준` : " "}</p>
          {tried ? errLine(e.area) : null}
          <div className={s.nav}><span className={s.cnt} /><Button onClick={() => { if (e.area) { setTried(true); return; } finish("area"); }}>다음</Button></div>
        </div>
      );
    }
    if (st === "work") return workCard();
    if (st === "start") {
      return (
        <div className={s.card}>
          <div className={s.ch}><span className={s.chip}>우리 집</span></div>
          {qHead({ id: "start", title: "공사는 언제 시작하고 싶으세요?" })}
          {opts([{ key: "none", label: "아직 몰라요", sub: "업체와 이야기하며 정해요" }, { key: "day", label: d.start ? dateLong(d.start, today) : "날짜 고르기", sub: d.start ? "달력에서 골랐어요" : "달력에서 골라요" }],
            done.includes("start") || d.start ? [d.start ? "day" : "none"] : [], (k) => (k === "none" ? set({ start: null }) : setSheet("date")), true, "시작 희망")}
          <div className={s.nav}><span className={s.cnt} /><Button onClick={() => finish("start")}>다음</Button></div>
        </div>
      );
    }
    return quoteCard();
  }

  function workCard() {
    const t = ks.includes(tab) ? tab : ks[0];
    const nx = ks.find((x) => !tdone.includes(x) && x !== t);
    const errs = tried ? tradeErrors(d, t) : [];
    const mokQ: Q[] = [
      { id: "mok-where", title: "어디를 바꾸세요?", sub: "여러 개 골라도 돼요", terms: ["천장 몰딩", "걸레받이"] },
      { id: "mok-scope", title: "어디까지 하세요?", note: "전체는 집 안 모든 방 · 거실이에요. 방 몇 개만 바꾸려면 부분을 골라요." },
    ];
    const dobQ: Q[] = [
      { id: "dob-grade", title: "어떤 벽지로 할까요?", terms: ["실크 벽지", "합지"] },
      { id: "dob-scope", title: "어디까지 하세요?", note: "전체는 집 안 벽 + 천장이에요. 방 몇 개나 벽만 하려면 부분을 골라요." },
    ];
    const next = () => {
      if (tradeErrors(d, t).length) { setTried(true); return; }
      setTried(false);
      setTips([]);
      const nd = tdone.includes(t) ? tdone : [...tdone, t];
      setTdone(nd);
      const left = ks.find((x) => !nd.includes(x));
      if (left) setTab(left);
      else finish("work");
    };
    return (
      <div className={s.card}>
        <div className={s.trs} role="tablist" aria-label="공사별로 적기">
          {ks.map((x) => <button key={x} type="button" role="tab" aria-selected={x === t} className={x === t ? s.trOn : tdone.includes(x) ? s.trOk : undefined} onClick={() => { setTried(false); setTab(x); }}>{tdone.includes(x) && x !== t ? "✓ " : ""}{tradeLabel(x)}</button>)}
        </div>
        <p className={s.trn}>{ks.length > 1 ? "순서는 상관없어요 · 탭을 눌러 아무 공사부터 적어도 돼요" : "고른 공사 하나예요"}</p>
        <div role="tabpanel" aria-label={tradeLabel(t)}>
          {t === "mokgong" ? (
            <>
              <div className={s.qq}>{qHead(mokQ[0])}{opts(MOK_OPTS, d.mokgong, (k) => set({ mokgong: (d.mokgong.includes(k as MokItem) ? d.mokgong.filter((x) => x !== k) : [...d.mokgong, k as MokItem]) }), false, "목공 할 곳")}</div>
              <div className={s.qq}>{qHead(mokQ[1])}{opts([{ key: "full", label: "전체", sub: "집 안 전부" }, { key: "partial", label: "부분", sub: "방을 골라요" }], [d.mokScope ?? "full"], (k) => set(k === "partial" ? { mokScope: "partial" } : { mokScope: "full", mokSpaces: [] }), true, "목공 범위")}
                {d.mokScope === "partial" ? <RoomPick what="목공" value={d.mokSpaces ?? []} error={tried ? e.mokSpaces : undefined} onChange={(v) => set({ mokSpaces: v })} /> : null}</div>
            </>
          ) : t === "floor" ? (
            <div className={s.qq}>{qHead({ id: "floor", title: "어떤 마루로 깔까요?", terms: ["마루"], note: "강마루는 합판 위에 나무 무늬 판을 붙인 마루예요. 흠집에 강해 아파트에 많이 깔아요." })}
              {opts([{ key: "maru", label: "강마루", sub: "나무 무늬 판을 바닥에 붙여요" }, { key: "deco", label: "데코타일", sub: "준비 중 · 단가 자료가 모이면 열어요", soon: true }], d.floor ? [d.floor] : [], () => set({ floor: "maru" }), true, "마루 종류")}</div>
          ) : (
            <>
              <div className={s.qq}>{qHead(dobQ[0])}{opts([{ key: "basic", label: "실크", sub: "닦기 쉽고 오래가요" }, { key: "economy", label: "합지", sub: "종이라 싸고 빨리 붙여요" }], d.grade ? [d.grade] : [], (k) => set({ grade: k === "economy" ? "economy" : "basic" }), true, "벽지")}</div>
              <div className={s.qq}>{qHead(dobQ[1])}{opts([{ key: "full", label: "전체", sub: "집 안 벽 + 천장" }, { key: "partial", label: "부분", sub: "방을 골라요" }], [d.scope], (k) => set(k === "partial" ? { scope: "partial" } : { scope: "full", spaces: [], faces: ["wall", "ceiling"] }), true, "도배 범위")}
                {d.scope === "partial" ? (
                  <div className={s.part}>
                    <RoomPick what="도배" value={d.spaces} error={tried ? e.spaces : undefined} onChange={(v) => set({ spaces: v })} />
                    {opts(FACES.map((f) => ({ key: f.key, label: f.label, sub: f.key === "wall" ? "벽만 새로" : "천장만 새로" })), d.faces, (k) => set({ faces: d.faces.includes(k as Face) ? d.faces.filter((x) => x !== k) : [...d.faces, k as Face] }), false, "면")}
                  </div>
                ) : null}</div>
            </>
          )}
        </div>
        {errs.map((m) => <div key={m}>{errLine(m)}</div>)}
        <div className={s.nav}><span className={s.cnt}>{tdone.length}/{ks.length} 적었어요</span>
          <Button onClick={next}>{nx ? `다음 · ${tradeLabel(nx)} →` : "다 적었어요"}</Button></div>
      </div>
    );
  }

  function quoteCard() {
    if (quote.kind === "loading") return <div className={s.card}><p className={s.qs} role="status">시장견적서를 계산하고 있어요</p></div>;
    if (quote.kind === "error") return <div className={s.card}><p role="alert">{quote.msg}</p><div className={s.acts}><Button size="sm" onClick={() => setQTry((n) => n + 1)}>다시 계산하기</Button></div></div>;
    const { m, partial } = quote;
    const q0 = m.parts[0].quote;
    const lines = m.parts.flatMap((p) => p.quote.trades.flatMap(tradeLines));
    const open = member ? lines : lines.slice(0, 2);
    const rest = member ? [] : lines.slice(2);
    const lineText = (l: (typeof lines)[number]) => `${l.name}${l.qty != null ? ` ${numText(Number(l.qty))}${l.unit ?? ""} × ${wonFull(l.unitPrice ?? 0).replace("원", "")}` : ""}`;
    return (
      <div ref={quoteTop} className={s.card}>
        <div className={s.ch}><h4>시장견적서</h4><span className={s.src}>{m.parts.map((p) => tradeLabel(p.trade)).join(" · ")} · 부가세 포함</span></div>
        <Money value={m.total} size="mid" full className={s.mqt} />
        <p className={s.mqs}>업체 견적 {q0.quotes}건 시장 단가 · {d.basis === "exclusive" ? "전용" : "공급"} {d.area}㎡({q0.pyeong}평)</p>
        <ul className={s.lines}>
          {m.parts.map((p) => <li key={p.trade}><span>{tradeLabel(p.trade)}{tradeAnswer(d, p.trade) ? ` - ${tradeAnswer(d, p.trade)}` : ""}</span><b className="mj-num">{wonFull(p.quote.total)}</b></li>)}
        </ul>
        {partial ? <p className={s.qs}>부분 공사는 집 전체 시장 견적을 고른 공간 몫으로 어림했어요. 실측 때 다시 재요.</p> : null}
        <div className={s.gl}>
          <p className={s.gh}>{member ? `줄별 내역 · ${lines.length}줄` : `줄별 내역 · ${lines.length}줄 중 ${open.length}줄 미리 보기`}</p>
          <table>
            <caption className="mj-sr">시장견적서 줄별 내역</caption>
            <tbody>{open.map((l) => <tr key={l.key}><td>{lineText(l)}</td><td className="mj-num">{wonFull(l.amount ?? 0).replace("원", "")}</td></tr>)}</tbody>
          </table>
          <p className={s.why}>단가는 업체 견적 {q0.quotes}건에서 가장 흔한 값이에요</p>
        </div>
        {rest.length ? (
          <div className={s.gwrap}>
            <table className={s.blur} aria-hidden="true"><tbody>{rest.slice(0, 7).map((l) => <tr key={l.key}><td>{l.name}</td><td>{wonFull(l.amount ?? 0).replace("원", "")}</td></tr>)}</tbody></table>
            <p className={s.lock}>🔒 가입하면 나머지 {rest.length}줄 · 근거를 다 볼 수 있어요</p>
          </div>
        ) : null}
        {err ? <p className="mj-error" role="alert">{err}</p> : null}
        <div className={s.acts}>
          {member ? <Button busy={busy} onClick={() => void create()}>이대로 내 공사 만들기</Button> : <Button onClick={() => setJoin(true)}>가입하고 업체 보기</Button>}
          <Button variant="secondary" onClick={() => { setNoteOpen(true); setSaid((x) => [...x, { me: "답 고칠래요", bot: "오른쪽 노트에서 고칠 항목을 눌러 주세요. 그 카드로 돌아가요." }]); }}>답 고치기</Button>
        </div>
      </div>
    );
  }

  /** 로그인한 고객: 같은 답으로 내 공사를 만들고 재재 화면으로(같은 키로 두 번 눌러도 하나) */
  async function create() {
    setBusy(true);
    setErr(null);
    try {
      const g = writeGuest(d);
      if (mock) { const { MOCK_PROJECT } = await import("@/lib/mock/v3a/mode"); router.push(`/projects/${MOCK_PROJECT.full}/assistant`); return; }
      const p = await call<Schemas["ProjectOut"]>("POST", "/projects", toHomeInfo(d), { "Idempotency-Key": g.key });
      const { clearGuest } = await import("@/lib/guest/store");
      clearGuest();
      router.push(`/projects/${encodeURIComponent(p.id)}/assistant`);
    } catch (er) {
      setErr(errorText(er));
      setBusy(false);
    }
  }

  // ── 말풍선 ──
  const readWords = [place.split(" ").at(-1), d.occupied == null ? "" : d.occupied ? "살면서 공사" : "빈 집"].filter(Boolean).join(" · ");
  const BOT: Record<Stage, ReactNode> = {
    trades: <p>안녕하세요, 재재예요. 어떤 공사를 하세요? 여러 개 골라도 돼요.</p>,
    home: <p>어느 지역 집인지, 공사할 때 집에 사는지 알려 주세요.</p>,
    name: <p>먼저 공사 이름이에요.</p>,
    area: <p>집 넓이예요. 공급 · 전용이 헷갈리면 <b>!</b>를 눌러 보세요.</p>,
    work: <p>{ks.length > 1 ? "이제 공사별로 물을게요." : `이제 ${tradeLabel(ks[0] ?? "dobae")}만 물을게요.`}</p>,
    start: <p>마지막이에요.</p>,
    quote: <p>다 적었어요. <b>시장견적서</b>예요. 업체 견적이 아니라 믿집 참고 금액이에요.</p>,
  };
  const ANSWER: Record<Stage, string> = {
    trades: ks.map(tradeLabel).join(" · "),
    home: [place.split(" ").at(-1), d.occupied == null ? "" : d.occupied ? "살면서 공사" : "빈 집"].filter(Boolean).join(" · "),
    name: d.title || DEFAULT_TITLE,
    area: d.area ? `${d.basis === "exclusive" ? "전용" : "공급"} ${d.area}㎡ · ${pyText(d.area)}평` : "",
    work: `${ks.map(tradeLabel).join(" · ")} 다 적었어요`,
    start: d.start ? dateLong(d.start, today) : "아직 몰라요",
    quote: "",
  };

  // 아래 입력 칸: 손님은 규칙으로 값만 읽어 노트에 넣어요(서버 AI 없음)
  function send() {
    const v = text.trim();
    if (!v) return;
    setText("");
    const p = readLine(v, regions, today);
    const tr = readTrades(v);
    const got: string[] = [];
    let next: InfoDraft = { ...d, ...p };
    if (tr.length) {
      next = withTrades(next, [...new Set([...ks, ...tr])]);
      got.push(tr.map(tradeLabel).join(" · "));
      // 새 공사가 더해지면 공종 카드를 다시 물어요(공사 고르기 카드와 같게)
      const added = tr.filter((y) => !ks.includes(y));
      if (added.length) { setDone((x) => x.filter((y) => y !== "work")); setTab(added[0]); }
    }
    if (p.sgg) got.push(placeText(regions, { sido: p.sido ?? "", sgg: p.sgg }));
    if (p.area) got.push(`${p.basis === "exclusive" ? "전용" : "공급"} ${p.area}㎡`);
    if (p.occupied != null) got.push(p.occupied ? "살면서 공사" : "빈 집");
    if (p.grade) got.push(p.grade === "basic" ? "실크" : "합지");
    if (p.start) got.push(`시작 ${dateLong(p.start, today)}`);
    if (got.length) set(next);
    setSaid((x) => [...x, { me: v, bot: got.length ? `노트에 넣었어요: ${got.join(" · ")}. 카드에서 확인하고 '다음'을 눌러 주세요.` : member ? "카드로 적어 주시면 바로 이어 갈게요. 궁금한 건 내 공사를 만든 뒤 물어보면 답해요." : "가입 전에는 카드로 적어 주세요. 궁금한 건 가입한 뒤 물어보면 답해요." }]);
  }

  if (!ready) return <div className={s.page}><p className={s.loading} role="status">재재가 준비하고 있어요</p></div>;
  const history = done.filter((x) => x !== stage);
  // 홈에서 넘어왔으면 첫 말풍선 앞에 고른 공사 · 읽은 값을 말해요
  const greet = intro && ks.length ? <p><b>{ks.map(tradeLabel).join(" · ")}</b>로 시작할게요.{readWords && intro.say ? <> 문장에서 <b>{readWords}</b>도 읽어 뒀어요. 틀리면 오른쪽 노트에서 눌러 고쳐요.</> : null}</p> : null;
  const firstBot = order.find((x) => x !== "trades");
  const botOf = (st: Stage) => (greet && st === firstBot && order[0] !== "trades" ? <>{greet}{BOT[st]}</> : BOT[st]);
  return (
    <div className={s.page}>
      {member ? null : (
        <aside className={s.side} aria-label="손님 안내">
          <div className={s.gbox}><b>손님으로 보는 중</b>가입하면 적은 것이 &apos;내 공사&apos;로 저장되고 업체를 고를 수 있어요.<Button size="sm" block onClick={() => setJoin(true)}>가입 · 로그인</Button></div>
          <nav className={s.links} aria-label="도움">
            <a href="/guide" target="_blank" rel="noopener noreferrer">📖 백과 ↗</a>
            <Link href="/faq">❓ 자주 묻는 질문</Link>
          </nav>
        </aside>
      )}
      <section className={s.chat} aria-label="재재와 대화">
        <header className={s.head}><b>새 공사</b><span>{member ? "내 공사 만들기 전" : "손님 · 가입 전"}</span></header>
        <button type="button" className={s.noteBar} aria-expanded={noteOpen} aria-controls="gf-note" onClick={() => setNoteOpen((x) => !x)}>
          <b>재재 노트 · {filled}/{rows.length}</b><span>{noteOpen ? "접기" : "보기"}</span>
        </button>
        <div ref={logRef} className={s.log} role="log" aria-live="polite">
          {intro ? <p className={s.me}>{intro.trades.length ? <small>고른 공사 · {intro.trades.map(tradeLabel).join(" · ")}</small> : null}{intro.say || `${intro.trades.map(tradeLabel).join(" · ")} 할게요`}</p> : null}
          {history.map((st) => (
            <div key={st} className={s.turn}>
              <div className={s.bot}><div className={s.face}><Jaejae mouth="smile" /></div><div className={s.bubble}><b className={s.who}>재재</b>{botOf(st)}</div></div>
              <p className={s.me}>{ANSWER[st]}</p>
            </div>
          ))}
          <div className={s.bot}>
            <div className={s.face}><Jaejae mouth={stage === "quote" ? "open" : "smile"} /></div>
            <div className={s.bubble}><b className={s.who}>재재</b>{edit ? <p>{rows.find((r) => r.st === edit)?.k ?? "이 칸"}을 고쳐요. 고치고 &apos;다음&apos;을 누르면 이어 가요.</p> : botOf(stage)}{card(stage)}</div>
          </div>
          {said.map((x, i) => (
            <div key={i} className={s.turn}>
              <p className={s.me}>{x.me}</p>
              <div className={s.bot}><div className={s.face}><Jaejae mouth="smile" /></div><div className={s.bubble}><b className={s.who}>재재</b><p>{x.bot}</p></div></div>
            </div>
          ))}

        </div>
        <form className={s.input} onSubmit={(ev) => { ev.preventDefault(); send(); }}>
          <label className="mj-sr" htmlFor="gf-in">재재에게 보낼 말</label>
          <textarea id="gf-in" rows={1} maxLength={300} value={text} placeholder="재재에게 부탁하거나 물어보세요"
            onChange={(ev) => setText(ev.target.value)} onKeyDown={(ev) => { if (ev.key === "Enter" && !ev.shiftKey && !ev.nativeEvent.isComposing) { ev.preventDefault(); send(); } }} />
          <Button type="submit" disabled={!text.trim()}>보내기</Button>
        </form>
        <p className={s.rule}>재재는 고르기 · 초안까지 해요. 보내기 · 수락 · 확정은 직접 눌러요.</p>
      </section>
      <aside id="gf-note" className={`${s.right} ${noteOpen ? s.rightOpen : ""}`} aria-label={term ? `백과 · ${term.term}` : "재재 노트"}>
        {termView ?? note}
      </aside>
      <RegionSheet open={sheet === "region"} regions={regions} value={{ sido: d.sido, sgg: d.sgg }} onClose={() => setSheet(null)} onApply={(p) => { set({ ...p, emd: "" }); setSheet(null); }} />
      <DateSheet open={sheet === "date"} value={d.start} today={today} onClose={() => setSheet(null)} onApply={(day) => { set({ start: day }); setSheet(null); }} />
      <JoinDialog open={join} onClose={() => setJoin(false)} />
    </div>
  );
}
