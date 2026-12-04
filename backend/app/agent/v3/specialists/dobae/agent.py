"""도배 상담 시작점."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from app.agent import usage_diagnostics
from app.agent.schemas import FAILED_TEXT
from app.agent.v3 import check, templates
from app.agent.v3.answer import NO_EXTRACT, Part, _supported_card, drop_promise
from app.agent.v3.schemas import AskSlot, Section, Sentence
from app.agent.v3.specialists.dobae.question import Conditions, conditions_for, interpret_question
from app.agent.v3.specialists.dobae.retrieval import reviewed_quotes, selected_quotes
from app.agent.v3.trades import BY_CODE
from app.knowledge import bm25, search_diagnostics
from app.knowledge.cards import AnswerCard, CardSentence, CardSet, build

if TYPE_CHECKING:
    from app.agent.v3.answer import KB, Task
    from app.agent.v3.specialists import TradeRunner
    from app.agent.v3.specialists.dobae.question import ComparisonCriterion

__all__ = ["interpret_question", "run"]

_MATERIAL_PAIR = re.compile(
    r"(?:합지(?:\s*벽지)?\s*(?:와|이?랑|하고|나|보다|,)\s*실크"
    r"|실크(?:\s*벽지)?\s*(?:와|이?랑|하고|나|보다|,)\s*합지)(?:\s*벽지)?"
)
_COMPARE = re.compile(r"차이|비교|달라|다르|어느\s*쪽|어떤\s*게|뭐가|뭘\s*골라|더\s*")
_GENERAL_COMPARISON = re.compile(
    r"\s*(?:중(?:에)?\s*(?:뭘|뭐|어느|어떤)|(?:는|가)?\s*(?:차이|비교|뭐가\s*달라))"
)
_MATERIAL_EVIDENCE = (
    (
        "care",
        re.compile(r"얼룩|오염|물걸레|닦|청소|관리"),
        (
            ("실크는 PVC 코팅이 있어 얼룩을 물걸레로 닦을 수 있어요.", "K737"),
            ("합지는 종이 벽지라 물걸레로 닦으면 표면이 벗겨질 수 있어요.", "K736"),
        ),
    ),
    (
        "price",
        re.compile(r"가격|비용|비싸|저렴|싼|값"),
        (("제조사 설명으로는 합지가 실크보다 저렴해요.", "K737"),),
    ),
    (
        "texture",
        re.compile(r"광택|질감|재질|겉면"),
        (
            ("합지는 종이 두 겹으로 만들어요.", "K736"),
            ("실크는 종이에 PVC를 코팅해 은은한 광택과 입체적인 질감이 나요.", "K737"),
        ),
    ),
    (
        "durability",
        re.compile(r"내구|오래|수명|튼튼"),
        (
            (
                "제조사 자료는 실크가 오래 쓰이는 편이라고 설명해요. 합지와의 구체적인 수명 차이는 확인하기 어려워요.",
                "K737",
            ),
        ),
    ),
)
_EXACT_COST = re.compile(r"견적|평당|단가|얼마|금액|총액|(?:우리|이)\s*집|\d")


def _comparison_card(
    card: AnswerCard, question: str, criteria: set[ComparisonCriterion], general: bool
) -> AnswerCard | None:
    lines = [
        CardSentence(
            text=" ".join(text for text, _ in statements),
            cites=[ref for _, ref in statements],
        )
        for criterion, _, statements in _MATERIAL_EVIDENCE
        if criterion in criteria
    ]
    if lines:
        refs = {ref for line in lines for ref in line.cites}
        return card.model_copy(
            update={
                "keys": [question],
                "answer": lines,
                "sources": [source for source in card.sources if source.ref in refs],
                "caution": None,
                "tip": None,
                "ask": None,
                "calc": [],
                "actions": [],
            }
        )
    if general:
        return card.model_copy(update={"keys": [*card.keys, question]})
    return None


def _guidance_lines(conditions: Conditions) -> list[str]:
    lines = []
    if conditions.tile_excluded:
        lines.append(
            "타일은 시공 범위에서 빼고 옆 일반 벽만 도배하는 조건이네요. "
            "실측 때 일반 벽의 들뜸과 균열, 타일과 벽지가 만나는 경계의 마감을 확인해 주세요."
        )
    if conditions.furniture:
        furniture = "가구" if conditions.furniture == "가구" else f"{conditions.furniture} 등 가구"
        if conditions.furniture_action == "keep":
            lines.append(
                f"{furniture}를 제자리에 두는 조건으로, 벽 앞 작업 공간과 "
                "가구·바닥 보양 범위를 업체에 확인해 주세요."
            )
        elif conditions.furniture_action == "move":
            lines.append(f"{furniture}를 옮기는 동선과 바닥 보양 범위를 업체에 확인해 주세요.")
        else:
            lines.append(
                f"{furniture}를 옮길 수 있는지, 제자리에서 작업한다면 "
                "가구와 바닥을 어디까지 보호해야 하는지 업체에 확인해 주세요."
            )
    if conditions.one_wall:
        wall = "작은방 벽 한 면" if conditions.small_room else "벽 한 면"
        scope = f"{wall}만 도배하는 범위"
        if conditions.ceiling_excluded:
            scope = f"{wall}만 도배하고 천장은 제외하는 범위"
        elif conditions.ceiling_included:
            scope = f"{wall}을 도배하고 천장도 포함하는 범위"
        lines.append(
            f"{scope}로 문의해 보세요. 기존 벽지와 맞닿는 경계의 마감은 실측 때 확인해 주세요."
        )
    elif conditions.ceiling_excluded:
        lines.append("시공 범위에서 천장을 제외한다고 업체에 전달해 주세요.")
    elif conditions.ceiling_included:
        lines.append("시공 범위에 천장도 포함한다고 업체에 전달해 주세요.")
    if not conditions.inspection_area:
        if "lifting" in conditions.uncertain:
            lines.append("벽지 이음매나 모서리가 벽에서 벌어진 곳이 있는지 눈으로 살펴보세요.")
        if "mold" in conditions.uncertain:
            signs = "얼룩이나 곰팡이 흔적" if conditions.water_mark is not False else "곰팡이 흔적"
            lines.append(f"벽지에 {signs}이 보이는지 살펴보세요.")
        elif "water_mark" in conditions.uncertain:
            lines.append("벽지에 물자국이 보이는지 살펴보세요.")
        if "moisture" in conditions.uncertain:
            lines.append(
                "벽지 뒤쪽에 습기가 남아 있는지는 실측 때 업체에 확인해 달라고 요청하세요."
            )
    if conditions.uncertain:
        lines.append("의심되는 부분은 사진으로 남겨 실측 때 업체에 보여 주세요.")
    return lines


def _reviewed_part(kb: KB, question: str, conditions: Conditions) -> Part | None:
    checks = tuple(c for c in conditions.search_conditions if c.kind == "check")
    stages = {c.work_stage: c.site_check for c in checks if c.work_stage}
    scopes = {
        scope: instruction
        for scope, instruction, required in (
            (
                "tile_surface",
                "타일 고정 상태와 표면·줄눈에 필요한 바탕 작업",
                conditions.tile_surface,
            ),
            ("one_wall", "기존 벽지와 맞닿는 경계의 마감", conditions.one_wall),
            (
                "multiple_walls",
                "도배할 벽의 범위와 각 벽의 바탕 상태",
                conditions.one_wall is False,
            ),
        )
        if required
    }
    if conditions.furniture:
        scope, instruction = {
            "keep": ("furniture_keep", "가구를 제자리에 뒀을 때의 작업 공간과 보양 범위"),
            "move": ("furniture_move", "가구를 옮기는 동선과 바닥 보양 범위"),
        }.get(
            conditions.furniture_action,
            ("furniture", "가구를 옮길 수 있는지와 가구·바닥 보양 범위"),
        )
        scopes[scope] = instruction
    for stage, site_check in stages.items():
        default = (
            "벽지가 마른 상태를 판단하는 기준, 창문을 열어도 되는 시점과 맞바람 주의사항"
            if stage == "post_installation"
            else "벽지 포장을 둘 장소의 습기와 환기 상태"
        )
        scopes[stage] = site_check or default
    if conditions.evidence_reviewed:
        for i, condition in enumerate(checks):
            scopes.setdefault(
                f"check:{i}", condition.site_check or condition.term or condition.quote
            )
    if not scopes and not conditions.evidence_quotes:
        return None
    if conditions.evidence_reviewed and conditions.preferred_cards and not scopes:
        return None

    other_checks = tuple(c for c in checks if stages and not c.work_stage)
    by_scope, by_check = reviewed_quotes(
        kb, question, conditions, set(scopes), () if conditions.evidence_reviewed else other_checks
    )
    part = Part(route="trade", trade="dobae")
    quotes = list(
        {
            (q.ref, q.text): q
            for q in (
                *by_scope.values(),
                *by_check.values(),
                *(selected_quotes(kb, conditions) if conditions.evidence_reviewed else ()),
            )
        }.values()
    )
    if quotes:
        part.used_chunks.extend(dict.fromkeys(q.ref for q in quotes))
        sentences = [
            Sentence(text=s, cites=[q.ref])
            for q in quotes
            for s in (q.summary[:2] or (f"“{q.text}” ({q.kind_ko} · {q.title[:40]})",))
        ]
        sources = {
            q.ref: {"ref": q.ref, "title": q.title, "kind": q.kind, "publisher": q.publisher}
            for q in quotes
        }
        part.add(
            Section(
                title="[도배]",
                route="trade",
                trade="dobae",
                source="extract",
                sentences=sentences,
                sources=list(sources.values()),
            ),
            "\n".join(s.text for s in sentences),
        )

    used = {ref for sec in part.sections for s in sec.sentences for ref in s.cites}
    part.used_chunks = [ref for ref in part.used_chunks if ref in used]
    site_checks = list(
        dict.fromkeys(
            [
                *(c.site_check for c in checks if c.site_check),
                *(
                    item
                    for scope, item in scopes.items()
                    if scope not in by_scope or by_scope[scope].ref not in used
                ),
                *(
                    (c.term or c.quote)
                    for c in other_checks
                    if c not in by_check or by_check[c].ref not in used
                ),
            ]
        )
    )
    lines = _guidance_lines(conditions)
    if conditions.evidence_reviewed and not used and not site_checks:
        site_checks.append(conditions.lookup_text or "문의한 작업의 적용 조건")
    if conditions.tile_surface and (
        "tile_surface" not in by_scope or by_scope["tile_surface"].ref not in used
    ):
        lines.insert(0, "믿집 자료만으로는 이 타일 바탕에 바로 도배할 수 있는지 확인하기 어려워요.")
    if site_checks:
        if not used and not conditions.tile_surface:
            lines.insert(0, "이 현장 조건에 어떻게 적용할지는 자료만으로 확인하기 어려워요.")
        coordinating = (
            "dobae" in conditions.requested_trades and len(conditions.requested_trades) > 1
        )
        recipient = "함께 요청한 공종 업체에" if coordinating else "업체에는"
        lines.append(f"{recipient} {', '.join(site_checks)} 등을 확인해 달라고 요청해 보세요.")
        if coordinating:
            lines.append(
                "현장마다 달라지는 작업 순서와 담당 범위는 각 업체와 확인하고, 합의한 내용을 견적서에 적어 주세요."
            )
    if lines:
        part.add(
            templates.section(
                lines, title="" if part.sections else "[도배]", route="trade", trade="dobae"
            ),
            "\n".join(lines),
        )
    return part


@usage_diagnostics.stage("dobae_answer_assembly")
def _grounded_part(kb: KB, conditions: Conditions) -> Part:
    """설명 요구별 원문을 조합한다. 모델의 지지 판단과 원문 검사는 별개다."""
    part = Part(route="trade", trade="dobae", vendor_request=())
    confirmed = {
        o.quote.strip()
        for o in conditions.observations
        if o.operation == "set" and o.value != "uncertain"
    } | {c.quote for c in conditions.search_conditions if c.kind != "check"}
    covered: set[str] = set()
    for index, point in enumerate(conditions.answer_points):

        def record_point(reason, point_index=index, item=point.item):
            search_diagnostics.record_decision(
                "dobae_grounding",
                {
                    "point_index": point_index,
                    "item_index": conditions.answer_items.index(item)
                    if item in conditions.answer_items
                    else None,
                    "reason": reason,
                },
            )

        if point.support == "unsupported":
            record_point("unsupported")
            continue
        quotes = selected_quotes(kb, replace(conditions, evidence_quotes=tuple(point.evidence)))
        if len(quotes) != len(point.evidence):
            continue
        if point.applicability == "general" and any(
            q.kind in {"experience", "platform", "blog", "community"} for q in quotes
        ):
            record_point("case_not_general")
            continue
        body = "\n".join(q.text for q in quotes)
        if any(not c.strip() or c.strip() not in body for c in point.conditions):
            record_point("application_condition")
            continue
        if point.support == "conditional" and not point.conditions:
            record_point("application_condition")
            continue
        if any(fact not in confirmed for fact in point.customer_facts):
            record_point("customer_fact")
            continue
        if point.applicability == "confirmed" and not (point.customer_facts and point.conditions):
            record_point("application_condition")
            continue
        sentences = [
            Sentence(text=f"‘{point.item}’에 대한 자료 기준: “{q.text}”", cites=[q.ref])
            for q in quotes
        ]
        if point.explanation.strip():
            sentences.insert(
                0,
                Sentence(
                    text=point.explanation.strip(), cites=list(dict.fromkeys(q.ref for q in quotes))
                ),
            )
        primary_texts = {check.mask(s.text).strip() for s in sentences}
        if point.conditions:
            sentences.append(
                Sentence(
                    text="자료 적용 조건: “" + " / ".join(point.conditions) + "”",
                    cites=list(dict.fromkeys(q.ref for q in quotes)),
                )
            )
        if point.applicability == "confirmed":
            sentences.append(
                Sentence(
                    text="고객이 알려 준 조건: “" + " / ".join(point.customer_facts) + "”",
                )
            )
        if point.applicability == "unconfirmed" or (
            point.support == "conditional" and point.applicability != "confirmed"
        ):
            sentences.append(
                Sentence(text="현장 미확인: 이 자료의 적용 조건에 해당하는지는 확인이 필요해요.")
            )
        refs = list(dict.fromkeys(q.ref for q in quotes))
        part.used_chunks.extend(ref for ref in refs if ref not in part.used_chunks)
        before = len(part.sections)
        part.add(
            Section(
                title="[도배]" if not part.sections else "",
                route="trade",
                trade="dobae",
                source="extract",
                sentences=sentences,
                sources=[
                    {"ref": q.ref, "title": q.title, "kind": q.kind, "publisher": q.publisher}
                    for q in quotes
                ],
            ),
            f"{body}\n{' '.join(point.customer_facts)}",
            calc_text="",
        )
        if len(part.sections) > before:
            retained = {s.text for s in part.sections[-1].sentences if s.cites}
            if primary_texts <= retained:
                covered.add(point.item)
                record_point("accepted")
            else:
                # 필수 근거가 삭제되면 조건 문장만으로 답한 것처럼 보이지 않게 한다.
                part.sections.pop()
                record_point("output_guard")
        else:
            record_point("output_guard")
    used = {ref for sec in part.sections for s in sec.sentences for ref in s.cites}
    part.used_chunks = [ref for ref in part.used_chunks if ref in used]
    missing = [
        f"‘{item}’에 답할 근거는 자료에서 확인하지 못했어요."
        for item in conditions.answer_items
        if item not in covered
    ]
    if conditions.generation_failed:
        missing.insert(0, FAILED_TEXT)
    generic_notice = False
    for line in missing:
        before = len(part.sections)
        part.add(
            templates.section(
                [line], title="" if part.sections else "[도배]", route="trade", trade="dobae"
            ),
            line,
            calc_text="",
        )
        generic_notice |= len(part.sections) == before
    if generic_notice:
        line = "요청하신 항목 중 자료에서 답할 근거를 확인하지 못했어요."
        part.add(
            templates.section(
                [line], title="" if part.sections else "[도배]", route="trade", trade="dobae"
            ),
            line,
            calc_text="",
        )
    # 근거 부재가 고객의 확인 사실·정정·현장 확인 요청까지 삭제하지 않게 한다.
    lines = [
        f"고객이 알려 준 내용: ‘{fact}’"
        for fact in dict.fromkeys(
            o.quote.strip()
            for o in conditions.observations
            if o.operation == "set" and o.value != "uncertain" and o.quote.strip()
        )
    ]
    lines.extend(
        f"고객이 알려 준 조건: ‘{c.quote}’"
        for c in conditions.search_conditions
        if c.kind != "check"
    )
    if conditions.requested_work:
        lines.append(f"희망 작업: ‘{conditions.requested_work}’")
    lines.extend(_guidance_lines(conditions))
    site_checks = list(
        dict.fromkeys(
            [
                *(
                    c.site_check
                    for c in conditions.search_conditions
                    if c.kind == "check" and c.site_check
                ),
                *conditions.inspection_checks,
            ]
        )
    )
    if site_checks:
        lines.append(f"업체에 {', '.join(site_checks)} 등을 확인해 달라고 요청해 보세요.")
        if "dobae" in conditions.requested_trades and len(conditions.requested_trades) > 1:
            lines.append(
                "현장마다 달라지는 작업 순서와 담당 범위는 각 업체와 확인하고, 합의한 내용을 견적서에 적어 주세요."
            )
    for line in dict.fromkeys(lines):
        part.add(
            templates.section(
                [line], title="" if part.sections else "[도배]", route="trade", trade="dobae"
            ),
            line,
            calc_text="",
        )
    return part


def run(task: Task, kb: KB, run_common: TradeRunner) -> Part:
    question = task.search_text
    use_model = task.ctx.mode == "llm"
    key = ("dobae", question)
    if use_model and key not in kb.interpretations:
        # 선택지 버튼은 해석 호출을 건너뛰므로 입력 문장을 다시 규칙으로 판정하지 않는다.
        kb = replace(kb, interpretations={**kb.interpretations, key: Conditions()})
    conditions = conditions_for(kb, question)
    coordinating = "dobae" in conditions.requested_trades and len(conditions.requested_trades) > 1
    if use_model and conditions.inquiry_draft and not task.policy:
        draft = conditions.inquiry_draft
        lines = ["도배팀에 보낼 문의 초안"]
        if draft.scope:
            lines.append(f"희망하는 작업은 ‘{draft.scope}’입니다.")
        lines.extend(
            [
                "도배를 상담받고 싶어요. 실측 가능 여부와 작업 범위, 자재 선택, 견적에 포함되는 항목을 알려 주세요.",
                "계약 조건을 검토한 뒤 진행 여부를 직접 확인해 답변드리겠습니다.",
                "이 답변으로 업체 발송이나 계약 수락·확정이 처리되지는 않아요. 초안 내용을 검토하고 업체와 조건을 직접 확인한 뒤 진행해 주세요.",
            ]
        )
        if draft.contract_request_quote:
            lines.append("요청하신 계약 처리는 직접 확인과 수락 절차가 필요해요.")
        part = Part(route="trade", trade="dobae")
        part.vendor_request = ()
        part.add(
            templates.section(lines, title="[도배]", route="trade", trade="dobae"), "\n".join(lines)
        )
        return part
    if (
        use_model
        and conditions.inspection_draft
        and set(task.policy) <= {"defect_judgement", "my_house"}
    ):
        draft = conditions.inspection_draft
        reported = [
            f"{label} ‘{value}’"
            for label, value in (
                ("시공 시점", draft.installation_time),
                ("발견 시점", draft.discovery_time),
                ("위치", draft.location),
            )
            if value
        ]
        lines = ["원인과 책임은 현장 확인이 필요해요.", "점검 요청 문안"]
        lines.extend(reported)
        lines.extend(
            [
                f"관찰한 상태는 ‘{draft.observation}’입니다. 상태와 원인을 점검하고 필요한 조치를 안내해 주세요.",
                "발송 전에 관찰 내용과 사진 유무를 확인해 주세요.",
            ]
        )
        missing = []
        if not draft.location:
            missing.append("자국의 구체적인 위치")
        if not draft.discovery_time:
            missing.append("자국을 발견한 시점")
        if missing:
            lines.append(f"문안을 보낼 때 {', '.join(missing)}을 확인해 적어 주세요.")
        part = Part(route="trade", trade="dobae")
        part.vendor_request = ()
        part.add(
            templates.section(lines, title="[도배]", route="trade", trade="dobae"), "\n".join(lines)
        )
        return part
    if not task.policy and (conditions.surface_needs_confirmation or task.slot == "dobae.surface"):
        part = Part(route="trade", trade="dobae")
        slot = next(slot for slot in BY_CODE["dobae"].slots if slot.key == "dobae.surface")
        if not task.slot:
            part.ask = AskSlot(
                trade="dobae", slot=slot.key, question=slot.question, options=list(slot.options)
            )
            lines = ["현장 확인 전에는 마감재와 필요한 작업을 확정하기 어려워요.", slot.question]
        elif conditions.surface_kind == "wallpaper" or task.value == "벽지예요":
            lines = [
                "벽지의 들뜬 위치와 상태를 사진으로 남겨 도배 업체에 보여 주세요. 실측 후 필요한 작업 범위를 확인해 주세요."
            ]
        else:
            lines = [
                "마감재와 위치를 먼저 확인해 주세요. 사진을 남겨 해당 마감재를 취급하는 업체에 문의해 보세요."
            ]
        part.vendor_request = ()
        part.add(
            templates.section(lines, title="[도배]", route="trade", trade="dobae"), "\n".join(lines)
        )
        return part
    if not task.policy and (
        conditions.scope_needs_confirmation or task.slot == "dobae.problem_area"
    ):
        part = Part(route="trade", trade="dobae")
        slot = next(slot for slot in BY_CODE["dobae"].slots if slot.key == "dobae.problem_area")
        if not task.slot:
            part.ask = AskSlot(
                trade="dobae", slot=slot.key, question=slot.question, options=list(slot.options)
            )
            part.add(
                templates.section([slot.question], title="[도배]", route="trade", trade="dobae"),
                slot.question,
            )
            return part
        area = conditions.problem_area or {
            "벽이에요": "벽",
            "천장이에요": "천장",
            "벽과 천장이에요": "벽과 천장",
        }.get(task.value or "")
        if area:
            lines = [
                f"말씀하신 범위는 ‘{area}’입니다. 실측 때 해당 부위의 상태와 필요한 보수 범위를 확인해 주세요.",
                "보수 방법과 비용은 현장 확인 후 업체와 상의해 주세요.",
            ]
            part.vendor_request = (
                f"‘{area}’ 범위를 확인하고 필요한 보수 방법을 알려 주세요.",
                "작업 범위와 비용을 견적서에 따로 적어 주세요.",
            )
        else:
            lines = [
                "문제 부위를 아직 확인하지 못했어요. 실측 때 벽과 천장의 상태와 필요한 작업 범위를 확인해 주세요."
            ]
            part.vendor_request = ("실측 때 벽과 천장의 상태와 필요한 작업 범위를 확인해 주세요.",)
        part.add(
            templates.section(lines, title="[도배]", route="trade", trade="dobae"), "\n".join(lines)
        )
        return part
    tile = conditions.tile_surface
    material_comparison = conditions.comparison
    if (
        use_model
        and material_comparison
        and material_comparison.price_scope == "exact"
        and "price" not in task.policy
    ):
        task = replace(task, policy=[*task.policy, "price"])
    blocked = NO_EXTRACT.intersection(task.policy)
    if blocked == {"price"} and conditions.definition_only and not task.slot:
        _, excluded = bm25.policy_of(question)
        for card_id in conditions.preferred_cards:
            card = kb.cards.by_id.get(card_id)
            if not card or card.trade != "dobae" or card.kind != "용어" or card.intent != "trade":
                continue
            cites = card.cites()
            if cites and all(
                ref in kb.ix.by_ref and kb.ix.by_ref[ref].doc.kind not in excluded for ref in cites
            ):
                # 견적은 용어를 본 맥락이므로 계산 대신 확인한 용어 설명을 제공한다.
                definition = card.model_copy(
                    update={"keys": [question], "calc": [], "actions": [], "ask": None}
                )
                definition_task = replace(
                    task, policy=[flag for flag in task.policy if flag != "price"]
                )
                return run_common(
                    definition_task, replace(kb, cards=build([definition], kb.cards.version))
                )
    if (
        use_model
        and not task.policy
        and not task.slot
        and conditions.evidence_reviewed
        and conditions.answer_items
        and not conditions.generation_skipped
    ):
        return _grounded_part(kb, conditions)
    if use_model and conditions.needs_clarification and not task.slot and not blocked:
        part = Part(route="trade", trade="dobae")
        lines = [
            "어느 부분에 어떤 도배 작업을 원하시는지, 또는 벽지에 어떤 변화가 보이는지 알려 주세요."
        ]
        part.add(templates.section(lines, title="[도배]", route="trade", trade="dobae"), lines[0])
        return part
    guidance = _guidance_lines(conditions) if not task.slot and not blocked else []
    interpreted_moisture = ("dobae", question) in kb.interpretations and conditions.moisture
    if (
        use_model
        and not task.slot
        and not task.policy
        and not (conditions.definition_only or conditions.duration_only)
        and (tile or not (conditions.lifting or conditions.water_mark or interpreted_moisture))
        and (reviewed := _reviewed_part(kb, question, conditions)) is not None
    ):
        return reviewed
    if not (
        tile
        or conditions.lifting
        or conditions.water_mark
        or interpreted_moisture
        or conditions.observed_moisture is not None
        or "moisture" in conditions.uncertain
        or task.slot in {"dobae.mold", "dobae.water_mark"}
    ):
        pair = _MATERIAL_PAIR.search(question) if not use_model else None
        general = bool(pair and _GENERAL_COMPARISON.match(question, pair.end()))
        comparison = bool(pair and (_COMPARE.search(question) or general))
        known_pair = bool(pair)
        criteria = {
            criterion
            for criterion, pattern, _ in _MATERIAL_EVIDENCE
            if pair and pattern.search(question)
        }
        if material_comparison:
            subjects = {
                material.removesuffix("벽지").strip() for material in material_comparison.materials
            }
            known_pair = subjects == {"합지", "실크"}
            comparison = True
            criteria = set(material_comparison.criteria)
            general = not criteria
        relative_price = blocked == {"price"} and (
            (
                material_comparison is not None
                and material_comparison.price_scope == "relative"
                and "price" in criteria
            )
            if use_model
            else not _EXACT_COST.search(question)
        )
        if not task.slot and known_pair and blocked == {"brand_reco"}:
            base_card = kb.cards.by_id.get("dobae.material.silk-vs-hapji")
            if base_card is None:
                return run_common(task, replace(kb, cards=CardSet([], kb.cards.version)))
            card = base_card.model_copy(
                update={"keys": [question], "caution": None, "ask": None, "calc": [], "actions": []}
            )
            return run_common(task, replace(kb, cards=build([card], kb.cards.version)))
        followup = task.slot == "dobae.comparison"
        button_criteria = {
            "관리하기 쉬워요": "care",
            "가격이 중요해요": "price",
            "질감이 중요해요": "texture",
            "내구성이 중요해요": "durability",
        }
        if followup and material_comparison is None and task.value in button_criteria:
            known_pair = all(name in task.asked for name in ("합지", "실크"))
            comparison, criteria, general = True, {button_criteria[task.value]}, False
            if criteria == {"price"} and blocked == {"price"}:
                relative_price = True
        if (
            use_model
            and not task.slot
            and not task.policy
            and known_pair
            and material_comparison
            and material_comparison.needs_confirmation
            and not criteria
        ):
            slot = next(slot for slot in BY_CODE["dobae"].slots if slot.key == "dobae.comparison")
            part = Part(route="trade", trade="dobae")
            part.ask = AskSlot(
                trade="dobae", slot=slot.key, question=slot.question, options=list(slot.options)
            )
            part.add(
                templates.section([slot.question], route="trade", trade="dobae"), slot.question
            )
            return part
        if (
            (not task.slot or followup)
            and known_pair
            and comparison
            and (not blocked or relative_price)
        ):
            base_card = kb.cards.by_id.get("dobae.material.silk-vs-hapji")
            card = _comparison_card(base_card, question, criteria, general) if base_card else None
            if card is not None:
                if relative_price and card.ask is None:
                    task = replace(task, policy=[flag for flag in task.policy if flag != "price"])
                return run_common(task, replace(kb, cards=build([card], kb.cards.version)))
            # 지원 근거가 확인되지 않은 비교 기준은 관련 없는 카드로 답하지 않는다.
            return run_common(task, replace(kb, cards=CardSet([], kb.cards.version)))
        other_comparison = material_comparison is not None and not known_pair
        if (conditions.cards_reviewed or other_comparison) and not task.slot and not blocked:
            # 해석에서 답변을 검토한 카드만 남긴다. 적합한 카드가 없으면 근거를 검색한다.
            reviewed = [
                card
                for card_id in conditions.preferred_cards
                if (card := kb.cards.by_id.get(card_id))
                and _supported_card(kb, card, question, "dobae", None)
            ]
            kb = replace(kb, cards=build(reviewed, kb.cards.version))
            if other_comparison:
                return run_common(task, kb)
        if conditions.existing_wallpaper_kept and not blocked:
            part = run_common(task, kb)
            if part.unknown or not part.sections:
                part.sections.clear()
                part.unknown.clear()
                lines = [
                    f"{conditions.overlay_scope} 붙이는 조건이네요.",
                    "기존 벽지의 종류와 들뜸·손상 상태를 살펴보고, 덧바를 수 있는지 업체에 확인해 주세요.",
                ]
                part.add(
                    templates.section(lines, title="[도배]", route="trade", trade="dobae"),
                    "\n".join(lines),
                )
            return part
        if guidance:
            part = run_common(task, replace(kb, cards=CardSet([], kb.cards.version)))
            part.unknown.clear()
            part.add(
                templates.section(guidance, title="[도배]", route="trade", trade="dobae"),
                "\n".join(guidance),
            )
            return part
        if (
            conditions.cards_reviewed
            and conditions.evidence_focus
            and not kb.cards.cards
            and not task.slot
            and not blocked
        ):
            # 검색 순위는 그대로 관측하고 발췌에는 질문에서 확인하려는 구절을 쓴다.
            focused = replace(
                conditions, lookup_text=conditions.evidence_focus, focused_extract=True
            )
            kb = replace(kb, interpretations={**kb.interpretations, key: focused})
        part = run_common(task, kb)
        if (
            use_model
            and not task.slot
            and not blocked
            and not (conditions.definition_only or conditions.duration_only)
            and (part.unknown or conditions.cards_reviewed or coordinating)
        ):
            site_checks = list(
                dict.fromkeys(c.site_check for c in conditions.search_conditions if c.site_check)
            )
            if part.unknown:
                post_installation = [
                    c for c in conditions.search_conditions if c.work_stage == "post_installation"
                ]
                if post_installation and not any(c.site_check for c in post_installation):
                    site_checks.append(
                        "벽지가 마른 상태를 판단하는 기준, 창문을 열어도 되는 시점과 맞바람 주의사항"
                    )
                if conditions.requested_work and not site_checks:
                    site_checks.append("요청한 작업의 시공 가능 여부와 작업 범위")
            if site_checks:
                recipient = "함께 요청한 공종 업체에" if coordinating else "업체에는"
                lines = [f"{recipient} {', '.join(site_checks)} 등을 확인해 달라고 요청해 보세요."]
                if coordinating:
                    lines.append(
                        "현장마다 달라지는 작업 순서와 담당 범위는 각 업체와 확인하고, 합의한 내용을 견적서에 적어 주세요."
                    )
                if part.unknown:
                    lines.insert(
                        0, "이 현장 조건에 어떻게 적용할지는 자료만으로 확인하기 어려워요."
                    )
                before = len(part.sections)
                part.add(
                    templates.section(
                        lines, title="[도배]" if not before else "", route="trade", trade="dobae"
                    ),
                    "",
                )
                if len(part.sections) > before:
                    part.unknown.clear()
        return part

    # 일반 카드가 특수 바탕이나 관찰 증상에 대한 근거를 대신하지 않도록 한다.
    part = run_common(task, replace(kb, cards=CardSet([], kb.cards.version)))
    if tile:
        if any(sec.source == "extract" for sec in part.sections):
            if guidance:
                part.add(
                    templates.section(guidance, route="trade", trade="dobae"), "\n".join(guidance)
                )
            return part
        lines = [
            "믿집 자료만으로는 이 타일 바탕에 바로 도배할 수 있는지 확인하기 어려워요.",
            "실측 때 타일이 단단히 붙어 있는지, 표면과 줄눈에 어떤 바탕 작업이 필요한지 확인해 주세요.",
        ]
    else:
        lines = ["벽지 상태만으로 원인을 단정하기 어려워요."]
        if task.slot == "dobae.mold" and conditions.inspection_location:
            area = conditions.inspection_area
            lines.append(
                (f"{area}과 맞닿은 " if area else "")
                + "벽지 가장자리, 벽 모서리나 창틀 주변을 살펴보세요. "
                "검거나 초록색 점, 누렇게 번진 물자국이 보이면 사진을 찍어 실측 때 보여 주세요."
            )
        if conditions.inspection_checks:
            lines.append(
                f"새 벽지로 덮기 전에 {', '.join(conditions.inspection_checks)} "
                "실측 때 업체에 확인해 달라고 요청하세요."
            )
        elif conditions.moisture or (task.slot == "dobae.mold" and conditions.mold is not False):
            lines.append(
                "새 벽지로 덮기 전에 해당 부분과 주변 벽지에 습기가 남아 있는지, "
                "누수·결로 가능성과 벽지 뒤쪽 바탕 손상 여부를 실측 때 업체에 확인해 달라고 요청하세요."
            )

    # 증상만 주어진 경우에는 원인 설명 발췌 대신 현장에서 확인할 조건을 전달한다.
    part.sections = [sec for sec in part.sections if sec.source != "extract"]
    part.used_chunks.clear()
    part.unknown.clear()
    drop_promise(part)
    lines.extend(guidance)
    part.add(
        templates.section(lines, title="[도배]", route="trade", trade="dobae"), "\n".join(lines)
    )

    unknown_sign = conditions.mold is None or conditions.water_mark is None
    missing_sign = (
        task.slot == "dobae.mold" and conditions.mold is False and conditions.water_mark is None
    )
    if (
        ((conditions.lifting is True and not task.slot) or missing_sign)
        and unknown_sign
        and not (tile or conditions.moisture or NO_EXTRACT.intersection(task.policy))
    ):
        water_mark_only = conditions.mold is False and conditions.water_mark is None
        slot_key = "dobae.water_mark" if water_mark_only else "dobae.mold"
        slot = next(slot for slot in BY_CODE["dobae"].slots if slot.key == slot_key)
        prompt = slot.question
        if conditions.water_mark is False and not water_mark_only:
            prompt = "벽에 곰팡이가 있나요?"
        part.ask = AskSlot(
            trade="dobae", slot=slot.key, question=prompt, options=list(slot.options)
        )
    return part
