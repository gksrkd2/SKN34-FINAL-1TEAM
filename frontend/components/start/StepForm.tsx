"use client";
// 인테리어 받기 · 기본 정보 고치기(#192, 2026-11-25 회의 · 멘토 피드백): 채팅 없는 단계 카드 화면(성민 v4 폼 카드 모양).
// - 단계 띠: 우리 집 → 원하는 공사 → 표준견적서. 카드 하나씩 [다음]으로 넘기고, 지난 카드는 한 줄 요약 + [고치기].
// - 칸은 dev 백엔드에 있는 것만: 지역 · 면적(공급 | 전용, ㎡ | 평) · 공사할 때 집 · 벽지 · 도배 범위 · 희망 시기.
//   방 개수 · 철거 범위는 DB 칸이 없어 두지 않아요. 예산은 고치기에서 저장된 값을 그대로 넘겨요(이 화면에서 묻지 않아요).
// - 원하는 공사(#193, 2026-11-30 사용자: 탭 대신 필터 칩): 위 '하고 싶은 공사' 체크 칩 한 줄(목공 · 도배 · 마루)에서 여러 개 고르면,
//   고른 공정의 자세히 칸만 아래에 공사 순서(목공 → 마루 → 도배)대로 펼쳐져요. 칩이 '해요 / 안 해요'를 대신해요.
//   시장 단가(모은 견적서) 자료가 있는 공정만 열어요. 도배(꼭, 처음부터 골라짐) · 목공(할 곳 하나 이상) · 마루(강마루만, 데코타일은 준비 중).
//   타일은 서버로 보내지 않아요.
//   제출할 때 오류가 있으면 위에서부터 첫 오류 칸으로 옮기고 초점을 줘요(workTab.firstErrorId).
// - 칸 이름 옆 '?'는 백과 용어 사전의 쉬운 말(HelpTip)이에요.
// - 손님: 답은 이 기기에만(mj_guest_v3) → /start/standard. 로그인한 고객: POST /projects → 재재 화면(/projects/{id}/assistant).
// - 고치기(mode=edit): 같은 카드, 마지막 단추가 저장(PATCH /projects/{id}) → 재재 화면.
// - 금액은 서버 계산 엔진이 세요. 여기서는 평 → ㎡ 넣기 도움만 해요.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Main, PageHead, type Crumb } from "@/components/site/Frame";
import { Button } from "@/components/ui/Button";
import { ChoiceChips } from "@/components/ui/ChoiceChip";
import { Field } from "@/components/ui/Field";
import { HelpTip } from "@/components/ui/HelpTip";
import { Icon } from "@/components/ui/Icon";
import { Segmented } from "@/components/ui/Segmented";
import type { Region } from "@/lib/api/project";
import { call, errorText, type Schemas } from "@/lib/backend/client";
import { dateShort } from "@/lib/format";
import { EMPTY_DRAFT, FACES, FLOOR_KINDS, GRADE_WORD, PYEONG_M2, MOK_ITEMS, checkDraft, placeText, pyeongToM2, toHomeInfo, type Face, type FloorKind, type InfoDraft, type InfoErrors, type MokItem } from "@/lib/guest/info";
import { clearGuest, draftOf, readGuest, writeGuest } from "@/lib/guest/store";
import { termByName, type Term } from "@/lib/guide";
import { TermDetail, TermHead } from "@/components/guide/TermDetail";
import { TermPanel } from "@/components/guide/TermPanel";
import { DateSheet } from "./DateSheet";
import { RoomPick } from "./RoomPick";
import { RegionSheet } from "./RegionSheet";
import { START_SAY_KEY, readLine } from "./StartChat";
import { firstErrorId, pickTrades, ERROR_ID, TRADE_CHIPS } from "./workTab";
import s from "./StepForm.module.css";

export type StepMode = "guest" | "member" | "edit";
type Step = "home" | "work";
const STEPS = ["우리 집", "원하는 공사", "표준견적서"] as const;
/** 12/1 시안: 공사는 목공 · 도배 · 마루 세 개만 칩으로 보여요(장판 · 타일 칩은 숨겨요) */
const KEYS: Record<Step, (keyof InfoErrors)[]> = { home: ["region", "area", "occupied"], work: ["grade", "spaces", "faces", "mokgong", "mokSpaces", "floor"] };
/** '하고 싶은 공사' 칩 이름 */
const TRADE_NAME: Record<(typeof TRADE_CHIPS)[number], string> = { mokgong: "목공", dobae: "도배", floor: "마루" };
const errorsIn = (e: InfoErrors, step: Step): InfoErrors => Object.fromEntries(KEYS[step].filter((k) => e[k]).map((k) => [k, e[k]]));

/** 백과 용어 쉬운 말 '?'(용어가 사전에 없으면 note만). '자세히'는 페이지를 옮기지 않고 이 화면 위 용어 칸(웹 오른쪽 · 폰 아래)으로 열어요 */
function Tip({ label, terms, note }: { label: string; terms: string[]; note?: string }) {
  const [more, setMore] = useState<Term | null>(null);
  const list = terms.map((n) => termByName(n)).filter((t) => t !== undefined);
  if (!list.length && !note) return null;
  return (
    <>
      <HelpTip label={`${label} 설명`} push>
        {list.map((t) => (
          <span key={t.id} className={s.tip}><b>{t.term}</b> {t.easy} <button type="button" className={s.tipMore} onClick={() => setMore(t)}>자세히</button></span>
        ))}
        {note ? <span className={s.tip}>{note}</span> : null}
      </HelpTip>
      {more ? (
        <TermPanel id={more.id} label={`${more.term} 자세히`} head={<TermHead term={more} />} onClose={() => setMore(null)}>
          <TermDetail term={more} nameId={`tip-${more.id}`} />
        </TermPanel>
      ) : null}
    </>
  );
}

export function StepForm({ regions, today, mode, projectId, initial, mock, crumbs, bare = false, onDone }: {
  regions: Region[];
  today: string;
  mode: StepMode;
  projectId?: string;
  initial?: InfoDraft;
  mock: boolean;
  crumbs: Crumb[];
  /** 재재 화면 창 안(머리 · 페이지 틀 없이, 2026-11-26) */
  bare?: boolean;
  /** 고치기 저장 뒤(창이면 닫고 새로 읽기). 없으면 재재 화면으로 가요 */
  onDone?: () => void;
}) {
  const router = useRouter();
  const [d, setD] = useState<InfoDraft>(initial ?? EMPTY_DRAFT);
  const [step, setStep] = useState<Step>("home");
  const [tried, setTried] = useState<Record<Step, boolean>>({ home: false, work: false });
  const [ready, setReady] = useState(mode === "edit");
  const [dirty, setDirty] = useState(false);
  const [unit, setUnit] = useState<"m2" | "py">("m2");
  const [py, setPy] = useState("");
  const [sheet, setSheet] = useState<null | "region" | "date">(null);
  const [busy, setBusy] = useState(false);
  const [formErr, setFormErr] = useState<string | null>(null);
  const head = useRef<HTMLHeadingElement>(null);
  const started = useRef(false);

  // 이 기기에 둔 답을 이어 채워요(고치기는 그 공사 값). 첫 화면에 쓴 한 줄이 있으면 규칙으로 읽은 칸만 덮어요(#205)
  useEffect(() => {
    if (mode === "edit" || started.current) return;
    started.current = true;
    const g = readGuest();
    const base = g ? draftOf(g) : null;
    let say = "";
    try { say = window.sessionStorage.getItem(START_SAY_KEY) ?? ""; window.sessionStorage.removeItem(START_SAY_KEY); } catch { /* 없으면 저장된 답만 */ }
    const got = say ? readLine(say, regions, today) : {};
    if (Object.keys(got).length) { setD({ ...(base ?? EMPTY_DRAFT), ...got }); setDirty(true); }
    else if (base) setD(base);
    setReady(true);
    // 처음 한 번만
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);
  // 손님 · 새 공사는 바꿀 때마다 이 기기에 둬요(백과 '자세히'를 보고 와도 이어져요)
  useEffect(() => { if (ready && dirty && mode !== "edit") writeGuest(d); }, [d, ready, dirty, mode]);
  // 카드를 넘기면 그 카드 제목에 초점(화면 읽기 프로그램이 새 카드를 읽어요)
  useEffect(() => { head.current?.focus({ preventScroll: false }); }, [step]);

  const set = (patch: Partial<InfoDraft>) => { setD((p) => ({ ...p, ...patch })); setDirty(true); setFormErr(null); };
  const all = checkDraft(d);
  const eHome = tried.home ? errorsIn(all, "home") : {};
  const eWork = tried.work ? errorsIn(all, "work") : {};
  const place = placeText(regions, d);
  const areaM2 = unit === "py" ? pyeongToM2(py) : null;
  // ㎡로 넣으면 옆에 평을 보여 줘요(표시만, 정석 피드백 6)
  const m2 = Number(d.area);
  const pyText = d.area.trim() && Number.isFinite(m2) && m2 > 0 ? (Math.round((m2 / 3.3058) * 10) / 10).toFixed(1) : null;
  // 도배 칩도 눌러서 끌 수 있어요(정석 피드백 7). 지금은 도배가 꼭 들어가서, 끄면 안내만 보이고 다음으로 못 가요
  // 12/1 시안: 도배도 처음엔 안 골라져 있어요(고객이 직접 골라요). 도배 없이도 공사를 만들 수 있어요
  const dobae = !!d.dobae;
  // 비었을 때 공용 글은 '평으로 넣기' 단추를 말해서, 이 화면의 ㎡ | 평 칸에 맞춰 바꿔요
  const areaErr = !eHome.area ? undefined
    : unit === "py" && !areaM2 ? "평을 숫자로 넣어 주세요. 예: 32"
    : !d.area.trim() ? "면적을 넣어 주세요. 평으로 알면 오른쪽 '평'을 눌러요."
    : eHome.area;

  function setArea(v: string) {
    if (unit === "m2") { set({ area: v }); return; }
    setPy(v);
    set({ area: pyeongToM2(v) ?? "" });
  }
  function switchUnit(v: string) {
    const next = v === "py" ? "py" : "m2";
    if (next === unit) return;
    if (next === "py") { const n = Number(d.area); setPy(d.area && Number.isFinite(n) ? String(Math.round((n / PYEONG_M2) * 10) / 10) : ""); }
    setUnit(next);
  }

  function nextHome() {
    setTried((x) => ({ ...x, home: true }));
    if (Object.keys(errorsIn(checkDraft(d), "home")).length) return;
    setStep("work");
  }

  async function finish() {
    setTried((x) => ({ ...x, work: true }));
    const workErr = Object.keys(errorsIn(checkDraft(d), "work"));
    // 첫 오류 칸으로 옮기고 초점을 줘요(#234: 아래 칸 오류가 안 보이지 않게)
    const to = firstErrorId(workErr, picked.length > 0);
    if (to) requestAnimationFrame(() => { const el = document.getElementById(to); el?.scrollIntoView({ block: "center", behavior: "smooth" }); el?.focus({ preventScroll: true }); });
    if (busy || workErr.length || !picked.length) return;
    if (Object.keys(errorsIn(checkDraft(d), "home")).length) { setTried({ home: true, work: true }); setStep("home"); return; }
    if (mode === "guest") {
      writeGuest(d);
      router.push("/start/standard");
      return;
    }
    setBusy(true);
    setFormErr(null);
    try {
      if (mode === "edit" && projectId) {
        if (!mock) await call("PATCH", `/projects/${encodeURIComponent(projectId)}`, toHomeInfo(d));
        if (onDone) { setBusy(false); onDone(); return; }
        router.push(`/projects/${encodeURIComponent(projectId)}/assistant`);
        router.refresh();
        return;
      }
      const g = writeGuest(d);
      if (mock) {
        const { MOCK_PROJECT } = await import("@/lib/mock/v3a/mode");
        clearGuest();
        router.push(`/projects/${d.scope === "partial" ? MOCK_PROJECT.part : MOCK_PROJECT.full}/standard`);
        return;
      }
      const p = await call<Schemas["ProjectOut"]>("POST", "/projects", toHomeInfo(d), { "Idempotency-Key": g.key });
      clearGuest();
      // 기본 정보를 받은 뒤부터 재재와 대화해요(2026-11-25 회의). 표준견적서는 그 화면에서 바로 열려요
      // 12/1 시안: 처음 들어갈 때 창(표준견적서)을 자동으로 열지 않고 재재 첫 말부터 보여요
      router.push(`/projects/${encodeURIComponent(p.id)}/assistant`);
    } catch (er) {
      setFormErr(errorText(er));
      setBusy(false);
    }
  }

  const homeLine = [place || "지역", d.area ? `${d.basis === "exclusive" ? "전용" : "공급"} ${d.area}㎡` : null, d.occupied === null ? null : d.occupied ? "살면서 공사" : "빈 집"].filter(Boolean).join(" · ");
  const doneLabel = mode === "edit" ? "저장하고 돌아가기" : busy ? "내 공사를 만들고 있어요" : "표준견적서 보기";
  const nWork = Object.keys(eWork).length;
  /** '하고 싶은 공사' 칩에서 고른 값(공정 키) */
  const picked = [d.mok && "mokgong", dobae && "dobae", d.flo && "floor"].filter((x): x is string => !!x);
  function onTrades(v: string[]) {
    const n = pickTrades(v);
    // 마루를 새로 켜면 고를 수 있는 하나(강마루)를 미리 골라 둬요. 예전에 고른 데코타일은 그대로 두어 다시 고르게 해요
    set({ dobae: n.dobae, mok: n.mok, flo: n.flo, ...(n.flo && !d.flo && !d.floor ? { floor: "maru" as const } : {}) });
  }
  const nHome = Object.keys(eHome).length;

  const body = (
    <>
        <ol className={s.steps} aria-label="인테리어 받기 단계">
          {STEPS.map((label, i) => {
            const now = step === "home" ? 0 : 1;
            return <li key={label} className={i < now ? s.done : i === now ? s.now : s.later} aria-current={i === now ? "step" : undefined}>{label}</li>;
          })}
        </ol>

        {step === "work" ? (
          <section className={`${s.card} ${s.past}`} aria-label="우리 집 요약">
            <div className={s.top}><h2>우리 집</h2><Button variant="text" onClick={() => setStep("home")}>고치기</Button></div>
            <p className={s.line}>{homeLine}</p>
          </section>
        ) : null}

        {step === "home" ? (
          <section className={s.card} aria-labelledby="sf-home">
            <div className={s.top}><h2 id="sf-home" ref={head} tabIndex={-1}>우리 집</h2><span className={s.mute}>아파트</span></div>
            <Row label="지역" error={eHome.region}>
              <button type="button" className={eHome.region ? `${s.pick} ${s.bad}` : s.pick} aria-label={`지역 ${place || "고르기"}`} onClick={() => setSheet("region")}>
                <span className={place ? undefined : s.ph}>{place || "지역 고르기"}</span><Icon name="chevron-down" size={18} />
              </button>
            </Row>
            <Row label="면적" help={<Tip label="면적" terms={["공급면적", "전용면적"]} />} error={areaErr}>
              <Segmented legend="면적 기준" hideLegend full value={d.basis} onChange={(v) => set({ basis: v === "exclusive" ? "exclusive" : "supply" })}
                options={[{ value: "supply", label: "공급면적" }, { value: "exclusive", label: "전용면적" }]} />
              <div className={s.area}>
                <Field id="sf-area" label={`${d.basis === "exclusive" ? "전용" : "공급"}면적(${unit === "py" ? "평" : "㎡"})`} hideLabel num maxLength={8}
                  value={unit === "py" ? py : d.area} onChange={(e) => setArea(e.target.value)} />
                <Segmented legend="면적 단위" hideLegend value={unit} onChange={switchUnit} options={[{ value: "m2", label: "㎡" }, { value: "py", label: "평" }]} />
              </div>
              {/* 보이는 ㎡는 실제로 보낼 값(d.area)이에요. ㎡로 넣고 평으로 바꾸면 평은 소수 한 자리로 어림해요 */}
              {areaM2 && d.area ? <p className={s.mute}>믿집 계산 {py.trim()}평 × {PYEONG_M2} ≈ <b className="mj-num">{d.area}㎡</b></p> : null}
              {unit === "m2" && pyText ? <p className={s.mute}>약 <b className="mj-num">{pyText}평</b>이에요</p> : null}
            </Row>
            <Row label="공사할 때 집" help={<Tip label="공사할 때 집" terms={[]} note="빈 집: 짐이 없어 바로 시작해요. 기간이 짧고 짐 옮기는 일이 없어요. 살면서 공사: 짐을 방마다 옮기며 나눠 해요. 기간이 늘고 짐 덮기 · 옮기기 비용이 더 들 수 있어요." />} error={eHome.occupied}>
              {/* 11/29 점검: 둘 중 하나 고르기는 공급/전용과 같은 묶음 단추 한 모양 */}
              <Segmented legend="공사할 때 집" hideLegend full value={d.occupied === null ? null : d.occupied ? "yes" : "no"} onChange={(v) => set({ occupied: v === "yes" })}
                options={[{ value: "yes", label: "살면서 공사" }, { value: "no", label: "빈 집" }]} />
            </Row>
            {nHome ? <p className={s.err} role="alert">고를 칸이 {nHome}개 있어요</p> : null}
            <div className={s.actions}><Button size="lg" onClick={nextHome}>다음</Button></div>
          </section>
        ) : (
          <section className={s.card} aria-labelledby="sf-work">
            <div className={s.top}><h2 id="sf-work" ref={head} tabIndex={-1}>원하는 공사</h2><span className={s.mute}>아파트</span></div>
            {/* 하고 싶은 공사(2026-11-30 사용자): 필터 칩 한 줄에서 여러 개 골라요. 칩 순서는 목공 · 도배 · 마루 */}
            {/* 12/1 시안: 공정 이름 옆 '!'는 빼고, 용어가 있는 칸(목공 할 곳 · 마루 종류 · 벽지) 옆에만 둬요. 칩의 체크 표시도 빼요 */}
            <Row id={ERROR_ID.trades} label="하고 싶은 공사">
              <ChoiceChips multiple plain legend="하고 싶은 공사" hideLegend value={picked} onChange={onTrades}
                options={TRADE_CHIPS.map((k) => ({ value: k, label: TRADE_NAME[k] }))} />
              {!picked.length && tried.work ? <span className={s.fieldErr}><Icon name="error" size={16} />하고 싶은 공사를 하나 이상 골라 주세요.</span> : null}
              {d.mok || d.flo || dobae ? <p className={s.order} aria-label="공사 순서">공사 순서 {d.mok ? <b>목공</b> : <span>목공</span>} → {d.flo ? <b>마루</b> : <span>마루</span>} → {dobae ? <b>도배</b> : <span>도배</span>}</p> : null}
            </Row>
            {/* 고른 공정만 자세히 칸을 공사 순서대로 펼쳐요 */}
            {d.mok ? (
              <section className={s.detail} aria-labelledby="sf-d-mokgong">
                <h3 id="sf-d-mokgong">목공</h3>
                <Row id={ERROR_ID.mokgong} label="목공 할 곳" help={<Tip label="목공 할 곳" terms={["천장 몰딩", "걸레받이", "문선", "문틀"]} />} error={eWork.mokgong}>
                  <ChoiceChips multiple legend="목공 할 곳" hideLegend value={d.mokgong} onChange={(v) => set({ mokgong: v as MokItem[] })} options={MOK_ITEMS.map((x) => ({ value: x.key, label: x.label }))} />
                </Row>
                {/* 11/29: 목공도 도배처럼 전체 · 부분(방 개수 + 그 밖의 곳). 부분이면 몰딩 · 걸레받이는 고른 곳만, 방문은 고른 방 수로 세요 */}
                <Row label="목공 범위" help={<Tip label="목공 범위" terms={[]} note="전체는 집 안 모든 방 · 거실이에요. 방 몇 개만 바꾸려면 부분을 골라요. 방문은 고른 방 수만큼 세요." />}>
                  <Segmented legend="목공 범위" hideLegend full value={d.mokScope ?? "full"} onChange={(v) => set(v === "partial" ? { mokScope: "partial" } : { mokScope: "full", mokSpaces: [] })}
                    options={[{ value: "full", label: "전체" }, { value: "partial", label: "부분" }]} />
                  {d.mokScope === "partial" ? <RoomPick what="목공" value={d.mokSpaces ?? []} error={eWork.mokSpaces} onChange={(v) => set({ mokSpaces: v })} /> : null}
                </Row>
              </section>
            ) : null}
            {d.flo ? (
              <section className={s.detail} aria-labelledby="sf-d-floor">
                <h3 id="sf-d-floor">마루</h3>
                {/* 데코타일은 시장 자료가 없어 '준비 중'(눌리지 않아요). 예전에 고른 데코타일은 다시 고르게 해요(checkDraft) */}
                <Row id={ERROR_ID.floor} label="마루 종류" help={<Tip label="마루 종류" terms={["마루"]} note="강마루는 합판 위에 얇은 원목 무늬판을 붙인 마루예요. 흠집에 강해 아파트에 많이 깔아요." />} error={eWork.floor}>
                  <ChoiceChips legend="마루 종류" hideLegend value={d.floor} onChange={(v) => set({ floor: v as FloorKind })} options={[...FLOOR_KINDS.map((x) => ({ value: x.key, label: x.label })), { value: "deco", label: "데코타일", soon: true }]} />
                </Row>
              </section>
            ) : null}
            {dobae ? (
              <section className={s.detail} aria-labelledby="sf-d-dobae">
                <h3 id="sf-d-dobae">도배</h3>
                  <Row id={ERROR_ID.grade} label="벽지" help={<Tip label="벽지" terms={["실크 벽지", "합지"]} />} error={eWork.grade}>
                    <div className={s.chips} role="group" aria-label="벽지">
                      {(["basic", "economy"] as const).map((g) => (
                        <button key={g} type="button" className={s.chip} aria-pressed={d.grade === g} onClick={() => set({ grade: g })}>{GRADE_WORD[g]}</button>
                      ))}
                    </div>
                  </Row>
                  <Row id={eWork.spaces || !eWork.faces ? ERROR_ID.spaces : ERROR_ID.faces} label="도배 범위" help={<Tip label="도배 범위" terms={[]} note="전체는 집 안 벽 + 천장이에요. 방 몇 개나 벽만 하려면 부분을 골라요." />}>
                    <Segmented legend="도배 범위" hideLegend full value={d.scope} onChange={(v) => set(v === "partial" ? { scope: "partial" } : { scope: "full", spaces: [], faces: ["wall", "ceiling"] })}
                      options={[{ value: "full", label: "전체" }, { value: "partial", label: "부분" }]} />
                    {d.scope === "partial" ? (
                      <div className={s.part}>
                        <RoomPick what="도배" value={d.spaces} error={eWork.spaces} onChange={(v) => set({ spaces: v })} />
                        <ChoiceChips multiple legend="면" value={d.faces} error={eWork.faces} onChange={(v) => set({ faces: v as Face[] })} options={FACES.map((x) => ({ value: x.key, label: x.label }))} />
                      </div>
                    ) : null}
                  </Row>
              </section>
            ) : null}
            <Row label="희망 시기">
              <div className={s.chips}>
                <button type="button" className={s.chip} aria-pressed={!d.start} onClick={() => set({ start: null })}>아직 몰라요</button>
                <button type="button" className={s.chip} aria-pressed={!!d.start} onClick={() => setSheet("date")}>{d.start ? `${dateShort(d.start, today)} 시작` : "날짜 고르기"}</button>
              </div>
            </Row>
            {formErr ? <p className={s.err} role="alert">{formErr}</p> : null}
            {nWork ? <p className={s.err} role="alert">고를 칸이 {nWork}개 있어요</p> : null}
            <div className={s.actions}>
              <Button size="lg" variant="secondary" disabled={busy} onClick={() => setStep("home")}>이전</Button>
              {/* 벽지를 고르기 전에는 꺼 둬요(정석 피드백 7) */}
              <Button size="lg" busy={busy} disabled={!picked.length || (dobae && !d.grade)} onClick={() => { void finish(); }}>{doneLabel}</Button>
            </div>
          </section>
        )}
          </>
  );

  return (
    <>
      {bare ? <div className={s.bare}>{body}</div> : (
      <Main narrow>
        <PageHead title={mode === "edit" ? "기본 정보 고치기" : "인테리어 받기"} crumbs={crumbs} />
        {body}
      </Main>
      )}

      <RegionSheet open={sheet === "region"} regions={regions} value={{ sido: d.sido, sgg: d.sgg }} onClose={() => setSheet(null)} onApply={(p) => { set({ ...p, emd: "" }); setSheet(null); }} />
      <DateSheet open={sheet === "date"} value={d.start} today={today} onClose={() => setSheet(null)} onApply={(day) => { set({ start: day }); setSheet(null); }} />
    </>
  );
}

/** id를 주면 제출할 때 오류가 있는 그 칸으로 옮기고 초점을 줘요(workTab.ERROR_ID) */
function Row({ id, label, help, error, children }: { id?: string; label: string; help?: ReactNode; error?: string; children: ReactNode }) {
  return (
    <div className={s.row} id={id} tabIndex={id ? -1 : undefined}>
      <span className={s.lbl}>{label}{help}</span>
      {children}
      {error ? <span className={s.fieldErr}><Icon name="error" size={16} />{error}</span> : null}
    </div>
  );
}
