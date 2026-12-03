"""바닥 질문 세트(questions.jsonl)로 지식 자료 · 검색 · 규칙 흐름 답이 바닥 질문을 얼마나 덮는지 잰다.

LLM · 임베딩 호출 · DB 없음.

    cd backend
    uv run --locked python -I -X utf8 ../evaluation/floor/coverage.py --out <저장소 밖 결과.json>

- 말뭉치: data/processed · data/consult · data/v3/knowledge(요지 + iter2)를 sources.assemble로 읽은 것, 카드는
  app/agent/cards 그대로
- 근거 낱말 규칙(문항의 evidence): 조각 목록이고, 조각마다 낱말 묶음이 모두 든 글이 하나라도 있으면 그 조각을 찾은 것.
  띄어쓰기는 무시하고, 영문 낱말은 앞뒤가 영문이 아닐 때만 센다
- 잰 값
  - 자료 있음: 모든 조각을 말뭉치 어딘가에서 찾음(부분: 일부 조각만)
  - 위 5개: 바닥 검색(search3.search, 공종 floor, BM25만)의 위 5개 글 안에서 모든 조각을 찾음
  - 한 턴: turn.run_turn(LLM 끔, 관문 포함)이 카드 · 조각 문장 · 모름 중 무엇으로 답했는지,
    보여 준 글이 규칙에 맞는지, 금액 · 기간 정해 둔 글('업체 견적서에서 확인' 등)이 붙었는지
- 결과: --out(저장소 밖 JSON), 표는 표준 출력(마크다운)
"""

import argparse
import asyncio
import csv
import hashlib
import io
import json
import re
import sys
import uuid
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.v3.answer import KB
from app.agent.v3.schemas import TurnContext
from app.agent.v3.trades import TAG_TO_CODE
from app.agent.v3.turn import run_turn
from app.knowledge import bm25, cards, search3
from app.knowledge.json_csv import EXTRA, REQUIRED
from app.knowledge.sources import assemble
from app.knowledge.v3_csv import START, START2
from app.knowledge.v3_csv import rows as v3_rows

DIRS = [ROOT / "data/processed", ROOT / "data/consult"]
V3 = [
    (ROOT / "data/v3/knowledge/chunks.jsonl", START, "v3_knowledge_rag"),
    (ROOT / "data/v3/knowledge/iter2/chunks.jsonl", START2, "v3_knowledge_iter2_rag"),
]
CATS = ["자재", "시공", "순서", "기간", "비용", "하자", "AS", "규정", "계약", "관리", "셀프"]
# 10공종 금액 · 기간 정해 둔 글(templates.PRICE_KNOWLEDGE · PERIOD_KNOWLEDGE)의 고정 부분
QUOTE_TEXT = ("금액은 실측 뒤 업체 견적서에서 확인해요", "기간은 집을 본 뒤 업체가 정해요")
TODAY = date(2026, 11, 25)
K = 5


def nz(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").lower())


def term(t: str):
    k = nz(t)
    if re.fullmatch(r"[0-9a-z/.\-]+", k):
        pat = re.compile(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])")
        return lambda s: bool(pat.search(s))
    return lambda s: k in s


def compile_rule(evidence: list) -> list:
    return [[[term(t) for t in grp] for grp in piece] for piece in evidence]


def piece_ok(piece, s: str) -> bool:
    return all(any(f(s) for f in grp) for grp in piece)


def all_ok(rule, texts: list[str]) -> bool:
    return bool(texts) and all(any(piece_ok(p, s) for s in texts) for p in rule)


def read_csv(path: Path) -> tuple[str, list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return path.stem, list(csv.DictReader(f))


def v3_dataset(path: Path, start: int, key: str) -> tuple[str, list[dict[str, str]]]:
    """v3 요지 JSONL → CSV 행(적재와 같은 열 · 같은 번호)으로 바꾼다."""
    raw = path.read_bytes()
    lines = [json.loads(x) for x in raw.decode("utf-8-sig").splitlines() if x.strip()]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=REQUIRED + EXTRA, lineterminator="\n")
    w.writeheader()
    w.writerows(v3_rows(lines, hashlib.sha256(raw).hexdigest(), start))
    buf.seek(0)
    return key, list(csv.DictReader(buf))


def datasets() -> list:
    sets = [read_csv(p) for d in DIRS for p in sorted(d.glob("*_rag.csv"))]
    return sets + [v3_dataset(p, s, k) for p, s, k in V3 if p.exists()]


def index(sets: list) -> bm25.Index:
    chunks, docs = assemble(sets)
    return bm25.build(chunks, docs, f"floor-eval:{len(chunks)}")


def find(rule, items) -> list[list[str]]:
    """조각마다 규칙에 맞는 글 번호."""
    return [[ref for ref, s in items if piece_ok(p, s)] for p in rule]


def state(found: list[list[str]]) -> str:
    n = sum(1 for x in found if x)
    return "all" if n == len(found) else ("part" if n else "none")


def one_or_part(one: list[str], found: list[list[str]]) -> str:
    """카드는 한 장이 모든 조각을 덮을 때만 '있음', 여러 장에 흩어져 있으면 '부분'."""
    return "all" if one else ("part" if any(found) else "none")


def card_text(c: cards.AnswerCard) -> str:
    xs = [s.text for s in c.answer] + [s.text for s in (c.caution, c.tip) if s]
    if c.compare:
        xs += [" ".join(r.cells) for r in c.compare.rows]
    return " ".join(xs)


def top(ix: bm25.Index, rule, q: str) -> tuple[bool, list[str]]:
    hits = search3.search(ix, q, trades=["floor"], tags=TAG_TO_CODE, k=K).hits
    return all_ok(rule, [nz(h.text) for h in hits]), [h.ref for h in hits]


def turn(kb: KB, rule, q: str) -> dict:
    """run_turn 한 번(LLM 끔). 근거 검사 = 보여 준 글(answer.plain) + 답이 인용한 조각 원문.
    조각 문장 답은 원문을 해요체로 풀어 써서 원문 낱말 규칙에 안 걸릴 수 있어 인용 조각도 같이 본다."""
    ctx = TurnContext(user_id=uuid.UUID(int=0), today=TODAY)
    a = asyncio.run(run_turn(q, ctx, kb=kb)).answer
    t = a.trace
    if t.route in ("out_of_scope", "ask_back"):
        how = t.route
    elif t.cards:
        how = "card"
    elif t.chunks:
        how = "extract"
    else:
        how = "unknown" if a.unknown else "template"
    plain = a.plain()
    cited = [nz(kb.ix.by_ref[r].chunk.text) for r in t.chunks if r in kb.ix.by_ref]
    shown = [nz(plain)] + cited if how in ("card", "extract") else []
    return {
        "route": t.route, "trades": t.trades, "policy": t.policy, "how": how,
        "cards": [c.split(":", 1)[-1] for c in t.cards], "chunks": t.chunks[:6],
        "shown_ok": all_ok(rule, shown), "quote_text": any(x in plain for x in QUOTE_TEXT),
        "plain": plain[:600],
    }  # fmt: skip


def pct(k: int, n: int) -> str:
    return f"{k}/{n} ({round(100 * k / n)}%)" if n else "-"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", type=Path, default=HERE / "questions.jsonl")
    ap.add_argument("--out", type=Path, required=True, help="문항별 결과 JSON(저장소 밖)")
    a = ap.parse_args()

    qs = [json.loads(x) for x in a.questions.read_text(encoding="utf-8").splitlines() if x.strip()]
    ix = index(datasets())
    cs = cards.default()
    kb = KB(ix=ix, cards=cs)
    items = [(x.chunk.ref, nz(x.chunk.text)) for x in ix.items]
    card_items = [(c.id, nz(card_text(c))) for c in cs.cards]

    out = []
    for q in qs:
        rule, text = compile_rule(q["evidence"]), q["text"]
        found = find(rule, items)
        card_one = [c for c, s in card_items if all(piece_ok(p, s) for p in rule)]
        ok, refs = top(ix, rule, text)
        out.append({
            "id": q["id"], "split": q["split"], "category": q["category"], "expect": q["expect"],
            "text": text, "needs_calc": bool(q.get("needs_calc")),
            "data": {"has": state(found), "refs": [x[:5] for x in found], "top5": ok, "top5_refs": refs},
            "card": {"has": one_or_part(card_one, find(rule, card_items)), "one_card": card_one[:5]},
            "turn": turn(kb, rule, text),
        })  # fmt: skip

    meta = {
        "corpus": {"chunks": ix.n, "cards": cs.n},
        "search": f"search3.search(trades=['floor'], k={K}), BM25만(의미 검색 없음)",
        "turn": "turn.run_turn(mode=free), 프로젝트 · 대화 맥락 없음", "today": TODAY.isoformat(),
    }  # fmt: skip
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps({"meta": meta, "rows": out}, ensure_ascii=False, indent=1) + "\n",
                     encoding="utf-8")  # fmt: skip
    report(out, meta)


def table(rows: list[dict], head: list[str], cols: list) -> None:
    print("| 분류 | 문항 | " + " | ".join(head) + " |")
    print("|" + " --- |" * (len(head) + 2))
    groups = [(c, [r for r in rows if r["category"] == c]) for c in CATS]
    groups += [("**dev 나눔**", [r for r in rows if r["split"] == "dev"]),
               ("**따로 둔 나눔**", [r for r in rows if r["split"] == "heldout"]), ("**전체**", rows)]  # fmt: skip
    for name, rs in groups:
        vals = [pct(sum(1 for r in rs if f(r)), len(rs)) for f in cols]
        print("| " + " | ".join([name, str(len(rs)), *vals]) + " |")
    print()


def report(rows: list[dict], meta: dict) -> None:
    c = meta["corpus"]
    print(f"말뭉치: 조각 {c['chunks']}개 · 카드 {c['cards']}장\n")
    print("### 자료 · 검색 · 한 턴(LLM 끔)\n")
    table(rows, ["자료 있음", "카드 한 장", "검색 위 5개", "카드 답", "조각 문장 답", "모름",
                 "보여 준 글에 근거", "'업체 견적서에서 확인' 글"], [
        lambda r: r["data"]["has"] == "all", lambda r: r["card"]["has"] == "all",
        lambda r: r["data"]["top5"], lambda r: r["turn"]["how"] == "card",
        lambda r: r["turn"]["how"] == "extract", lambda r: r["turn"]["how"] in ("unknown", "template"),
        lambda r: r["turn"]["shown_ok"], lambda r: r["turn"]["quote_text"]])  # fmt: skip

    ko = {"card": "카드", "extract": "조각", "unknown": "모름", "template": "정해 둔 글만", "out_of_scope": "범위 밖",
          "ask_back": "되묻기"}  # fmt: skip
    mark = {"all": "있음", "part": "부분", "none": "없음"}
    print("### 문항별\n")
    print("| id | 나눔 | 분류 | 질문 | 자료 | 카드 | 위 5개 | 한 턴 |")
    print("|" + " --- |" * 8)
    for r in rows:
        v = r["turn"]
        how = f"{ko[v['how']]}({v['route']}{'/' + ','.join(v['trades']) if v['trades'] else ''})"
        how += " · 근거 맞음" if v["shown_ok"] else ""
        print(f"| {r['id']} | {r['split']} | {r['category']} | {r['text']} | {mark[r['data']['has']]} | "
              f"{mark[r['card']['has']]} | {'O' if r['data']['top5'] else 'X'} | {how} |")  # fmt: skip


if __name__ == "__main__":
    main()
