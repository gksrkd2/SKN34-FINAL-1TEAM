"""한 턴 (무료 · LLM 모드 공통). agents.md 2.1 · 10.1절.

가림 · 길이 → 입구 관문 → (범위 밖 · 되묻기 · 담당 하나 · 오케스트레이터) → [LLM 모드면 글 다시 쓰기] → 출력 검사.
DB · HTTP를 모른다: 프로젝트 사실(ProjectFacts)과 지식(KB)은 chat.service가 짧은 DB 세션으로 읽어 넘긴다.
돌려주는 waiting은 되물은 담당의 칸(다음 턴의 짧은 답을 그 담당이 받게). 저장은 chat.service가 한다.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from app.agent import llm
from app.agent.schemas import FAILED_TEXT
from app.agent.v3 import check, house, llm_mode, orchestrator, policy, templates
from app.agent.v3 import gate as gate_mod
from app.agent.v3.answer import KB, T_HIGH, Part, Task, next_card
from app.agent.v3.schemas import (
    TEXT_MAX,
    AgentAnswer,
    Button,
    GateResult,
    ProjectFacts,
    Trace,
    TradeCode,
    TurnContext,
    UiCard,
)
from app.agent.v3.specialists import registered
from app.agent.v3.trades import BY_CODE, TRADE_CODES, trades_in
from app.config import settings
from app.knowledge import search_diagnostics

CHITCHAT = re.compile(r"로또|주식|코인|집값|영화|점심|저녁\s*뭐|강아지|번역|날씨|심심|노래|게임")


@dataclass
class TurnResult:
    answer: AgentAnswer
    waiting: dict | None  # {route, trade, slot, q} — chat.service가 짧게 보관
    label: str | None  # 분류기 라벨(대화 표 intent_label 기록용)
    confidence: float
    source: str


def ignore_words(facts: ProjectFacts | None) -> list[str]:
    """업체 이름(예: '마루와벽')을 공종 낱말로 읽지 않게."""
    if facts is None:
        return []
    names = list(facts.visit_draft.vendors) if facts.visit_draft else []
    if facts.visit_draft:
        names += [r.vendor for r in facts.visit_draft.ranges]
    names += [e.vendor for e in facts.estimates]
    return sorted({n for n in names if n}, key=len, reverse=True)


def _out(
    text: str, flags: list[str], facts: ProjectFacts | None, *, calc_trade: TradeCode | None = None
) -> Part:
    part = Part(route="out_of_scope")
    found = trades_in(text)
    if "legal_case" in flags:
        line = templates.OUT["legal"]
    elif calc_trade:
        line = templates.OUT["calc"].format(ko=BY_CODE[calc_trade].ko)
    elif policy.calc_request(text) and found and not BY_CODE[found[0]].calc:
        line = templates.OUT["calc"].format(ko=BY_CODE[found[0]].ko)
    elif CHITCHAT.search(text):
        line = templates.OUT["chat"]
    else:
        line = templates.OUT["service"]
    part.add(templates.section([line], route="out_of_scope"), f"{line}\n{templates.ALLOWED}")
    nxt = templates.NEXT.get(facts.stage, []) if facts else templates.NO_PROJECT_NEXT
    part.cards.append(UiCard(kind="next_step", choices=list(nxt)))
    return part


async def _llm(part: Part, kb: KB, question: str) -> tuple[Part, list[str]]:
    """카드 · 조각 묶음만 다시 쓴다. 점수 높은 카드 · 정해 둔 글 · 계산 묶음은 그대로(카드 먼저)."""
    used: list[str] = []
    calc = " ".join(f"{c.label} {c.qty or ''}{c.unit} {c.amount or ''} {c.note}" for c in part.calc)
    interpreted = {code for code, _ in kb.interpretations}
    failed = {code for (code, _), result in kb.interpretations.items() if result is None}
    if part.ask and part.ask.trade in failed:
        part.ask = None
    out = []
    for sec in part.sections:
        if sec.route == "trade" and sec.trade in interpreted:
            if sec.trade not in failed or sec.source not in ("card", "extract"):
                out.append(sec)
            continue
        tag = next((c for x in sec.sentences for c in x.cites if c.startswith("card:")), None)
        if sec.source == "card" and tag and part.scores.get(tag, 0) >= T_HIGH:
            out.append(sec)
            continue
        refs = {c for x in sec.sentences for c in x.cites if c.startswith("K")}
        evidence = {r: kb.ix.by_ref[r].chunk.text for r in refs if r in kb.ix.by_ref}
        new, dropped = await llm_mode.rewrite(
            sec, route=sec.route, question=question, evidence=evidence, calc=calc
        )
        part.dropped.extend(dropped)
        if new is not None and sec.route in llm_mode.VERSION:
            used.append(sec.route)
        out.append(new or sec)
    part.sections = out
    return part, list(dict.fromkeys(used))


type VectorLookup = Callable[[str], Awaitable[tuple[str, ...]]]


async def _interpret_before_split(
    trades: list[TradeCode], question: str, *, context: str = ""
) -> dict[TradeCode, object | None]:
    results: dict[TradeCode, object | None] = {}
    for code in dict.fromkeys(trades):
        specialist = registered().get(code)
        if specialist is None or specialist.interpret_question is None:
            continue
        try:
            results[code] = await specialist.interpret_question(question, context=context)
        except llm.LLMError:
            results[code] = None
        if len(results) == orchestrator.MAX_PARTS:
            break
    return results


async def _interpret(
    tasks: list[Task],
    kb: KB,
    masked: str,
    button: Button | None,
    *,
    before_split: dict[TradeCode, object | None],
) -> KB:
    results: dict[tuple[str, str], object | None] = {}
    for task in tasks:
        if (
            task.route == "quote_explanation"
            and button is None
            and settings.jev_enabled
            and task.facts
            and task.facts.standard
        ):
            choice, _ = await _route_choice(
                task.text,
                "견적 질문 전체에서 고객이 마지막으로 확인하려는 금액의 범위를 고르세요. "
                "특정 항목을 언급해도 여러 항목을 합산한 값이나 전체 계산 근거를 물으면 standard_total, "
                "그 항목 한 줄 자체를 물으면 standard_line입니다. 금액은 계산하지 마세요.",
                {
                    "standard_total": "표준견적서의 여러 항목을 모두 합한 값 또는 전체 합계의 근거",
                    "standard_line": "표준견적서에서 특정 항목 한 줄만의 금액 또는 포함 여부",
                    "other": "업체 가견적 차이 또는 실측 견적서 비교",
                    "unclear": "어떤 금액이나 비교를 원하는지 불명확함",
                },
            )
            results["quote_explanation", task.text] = choice or "unclear"
        if task.route != "trade" or not task.trades:
            continue
        code = task.trades[0]
        if code in before_split:
            results[code, task.search_text] = before_split[code]
            continue
        specialist = registered().get(code)
        if specialist is None or specialist.interpret_question is None:
            continue
        if (
            button
            and task.slot
            and button.slot == task.slot
            and button.trade == code
            and button.value == task.value
        ):
            pick = next_card(kb, task.slot, task.value or "")
            options = next((s.options for s in BY_CODE[code].slots if s.key == task.slot), ())
            if task.value in options or (pick and pick.card is not None):
                continue
        question = masked if task.slot else task.text
        context = task.asked if task.slot else masked if masked != question else ""
        if not question:
            continue
        try:
            result = await specialist.interpret_question(question, context=check.mask(context))
        except llm.LLMError:
            result = None
        results[code, task.search_text] = result
    return replace(kb, interpretations=results) if results else kb


async def _prepare_search(tasks: list[Task], kb: KB, lookup: VectorLookup) -> KB:
    vectors = dict(kb.vector_rids)
    cached: dict[str, tuple[str, ...]] = {}
    for task in tasks:
        if task.route != "trade" or not task.trades:
            continue
        code = task.trades[0]
        specialist = registered().get(code)
        if specialist is None or specialist.vector_query is None:
            continue
        pick = next_card(kb, task.slot, task.value) if task.slot and task.value else None
        if pick and (pick.card is not None or pick.again):
            continue
        question = task.search_text
        query = specialist.vector_query(question)
        if query and question:
            query = check.mask(query).strip()[:TEXT_MAX]
            if query and query not in cached:
                cached[query] = await lookup(query)
            if query:
                vectors[code, question] = cached[query]
    return replace(kb, vector_rids=vectors) if vectors else kb


async def _route_choice(
    text: str, instructions: str, criteria: dict[str, str]
) -> tuple[str | None, float]:
    try:
        choice, confidence = await llm.jev_choice(text, instructions, criteria)
    except llm.LLMError:
        return None, 0.0
    return (choice if confidence >= settings.intent_confidence_threshold else None), confidence


async def run_turn(
    text: str,
    ctx: TurnContext,
    *,
    kb: KB,
    facts: ProjectFacts | None = None,
    waiting: dict | None = None,
    button: Button | None = None,
    load_vectors: VectorLookup | None = None,
) -> TurnResult:
    masked = check.mask(text or "").strip()[:TEXT_MAX]
    ignored = ignore_words(facts)
    has_project = facts is not None
    w_route = waiting.get("route") if waiting else None
    g = gate_mod.gate(
        masked, view=ctx.view, waiting=w_route, button=button, has_project=has_project,
        ignore=ignored, mode=ctx.mode,
    )  # fmt: skip
    ask_prompt = "어떤 공사나 자재에 관한 질문인지 조금 더 알려 주세요."
    if ctx.mode == "llm" and button is None and settings.jev_enabled:
        if g.source == "waiting" and waiting and waiting.get("slot"):
            spec = BY_CODE.get(waiting.get("trade"))
            slot = next((s for s in spec.slots if s.key == waiting["slot"]), None) if spec else None
            previous = check.mask(waiting.get("q") or "")[:TEXT_MAX]
            choice, confidence = await _route_choice(
                masked,
                "입력된 현재 메시지만 분류하세요. 다음 이전 대화는 현재 메시지가 어디에 이어지는지 판단하는 문맥입니다. "
                f"이전 요청: {previous}\n확인 중인 질문: {slot.question if slot else ''}",
                {
                    "followup": "현재 메시지가 앞선 확인에 답하거나, 같은 증상에 대한 정정 또는 확인 방법을 물음",
                    "new": "현재 메시지가 별개의 집 공사·견적·일정·업체 상담을 요청함",
                    "outside": "현재 메시지가 별개의 주제로 바뀌었고 집 공사·견적·일정·업체 상담 범위 밖임",
                    "unclear": "앞선 질문과 현재 메시지의 관계를 알 수 없음",
                },
            )
            if choice in ("new", "outside"):
                waiting = None
                g = (
                    GateResult(
                        route="out_of_scope", source="model", policy=g.policy, confidence=confidence
                    )
                    if choice == "outside"
                    else gate_mod.gate(
                        masked,
                        view=ctx.view,
                        has_project=has_project,
                        ignore=ignored,
                        mode=ctx.mode,
                    )
                )
        if g.route == "schedule" and g.source == "rule":
            choice, confidence = await _route_choice(
                masked,
                "현재 메시지가 이 프로젝트의 공사·실측 일정에 관한지 판단하세요.",
                {
                    "project": "프로젝트의 공사·실측 일정이나 공정표에 관한 요청",
                    "outside": "공사·실측과 관계없는 별개의 일정 요청",
                    "unclear": "어떤 일정인지 질문만으로 판단하기 어려움",
                },
            )
            if choice != "project":
                if choice == "outside":
                    g = GateResult(
                        route="out_of_scope", source="model", policy=g.policy, confidence=confidence
                    )
                else:
                    g = GateResult(
                        route="ask_back", source="model", policy=g.policy, confidence=confidence
                    )
                    ask_prompt = (
                        "어떤 일정인지 조금 더 알려 주세요. 우리 집 공사나 실측 일정인가요?"
                    )
    if (
        ctx.mode == "llm"
        and button is None
        and g.source != "waiting"
        and g.route == "trade"
        and not g.trades
        and settings.jev_enabled
    ):
        criteria = {
            code: f"{BY_CODE[code].ko} 공사의 자재·시공 방법·상태에 관한 질문"
            for code in TRADE_CODES
        }
        criteria["unclear"] = "어느 한 공종인지 판단하기 어렵거나 특정 공종 상담이 아님"
        try:
            code, confidence = await llm.jev_choice(
                masked,
                "표현에 쓰인 단어보다 질문 전체의 뜻으로 담당 공종 하나를 고르세요. "
                "공종 하나를 확실히 고르기 어렵다면 unclear를 선택하세요.",
                criteria,
            )
        except llm.LLMError:
            code, confidence = "unclear", 0.0
        if code in TRADE_CODES and confidence >= settings.intent_confidence_threshold:
            g = g.model_copy(update={"trades": [code], "source": "model", "confidence": confidence})
        else:
            g = g.model_copy(update={"route": "ask_back", "candidates": []})
    before_split: dict[TradeCode, object | None] = {}
    excluded_trades: set[TradeCode] = set()
    blocked_calc_trade: TradeCode | None = None
    if ctx.mode == "llm" and button is None:
        if g.route in ("trade", "multi") and len(g.trades) > 1:
            before_split = await _interpret_before_split(g.trades, masked)
            requested: set[TradeCode] = set()
            contextual: set[TradeCode] = set()
            for interpretation in before_split.values():
                if getattr(interpretation, "lookup_text", None):
                    requested.update(getattr(interpretation, "requested_trades", ()))
                    contextual.update(getattr(interpretation, "contextual_trades", ()))
            # 다른 담당이 실제 요청으로 확인한 공종은 한쪽의 배경 판단으로 빼지 않는다.
            excluded_trades = contextual.intersection(g.trades) - requested
            remaining = [code for code in g.trades if code not in excluded_trades]
            if not remaining:
                excluded_trades.clear()
                remaining = g.trades
            route = "multi" if requested.intersection(remaining) else g.route
            if g.source != "waiting" and gate_mod.mixed_calc_request(
                masked, g.trades, ignore=ignored
            ):
                blocked_calc_trade = next(
                    (code for code in remaining if not BY_CODE[code].calc), None
                )
                if blocked_calc_trade is not None:
                    route, remaining = "out_of_scope", []
                elif len(remaining) == 1:
                    route = "trade"
            g = g.model_copy(update={"route": route, "trades": remaining})
        elif g.route == "guide" and waiting is not None:
            code = waiting.get("trade")
            spec = BY_CODE.get(code)
            slot = (
                next((s for s in spec.slots if s.key == waiting.get("slot")), None)
                if spec
                else None
            )
            if slot and slot.interpret_followup:
                previous = f"{waiting.get('q', '')}\n확인 중인 질문: {slot.question}"
                before_split = await _interpret_before_split(
                    [code], masked, context=check.mask(previous)
                )
                if getattr(before_split.get(code), "continue_waiting", False):
                    g = g.model_copy(
                        update={"route": "trade", "trades": [code], "source": "waiting"}
                    )
    followup_guidance = ""
    if waiting and waiting.get("slot"):
        waiting_code = waiting.get("trade")
        waiting_spec = BY_CODE.get(waiting_code)
        waiting_slot = (
            next((s for s in waiting_spec.slots if s.key == waiting.get("slot")), None)
            if waiting_spec
            else None
        )
        if waiting_slot and waiting_slot.followup_routes:
            routes = dict(waiting_slot.followup_routes)
            target = None
            if button and button.slot == waiting_slot.key and button.trade == waiting_code:
                target = routes.get(button.value or "")
                if target:
                    masked = button.value or masked
            elif button is None and g.source == "waiting":
                previous = f"{waiting.get('q', '')}\n확인 중인 질문: {waiting_slot.question}"
                if waiting_code not in before_split:
                    before_split.update(
                        await _interpret_before_split(
                            [waiting_code], masked, context=check.mask(previous)
                        )
                    )
                candidate = getattr(before_split.get(waiting_code), "followup_trade", None)
                if candidate in routes.values():
                    target = candidate
            if target in BY_CODE:
                followup_guidance = waiting_slot.followup_guidance
                g = g.model_copy(update={"route": "trade", "trades": [target]})
                waiting = None
    slot = value = None
    asked = ""
    if waiting and waiting.get("slot") and (g.source == "waiting" or (button and button.slot)):
        slot = waiting["slot"]
        value = (button.value if button and button.value else masked)[:40]
        asked = waiting.get("q", "")
        if waiting.get("trade"):
            g = g.model_copy(update={"route": "trade", "trades": [waiting["trade"]]})
    task = Task(text=masked, route=g.route, trades=g.trades, policy=g.policy, ctx=ctx, facts=facts,
                slot=slot, value=value, asked=asked)  # fmt: skip
    tasks = orchestrator.split(task) if g.route == "multi" else [task]
    if g.route == "multi" and excluded_trades:
        tasks = [
            subtask
            for subtask in tasks
            if not (subtask.route == "trade" and set(subtask.trades) & excluded_trades)
        ]
        if len(g.trades) == 1 and all(
            subtask.route == "trade" and subtask.trades == g.trades for subtask in tasks
        ):
            g = g.model_copy(update={"route": "trade"})
            task = replace(task, route="trade")
            tasks = [task]
    if ctx.mode == "llm":
        kb = await _interpret(tasks, kb, masked, button, before_split=before_split)
        if load_vectors is not None:
            kb = await _prepare_search(tasks, kb, load_vectors)
    names: list[str] = []
    failed_parts = 0
    if g.route == "out_of_scope":
        part = _out(masked, g.policy, facts, calc_trade=blocked_calc_trade)
    elif g.route == "ask_back":
        part = Part(route="ask_back")
        prompt = templates.ASK_BACK if g.candidates else ask_prompt
        part.add(templates.section([prompt], route="ask_back"), prompt)
        if g.candidates:
            part.cards.append(UiCard(kind="choices", title="궁금한 것", choices=g.candidates))
    elif g.route == "multi":
        part, names, failed_parts = orchestrator.run(task, kb, tasks=tasks)
    else:
        part = orchestrator.AGENTS[g.route](task, kb)
    routes: list[str] = []
    if ctx.mode == "llm" and g.route in ("guide", "trade", "multi"):
        part, routes = await _llm(part, kb, masked)
        for (code, _), result in kb.interpretations.items():
            if result is None:
                line = f"{FAILED_TEXT}."
                part.add(
                    templates.section(
                        [line], title=f"[{BY_CODE[code].ko}]", route="trade", trade=code
                    ),
                    line,
                )
    if followup_guidance and not part.sections and part.unknown:
        part.unknown.clear()
        part.add(
            templates.section([followup_guidance], route="trade", trade=g.trades[0]),
            followup_guidance,
        )
    prompts = [llm_mode.VERSION[r] for r in routes]
    ans = AgentAnswer(
        sections=part.sections, calc=part.calc, cards=part.cards, ask=part.ask,
        unknown=part.unknown, suggest=part.suggest[:3],
        trace=Trace(
            route=g.route, source=g.source, confidence=g.confidence, trades=g.trades, policy=g.policy,
            mode=ctx.mode, cards=list(dict.fromkeys(part.used_cards)),
            chunks=list(dict.fromkeys(part.used_chunks)), prompts=prompts, card_set=kb.cards.version,
            parts=names, failed_parts=failed_parts, dropped=part.dropped,
        ),
    )  # fmt: skip
    ans = check.final(ans, prompt="\n".join(llm_mode.prompt(r) for r in routes) or None)
    interpretation = kb.interpretations.get((part.trade, task.search_text)) if part.trade else None
    ans = house.shape(
        ans,
        task,
        part.trade,
        vendor_request=part.vendor_request
        if part.vendor_request is not None
        else getattr(interpretation, "vendor_request", None),
    )  # 결론 한 줄 · 이 집 견적서 카드 · 업체에 요청할 말
    new_wait = None
    if ans.ask is not None:
        new_wait = {"route": "trade", "trade": ans.ask.trade, "slot": ans.ask.slot, "q": masked}
    if (observed := search_diagnostics.active.get()) is not None:
        trace = ans.trace
        refs = list(
            dict.fromkeys(
                ref
                for sec in ans.sections
                for sentence in [*sec.sentences, sec.tip, sec.caution]
                if sentence is not None
                for ref in sentence.cites
            )
        )
        observed.analysis = {
            "route": g.route,
            "route_source": g.source,
            "confidence": g.confidence,
            "trades": [BY_CODE[code].ko for code in trace.trades],
            "handlers": [
                BY_CODE[code].ko if code in BY_CODE else route
                for part_name in trace.parts
                for route, _, code in [part_name.partition(":")]
            ]
            or ([BY_CODE[trace.trades[0]].ko] if g.route == "trade" and trace.trades else []),
            "sources": list(dict.fromkeys(sec.source for sec in ans.sections)),
            "cards": trace.cards,
            "refs": refs,
            "searches": [
                {
                    "query": search.query,
                    "enough": search.enough,
                    "trades": list(search.trades),
                    "trade_labels": [
                        BY_CODE[code].ko if code in BY_CODE else code for code in search.trades
                    ],
                    "elapsed_ms": search.elapsed_ms,
                    "actual_k": search.actual_k,
                    "retained": sorted(search.retained),
                    "candidates": [
                        {
                            "ref": hit.ref,
                            "title": hit.title,
                            "section": hit.section,
                            "score": round(hit.score, 2),
                            "excluded": hit.ref not in search.retained,
                            "used": hit.ref in refs,
                        }
                        for hit in search.hits
                    ],
                    "top10": [
                        {
                            "ref": hit.ref,
                            "title": hit.title,
                            "section": hit.section,
                            "score": round(hit.score, 2),
                            "retained": hit.ref in search.retained,
                            "used": hit.ref in refs,
                        }
                        for hit in search.top10
                    ]
                    if search.actual_k is not None
                    else None,
                }
                for search in observed.searches
            ],
            "quote_available": bool(facts and facts.standard is not None),
            "quote_used": any(box.ref.startswith("standard.") for box in ans.calc)
            or any(card.kind == "house" for card in ans.cards),
            "schedule_available": bool(facts and facts.plan is not None),
            "schedule_used": any(box.ref.startswith("plan.") for box in ans.calc),
            "waiting_before": waiting.get("slot") if waiting else None,
            "waiting_used": slot is not None,
            "waiting_after": new_wait.get("slot") if new_wait else None,
        }
    return TurnResult(ans, new_wait, g.label, g.confidence, g.source)
