"""기존 목공 TradeSpec를 specialist 폴더에 명시적으로 등록한다."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.trades import Slot, TradeSpec


def build(spec_type: type[TradeSpec], slot_type: type[Slot]) -> TradeSpec:
    return spec_type(
        "mokgong",
        "목공",
        "deep",
        r"목공|목수|목재|몰딩|걸레받이|굽도리|문틀|문선|(?<!사전)(?<!실측 )방문(?!판매)|문짝|경첩|석고|"
        r"도어(?!락|록)|다루끼|각재|가벽|칸막이|천장틀|평탄화|단내림|커튼박스|단열|웨인스코팅|템바보드|분리대",
        ("목공",),
        4,
        cautions=("목공을 도배 · 필름보다 먼저 끝내요.",),
        survey=("몰딩 · 걸레받이 길이", "방문 개수 · 크기", "천장 · 벽 상태"),
        prep=("바꿀 방문 고르기",),
        slots=(
            slot_type(
                "mokgong.molding",
                "몰딩도 바꾸실 건가요?",
                ("바꿔요", "그대로 둬요", "아직 몰라요"),
            ),
            slot_type(
                "mokgong.molding_scope",
                "이번 공사는 어디까지 하세요?",
                ("벽 · 천장까지 새로", "도배만 새로", "몰딩 색만 바꾸기"),
            ),
            slot_type(
                "mokgong.doors",
                "방문은 문짝만 바꾸세요, 문틀까지 바꾸세요?",
                ("문짝만", "문틀까지", "아직 몰라요"),
            ),
            slot_type(
                "mokgong.ceiling",
                "천장을 평평하게 잡는 공사도 생각하세요?",
                ("네", "아니요", "아직 몰라요"),
            ),
        ),
        calc=True,
    )
