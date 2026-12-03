import asyncio
from types import SimpleNamespace

import pytest

from app.agent.v3.specialists.mokgong import agent, source_policy, topics
from app.agent.v3.specialists.mokgong.engine import (
    evidence,
    question_plan,
    stateful_requirements,
    understanding,
    validation,
    workflow,
)
from app.agent.v3.specialists.mokgong.engine.index import MokgongIndex, Record, digest, source_id
from app.agent.v3.specialists.mokgong.engine.retrieval import LocalSearch
from app.agent.v3.specialists.mokgong.engine.schemas import (
    Claim,
    ClaimReview,
    ConsultationState,
    ConsultInput,
    EvidenceItem,
    EvidenceMatch,
    GenerationDraft,
    VerificationReport,
)
from app.agent.v3.specialists.mokgong.engine.search_pipeline import R24Search
from app.knowledge import bm25


def _assigned(root: str, lead: str, tail: str):
    lead_start = root.index(lead)
    tail_start = root.index(tail)
    task = SimpleNamespace(
        slot=None,
        value=None,
        source_question=root,
        source_spans=[
            (lead_start, lead_start + len(lead), lead),
            (tail_start, tail_start + len(tail), tail),
        ],
        ctx=SimpleNamespace(wood_context=None, wood_state=None),
    )
    return agent._request_for_task(task)


def _plan(question: str, context_conditions: list[str] | None = None):
    request = ConsultInput(question=question, context_conditions=context_conditions or [])
    scoped = stateful_requirements.prepare_request(request)
    base = understanding.deterministic_plan(scoped)
    frame = question_plan.build_question_frame(request, scoped, base, None)
    return question_plan.project_r15_plan(frame)


def _candidate(subjects: set[str], *, card_id: str = "", body: str = ""):
    return SimpleNamespace(subjects=frozenset(subjects), card_id=card_id, body=body)


def _scope(subject: str, text: str, intent: str = "order"):
    sub = SimpleNamespace(subject=subject, text=text, intent=intent)
    plan = SimpleNamespace(subquestions=[sub], subjects=[subject], requirement_mode=True)
    return sub, plan


def _reviewed_match(
    doc_id: str,
    reviewed_claim: str,
    *,
    support: str = "direct",
    answer_index: int = 1,
):
    evidence_item = EvidenceItem(
        id=f"claim:{doc_id}:answer:{answer_index}",
        stable_rid=f"card:{doc_id}@1:answer:{answer_index}",
        source_sha="a" * 64,
        doc_id=doc_id,
        title=doc_id,
        reviewed_claim=reviewed_claim,
        source_type="reviewed_claim",
        review_status="author_checked",
    )
    return EvidenceMatch(
        evidence=evidence_item,
        subquestion_ids=["q1"],
        score=1.0,
        support=support,
    )


def _report_with_missing(*, reviewed_claims: int = 1):
    return VerificationReport(
        reviews=[
            ClaimReview(
                claim_index=index,
                supported=True,
                applicable=True,
                safe=True,
                issue="",
            )
            for index in range(reviewed_claims)
        ],
        missing_subquestion_ids=["q1"],
        safety_complete=True,
        clarification_necessary=False,
    )


def _retrieve_records(index, question: str, context_conditions: list[str] | None = None):
    plan = _plan(question, context_conditions)
    result = asyncio.run(R24Search(LocalSearch()).search(index, plan, mode="bm25", limit=30))
    return [index.records[match.evidence.id] for match in result.matches]


def _retrieve(index, question: str, context_conditions: list[str] | None = None):
    return {
        record.card_id
        for record in _retrieve_records(index, question, context_conditions)
        if record.card_id
    }


@pytest.fixture
def synthetic_mokgong_index(monkeypatch):
    """비공개 자료 없이 카드 적격성·BM25·R24 검색을 검증하는 인메모리 색인."""
    citation_doc = "synthetic:reviewed-card-source"
    citation_text = "CI 회귀 테스트용 합성 검토 출처입니다."
    citation = bm25.build(
        [
            bm25.Chunk(
                ref="SYNTHETIC-REF",
                doc=citation_doc,
                text=citation_text,
                rid="synthetic:reviewed-card-source",
                trades=("공통",),
            )
        ],
        {citation_doc: bm25.Doc(title="합성 검토 출처", kind="kcs")},
    ).items[0]
    policy = source_policy.PolicyEntry(
        rid=citation.chunk.rid,
        content_sha256=digest(citation.chunk.text),
        doc=citation.chunk.doc,
        source_type=citation.doc.kind,
        scope="cross_trade_consult",
        raw_extract="conditional",
        retrieval="background_only",
        baseline_ref="SYNTHETIC-REF",
        duplicate_group=None,
    )
    manifest = source_policy.Manifest(
        entries={citation.chunk.rid: policy},
        supplemental_entries={},
        scope_rules={},
        source_rules={},
        kind_rules={},
    )
    monkeypatch.setattr(source_policy, "_manifest", lambda: manifest)

    def card(name: str, body: str, *, applicability: str = "") -> Record:
        card_id = f"mokgong.{name}"
        profile_subjects, intents = topics.PROFILES[name]
        subjects = frozenset(profile_subjects) | frozenset(topics.topics(body))
        aliases = " ".join(
            topics.BY_TOPIC[subject].aliases
            for subject in sorted(subjects)
            if subject in topics.BY_TOPIC
        )
        stable_rid = f"{card_id}:answer:0"
        linked_id = source_id(citation)
        claim_hash = digest(f"{card_id}\n{body}\n{linked_id}")
        evidence_item = EvidenceItem(
            id=f"claim:{stable_rid}@{claim_hash}",
            stable_rid=stable_rid,
            source_sha=claim_hash,
            doc_id=card_id,
            title="합성 검토 출처",
            reviewed_claim=body,
            source_type="reviewed_claim",
            applicability=applicability,
            related_refs=[linked_id],
            review_status="author_checked",
        )
        return Record(
            evidence=evidence_item,
            search_text=" ".join((body, body, name.split(".", 1)[0], aliases)),
            body=body,
            subjects=subjects,
            intents=frozenset(intents),
            searchable=True,
            citations=(citation,),
            card_id=card_id,
            duplicate_group="claim:" + digest("".join(body.split()).casefold()),
        )

    card_records = [
        card(
            "order.mokgong-timing",
            "도배 같은 마감 작업은 필요한 목공 바탕이 준비된 뒤 진행해요. 목공을 시작하기 전에 전기 배선과 조명 위치 등 숨은 작업도 확인해요.",
        ),
        card(
            "order.baseboard-timing",
            "마루 시공 후 걸레받이를 설치해요. 바닥 마감과 목공 작업 순서를 함께 확인해요.",
        ),
        card(
            "material.door-types",
            "포켓도어는 종류에 따라 벽체 안에 필요한 공간과 레일이 움직이는 공간이 달라요. 벽체 두께와 레일 여유를 확인해요.",
            applicability="대상: door, door_type",
        ),
        card(
            "order.film-before-wallpaper",
            "필름 작업은 도배 전에 진행해요. 목공 바탕 상태를 확인한 뒤 마감 순서를 정해요.",
        ),
        card(
            "order.molding-and-wallpaper",
            "몰딩을 교체할 때는 목공 몰딩 작업을 먼저 마치고 도배를 진행해요. 벽지와 새 몰딩의 접합부를 확인해요.",
        ),
        card(
            "order.downlight-ceiling",
            "목공 공사 전에 천장 속 전기 배선과 다운라이트 위치를 협의하는 작업 순서를 확인한 뒤 천장을 닫아요. 조명 기구 위치와 배선 경로를 함께 점검해요.",
        ),
        card(
            "prep.hidden-work-check",
            "목공 벽체와 천장을 닫기 전에 전기 배선, 단열재, 석고보드, 칸막이 내부의 숨은 작업 상태를 확인해요.",
        ),
    ]
    source_record = Record(
        evidence=EvidenceItem(
            id=source_id(citation),
            stable_rid=citation.chunk.rid,
            source_sha=digest(citation.chunk.text),
            doc_id=citation.chunk.doc,
            title=citation.doc.title,
            source_type="background",
            review_status="citation_identity_only",
        ),
        search_text="",
        body=citation.chunk.text,
        subjects=frozenset(),
        intents=frozenset(),
        searchable=False,
        original=citation,
    )
    return MokgongIndex(
        [source_record, *card_records],
        source_hashes={},
        card_count=len(card_records),
        source_count=1,
        rejected=[],
    )


def test_generic_multi_trade_order_is_one_order_request_with_dobae_context():
    root = "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요."
    tail = "같이 진행하려고 합니다. 공정 순서를 알려주세요."
    assigned = _assigned(root, "목공하고", tail)

    assert assigned.assigned_question == f"목공하고\n{tail}"
    assert assigned.context.context_conditions == ["함께 언급된 공종 문맥: 도배"]
    assert stateful_requirements.valid_context_conditions(assigned.context.context_conditions)

    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    assert len(plan.subquestions) == 1
    assert plan.subquestions[0].intent == "order"
    assert plan.subquestions[0].subject == "general"
    assert plan.subquestions[0].request_quote == assigned.assigned_question
    assert "함께 언급된 공종 문맥: 도배" in plan.explicit_conditions


def test_partial_claim_does_not_clear_verifier_declared_missing_subquestion():
    question = "문틀을 교체하려는데 문선과 문틀은 뭐가 다르고 경첩·손잡이는 언제 설치하나요?"
    plan = _plan(question)
    assert len(plan.subquestions) == 1
    assert plan.subquestions[0].subject in {"door", "door_frame"}

    # The hinge claim is accepted for q1, but the verifier says the compound
    # door-frame/trim requirement remains incomplete.
    missing = workflow._final_missing({"q1"}, {"q1"}, {"q1"})
    state = ConsultationState(
        unresolved=sorted(missing),
        pending_question=question if missing else "",
    )
    assert state.unresolved == ["q1"]
    assert state.pending_question == question
    assert workflow._final_missing({"q1", "q2"}, {"q1"}, set()) == {"q2"}
    assert workflow._final_missing({"q1"}, {"q1"}, set()) == set()


def test_supported_single_wood_dobae_order_overrides_false_verifier_missing():
    root = "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요."
    tail = "같이 진행하려고 합니다. 공정 순서를 알려주세요."
    assigned = _assigned(root, "목공하고", tail)
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    match = _reviewed_match(
        "mokgong.order.mokgong-timing",
        "도배 같은 마감은 필요한 목공 바탕이 준비된 뒤 진행해요. "
        "실제 공정 순서는 현장 여건에 맞춰 정해요.",
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text="목공 바탕이 필요한 마감 공사는 해당 바탕이 준비된 뒤 진행하고, 구체적인 순서는 현장 여건에 따라 정하세요.",
                evidence_ids=[match.evidence.id],
                applicability="",
                status="answered",
            )
        ],
        clarification="",
    )

    checked = validation.validate(
        draft,
        plan,
        [match],
        ConsultationState(),
        plan.requested_scope,
        report=_report_with_missing(),
        require_review=True,
    )

    assert checked.accepted_indices == [0]
    assert checked.missing == set()
    assert "verifier_missing_overridden_by_supported_order_relation" in checked.issues


def test_conditional_order_scope_is_copied_only_from_claim_text():
    root = "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요."
    tail = "같이 진행하려고 합니다. 공정 순서를 알려주세요."
    assigned = _assigned(root, "목공하고", tail)
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    match = _reviewed_match(
        "mokgong.order.mokgong-timing",
        "도배 같은 마감은 필요한 목공 바탕이 준비된 뒤 진행해요. "
        "실제 공정 순서는 현장 여건에 맞춰 정해요.",
        support="conditional",
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text=(
                    "목공과 도배를 함께 진행할 때는 필요한 목공 바탕을 먼저 준비하고, "
                    "그 뒤 도배 같은 마감을 진행하세요. 실제 순서는 현장 여건에 따라 정하세요."
                ),
                evidence_ids=[match.evidence.id],
                applicability="",
                status="conditional",
            )
        ],
        clarification="",
    )

    checked = validation.validate(
        draft,
        plan,
        [match],
        ConsultationState(),
        plan.requested_scope,
        report=_report_with_missing(),
        require_review=True,
    )

    assert checked.accepted_indices == [0]
    assert checked.claims[0].applicability == "목공과 도배를 함께 진행할 때는"
    assert checked.missing == set()


def test_molding_order_claim_with_matching_conditional_scope_overrides_missing():
    root = "몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?"
    tail = "새로 하려는데 순서가 어떻게 돼요?"
    assigned = _assigned(root, "몰딩 바꾸고", tail)
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    match = _reviewed_match(
        "mokgong.order.molding-and-wallpaper",
        "목공과 바탕 보수는 도배 전 끝내고, 마감할 바탕면의 평활도와 건조 상태를 확인해요.",
        support="conditional",
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text=(
                    "도배도 함께 한다면 몰딩 교체와 필요한 바탕 보수를 "
                    "도배 전에 끝내고, 바탕면의 평활도와 건조 상태를 확인하세요."
                ),
                evidence_ids=[match.evidence.id],
                applicability="도배도 함께 한다면",
                status="conditional",
            )
        ],
        clarification="",
    )

    checked = validation.validate(
        draft,
        plan,
        [match],
        ConsultationState(),
        plan.requested_scope,
        report=_report_with_missing(),
        require_review=True,
    )

    assert checked.accepted_indices == [0]
    assert checked.missing == set()


def test_supported_partial_doorframe_claim_keeps_verifier_missing():
    question = "문틀을 교체하려는데 문선과 문틀은 뭐가 다르고 경첩·손잡이는 언제 설치하나요?"
    plan = _plan(question)
    match = _reviewed_match(
        "mokgong.material.door-materials",
        "경첩은 문짝의 무게와 제품 규격에 맞는지 확인해요.",
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text="경첩을 고를 때는 문짝의 무게와 제품 규격에 맞는지 확인하세요.",
                evidence_ids=[match.evidence.id],
                applicability="",
                status="answered",
            )
        ],
        clarification="",
    )

    checked = validation.validate(
        draft,
        plan,
        [match],
        ConsultationState(),
        question,
        report=_report_with_missing(),
        require_review=True,
    )

    assert checked.accepted_indices == [0]
    assert checked.missing == {"q1"}


def test_no_evidence_order_keeps_verifier_missing():
    root = "목공하고 도배도 같이 진행하려고 합니다. 공정 순서를 알려주세요."
    tail = "같이 진행하려고 합니다. 공정 순서를 알려주세요."
    assigned = _assigned(root, "목공하고", tail)
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    draft = GenerationDraft(claims=[], clarification="")

    checked = validation.validate(
        draft,
        plan,
        [],
        ConsultationState(),
        plan.requested_scope,
        report=_report_with_missing(reviewed_claims=0),
        require_review=True,
    )

    assert checked.accepted_indices == []
    assert checked.missing == {"q1"}


def test_generic_order_does_not_answer_exact_wait_time_requirement():
    question = "목공 몰딩 교체 후 도배까지 몇 시간 기다려야 하나요?"
    plan = _plan(question, ["함께 언급된 공종 문맥: 도배"])
    wallpaper_match = _reviewed_match(
        "mokgong.order.molding-and-wallpaper",
        "몰딩 교체 후 기존 벽지를 그대로 둘 수 있는지는 벽지 상태와 교체 범위를 확인해요.",
        answer_index=0,
    )
    gap_match = _reviewed_match(
        "mokgong.order.molding-and-wallpaper",
        "기존보다 작은 몰딩으로 바꾸면 틈이 드러날 수 있어 필요한 바탕 보수를 확인해요.",
        answer_index=1,
    )
    draft = GenerationDraft(
        claims=[
            Claim(
                subquestion_id="q1",
                text="몰딩 교체 후 기존 벽지를 그대로 둘 수 있는지는 벽지 상태와 교체 범위를 확인해야 합니다.",
                evidence_ids=[wallpaper_match.evidence.id],
                applicability="",
                status="answered",
            ),
            Claim(
                subquestion_id="q1",
                text="기존보다 작은 몰딩으로 바꾸면 틈이 드러날 수 있어 필요한 바탕 보수를 확인하세요.",
                evidence_ids=[gap_match.evidence.id],
                applicability="",
                status="answered",
            ),
        ],
        clarification="",
    )

    checked = validation.validate(
        draft,
        plan,
        [wallpaper_match, gap_match],
        ConsultationState(),
        question,
        report=_report_with_missing(reviewed_claims=2),
        require_review=True,
    )

    assert checked.accepted_indices == []
    assert checked.missing == {"q1"}
    assert "claim_0:claim_not_answering_requested_duration" in checked.issues
    assert "claim_1:claim_not_answering_requested_duration" in checked.issues


def test_molding_and_wallpaper_order_keeps_molding_subject():
    root = "몰딩 바꾸고 도배도 새로 하려는데 순서가 어떻게 돼요?"
    tail = "새로 하려는데 순서가 어떻게 돼요?"
    assigned = _assigned(root, "몰딩 바꾸고", tail)

    assert assigned.context.context_conditions == ["함께 언급된 공종 문맥: 도배"]
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    assert len(plan.subquestions) == 1
    assert plan.subquestions[0].intent == "order"
    assert plan.subquestions[0].subject == "molding"


def test_conditional_applicability_must_be_expressed_in_claim_text():
    claim_text = (
        "몰딩을 새로 교체한다면 목공 단계에서 먼저 시공하고, "
        "도배 같은 마감 공사 전에 끝내는 순서가 적절합니다."
    )

    assert not validation._condition_expressed(
        claim_text,
        "목공·마감 공정이 포함된 일반적인 작업 순서이며, 현장 공정은 시공 범위에 따라 확인하세요.",
    )
    assert validation._condition_expressed(claim_text, "몰딩을 새로 교체한다면")


def test_generic_order_rejects_specific_sources_but_explicit_topics_keep_them():
    generic, generic_plan = _scope("general", "목공하고 공정 순서를 알려주세요.")
    general_timing = _candidate(
        {"general", "finish", "electrical"},
        card_id="mokgong.order.mokgong-timing",
        body="타일·도배 같은 마감은 필요한 목공 바탕이 준비된 뒤 진행해요.",
    )
    baseboard = _candidate({"baseboard", "floor"})
    pocket_door = _candidate({"door", "door_frame", "door_type"})

    assert evidence._topic_fit(general_timing, generic, generic_plan)
    assert not evidence._topic_fit(baseboard, generic, generic_plan)
    assert not evidence._topic_fit(pocket_door, generic, generic_plan)

    molding, molding_plan = _scope("molding", "몰딩 바꾸고 도배 순서가 어떻게 돼요?")
    door, door_plan = _scope("door", "포켓도어 설치 순서가 어떻게 돼요?")
    floor, floor_plan = _scope("floor", "마루 시공 후 걸레받이 순서가 어떻게 돼요?")
    method, method_plan = _scope("general", "목공 작업 방법을 알려주세요.", "method")

    assert evidence._topic_fit(_candidate({"molding", "finish"}), molding, molding_plan)
    assert evidence._topic_fit(pocket_door, door, door_plan)
    assert evidence._topic_fit(baseboard, floor, floor_plan)
    assert evidence._topic_fit(baseboard, method, method_plan)


def test_validated_electric_context_allows_only_electrical_wood_order_evidence():
    sub, plan = _scope("general", "목공 공사 전에 작업 순서를 알려주세요.")
    plan.explicit_conditions = ["함께 언급된 공종 문맥: 전기 · 조명"]
    electrical_order = _candidate(
        {"wood", "electrical"},
        card_id="mokgong.order.downlight-ceiling",
        body="천장 속 전기 배선과 조명 작업을 먼저 협의하고 확인한 뒤 천장을 닫아요.",
    )
    generic_timing = _candidate(
        {"wood", "finish"},
        card_id="mokgong.order.mokgong-timing",
        body="도배 같은 마감은 필요한 목공 바탕이 준비된 뒤 진행해요.",
    )

    assert evidence._topic_fit(electrical_order, sub, plan)
    assert not evidence._topic_fit(generic_timing, sub, plan)


def test_electric_context_survives_requirement_scope_for_reviewed_order_card(
    synthetic_mokgong_index,
):
    root = "목공 공사 전에 콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요."
    assigned = _assigned(root, "목공 공사 전에", "작업 순서를 알려주세요.")
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)
    assert len(plan.subquestions) == 1
    sub = plan.subquestions[0]
    index = synthetic_mokgong_index
    record = next(
        record
        for record in index.records.values()
        if record.card_id == "mokgong.order.downlight-ceiling"
        and "electrical" in record.subjects
        and "electrical" in evidence.topics.topics(record.body)
    )

    assert evidence.support_for(record, sub, plan) == "conditional"


def test_electric_temporal_order_retrieves_reviewed_coordination_cards(synthetic_mokgong_index):
    root = "목공 공사 전에 콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요."
    assigned = _assigned(root, "목공 공사 전에", "작업 순서를 알려주세요.")
    records = _retrieve_records(
        synthetic_mokgong_index, assigned.assigned_question, assigned.context.context_conditions
    )
    cards = {record.card_id for record in records if record.card_id}

    assert "mokgong.order.mokgong-timing" in cards
    assert "mokgong.order.downlight-ceiling" in cards
    assert "mokgong.prep.hidden-work-check" in cards


def test_electric_temporal_order_request_stays_one_order_subquestion():
    root = "목공 공사 전에 콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요."
    assigned = _assigned(root, "목공 공사 전에", "작업 순서를 알려주세요.")

    assert assigned.assigned_question == "목공 공사 전에\n작업 순서를 알려주세요."
    assert assigned.request_spans[0].quote == "목공 공사 전에"
    assert assigned.request_spans[1].quote == "작업 순서를 알려주세요."
    plan = _plan(assigned.assigned_question, assigned.context.context_conditions)

    assert len(plan.subquestions) == 1
    assert plan.subquestions[0].intent == "order"


def test_synthetic_index_retrieval_keeps_generic_order_narrow_and_explicit_topics(
    synthetic_mokgong_index,
):
    index = synthetic_mokgong_index

    generic_records = _retrieve_records(
        index,
        "목공하고\n같이 진행하려고 합니다. 공정 순서를 알려주세요.",
        ["함께 언급된 공종 문맥: 도배"],
    )
    generic = {record.card_id for record in generic_records if record.card_id}
    assert len(generic_records) == 1
    assert "필요한 목공 바탕이 준비된 뒤" in generic_records[0].body
    assert "mokgong.order.mokgong-timing" in generic
    assert "mokgong.order.baseboard-timing" not in generic
    assert "mokgong.material.door-types" not in generic
    assert "mokgong.order.film-before-wallpaper" not in generic

    molding = _retrieve(
        index,
        "몰딩 바꾸고\n새로 하려는데 순서가 어떻게 돼요?",
        ["함께 언급된 공종 문맥: 도배"],
    )
    assert "mokgong.order.molding-and-wallpaper" in molding

    pocket_door = _retrieve(
        index,
        "포켓도어 종류별로 벽체 공간과 레일 공간이 어떻게 다른지 알려주세요?",
    )
    assert "mokgong.material.door-types" in pocket_door

    floor = _retrieve(index, "마루 시공 후 걸레받이 설치 순서를 알려주세요.")
    assert "mokgong.order.baseboard-timing" in floor

    electrical = _retrieve(
        index,
        "목공 공사 전에 콘센트 배선을 옮기는 방법과 작업 순서를 알려주세요.",
    )
    assert "mokgong.order.downlight-ceiling" in electrical
    assert "mokgong.prep.hidden-work-check" in electrical
    assert "mokgong.order.film-before-wallpaper" not in electrical

    switch = _retrieve(
        index, "조명 스위치 위치를 옮기려면 어떤 자격을 가진 업체와 먼저 협의해야 하나요?"
    )
    assert "mokgong.order.downlight-ceiling" in switch
    assert "mokgong.order.film-before-wallpaper" not in switch


def test_reviewed_term_definition_survives_conditional_scope_without_widening_it():
    plan = _plan("문선은 무엇인가요?")
    assert len(plan.subquestions) == 1
    assert plan.subquestions[0].intent == "meaning"
    match = _reviewed_match(
        "mokgong.term.synthetic-trim",
        "문선은 문틀과 벽 사이 경계를 덮는 마감재예요.",
        support="conditional",
    )
    match = match.model_copy(
        update={
            "evidence": match.evidence.model_copy(
                update={
                    "exclusions": [
                        "검토된 문장 범위만 사용; 원문 인용 허가를 뜻하지 않음",
                        "현장 조건·수치·안전 확정으로 확대하지 않음",
                    ]
                }
            )
        }
    )
    claim = Claim(
        subquestion_id="q1",
        text="문선은 문틀과 벽 사이의 경계를 덮는 마감재예요.",
        evidence_ids=[match.evidence.id],
        applicability="문틀과 벽 사이 경계를 덮는 마감재를 말할 때",
        status="conditional",
    )
    draft = GenerationDraft(claims=[claim], clarification="")
    report = VerificationReport(
        reviews=[ClaimReview(claim_index=0, supported=True, applicable=True, safe=True, issue="")],
        missing_subquestion_ids=[],
        safety_complete=True,
        clarification_necessary=False,
    )

    checked = validation.validate(
        draft,
        plan,
        [match],
        ConsultationState(),
        plan.requested_scope,
        report=report,
        require_review=True,
    )
    assert checked.accepted_indices == [0]
    assert checked.missing == set()

    unrelated = match.model_copy(
        update={
            "evidence": match.evidence.model_copy(
                update={"doc_id": "mokgong.material.synthetic-trim"}
            )
        }
    )
    rejected = validation.validate(
        draft,
        plan,
        [unrelated],
        ConsultationState(),
        plan.requested_scope,
        report=report,
        require_review=True,
    )
    assert rejected.accepted_indices == []
    assert "claim_0:conditional_scope_not_expressed" in rejected.issues

    comparison = _plan("방문을 교체할 때 문틀과 문선은 어떻게 다른가요?")
    comparison = comparison.model_copy(
        update={
            "operation": "meaning",
            "intents": ["meaning"],
            "subquestions": [comparison.subquestions[0].model_copy(update={"intent": "meaning"})],
        }
    )
    assert comparison.subquestions[0].intent == "meaning"
    incomplete = Claim(
        subquestion_id="q1",
        text="문틀은 문짝을 지지하는 프레임이에요.",
        evidence_ids=[match.evidence.id],
        applicability="",
        status="conditional",
    )
    comparison_report = VerificationReport(
        reviews=[
            ClaimReview(claim_index=i, supported=True, applicable=True, safe=True, issue="")
            for i in range(2)
        ],
        missing_subquestion_ids=[],
        safety_complete=True,
        clarification_necessary=False,
    )
    partial = validation.validate(
        GenerationDraft(claims=[claim, incomplete], clarification=""),
        comparison,
        [match],
        ConsultationState(),
        comparison.requested_scope,
        report=comparison_report,
        require_review=True,
    )
    assert partial.accepted_indices == [0], partial.issues
    assert partial.missing == {"q1"}, (partial.issues, comparison.subquestions[0].text)
