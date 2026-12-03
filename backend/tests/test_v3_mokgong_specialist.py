from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from v3_kb import repo_kb

from app.agent.v3 import gate, orchestrator, trade_agent
from app.agent.v3.answer import Part, Task
from app.agent.v3.schemas import Section, Sentence, TurnContext
from app.agent.v3.specialists import registered
from app.agent.v3.specialists.mokgong import agent
from app.config import settings

QUESTION = "목공 자재를 고를 때 무엇을 확인해야 하나요?"
MULTI_TRADE_CASES = (
    (
        "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요.",
        "목공하고\n같이 진행하려고 합니다. 공정 순서를 알려주세요.",
    ),
    (
        "몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?",
        "몰딩 바꾸고\n새로 하려는데 순서가 어떻게 돼요?",
    ),
)
MULTI_TRADE_QUESTIONS = tuple(question for question, _ in MULTI_TRADE_CASES)


def _context() -> TurnContext:
    return TurnContext(user_id=uuid4(), today=date(2026, 12, 1), mode="llm")


def _task() -> Task:
    return Task(
        text=QUESTION,
        route="trade",
        trades=["mokgong"],
        policy=[],
        ctx=_context(),
        asked=QUESTION,
    )


def _multi_trade_tasks(monkeypatch: pytest.MonkeyPatch, question: str) -> list[Task]:
    monkeypatch.setattr(gate.clf, "probs", lambda _text: {"trade": 0.99})
    routed = gate.gate(question)
    assert routed.route == "multi"
    assert set(routed.trades) == {"mokgong", "dobae"}
    root = Task(
        text=question,
        route=routed.route,
        trades=routed.trades,
        policy=routed.policy,
        ctx=_context(),
    )
    return orchestrator.split(root)


def test_wood_electric_temporal_order_keeps_exact_original_request_spans(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    question = "목공 공사 전에 콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요."
    monkeypatch.setattr(gate.clf, "probs", lambda _text: {"schedule": 0.99})
    routed = gate.gate(question, view="thread", has_project=False)
    assert routed.route == "multi"

    root = Task(
        text=question,
        route=routed.route,
        trades=routed.trades,
        policy=routed.policy,
        ctx=_context(),
    )
    tasks = orchestrator.split(root)
    wood = next(task for task in tasks if task.trades == ["mokgong"])
    electric = next(task for task in tasks if task.trades == ["electric"])

    assert wood.text == "목공 공사 전에\n작업 순서를 알려주세요."
    assert wood.source_question == question
    assert wood.source_spans == (
        (0, 8, "목공 공사 전에"),
        (25, 38, "작업 순서를 알려주세요."),
    )
    assert all(question[start:end] == quote for start, end, quote in wood.source_spans)
    assert not any(token in wood.text for token in ("콘센트", "배선", "옮기는", "을 옮"))

    request = agent._request_for_task(wood)
    assert request.assigned_question == wood.text
    assert "함께 언급된 공종 문맥: 전기 · 조명" in request.context.context_conditions
    assert electric.text == "콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요."
    assert electric.text == question[9:]


def test_wood_electric_temporal_focus_does_not_change_other_trade_pairs():
    question = "창호 공사 전에 도배 작업 순서를 알려주세요."
    assert orchestrator._focus_source_spans(question, "dobae", ["window", "dobae"]) == [
        (0, len(question))
    ]


@pytest.mark.parametrize(("question", "expected_assigned"), MULTI_TRADE_CASES)
def test_multi_trade_mokgong_request_uses_exact_original_spans(
    monkeypatch: pytest.MonkeyPatch, question: str, expected_assigned: str
) -> None:
    from app.agent.v3.specialists.mokgong.engine import subordinate

    tasks = _multi_trade_tasks(monkeypatch, question)
    wood = next(task for task in tasks if task.trades == ["mokgong"])
    dobae = next(task for task in tasks if task.trades == ["dobae"])

    request = agent._request_for_task(wood)

    assert request.root_question == question
    assert request.assigned_question == expected_assigned
    assert request.assigned_question == wood.text
    assert "도배" not in request.assigned_question
    assert "도 같이" not in request.assigned_question
    assert "도 새로" not in request.assigned_question
    assert dobae.source_spans is None
    assert dobae.text == orchestrator.focus(question, "dobae", ["mokgong", "dobae"])
    assert len(request.request_spans) == 2
    for span in request.request_spans:
        assert request.root_question[span.start_offset : span.end_offset] == span.quote
    prepared = asyncio.run(subordinate.prepare_assigned_wood(request))
    assert prepared.request.question == request.assigned_question


def test_wood_span_fallback_rejects_reconstructed_noncontiguous_text() -> None:
    with pytest.raises(ValueError, match="assigned_wood_request_source_spans_required"):
        agent._span_offsets(
            "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요.",
            "목공하고 같이 진행하려고 합니다. 공정 순서를 알려주세요.",
        )


@pytest.mark.parametrize("question", MULTI_TRADE_QUESTIONS)
def test_live_multi_trade_mokgong_branch_keeps_no_evidence_abstention(
    monkeypatch: pytest.MonkeyPatch, question: str
) -> None:
    from app.agent.v3.specialists.mokgong.engine import subordinate

    tasks = _multi_trade_tasks(monkeypatch, question)
    wood = next(task for task in tasks if task.trades == ["mokgong"])
    runtime = SimpleNamespace(kb=object(), model=object(), search=object(), options=object())
    prepared = object()
    calls = {}
    no_evidence = "승인된 근거를 확인하지 못해 답변을 확정하지 못했습니다."
    monkeypatch.setattr(settings, "llm_live", True)
    monkeypatch.setattr(agent, "_build_runtime", lambda: runtime)

    async def prepare(request, **_kwargs):
        calls["request"] = request
        return prepared

    async def consult(received, **_kwargs):
        assert received is prepared
        return SimpleNamespace(
            status="no_evidence",
            answer=no_evidence,
            claims=[],
            sources=[],
            notices=[],
        )

    monkeypatch.setattr(subordinate, "prepare_assigned_wood", prepare)
    monkeypatch.setattr(subordinate, "consult_assigned_wood", consult)

    part = agent.run(
        wood,
        object(),
        lambda _task, _kb: Part(route="trade", trade="mokgong"),
    )

    assert calls["request"].assigned_question == wood.text
    assert part.sections == []
    assert part.unknown == [no_evidence]


def test_orchestrator_routes_mokgong_to_registered_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    task = _task()
    kb = repo_kb()
    reached = []
    evidence_id = "claim:mokgong.prep.base-condition@1:answer:0"
    expected = Part(
        route="trade",
        trade="mokgong",
        sections=[
            Section(
                title="[목공]",
                source="llm",
                route="trade",
                trade="mokgong",
                sentences=[Sentence(text="검토된 목공 답변입니다. [근거 1]", cites=[evidence_id])],
                sources=[{"ref": evidence_id, "title": "목공 바탕 상태 확인"}],
            )
        ],
    )
    request = SimpleNamespace(
        assigned_trade="mokgong",
        root_question=QUESTION,
        assigned_question=QUESTION,
    )
    monkeypatch.setattr(settings, "llm_live", True)
    monkeypatch.setattr(agent, "_request_for_task", lambda _task: request)

    async def run_assigned(received):
        reached.append(received)
        return expected

    monkeypatch.setattr(agent, "_run_assigned", run_assigned)

    assert orchestrator.AGENTS["trade"] is trade_agent.run
    assert registered()["mokgong"].run is agent.run
    part, names, failed = orchestrator.run(task, kb, tasks=[task])

    assert reached == [request]
    assert part.sections[0].sentences[0].cites == [evidence_id]
    assert part.sections[0].sources[0]["ref"] == evidence_id
    assert names == ["trade:mokgong"]
    assert failed == 0


@pytest.mark.parametrize("status", ["complete", "partial"])
def test_public_part_preserves_source_citation_and_notice(status: str) -> None:
    claim_text = "몰딩 규격은 현장 치수를 확인한 뒤 정해야 합니다."
    evidence_id = "claim:mokgong.prep.base-condition@1:answer:0"
    notice = "습기와 들뜸 여부를 실측 때 확인하세요."
    claim = SimpleNamespace(text=claim_text, evidence_ids=[evidence_id])
    source = SimpleNamespace(
        id=evidence_id,
        title="목공 바탕 상태 확인",
        source_type="reviewed_claim",
        authority="검토 카드",
        stable_rid="card:mokgong.prep.base-condition@1:answer:0",
        source_sha="source-sha",
        doc_id="mokgong-prep",
        edition="2026",
        section="시공 전 확인",
        applicability="목공 바탕 상태",
    )
    output = SimpleNamespace(
        status=status,
        answer=f"{claim_text} [근거 1]",
        claims=[claim],
        sources=[source],
        notices=[notice, notice],
    )

    part = agent._public_part(output)

    assert len(part.sections) == 1
    section = part.sections[0]
    assert [sentence.text for sentence in section.sentences] == [
        f"{claim_text} [근거 1]",
        notice,
    ]
    assert section.sentences[0].cites == [evidence_id]
    assert section.sentences[1].cites == []
    assert section.sources[0]["ref"] == evidence_id
    assert section.sources[0]["applicability"] == "목공 바탕 상태"
    assert part.used_chunks == [evidence_id]


def test_public_part_keeps_no_evidence_as_abstention() -> None:
    answer = "승인된 근거를 확인하지 못해 답변을 확정하지 못했습니다."
    output = SimpleNamespace(status="no_evidence", answer=answer, claims=[], sources=[])

    part = agent._public_part(output)

    assert part.sections == []
    assert part.unknown == [answer]
    assert part.used_chunks == []
