from app.agent.v3.specialists.mokgong.engine import subordinate, workflow
from app.agent.v3.specialists.mokgong.engine.schemas import (
    Claim,
    ConsultationState,
    ConsultOutput,
    EvidenceItem,
    Trace,
)

QUESTION = "목공 공사 전에 작업 순서를 알려주세요."
ELECTRIC_METHOD = "콘센트 배선을 옮기는 방법"


def _source() -> EvidenceItem:
    return EvidenceItem(
        id="claim:card:mokgong.order.mokgong-timing@2:answer:1@" + "a" * 64,
        stable_rid="card:mokgong.order.mokgong-timing@2:answer:1",
        source_sha="a" * 64,
        doc_id="mokgong.order.mokgong-timing",
        title="전기와 목공 작업 순서",
        edition="2022-05-23",
        section="전기와 목공",
        reviewed_claim=(
            "설비 · 전기 작업과 목공은 천장과 가벽 속 배관 · 배선 및 보강 위치를 "
            "협의하고, 마감재로 닫기 전에 확인해요."
        ),
        source_type="reviewed_claim",
        authority="reviewed_card:maker_guide,book",
        applicability="대상: general, finish, electrical; 상담 목적: order",
        review_status="author_checked",
    )


def test_missing_requirement_with_accepted_claim_is_partial_not_no_evidence():
    claim = Claim(
        subquestion_id="q1",
        text="목공과 전기 작업 조건을 협의하고 마감 전에 확인하세요.",
        evidence_ids=[_source().id],
        applicability="마감 전에 확인",
        status="conditional",
    )

    assert workflow._requirement_coverage_status("q1", {"q1"}, [claim]) == "partial"
    assert workflow._requirement_coverage_status("q1", {"q1"}, []) == "no_evidence"
    assert workflow._requirement_coverage_status("q1", set(), [claim]) == "answered"


def test_public_output_marks_partial_and_suppresses_incomplete_applicability_fragment():
    source = _source()
    claim = Claim(
        subquestion_id="q1",
        text="목공과 전기 작업 조건을 협의하고 마감 전에 확인하세요.",
        evidence_ids=[source.id],
        applicability="마감에 가려지는 부분은 석고보드나 벽지로 덮기 전에",
        status="conditional",
    )
    output = ConsultOutput(
        answer=claim.text,
        claims=[claim],
        clarification="",
        sources=[source],
        next_state=ConsultationState(unresolved=["q1"]),
        trace=Trace(
            strategy="R24",
            path="r24_single_review",
            requirement_coverage=[
                {
                    "requirement_id": "q1",
                    "text": QUESTION,
                    "status": "partial",
                    "evidence_ids": [source.id],
                }
            ],
        ),
    )

    public = subordinate._public_output(output)

    assert public.status == "partial"
    assert "확인된 내용 외의 나머지 요청 사항은 근거가 부족해 확정할 수 없습니다." in public.answer
    assert "요청하신 내용은 승인된 근거를 확인하지 못했습니다" not in public.answer
    assert "적용 범위:" not in public.answer
    assert "석고보드나 벽지로 덮기 전에" not in public.answer
    assert public.claims[0].applicability == claim.applicability


def test_unanswered_electrical_method_remains_no_evidence():
    output = ConsultOutput(
        answer="",
        claims=[],
        clarification="",
        sources=[],
        next_state=ConsultationState(unresolved=["q1"]),
        trace=Trace(
            strategy="R24",
            path="r24_single_review",
            requirement_coverage=[
                {
                    "requirement_id": "q1",
                    "text": ELECTRIC_METHOD,
                    "status": "no_evidence",
                    "evidence_ids": [],
                }
            ],
        ),
    )

    public = subordinate._public_output(output)

    assert public.status == "no_evidence"
    assert "요청하신 내용은 승인된 근거를 확인하지 못했습니다" in public.answer
    assert ELECTRIC_METHOD in public.answer
    assert "일부는 승인된 근거로 확인했지만" not in public.answer
