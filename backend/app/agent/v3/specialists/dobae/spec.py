"""도배 상담의 기본 설정."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.trades import Slot, TradeSpec


# '타일 위에 벽지'에서 타일은 작업 대상이다. 타일 공정과 같은 위치에서 도배를 먼저 잡는다.
_TILE_WALLPAPER = (
    r"(?=타일(?:을 붙인|로 마감한)?\s*(?:벽(?:면)?|바탕(?:면)?|위)"
    r"(?:\s*위)?(?:에(?:도)?)?\s*(?:바로\s*)?(?:(?:새|실크|합지)\s*)?(?:벽지|도배))타일"
)


def build(spec_type: type[TradeSpec], slot_type: type[Slot]) -> TradeSpec:
    return spec_type(
        "dobae",
        "도배",
        "deep",
        rf"{_TILE_WALLPAPER}|도배|벽지|초배|정배|합지|실크|도배풀|풀자국|퍼티|빠데|광폭|소폭|띠벽지|덧방\s*도배",
        ("도배",),
        7,
        cautions=(
            "천장 평탄화 · 몰딩 같은 목공이 끝난 뒤에 도배해요.",
            "곰팡이 · 습기가 있는 벽은 벽지보다 바탕부터 손봐요.",
        ),
        survey=("벽 · 천장 면적", "기존 벽지 상태(들뜸 · 곰팡이 · 결로)"),
        prep=("벽 앞 가구 옮기기", "벽에 건 액자 · 선반 떼기"),
        slots=(
            slot_type(
                "dobae.comparison",
                "어떤 점이 중요하세요?",
                (
                    "관리하기 쉬워요",
                    "가격이 중요해요",
                    "질감이 중요해요",
                    "내구성이 중요해요",
                    "아직 모르겠어요",
                ),
                interpret_followup=True,
            ),
            slot_type(
                "dobae.surface",
                "들뜬 곳이 벽 마감인가요, 가구 표면인가요? 어떤 재질인지도 알려 주세요.",
                ("벽지예요", "가구 표면 필름이에요", "아직 몰라요"),
                interpret_followup=True,
                followup_routes=(("가구 표면 필름이에요", "film"),),
                followup_guidance="가구 표면 필름이 들뜬 위치와 상태를 사진으로 남겨 필름 업체에 보여 주세요. 실측 때 보수 또는 교체 범위를 확인해 주세요.",
            ),
            slot_type(
                "dobae.problem_area",
                "문제가 있는 곳이나 손보고 싶은 범위가 벽과 천장 중 어디인가요?",
                ("벽이에요", "천장이에요", "벽과 천장이에요", "아직 몰라요"),
                interpret_followup=True,
            ),
            slot_type(
                "dobae.grade",
                "오래 사실 집인가요, 세 놓을 집인가요?",
                ("오래 살 집", "세 놓을 집", "아직 몰라요"),
                fact="grade",
            ),
            slot_type(
                "dobae.ceiling",
                "천장도 같이 도배하실 건가요?",
                ("천장도 해요", "벽만 해요", "아직 몰라요"),
            ),
            slot_type(
                "dobae.living",
                "공사하는 동안 그 집에 사세요?",
                ("살면서 해요", "빈 집이에요", "아직 몰라요"),
                fact="living",
            ),
            slot_type(
                "dobae.mold",
                "벽에 곰팡이나 물자국이 있나요?",
                ("있어요", "없어요", "아직 몰라요"),
                interpret_followup=True,
            ),
            slot_type(
                "dobae.water_mark", "벽에 물자국이 있나요?", ("있어요", "없어요", "아직 몰라요")
            ),
            slot_type(
                "dobae.area_basis",
                "넣으신 면적이 공급면적인가요, 전용면적인가요?",
                ("공급면적이에요", "전용면적이에요", "아직 몰라요"),
                fact="area_basis",
            ),
        ),
        calc=True,
        route_priority=1,
    )
