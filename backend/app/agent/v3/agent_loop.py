"""공종 에이전트 판단 루프(LLM 켬에서만). 처음 쓰는 공종은 바닥이에요.

- LLM은 도구를 고르고 칸만 채워요. 실행 · 결과 · 검사는 코드가 해요. DB에 쓰지 않아요.
- 상한: 도구 차례 4번 · 글 쓰는 LLM 호출 6번(v2/ask.py와 같음)과 뜻 검사 호출 2번(작은 모델). 도구 차례를 다 쓰면 도구 없이 답만 받아요.
  한 턴은 45초까지예요(MAX_SECONDS).
- 답 꼴: {"sentences": [{"text", "cites"}]}. 꼴이 틀리면 한 번만 다시 쓰라고 해요.
- LLM 실패 · 상한 초과 · 검사 뒤 남은 문장 없음 → part=None(부르는 쪽이 규칙 흐름 답을 그대로 씀).
- 근거 검사: 작은 모델이 문장마다 근거 글(조각 · 카드)과 뜻을 견줘 판정해요(agent_verify). 근거에 있는 문장과 사실을
  말하지 않는 문장(할 일 안내 · 단정하지 않는 말 · 몸을 지키는 말 · 고지)만 남겨요. 판정을 못 받으면 낱말 겹침
  (OVERLAP)으로 봐요. 걸린 문장이 있으면 한 번만 고쳐 쓰라고 하고, 그래도 걸리면 빼요.
- 범위 검사: 공종 도구 모음의 scope가 정해 둔 글을 돌려주면 그 문장을 정해 둔 글로 바꿔요.
- 답 먼저: 에이전트 글이 맨 앞이라 첫 문장부터 답해요. 규칙 흐름의 정해 둔 고지(정책 · 주의)는 '꼭 알릴 것'으로
  넘겨 답 안에 넣게 하고, 코드는 뜻이 빠졌는지만 봐서(COVER) 빠진 고지만 답 뒤에 붙여요.
- 공종 도구 모음(Toolbox)의 상태는 hits(보인 근거) · cards(보인 카드) · calc_refs(계산 상자 번호) · ask · handoff를
  가져야 해요.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.agent import llm
from app.agent.v3 import agent_verify, check, templates
from app.agent.v3.answer import KB, Part, Task, calc_box
from app.agent.v3.llm_mode import LlmSection
from app.agent.v3.llm_mode import _data as data_text
from app.agent.v3.schemas import Section, Sentence
from app.agent.v3.specialists import registered
from app.agent.v3.trades import BY_CODE
from app.knowledge import bm25

log = logging.getLogger(__name__)
VERSION = "trade_agent_v4"
PROMPT = Path(__file__).with_name("prompts") / f"{VERSION}.md"
MAX_TOOL_ROUNDS = 4
MAX_CALLS = 6
MAX_CALLS_PER_ROUND = 3
MAX_SECONDS = 45  # 한 턴 전체(잰 값은 평균 10초 · 최대 19초). 넘으면 앞 답이나 규칙 흐름 답
MAX_SENTENCES = 5
SAME = 0.8  # 앞 문장과 이만큼 겹치면 같은 말로 봐요
FIX = '답 꼴이 틀렸어요. {"sentences": [{"text": "...", "cites": ["K123"]}]} JSON 하나로만 다시 써 주세요.'
_JSON = re.compile(r"\{.*\}", re.DOTALL)
# 문장의 두 글자 묶음 중 근거 글에 있는 몫. 카드 문장으로 재면 사람이 쓴 문장의 99.2%가 넘고 엉뚱한 글은 0.8%만 넘어요
OVERLAP = 0.25
# 고객 질문 낱말을 받아 쓴 답은 근거만으로 0.25가 안 나와요. 근거와 0.15 이상, 근거 + 질문과 0.4 이상 겹치면 받아요
OVERLAP_LOW, OVERLAP_Q = 0.15, 0.4
OVERLAP_STRICT = 0.4  # 위험한 행동 · 위험물 · 약속이 든 문장(판정을 못 받았을 때)
# 근거 글에 없어도 쓸 수 있는 번호(신고 · 상담 전화로 쓸 때만 숫자 검사에서 허용)
EMERGENCY = re.compile(
    r"(?<!\d)(119|112|1372)(?:에|로|번|\s*소비자)[^.]{0,20}(?:신고|연락|전화|상담|문의|요청|물어)"
)
FIX_CITES = (
    "아래 문장은 근거 글과 맞지 않아 고객에게 보이지 않아요. 근거 글의 낱말을 살려 다시 쓰고 맞는 ref를 달아 주세요. "
    "근거가 없으면 사실을 말하지 말고 '단정하기 어려워요'나 확인할 곳 안내로 바꾸거나 빼 주세요. 첫 문장은 질문의 "
    "답으로 두고, 나머지 문장은 그대로 넣되 같은 말을 두 번 쓰지 말고 JSON 전체를 다시 써 주세요."
)
# 앞 문장이 검사에서 빠진 뒤 남은 첫 문장 앞의 이음말은 떼요
LEAD = re.compile(r"^(?:다만|또한|그리고|그래서|따라서|하지만|그러나|게다가|특히)\s*,?\s*")
# 정해 둔 고지(templates 정책 글)와, 그 뜻이 에이전트 글에 이미 들었는지 보는 말. 짝이 없는 고지는 늘 뒤에 붙여요
COVER = (
    # '표준견적서'는 믿집 양식이라 업체 견적서에서 확인하라는 말이 아니에요
    (
        "금액은 실측 뒤 업체 견적서",
        re.compile(r"(?<!표준)(?<!표준 )(?:견적서|견적.{0,12}(?:확인|비교|받))"),
    ),
    (
        "표준견적서 합계에는 안 들어",
        re.compile(
            r"표준\s*견적서.{0,24}(?:안\s*들|들어가지\s*않|포함되지|포함하지|따로|별도|빠|제외)"
        ),
    ),
    ("마루는 강마루 기준", re.compile(r"강마루\s*(?:를\s*)?(?:기준|로\s*(?:계산|보|본))")),
    (
        "걸레받이 · 현관과 발코니 타일은",
        re.compile(
            r"걷어내기.{0,40}(?:포함되지|포함하지|들어\s*있지|안\s*들어|빠져|빠졌|빠진|제외|빼)"
        ),
    ),
    ("말씀하신 평수가 아니라", re.compile(r"평이?\s*아니라|이\s*공사에\s*넣은|공사\s*면적")),
    (
        "만 계산해요",
        re.compile(
            r"계산하지\s*(?:않|못)|만\s*계산|(?:금액|가격|비용).{0,20}(?:없어|안내하기\s*어려|말하기\s*어려)"
        ),
    ),
    ("믿집이 계산하지 않아요", re.compile(r"계산하지\s*(?:않|못)|계산(?:이|은)?\s*(?:없|안\s)")),
    ("기간은 집을 본 뒤", re.compile(r"기간.{0,24}(?:업체|실측|집을 본)|(?:업체|실측).{0,24}기간")),
    (
        "하자인지는 믿집이 판정",
        re.compile(
            r"(?:판정|단정|판단).{0,40}(?:사진|기록)|(?:사진|기록).{0,40}(?:업체|상담|1372)"
        ),
    ),
    ("추천하지 않아요", re.compile(r"추천(?:하지|은\s*하지|드리지|은\s*어려|하기\s*어려)")),
    ("전문 업체에 맡기는 게 안전", re.compile(r"전문\s*업체")),
    (
        "실측 때 업체가 바닥",
        re.compile(r"실측.{0,40}(?:수평|습기|문턱|배관)|(?:수평|습기|문턱|배관).{0,40}실측"),
    ),
    ("직접 봐야 정확히", re.compile(r"실측|직접\s*(?:보|확인)")),
)


@dataclass(frozen=True)
class Toolbox:
    defs: list[dict]
    call: Callable[..., Any]  # (name, arguments, task, kb, state) → Out(content, ok, end_turn)
    state: Callable[[], Any]
    scope: Callable[..., str | None] | None = None  # 범위 밖 말이면 정해 둔 글(글, 답 문장인지)


@dataclass
class Result:
    part: Part | None
    why: str  # ok · ask · llm_error · timeout · over_budget · bad_format · all_dropped · error
    calls: int = 0
    rounds: int = 0
    tools: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {"input": 0, "cached": 0, "output": 0})
    dropped: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)  # 근거 검사에서 빠진 문장(평가 기록용)


def system(code: str) -> str:
    base = PROMPT.read_text(encoding="utf-8").rstrip()
    sp = registered().get(code)
    if sp is None or sp.prompt_path is None:
        return base
    return f"{base}\n\n{sp.prompt_path.read_text(encoding='utf-8')}"


def user_message(task: Task, notes: list[str] | None = None) -> str:
    lines = [f"고객 질문: {check.mask(task.text)}"]
    if task.slot and task.value:
        lines += [
            f"앞에서 물은 것: {check.mask(task.asked)}",
            f"고객이 고른 답: {check.mask(task.value)}",
        ]
    if notes:
        lines.append("꼭 알릴 것(첫 문장은 질문의 답으로 두고, 이 뜻을 답 안에 자연스럽게 넣어):")
        lines += [f"- {n}" for n in notes]
    return "\n".join(lines)


def notices(free: Part) -> list[str]:
    """규칙 흐름이 만든 정해 둔 고지 문장들."""
    return [x.text for sec in free.sections if sec.source == "template" for x in sec.sentences]


def missing(notes: list[str], sents: list[Sentence]) -> list[str]:
    """에이전트 글에 뜻이 없는 고지만. 뜻을 볼 말(COVER)이 없는 고지는 늘 남겨요."""
    text = " ".join(x.text for x in sents)
    out = []
    for n in notes:
        rule = next((pat for key, pat in COVER if key in n), None)
        if rule is None or not rule.search(text):
            out.append(n)
    return out


def parse(text: str) -> list[Sentence] | None:
    m = _JSON.search(text or "")
    if m is None:
        return None
    try:
        sec = LlmSection.model_validate(json.loads(m.group(0)))
    except (json.JSONDecodeError, ValidationError):
        return None
    out = [Sentence(text=x.text.strip(), cites=x.cites) for x in sec.sentences if x.text.strip()]
    return out[:MAX_SENTENCES] or None


def card_text(c: Any) -> str:
    xs = [x.text for x in c.answer] + [x.text for x in (c.caution, c.tip) if x]
    if c.compare:
        xs += [" · ".join(r.cells) for r in c.compare.rows]
    return " ".join(xs)


def _have(refs: list[str], kb: KB, cards: dict[str, Any] | None = None) -> set[str]:
    out: set[str] = set()
    for r in refs:
        if r in kb.ix.by_ref:
            out |= set(bm25.grams(kb.ix.by_ref[r].chunk.text))
        elif cards and r in cards:
            out |= set(bm25.grams(card_text(cards[r])))
    return out


def overlap(
    text: str, refs: list[str], kb: KB, extra: str = "", cards: dict[str, Any] | None = None
) -> float:
    g = set(bm25.grams(text))
    have = _have(refs, kb, cards) | set(bm25.grams(extra))
    return len(g & have) / len(g) if g else 0.0


def grounded(
    text: str, refs: list[str], kb: KB, question: str, cards: dict[str, Any] | None = None
) -> bool:
    c = overlap(text, refs, kb, cards=cards)
    if agent_verify.blocked(text) or agent_verify.HAZARD.search(text):
        return c >= OVERLAP_STRICT
    return c >= OVERLAP or (
        c >= OVERLAP_LOW and overlap(text, refs, kb, question, cards) >= OVERLAP_Q
    )


def ground(
    sec: Section,
    kb: KB,
    scope: Callable[..., str | None] | None,
    question: str = "",
    cards: dict[str, Any] | None = None,
    judged: dict[str, agent_verify.Verdict] | None = None,
    shown: list[str] | None = None,
    notes: str = "",
) -> tuple[Section | None, list[str], list[str]]:
    """범위 밖 문장은 정해 둔 글로, 근거와 안 맞는 번호 · 문장은 빼요. 남은 문장이 없으면 None.

    정해 둔 글은 고객이 그 일을 물었을 때만 넣고, 묻지 않았는데 나온 범위 밖 문장은 빼기만 해요."""
    out: list[Sentence] = []
    dropped: list[str] = []
    removed: list[str] = []  # 빠진 문장(평가 기록용, 답 · 로그에는 남기지 않음)
    asked = scope(question) if scope else None
    for x in sec.sentences:
        fixed = scope(x.text, True) if scope else None
        if fixed and fixed == asked:
            if all(o.text != fixed for o in out):
                out.append(Sentence(text=fixed))
            dropped.append("범위 밖 말을 정해 둔 글로 바꿈")
            continue
        if fixed:
            dropped.append("묻지 않은 범위 밖 말")
            removed.append(x.text)
            continue
        refs = [r for r in x.cites if r in kb.ix.by_ref or (cards and r in cards)]
        good = [r for r in refs if grounded(x.text, [r], kb, question, cards)]
        if not good and refs and grounded(x.text, refs, kb, question, cards):
            good = refs  # 근거 둘을 합쳐 한 문장으로 쓴 경우
        v = judged.get(x.text) if judged is not None else None
        if v == "supported":  # 근거 번호를 잘못 달았어도 보인 글 하나나 고지와는 겹쳐야 해요
            near = [
                r for r in shown or refs if overlap(x.text, [r], kb, cards=cards) >= OVERLAP_LOW
            ]
            said = overlap(x.text, [], kb, notes) >= OVERLAP_LOW or agent_verify.NOT.search(x.text)
            risky = agent_verify.blocked(x.text) and not good
            keep = bool(near or (notes and said)) and not risky
            cites = good or [r for r in refs if r in near]
        elif v == "no_claim":
            keep, cites = not agent_verify.blocked(x.text), []
        elif v is not None:
            keep, cites = False, []
        else:
            keep, cites = bool(good) or agent_verify.plain(x.text), good
        if keep:
            out.append(x.model_copy(update={"cites": cites}))
        else:
            dropped.append("근거와 안 맞는 문장" if refs else "근거 없는 문장")
            removed.append(x.text)
    if not out:
        return None, dropped, removed
    if sec.sentences and out[0].text != sec.sentences[0].text:  # 첫 문장이 빠졌으면 이음말을 뗀다
        first = LEAD.sub("", out[0].text)
        out[0] = out[0].model_copy(update={"text": first or out[0].text})
    return sec.model_copy(update={"sentences": out}), dropped, removed


def _repeats(a: str, b: str) -> bool:
    """b가 앞 문장 a와 거의 같은 말인지(두 글자 묶음의 SAME 이상이 a에 있음)."""
    g = set(bm25.grams(b))
    return bool(g) and len(g & set(bm25.grams(a))) / len(g) >= SAME


def _merge(part: Part, other: Part) -> None:
    part.sections += other.sections
    part.calc += other.calc
    part.cards += other.cards
    part.unknown += other.unknown
    part.used_cards += other.used_cards
    part.used_chunks += other.used_chunks
    part.dropped += other.dropped


def _ask_part(free: Part, st: Any) -> Part:
    code = st.ask.trade
    part = Part(route="trade", trade=code, ask=st.ask)
    part.add(
        templates.section(
            [st.ask.question], title=f"[{BY_CODE[code].ko}]", route="trade", trade=code
        ),
        st.ask.question,
    )
    notes = notices(free)
    if notes:  # 되묻기가 먼저, 고지는 뒤에
        part.add(templates.section(notes, route="trade", trade=code), "\n".join(notes))
    if st.handoff is not None:  # 같은 턴에 맡긴 공종 답도 같이 보여요
        _merge(part, st.handoff)
    return part


def build(
    task: Task,
    kb: KB,
    free: Part,
    st: Any,
    sents: list[Sentence],
    prompt: str,
    tool_text: list[str],
    scope: Callable[..., str | None] | None = None,
    removed: list[str] | None = None,
    judged: dict[str, agent_verify.Verdict] | None = None,
) -> tuple[Part | None, list[str]]:
    """에이전트 글을 검사해 몫으로 만든다. 숫자 · 근거 번호 · 지시문 누출은 check.section이 걸러요."""
    code = free.trade or task.trades[0]
    hits, cards = st.hits, st.cards
    refs = dict.fromkeys(st.calc_refs)  # 같은 값은 상자 하나
    boxes = [b for b in (calc_box(r, task.facts) for r in refs) if b is not None]
    calc_text = " ".join(
        f"{c.label} {c.qty or ''}{c.unit} {c.amount or ''} {c.note}" for c in boxes
    )
    sec = Section(
        title=f"[{BY_CODE[code].ko}]", source="llm", route="trade", trade=code, sentences=sents
    )
    evidence = [kb.ix.by_ref[r].chunk.text for r in hits if r in kb.ix.by_ref]
    notes = notices(free)
    allowed = "\n".join(
        [
            *evidence,
            *tool_text,
            *notes,
            task.text,
            task.asked,
            task.value or "",
            calc_text,
            *(n for x in sents for n in EMERGENCY.findall(x.text)),
        ]
    )
    shown = set(hits) | set(cards)
    kept, dropped = check.section(sec, allowed, calc_text=calc_text, shown=shown, prompt=prompt)
    if removed is not None:  # 숫자 · 표현 검사에서 빠진 문장도 남겨요(고쳐 쓰기 · 평가 기록)
        left = {x.text for x in kept.sentences} if kept else set()
        removed += [x.text for x in sents if check.mask(x.text).strip() not in left]
    if kept is not None:
        kept, more, gone = ground(
            kept, kb, scope, task.search_text, cards, judged, [*hits, *cards], " ".join(notes)
        )
        dropped += more
        if removed is not None:
            removed += gone
    if kept is None:
        return None, dropped
    cited = list(dict.fromkeys(c for x in kept.sentences for c in x.cites if c in hits))
    tags = list(dict.fromkeys(c for x in kept.sentences for c in x.cites if c in cards))
    kept.sources = [
        {
            "ref": r,
            "title": hits[r].title,
            "kind": hits[r].source_type,
            "publisher": hits[r].publisher,
        }
        for r in cited
    ]
    more_src = {x.ref: x.model_dump() for t in tags for x in cards[t].sources}
    kept.sources += [v for r, v in more_src.items() if r not in cited]
    once: list[Sentence] = []
    for x in kept.sentences:  # 고쳐 쓰다 같은 말을 두 번 하는 일 막기
        if not any(_repeats(y.text, x.text) for y in once):
            once.append(x)
    kept.sentences = once
    part = Part(route="trade", trade=code)  # type: ignore[arg-type]
    part.sections = [kept]
    tail = missing(notes, kept.sentences)
    if tail:  # 에이전트 글에 뜻이 빠진 고지만 답 뒤에(제목 없이)
        part.sections.append(templates.section(tail, route="trade", trade=code))
    part.calc = boxes
    part.cards = [c for c in free.cards if c.kind == "next_step"]
    part.suggest = list(free.suggest)  # 규칙 흐름이 고른 추천 질문 칩은 그대로
    part.used_cards = tags
    part.used_chunks = cited
    part.dropped = dropped
    if st.handoff is not None:
        _merge(part, st.handoff)
    return part, dropped


def evidence_of(st: Any, kb: KB) -> dict[str, str]:
    """이번 턴에 에이전트에게 보인 근거 글(카드 먼저)."""
    out = {t: check.mask(card_text(c)) for t, c in st.cards.items()}
    out |= {r: check.mask(kb.ix.by_ref[r].chunk.text) for r in st.hits if r in kb.ix.by_ref}
    return out


def _done(res: Result, got: tuple[Part | None, list[str], list[str]]) -> Result:
    res.part, res.dropped, res.removed = got
    res.why = "ok" if res.part is not None else "all_dropped"
    return res


def _worse(new: Part | None, old: Part | None) -> bool:
    """고쳐 쓴 답이 앞 답보다 남은 문장이나 근거 달린 문장이 적으면 앞 답을 써요."""

    def n(p: Part | None) -> tuple[int, int]:
        xs = p.sections[0].sentences if p is not None and p.sections else []
        return len(xs), sum(bool(x.cites) for x in xs)

    (a, b), (c, d) = n(new), n(old)
    return a < c or b < d


async def run(task: Task, kb: KB, free: Part, box: Toolbox) -> Result:
    """한 턴 판단 루프. free는 같은 턴의 규칙 흐름 답(고정 몫 · 되돌아갈 답)."""
    code = free.trade or task.trades[0]
    prompt = system(code)
    st = box.state()
    messages: list[dict] = [{"role": "user", "content": user_message(task, notices(free))}]
    res = Result(part=None, why="over_budget")
    tool_text: list[str] = []
    other: list[str] = []  # 검색이 아닌 도구 결과(공사 정보 · 계산 · 다른 공종 답)
    retried = False
    before: tuple[Part | None, list[str], list[str]] | None = None  # 고쳐 쓰기 전 답
    deadline = asyncio.get_running_loop().time() + MAX_SECONDS
    while res.calls < MAX_CALLS:
        offer = box.defs if res.rounds < MAX_TOOL_ROUNDS and before is None else []
        try:
            async with asyncio.timeout_at(deadline):
                r = await llm.chat_tools(prompt, messages, offer)
        except (llm.LLMError, TimeoutError) as e:
            if before is not None:  # 고쳐 쓰기만 실패: 앞 답을 써요
                return _done(res, before)
            res.why = "timeout" if isinstance(e, TimeoutError) else "llm_error"
            return res
        res.calls += 1
        for k in res.usage:
            res.usage[k] += int((r.get("usage") or {}).get(k) or 0)
        calls = r.get("tool_calls") or []
        if calls and offer:
            res.rounds += 1
            messages.append(
                {"role": "assistant", "content": r.get("text") or "", "tool_calls": calls}
            )
            for i, c in enumerate(calls):
                if i >= MAX_CALLS_PER_ROUND:
                    content = json.dumps(
                        {"error": "한 번에 도구는 3개까지예요"}, ensure_ascii=False
                    )
                    end = False
                else:
                    try:
                        out = box.call(c["name"], c.get("arguments"), task, kb, st)
                    except Exception as e:  # noqa: BLE001 - 도구 오류는 오류 글로 돌려주고 루프를 이어 가요
                        log.warning("판단 루프 도구 오류: %s", type(e).__name__)
                        out = None
                    res.tools.append(str(c.get("name")))
                    if out is None:
                        content = json.dumps(
                            {"error": "도구를 실행하지 못했어요"}, ensure_ascii=False
                        )
                        end = False
                    else:
                        content, end = data_text(out.content), out.end_turn
                    tool_text.append(content)
                    if c.get("name") != "search_knowledge":
                        other.append(content)
                messages.append(
                    {"role": "tool", "tool_call_id": c.get("id") or "", "content": content}
                )
                if end:
                    res.part, res.why = _ask_part(free, st), "ask"
                    return res
            continue
        sents = parse(r.get("text") or "")
        if sents is None and before is not None:
            break
        if sents is None:
            if retried:
                res.why = "bad_format"
                return res
            retried = True
            messages += [
                {"role": "assistant", "content": r.get("text") or ""},
                {"role": "user", "content": FIX},
            ]
            continue
        removed: list[str] = []
        judged = None  # 시간이 다 됐으면 낱말 겹침으로 봐요
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout_at(deadline):
                judged = await agent_verify.judge(
                    task.search_text,
                    [check.mask(x.text).strip() for x in sents],
                    evidence_of(st, kb),
                    notices(free),
                    other,
                )
        try:
            part, dropped = build(
                task, kb, free, st, sents, prompt, tool_text, box.scope, removed, judged
            )
        except Exception as e:  # noqa: BLE001 - 검사 · 조립이 깨지면 규칙 흐름 답으로
            log.warning("판단 루프 답 조립 오류: %s", type(e).__name__)
            res.part, res.why = None, "error"
            return res
        if before is None and removed and res.calls < MAX_CALLS:
            before = (part, dropped, removed)
            messages += [
                {"role": "assistant", "content": r.get("text") or ""},
                {
                    "role": "user",
                    "content": FIX_CITES + "\n" + "\n".join(f"- {x}" for x in removed),
                },
            ]
            continue
        if before is not None and _worse(part, before[0]):
            part, dropped, removed = before
        return _done(res, (part, dropped, removed))
    return _done(res, before) if before is not None else res
