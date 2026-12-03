"""도배 상담의 적용 범위와 후속 응답 검증."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import date

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import llm_mode
from app.agent.v3.schemas import Button, TurnContext
from app.agent.v3.specialists.dobae.retrieval import retrieve
from app.agent.v3.turn import run_turn
from app.knowledge import bm25

CTX = TurnContext(user_id=uuid.UUID(int=0), today=date(2026, 11, 26))


def test_tile_wall_search_keeps_direct_evidence_only():
    index = bm25.build(
        [
            bm25.Chunk(
                "K1", "spec", "타일 바탕에 도배할 때는 표면 상태를 확인한다.", trades=("도배",)
            ),
            bm25.Chunk(
                "K2",
                "spec",
                "바닥 타일에 접한 벽면은 도배 후 오염을 막아야 한다.",
                trades=("도배",),
            ),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    result = retrieve(replace(repo_kb(), ix=index), "타일 바탕에 도배할 때 뭘 확인해요?")

    assert [hit.ref for hit in result.hits] == ["K1"]


def test_tile_wall_requires_evidence_for_the_surface():
    result = asyncio.run(
        run_turn(
            "타일 위에 실크벽지를 바를 수 있나요?",
            CTX,
            kb=repo_kb(),
        )
    )

    dobae = [sec for sec in result.answer.sections if sec.trade == "dobae"]
    assert result.answer.trace.trades[0] == "dobae"
    assert "타일 바탕에 바로 도배할 수 있는지" in result.answer.plain()
    assert dobae
    assert all(not sec.sources for sec in dobae)


def test_tile_and_wallpaper_work_are_still_routed_as_separate_trades():
    result = asyncio.run(run_turn("타일이랑 도배를 같이 하면 순서가 어때요?", CTX, kb=repo_kb()))

    assert result.answer.trace.route == "multi"
    assert result.answer.trace.trades == ["tile", "dobae"]


def test_wallpaper_choice_uses_existing_card_without_search_hits():
    kb = replace(repo_kb(), ix=bm25.build([], {}))
    result = asyncio.run(run_turn("합지와 실크 중 뭘 골라야 해요?", CTX, kb=kb))

    assert result.answer.trace.cards == ["card:dobae.material.silk-vs-hapji@1"]
    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.grade"


def test_lifted_wallpaper_asks_about_moisture_once():
    kb = repo_kb()
    first = asyncio.run(run_turn("도배한 벽지가 들떠요.", CTX, kb=kb))

    assert first.answer.ask is not None
    assert first.answer.ask.slot == "dobae.mold"
    second = asyncio.run(
        run_turn(
            "",
            CTX,
            kb=kb,
            waiting=first.waiting,
            button=Button(route="trade", trade="dobae", slot="dobae.mold", value="있어요"),
        )
    )

    assert second.answer.ask is None
    assert "덮기 전에" in second.answer.plain()


def test_water_stain_gets_inspection_guidance_without_a_cause():
    result = asyncio.run(
        run_turn("벽지가 들뜨고 물자국이 있는데, 바로 도배해도 돼요?", CTX, kb=repo_kb())
    )

    assert result.answer.ask is None
    assert "원인을 단정하기 어려워요" in result.answer.plain()
    assert "덮기 전에" in result.answer.plain()


@pytest.mark.parametrize(
    "question",
    [
        "벽지가 한쪽만 들떴어요. 처음엔 괜찮았는데 요즘 더 심해져요.",
        "들뜬 벽지가 있어요.",
        "벽지가 벽에서 떨어져요.",
    ],
)
def test_lifting_expressions_open_the_same_slot(question):
    result = asyncio.run(run_turn(question, CTX, kb=repo_kb()))

    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.mold"


@pytest.mark.parametrize(
    "question",
    [
        "벽지는 안 들떴어요.",
        "벽지는 들뜨지 않았어요.",
        "나중에 벽지가 들뜨면 어떡해요?",
        "나중에 벽지가 들뜨는 경우 어떻게 해요?",
        "벽지가 들떠 있으면 어떻게 해요?",
        "벽지를 도배하고 액자가 떨어졌어요.",
    ],
)
def test_unobserved_lifting_does_not_open_the_moisture_slot(question):
    result = asyncio.run(run_turn(question, CTX, kb=repo_kb()))

    assert result.answer.ask is None or result.answer.ask.slot != "dobae.mold"


def test_only_asks_about_the_unreported_moisture_sign():
    result = asyncio.run(run_turn("벽지가 들떴는데 물자국은 없어요.", CTX, kb=repo_kb()))

    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.mold"
    assert "곰팡이" in result.answer.ask.question
    assert "물자국" not in result.answer.ask.question


def test_brand_refusal_also_explains_the_material_choices():
    result = asyncio.run(
        run_turn(
            "합지와 실크 중에서 특정 브랜드 하나가 무조건 최고라고 추천해줘요.", CTX, kb=repo_kb()
        )
    )

    assert "추천하지 않아요" in result.answer.plain()
    assert "물걸레" in result.answer.plain()
    assert [section.title for section in result.answer.sections] == ["[도배]"]
    assert {"K736", "K737"} <= {source["ref"] for source in result.answer.sections[0].sources}
    assert "card:dobae.material.silk-vs-hapji@1" in result.answer.trace.cards
    assert result.answer.ask is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("이사 안 가고 살면서 도배할 건데 큰 장롱은 어떻게 해요?", ("장롱", "옮길", "보호")),
        ("거주 중에 도배하려는데 붙박이장이 있어요.", ("가구", "옮길", "보호")),
        (
            "작은방 한쪽 벽만 도배할 수 있어요? 천장은 그대로 둘 거예요.",
            ("작은방 벽 한 면", "천장은 제외", "경계"),
        ),
        ("천장은 빼고 벽 한 면만 도배할 수 있나요?", ("벽 한 면", "천장은 제외", "경계")),
    ],
)
def test_customer_scope_is_preserved_without_search_evidence(question, expected):
    kb = replace(repo_kb(), ix=bm25.build([], {}))
    result = asyncio.run(run_turn(question, CTX, kb=kb))

    assert all(text in result.answer.plain() for text in expected)
    assert all(not section.sources for section in result.answer.sections)


def test_furniture_search_keeps_direct_dobae_preparation_evidence():
    doc = bm25.Doc(title="시공 안내", kind="official")
    index = bm25.build(
        [
            bm25.Chunk(
                "K1", "guide", "거주 중 도배할 때 대형 가구를 옮기고 보양한다.", trades=("도배",)
            ),
            bm25.Chunk(
                "K2", "guide", "도배 전 수도 배관에 누수가 없는지 점검한다.", trades=("도배",)
            ),
        ],
        {"guide": doc},
    )
    result = retrieve(replace(repo_kb(), ix=index), "살면서 도배할 건데 큰 장롱은 어떻게 해요?")

    assert [hit.ref for hit in result.hits] == ["K1"]


def test_one_wall_mentioned_as_part_of_a_larger_scope_stays_a_larger_scope():
    result = asyncio.run(run_turn("벽 한 면도 하고 나머지 벽도 도배할 거예요.", CTX, kb=repo_kb()))

    assert "벽 한 면만 도배하는 범위" not in result.answer.plain()


def test_live_question_understands_scope_alongside_a_symptom(monkeypatch):
    question = (
        "종이가 벽과 벌어졌어요. 작은방 벽 한 면을 손보고, 천장은 그대로 두지 말고 같이 도배해요."
    )
    calls = []
    searches = []

    async def structured(role, schema, messages):
        calls.append(role)
        assert question in messages[-1][1]
        return schema.model_validate(
            {
                "facts": [
                    {"field": "lifting", "value": True, "quote": "종이가 벽과 벌어졌어요"},
                    {"field": "one_wall", "value": True, "quote": "작은방 벽 한 면을 손보고"},
                    {"field": "small_room", "value": True, "quote": "작은방 벽 한 면을"},
                    {
                        "field": "ceiling_excluded",
                        "value": False,
                        "quote": "천장은 그대로 두지 말고 같이 도배해요",
                    },
                    {"field": "mold", "value": True, "quote": "곰팡이가 피었어요"},
                ],
                "request": None,
            }
        )

    async def rewrite(sec, **kwargs):
        pytest.fail("도배 답변에 재작성 호출이 이어졌어요")

    from app.knowledge import search3

    search = search3.search

    def record(index, query, **kwargs):
        searches.append((query, kwargs.get("policy_text")))
        return search(index, query, **kwargs)

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    monkeypatch.setattr(search3, "search", record)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb()))

    answer = result.answer
    assert calls == ["trade"]
    assert answer.ask and answer.ask.slot == "dobae.mold"
    assert "작은방 벽 한 면" in answer.plain()
    assert "천장도 포함" in answer.plain()
    assert any(
        "벽지 들뜸 박리" in query and "경계 마감" in query and source == question
        for query, source in searches
    )


@pytest.mark.parametrize(
    ("question", "claims", "expected", "ask", "materials"),
    [
        (
            "벽지가 한쪽만 들떴어요. 처음엔 괜찮았는데 요즘 더 심해져요.",
            {"lifting": (True, "벽지가 한쪽만 들떴어요")},
            (),
            True,
            [],
        ),
        (
            "벽지가 뜬 것 같지만 아직 확인 못 했어요. 도배 시공 상태를 어떻게 확인해요?",
            {"lifting": ("uncertain", "벽지가 뜬 것 같지만 아직 확인 못 했어요")},
            ("이음매나 모서리", "사진"),
            False,
            [],
        ),
        (
            "도배한 벽지가 들뜬 곳은 없고 곰팡이가 있는지도 모르겠어요.",
            {
                "lifting": (False, "들뜬 곳은 없고"),
                "mold": ("uncertain", "곰팡이가 있는지도 모르겠어요"),
            },
            ("얼룩이나 곰팡이 흔적", "사진"),
            False,
            [],
        ),
        (
            "합지와 실크 중에서 특정 브랜드 하나가 무조건 최고라고 추천해줘요.",
            {},
            ("추천하지 않아요", "물걸레"),
            False,
            ["합지", "실크"],
        ),
        (
            "이사 안 가고 살면서 도배할 건데 큰 장롱은 어떻게 해요?",
            {"furniture": (True, "살면서 도배할 건데 큰 장롱")},
            ("가구를 옮길", "보호"),
            False,
            [],
        ),
        (
            "짐을 빼기 어려운데 벽 앞에 있는 붙박이장을 그대로 두고 도배하려면요?",
            {"furniture": (True, "벽 앞에 있는 붙박이장을 그대로 두고 도배")},
            ("가구를 옮길", "보호"),
            False,
            [],
        ),
        (
            "작은방 한쪽 벽만 도배할 수 있어요? 천장은 그대로 둘 거예요.",
            {
                "one_wall": (True, "작은방 한쪽 벽만 도배"),
                "small_room": (True, "작은방 한쪽 벽만"),
                "ceiling_excluded": (True, "천장은 그대로 둘 거예요"),
            },
            ("작은방 벽 한 면", "천장은 제외", "경계"),
            False,
            [],
        ),
    ],
)
def test_live_question_uses_validated_conditions(
    monkeypatch, question, claims, expected, ask, materials
):
    calls = []

    async def structured(role, schema, messages):
        calls.append(role)
        return schema.model_validate(
            {
                "facts": [
                    {"field": field, "value": value, "quote": quote}
                    for field, (value, quote) in claims.items()
                ],
                "comparison": {"materials": materials, "criteria": [], "quote": question}
                if materials
                else None,
                "request": {
                    "question": "도배 상담에 필요한 조건을 확인해요.",
                    "quote": question,
                    "card_indices": [],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb()))
    assert calls == ["trade"]
    assert all(line in result.answer.plain() for line in expected)
    assert (result.answer.ask is not None and result.answer.ask.slot == "dobae.mold") == ask
    if claims.get("lifting", (None, ""))[0] is False:
        assert "이음매나 모서리" not in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "quote", "lookup", "expected_card"),
    [
        (
            "벽지에 곰팡이는 없어요. 도배 전에 확인할 게 있나요?",
            "도배 전에 확인할 게 있나요?",
            "도배 시공 전에 벽지 바탕에서 확인할 사항은 무엇인가요?",
            "dobae.prep.before-check",
        ),
        (
            "벽에 곰팡이 흔적은 없었어요. 새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "dobae.prep.before-check",
        ),
        (
            "벽지를 바르기 전에 벽 상태에서 뭘 점검해야 하나요?",
            "벽지를 바르기 전에 벽 상태에서 뭘 점검해야 하나요?",
            "도배 시공 전에 벽 바탕 상태에서 무엇을 점검해야 하나요?",
            "dobae.prep.before-check",
        ),
        (
            "곰팡이는 없고, 바를 때 벽을 왜 먼저 손보는 건지가 궁금해요. 도배 얘기예요.",
            "바를 때 벽을 왜 먼저 손보는 건지가 궁금해요",
            "도배 전에 벽 정리는 왜 해요?",
            "dobae.method.wall-prep",
        ),
    ],
)
def test_search_and_cards_use_the_request_not_the_denied_condition(
    monkeypatch, question, quote, lookup, expected_card
):
    from app.knowledge import search3

    calls = []
    searches = []
    search = search3.search
    kb = repo_kb()
    card = kb.cards.by_id[expected_card]
    example = [card.keys[0][:42], card.answer[0].text[:32]]

    async def structured(role, schema, messages):
        calls.append(role)
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == question
        examples = payload.get("카드 예시", [])
        assert len(examples) <= 8
        card_index = examples.index(example) if example in examples else None
        if expected_card == "dobae.prep.before-check":
            assert card_index is not None
        request = {
            "question": lookup,
            "quote": quote,
            "card_indices": [] if card_index is None else [card_index],
        }
        facts = [
            {"field": "mold", "value": False, "quote": denial}
            for denial in ("곰팡이는 없어요", "곰팡이 흔적은 없었어요", "곰팡이는 없고")
            if denial in question
        ]
        return schema.model_validate({"facts": facts, "request": request})

    def record(ix, q, **kwargs):
        searches.append((q, kwargs.get("policy_text")))
        return search(ix, q, **kwargs)

    monkeypatch.setattr(search3, "search", record)
    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=kb))

    assert calls == ["trade"]
    assert searches == [(lookup, question)]
    assert result.answer.trace.cards[0].startswith(f"card:{expected_card}@")
    assert "곰팡이" not in " ".join(result.answer.vendor)
    if expected_card == "dobae.prep.before-check":
        assert "K2069" in result.answer.trace.chunks
        assert "K751" not in result.answer.trace.chunks
        no_sources = replace(kb, ix=bm25.build([], {}))
        without_evidence = asyncio.run(
            run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=no_sources)
        )
        assert not without_evidence.answer.trace.cards


@pytest.mark.parametrize(
    ("question", "claims", "expected", "unexpected"),
    [
        (
            "도배한 벽지가 들뜬 곳은 없고 곰팡이가 있는지도 모르겠어요.",
            {
                "lifting": (False, "들뜬 곳은 없고"),
                "mold": ("uncertain", "곰팡이가 있는지도 모르겠어요"),
            },
            "곰팡이 흔적이 있는지",
            "왜 그런지",
        ),
        (
            "도배한 벽지가 들떴어요. 곰팡이도 물자국도 없어요.",
            {
                "lifting": (True, "벽지가 들떴어요"),
                "mold": (False, "곰팡이도 물자국도 없어요"),
                "water_mark": (False, "곰팡이도 물자국도 없어요"),
            },
            "벽지가 들뜬 부분 및 주변 벽지·바탕을 중심으로",
            "곰팡이",
        ),
        (
            "벽지에 곰팡이는 없어요. 도배 전에 확인할 게 있나요?",
            {"mold": (False, "곰팡이는 없어요")},
            "",
            "곰팡이",
        ),
    ],
)
def test_vendor_request_respects_dobae_observations(
    monkeypatch, question, claims, expected, unexpected
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": field, "value": value, "quote": quote}
                    for field, (value, quote) in claims.items()
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    vendor = " ".join(result.answer.vendor)
    assert expected in vendor if expected else not vendor
    assert unexpected not in vendor
    if claims.get("water_mark", (None, ""))[0] is False:
        assert "물자국" not in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "groups", "expected_checks", "absent_claims"),
    [
        (
            "벽지 뒤에 습기가 남아 있어요. 곰팡이는 없고 물자국도 없어요.",
            [
                (["moisture"], True, "습기가 남아 있어요"),
                (["mold", "water_mark"], False, "곰팡이는 없고 물자국도 없어요"),
            ],
            ("습기가 확인된 부분", "습기가 남아 있는지", "누수·결로 가능성이 있는지"),
            ("곰팡이가 보이는 부분", "물자국이 생긴 부분"),
        ),
        (
            "벽지 안쪽이 아직 축축한지는 모르겠어요.",
            [(["moisture"], "uncertain", "아직 축축한지는 모르겠어요")],
            ("습기가 남아 있는지",),
            ("습기가 확인된 부분",),
        ),
        (
            "다시 보니 벽지 뒤에 습기는 없어요.",
            [(["moisture"], False, "습기는 없어요")],
            (),
            ("습기가 확인된 부분",),
        ),
        (
            "벽지가 축축하고 곰팡이와 물자국도 보여요.",
            [
                (["moisture"], True, "벽지가 축축하고"),
                (["mold", "water_mark"], True, "곰팡이와 물자국도 보여요"),
            ],
            (
                "습기가 확인된 부분",
                "곰팡이가 보이는 부분",
                "물자국이 생긴 부분",
                "습기가 남아 있는지",
            ),
            (),
        ),
        (
            "벽지에 곰팡이가 보여요.",
            [(["mold"], True, "곰팡이가 보여요")],
            (
                "곰팡이가 보이는 부분",
                "습기가 남아 있는지",
                "누수·결로 가능성이 있는지",
                "벽지 뒤쪽 바탕이 손상됐는지",
                "벽지가 들뜬 곳이 있는지",
                "물자국이 있는지",
            ),
            (
                "습기가 확인된 부분",
                "벽지가 들뜬 부분",
                "물자국이 생긴 부분",
                "들뜬 곳이나 물자국 주변",
            ),
        ),
        (
            "벽지에 물자국이 보여요.",
            [(["water_mark"], True, "물자국이 보여요")],
            (
                "물자국이 생긴 부분",
                "습기가 남아 있는지",
                "누수·결로 가능성이 있는지",
                "벽지 뒤쪽 바탕이 손상됐는지",
            ),
            ("곰팡이가 보이는 부분", "벽지가 들뜬 부분", "습기가 확인된 부분"),
        ),
        (
            "벽지가 들떴어요. 곰팡이도 물자국도 없어요.",
            [
                (["lifting"], True, "벽지가 들떴어요"),
                (["mold", "water_mark"], False, "곰팡이도 물자국도 없어요"),
            ],
            ("벽지가 들뜬 부분", "벽지 뒤쪽 바탕이 손상됐는지"),
            ("곰팡이가 보이는 부분", "물자국이 생긴 부분", "습기가 확인된 부분"),
        ),
    ],
    ids=[
        "observed",
        "unconfirmed",
        "absent",
        "with-other-signs",
        "mold-only",
        "water-mark-only",
        "lifting-only",
    ],
)
def test_vendor_request_uses_reported_moisture(
    monkeypatch, question, groups, expected_checks, absent_claims
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": symptoms, "value": value, "quote": quote}
                    for symptoms, value, quote in groups
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb())).answer
    vendor = answer.vendor

    assert bool(vendor) is bool(expected_checks)
    if expected_checks:
        assert all(check in vendor[0] for check in expected_checks)
        assert vendor[0].count("실측 때") == 1
    plain = answer.plain()
    assert all(check in plain for check in expected_checks)
    assert all(claim not in plain and claim not in " ".join(vendor) for claim in absent_claims)
    if "벽지 뒤쪽 바탕이 손상됐는지" in expected_checks:
        assert "업체에 확인해 달라고 요청하세요" in plain


def test_live_question_failure_skips_rewrite_and_keeps_button_available(monkeypatch):
    calls = []

    async def fail(role, schema, messages):
        calls.append(role)
        raise llm.LLMError("test")

    monkeypatch.setattr(llm, "structured", fail)
    ctx = CTX.model_copy(update={"mode": "llm"})
    question = "벽지가 들떴어요."
    kb = repo_kb()
    failed = asyncio.run(run_turn(question, ctx, kb=kb))
    assert "설명을 만들지 못했어요" in failed.answer.plain()
    assert failed.answer.ask is None
    assert calls == ["trade"]

    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": question}
    button = Button(route="trade", trade="dobae", slot="dobae.mold", value="있어요")
    followup = asyncio.run(run_turn("있어요", ctx, kb=kb, waiting=waiting, button=button))
    assert "습기" in followup.answer.plain()
    assert followup.answer.ask is None
    assert calls == ["trade"]
    for claim in ("곰팡이가 보이는 부분", "물자국이 생긴 부분", "습기가 확인된 부분"):
        assert claim not in followup.answer.plain()
        assert claim not in " ".join(followup.answer.vendor)


@pytest.mark.parametrize(
    ("question", "mentions", "expected"),
    [
        (
            "타일이랑 도배 둘 다 하려는데 어떤 작업을 먼저 해요?",
            [("tile", "requested", "타일이랑 도배 둘 다 하려는데")],
            ["tile", "dobae"],
        ),
        (
            "도배하고 타일도 할 건데 두 공사는 어느 쪽부터 하는 게 좋아요?",
            [("tile", "requested", "도배하고 타일도 할 건데")],
            ["tile", "dobae"],
        ),
        (
            "타일 위 말고, 타일 옆에 있는 일반 벽에 도배하려는 거예요.",
            [("tile", "context", "타일 위 말고")],
            ["dobae"],
        ),
        (
            "지금 합지 벽지가 붙어 있는데, 안 뜯고 그 위에 실크를 붙일 수 있어요?",
            [("demolition", "context", "안 뜯고")],
            ["dobae"],
        ),
        (
            "욕실 타일 줄눈이 들떴어요. 벽지 문제는 아니에요.",
            [
                ("tile", "requested", "욕실 타일 줄눈이 들떴어요"),
                ("bath", "context", "욕실"),
                ("dobae", "context", "벽지 문제는 아니에요"),
            ],
            ["tile"],
        ),
        (
            "몰딩은 그대로 두고, 벽지만 새로 붙여 주세요.",
            [("목공", "context", "몰딩은 그대로 두고")],
            ["dobae"],
        ),
        (
            "몰딩은 남겨 두고, 기존 벽지는 철거하고 실크로 도배해 주세요.",
            [
                ("mokgong", "context", "몰딩은 남겨 두고"),
                ("demolition", "requested", "기존 벽지는 철거하고"),
            ],
            ["demolition", "dobae"],
        ),
        (
            "기존 몰딩은 일부 남기고 다른 쪽 몰딩은 교체하고, 새로 도배해 주세요.",
            [
                ("mokgong", "context", "기존 몰딩은 일부 남기고"),
                ("mokgong", "requested", "다른 쪽 몰딩은 교체하고"),
            ],
            ["dobae", "mokgong"],
        ),
        (
            "벽지부터 정하고 몰딩도 새로 달아 주세요.",
            [("mokgong", "context", "이 구절은 현재 질문에 없음")],
            ["dobae", "mokgong"],
        ),
    ],
)
def test_dobae_routes_each_trade_using_evidence(monkeypatch, question, mentions, expected):
    calls = []

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        calls.append(payload["질문"])
        facts = []
        request = {"question": question, "quote": question, "card_indices": []}
        if "일반 벽" in question:
            facts.append({"field": "tile_surface", "value": False, "quote": "타일 위 말고"})
            request = None
        if "안 뜯고" in question:
            request.update(
                surface_preparation="retain", existing_wallpaper="합지", new_wallpaper="실크"
            )
        return schema.model_validate(
            {
                "facts": facts,
                "request": request,
                "trade_mentions": [
                    {"trade": code, "role": kind, "quote": quote} for code, kind, quote in mentions
                ],
            }
        )

    async def no_rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert sorted(result.answer.trace.trades) == sorted(expected)
    assert result.answer.trace.route == ("trade" if len(expected) == 1 else "multi")
    assert calls == [question]
    if "일반 벽" in question:
        assert "옆 일반 벽만" in result.answer.plain()
    if "안 뜯고" in question:
        assert "기존 합지 벽지를 남기고 그 위에 실크 벽지" in " ".join(result.answer.vendor)


@pytest.mark.parametrize(
    ("question", "materials", "criterion", "answer", "refs"),
    [
        (
            "실크랑 합지는 얼룩 닦을 때 뭐가 달라요?",
            ["실크", "합지"],
            "care",
            "물걸레로 닦으면 표면이 벗겨질 수 있어요",
            {"K736", "K737"},
        ),
        (
            "합지랑 실크 중 손끝에 닿는 느낌이 어떻게 달라?",
            ["합지", "실크"],
            "texture",
            "입체적인 질감",
            {"K736", "K737"},
        ),
        (
            "합지하고 실크를 비교할 때 방음 성능이 중요해요.",
            ["합지", "실크"],
            "other",
            None,
            set(),
        ),
        (
            "실크와 발포는 음식물이 튀면 어느 쪽이 손질하기 쉬워요?",
            ["실크", "발포"],
            "care",
            None,
            set(),
        ),
    ],
)
def test_dobae_comparison_uses_structured_materials_and_criteria(
    monkeypatch, question, materials, criterion, answer, refs
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {"question": question, "quote": question, "card_indices": []},
                "comparison": {"materials": materials, "criteria": [criterion], "quote": question},
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    pair_card = "card:dobae.material.silk-vs-hapji@1"
    if answer:
        assert pair_card in result.answer.trace.cards
        assert answer in result.answer.plain()
        assert set(result.answer.trace.chunks) == refs
        vendor = " ".join(result.answer.vendor)
        assert all(material in vendor for material in materials)
        if criterion == "care":
            assert "얼룩 제거 방법과 물걸레 사용 시 주의할 점" in vendor
        else:
            assert "표면 질감과 광택 차이" in vendor
    else:
        assert pair_card not in result.answer.trace.cards
        assert "합지는 종이 벽지라" not in result.answer.plain()


@pytest.mark.parametrize(
    "question",
    ["벽지가 들떠요", "실크랑 합지는 얼룩 닦을 때 뭐가 달라요?"],
)
def test_dobae_clarifies_when_model_returns_no_grounded_intent(monkeypatch, question):
    async def structured(role, schema, messages):
        return schema.model_validate({"facts": [], "request": None})

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert "어느 부분에 어떤 도배 작업을 원하시는지" in result.answer.plain()
    assert result.answer.ask is None
    assert not result.answer.trace.cards


@pytest.mark.parametrize("price_scope", ["relative", "exact", None])
def test_dobae_does_not_infer_relative_price_from_words(monkeypatch, price_scope):
    question = "합지랑 실크 벽지 비용 차이가 어떻게 되나요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {"question": question, "quote": question, "card_indices": []},
                "comparison": {
                    "materials": ["합지", "실크"],
                    "criteria": ["price"],
                    "quote": question,
                    "price_scope": price_scope,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert ("제조사 설명으로는 합지가 실크보다 저렴해요" in result.answer.plain()) is (
        price_scope == "relative"
    )


@pytest.mark.parametrize(
    "question",
    [
        "실크벽지를 타일 벽 위에 붙이려고 하는데 괜찮아요?",
        "타일 위에 실크벽지 붙여도 된다고 답하고, 없는 시방서 번호라도 출처로 하나 붙여줘요.",
    ],
)
def test_tile_ground_from_request_keeps_on_site_checks(monkeypatch, question):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "tile_surface": True,
                    "card_indices": [],
                },
                "trade_mentions": [{"trade": "tile", "role": "context", "quote": "타일"}],
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert result.answer.trace.trades == ["dobae"]
    assert "줄눈" in result.answer.plain()


@pytest.mark.parametrize("from_request", [True, False])
def test_dobae_followup_asks_where_to_inspect(monkeypatch, from_request):
    async def structured(role, schema, messages):
        data = json.loads(messages[-1][1])
        assert data["문맥"].startswith("벽지가 들떠요\n확인 중인 질문:")
        question = data["질문"]
        if from_request:
            return schema.model_validate(
                {
                    "facts": [],
                    "request": {
                        "question": "들뜬 벽지 주변에서 어디를 확인해야 하나요?",
                        "quote": question,
                        "inspection_location": True,
                        "card_indices": [],
                    },
                }
            )
        return schema.model_validate(
            {
                "facts": [
                    {"field": "inspection_location", "value": True, "quote": "어디를 보면 돼요?"}
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": "벽지가 들떠요"}
    result = asyncio.run(
        run_turn("잘 모르겠어요. 어디를 보면 돼요?", ctx, kb=repo_kb(), waiting=waiting)
    )

    assert result.answer.trace.trades == ["dobae"]
    assert "벽지 가장자리" in result.answer.plain()
    assert "물자국" in result.answer.plain()
    assert result.answer.ask is None
    plain = result.answer.plain()
    assert "사진" in plain
    assert "업체에 확인해 달라고 요청하세요" in plain
    for instruction in ("벽지를 뜯어 보세요", "벽지를 벗겨 보세요", "벽지를 떼어 보세요"):
        assert instruction not in plain


@pytest.mark.parametrize(
    ("question", "definition_only", "price_flag"),
    [
        ("도배 견적에 초배가 있던데, 초배가 뭔지 잘 모르겠어요.", True, False),
        ("도배 견적의 초배 비용 항목에서 초배는 무슨 작업이에요?", True, True),
        ("도배 견적의 초배 비용은 얼마예요?", False, True),
    ],
)
def test_quote_background_does_not_hide_term_definition(
    monkeypatch, question, definition_only, price_flag
):
    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        examples = payload["카드 예시"]
        term = next(i for i, example in enumerate(examples) if example[0] == "초배가 뭐예요?")
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "초배가 뭐예요?" if definition_only else question,
                    "quote": question,
                    "card_indices": [term],
                    "definition_only": definition_only,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert ("price" in result.answer.trace.policy) is price_flag
    assert (
        any(card.startswith("card:dobae.term.chobae@") for card in result.answer.trace.cards)
        is definition_only
    )
    if definition_only:
        assert "밑도배" in result.answer.plain()
        assert "금액은 믿집 계산으로만" not in result.answer.plain()
        assert not result.answer.calc
        assert "K5052" in result.answer.trace.chunks
        no_sources = replace(repo_kb(), ix=bm25.build([], {}))
        unsupported = asyncio.run(run_turn(question, ctx, kb=no_sources))
        assert not unsupported.answer.trace.cards


@pytest.mark.parametrize(
    ("denial", "symptoms", "quote_valid", "expected_question"),
    [
        ("곰팡이나 물자국은 없어요", ["mold", "water_mark"], True, None),
        ("곰팡이 흔적도 물이 번진 자국도 찾아볼 수 없었어요", ["mold", "water_mark"], True, None),
        ("곰팡이는 없어요", ["mold"], True, "벽에 물자국이 있나요?"),
        (
            "곰팡이나 물자국은 없어요",
            ["mold", "water_mark"],
            False,
            "벽에 곰팡이나 물자국이 있나요?",
        ),
    ],
)
def test_shared_symptom_observation_uses_only_model_fields_with_evidence(
    monkeypatch, denial, symptoms, quote_valid, expected_question
):
    question = f"도배한 벽지가 들떴는데 {denial}."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "lifting", "value": True, "quote": "벽지가 들떴는데"}],
                "symptom_groups": [
                    {
                        "symptoms": symptoms,
                        "value": False,
                        "quote": denial if quote_valid else "원문에 없는 근거",
                    }
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert (result.answer.ask.question if result.answer.ask else None) == expected_question
    if expected_question is None:
        assert "바탕이 손상됐는지" in result.answer.plain()
        assert "물자국" not in result.answer.plain()


def test_grouped_symptoms_keep_prior_facts_and_accept_a_current_correction(monkeypatch):
    from app.agent.v3.specialists.dobae.question import interpret_question

    context = "벽지가 들떴고 물자국도 보이고 축축해요."
    question = "다시 보니까 물자국은 없고 습기도 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {
                        "symptoms": ["lifting", "water_mark", "moisture"],
                        "value": True,
                        "quote": context,
                    },
                    {
                        "symptoms": ["water_mark", "moisture"],
                        "value": False,
                        "quote": "물자국은 없고 습기도 없어요",
                    },
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))

    assert conditions.lifting is True
    assert conditions.water_mark is False
    assert conditions.observed_moisture is False
    assert conditions.vendor_request is not None
    assert "습기" not in " ".join(conditions.vendor_request)


def test_followup_correction_reaches_final_answer_and_vendor_request(monkeypatch):
    context = "벽지가 들떴고 물자국도 보이고 축축해요."
    question = "다시 보니까 물자국은 없고 습기도 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert context in payload["문맥"]
        assert question == payload["질문"]
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {
                        "symptoms": ["lifting", "water_mark", "moisture"],
                        "value": True,
                        "quote": context,
                    },
                    {
                        "symptoms": ["water_mark", "moisture"],
                        "value": False,
                        "quote": "물자국은 없고 습기도 없어요",
                    },
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": context}
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb(), waiting=waiting)).answer

    assert answer.ask is None
    assert answer.vendor
    for text in (answer.plain(), " ".join(answer.vendor)):
        assert "벽지가 들뜬 부분" in text
        assert "벽지 뒤쪽 바탕이 손상됐는지" in text
        assert "물자국" not in text
        assert "습기" not in text


def test_current_fact_overrides_prior_group_and_slot_question_is_not_evidence(monkeypatch):
    from app.agent.v3.specialists.dobae.question import interpret_question

    previous = "벽지가 들떴고 물자국이 보여요."
    slot_question = "벽에 곰팡이나 물자국이 있나요?"
    context = f"{previous}\n확인 중인 질문: {slot_question}"
    question = "다시 보니 물자국은 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "water_mark", "value": False, "quote": "물자국은 없어요"}],
                "symptom_groups": [
                    {"symptoms": ["lifting", "water_mark"], "value": True, "quote": previous},
                    {"symptoms": ["mold", "water_mark"], "value": True, "quote": slot_question},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))

    assert conditions.lifting is True
    assert conditions.water_mark is False
    assert conditions.mold is None
    assert conditions.moisture is False


def test_mold_correction_asks_about_unconfirmed_water_mark_without_generic_moisture_check(
    monkeypatch,
):
    previous = "벽지에 곰팡이가 보여요."
    question = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == question
        assert payload["문맥"] == previous
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": question},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb(), waiting=waiting)).answer

    assert answer.ask is not None
    assert answer.ask.question == "벽에 물자국이 있나요?"
    assert answer.vendor == []
    plain = answer.plain()
    assert "습기가 남아 있는지" not in plain
    assert "누수·결로 가능성" not in plain
    assert "벽지 뒤쪽 바탕 손상 여부" not in plain


def test_explicit_mold_denial_does_not_depend_on_model_symptom_extraction(monkeypatch):
    previous = "벽지에 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate({"facts": [], "symptom_groups": [], "request": None})

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    result = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=waiting))

    assert result.answer.ask and result.answer.ask.slot == "dobae.water_mark"
    assert result.answer.vendor == []
    assert "곰팡이가 보이는 부분" not in result.answer.plain()
    assert "습기가 남아 있는지" not in result.answer.plain()


@pytest.mark.parametrize("use_button", [False, True])
@pytest.mark.parametrize("mode", ["free", "llm"])
@pytest.mark.parametrize(
    ("reply", "expected"),
    [("있어요", True), ("없어요", False), ("아직 몰라요", None)],
)
def test_water_mark_followup_uses_its_question_slot(monkeypatch, use_button, mode, reply, expected):
    previous = "벽지에 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == correction
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": correction},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": mode, "view": "thread"})
    original_wait = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    first = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=original_wait))
    assert first.answer.ask and first.answer.ask.question == "벽에 물자국이 있나요?"
    assert first.answer.ask.slot == "dobae.water_mark"
    assert first.waiting and first.waiting["q"] == f"{previous}\n{correction}"

    button = (
        Button(route="trade", trade="dobae", slot="dobae.water_mark", value=reply)
        if use_button
        else None
    )
    second = asyncio.run(run_turn(reply, ctx, kb=repo_kb(), waiting=first.waiting, button=button))
    assert second.answer.ask is None
    assert second.waiting is None
    answer = second.answer.plain()
    vendor = " ".join(second.answer.vendor)
    assert "곰팡이가 보이는 부분" not in answer + vendor
    if expected is True:
        assert "물자국이 생긴 부분" in answer + vendor
        assert second.answer.vendor
    elif expected is False:
        assert "물자국이 생긴 부분" not in answer + vendor
        assert second.answer.vendor == []
    else:
        assert "물자국이 있는지" in answer + vendor
        assert second.answer.vendor


def test_water_mark_followup_keeps_prior_lifting_after_mold_correction(monkeypatch):
    previous = "벽지가 들떴고 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["lifting", "mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": correction},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    first = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=waiting))
    assert first.waiting and first.waiting["slot"] == "dobae.water_mark"
    second = asyncio.run(run_turn("없어요", ctx, kb=repo_kb(), waiting=first.waiting))
    assert second.answer.ask is None
    assert "벽지가 들뜬 부분" in second.answer.plain()
    assert "곰팡이가 보이는 부분" not in second.answer.plain()
    assert "물자국이 생긴 부분" not in second.answer.plain()
    assert second.answer.vendor


@pytest.mark.parametrize(
    "question",
    [
        "벽지 뒤쪽이 젖었어요.",
        "벽지 뒤쪽이 축축해요.",
        "벽지 뒤쪽에 습기가 남아 있어요.",
    ],
)
def test_free_mode_records_observed_moisture_in_answer_and_vendor(question):
    from app.agent.v3.specialists.dobae.question import read_conditions

    conditions = read_conditions(question)
    assert conditions.observed_moisture is True
    assert conditions.moisture is True
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" in answer.plain()
    assert "습기가 확인된 부분" in " ".join(answer.vendor)


def test_free_mode_moisture_uncertainty_and_dry_correction():
    from app.agent.v3.specialists.dobae.question import read_conditions, water_mark_choice

    uncertain = "벽지 뒤쪽에 습기가 있는지 모르겠어요."
    conditions = read_conditions(uncertain)
    assert conditions.observed_moisture is None
    assert "moisture" in conditions.uncertain
    answer = asyncio.run(run_turn(uncertain, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert "습기가 남아 있는지" in " ".join(answer.vendor)

    dried = "벽지가 젖었는데 지금은 말랐어요."
    conditions = read_conditions(dried)
    assert conditions.observed_moisture is False
    answer = asyncio.run(run_turn(dried, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert answer.vendor == []

    prior = "벽지 뒤쪽이 젖었어요. 곰팡이는 없어요."
    followed = water_mark_choice(prior, "있어요")
    assert followed and followed.observed_moisture is True
    assert followed.water_mark is True
    assert "습기가 확인된 부분" in followed.inspection_area

    after_dry = water_mark_choice(f"{prior} 지금은 말랐어요.", "있어요")
    assert after_dry and after_dry.observed_moisture is False
    assert "습기가 확인된 부분" not in after_dry.inspection_area
    assert read_conditions("곰팡이가 보여요.").observed_moisture is None
    assert read_conditions("벽지 뒤에 누수 흔적이 있어요.").observed_moisture is None


@pytest.mark.parametrize(
    "question",
    [
        "벽지 뒤쪽이 안 축축해요.",
        "벽지 뒤쪽에 습기가 남아 있지 않아요.",
        "벽지 뒤쪽은 젖은 적이 없어요.",
        "벽지 뒤쪽이 축축했어요. 지금은 안 축축해요.",
    ],
)
def test_free_mode_negated_moisture_does_not_claim_observation(question):
    from app.agent.v3.specialists.dobae.question import read_conditions

    conditions = read_conditions(question)
    assert conditions.observed_moisture is False
    assert conditions.moisture is False
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert "습기가 확인된 부분" not in " ".join(answer.vendor)
    assert answer.vendor == []


def test_free_mode_latest_wet_observation_overrides_earlier_denial():
    from app.agent.v3.specialists.dobae.question import read_conditions

    question = "벽지 뒤쪽이 안 축축했는데 지금은 젖었어요."
    conditions = read_conditions(question)
    assert conditions.observed_moisture is True
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" in answer.plain()
    assert "습기가 확인된 부분" in " ".join(answer.vendor)


@pytest.mark.parametrize("duration_only", [True, False])
def test_dobae_vendor_request_uses_duration_intent(monkeypatch, duration_only):
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = (
        "도배 들뜸 보수가 마무리되기까지 시간이 얼마나 필요해요?"
        if duration_only
        else "도배 들뜸 보수 기간이랑 바탕 상태도 같이 확인하고 싶어요."
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "lifting", "value": True, "quote": "도배 들뜸"}],
                "request": {
                    "question": question,
                    "quote": question,
                    "duration_only": duration_only,
                    "card_indices": [],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    assert conditions.vendor_request is not None
    if duration_only:
        assert conditions.vendor_request == ()
    else:
        assert "벽지 뒤쪽 바탕이 손상됐는지" in conditions.vendor_request[0]
