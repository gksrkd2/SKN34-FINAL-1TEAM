// 홈에서 고른 공사 · 적은 한 줄을 재재 채팅(/start) 첫 말풍선으로 넘겨요(이 탭 sessionStorage, 주소에 넣지 않아요).
// 공사 낱말 읽기도 여기(규칙만, 서버에 묻지 않아요).
export type TradeKey = "mokgong" | "floor" | "dobae";
/** 공사 순서(목공 → 마루 → 도배) */
export const TRADE_ORDER: TradeKey[] = ["mokgong", "floor", "dobae"];
export const START_INTRO_KEY = "mj_start_intro";
export type StartIntro = { trades: TradeKey[]; say: string };

const WORDS: [TradeKey, RegExp][] = [
  ["mokgong", /목공|몰딩|걸레받이|문틀|방문/],
  ["floor", /마루/],
  ["dobae", /도배|벽지|실크|합지/],
];

/** 글에 나온 공사(공사 순서대로). 없으면 빈 배열 */
export function readTrades(text: string): TradeKey[] {
  return WORDS.filter(([, re]) => re.test(text)).map(([k]) => k);
}

/** 홈이 남긴 첫 말. 한 번 읽으면 지워요. 모양이 틀리면 null */
export function takeIntro(): StartIntro | null {
  try {
    const raw = window.sessionStorage.getItem(START_INTRO_KEY);
    window.sessionStorage.removeItem(START_INTRO_KEY);
    const x = raw ? JSON.parse(raw) : null;
    if (!x || typeof x.say !== "string" || !Array.isArray(x.trades)) return null;
    const out = { say: x.say.slice(0, 300), trades: TRADE_ORDER.filter((k) => x.trades.includes(k)) };
    return out.say || out.trades.length ? out : null;
  } catch {
    return null;
  }
}
