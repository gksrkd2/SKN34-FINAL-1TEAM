"""바닥 상담의 기본 설정.

- 깊이는 'knowledge'예요. 계산 엔진에 바닥 항목이 생기면 'deep' · calc=True로 올려요.
- 되묻기 칸은 고객이 단추로 고른 값만 쓰고 에이전트는 저장하지 않아요(바닥 되묻기 도구가 물어요).
- 정해 둔 글(주의 · 칸 질문 · 단추)에는 금액 · 기간 숫자를 쓰지 않아요. 장판 두께 이름은 견적서처럼 T로 써요.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.trades import Slot, TradeSpec

# 무늬 이름(헤링본) · 'PVC 시트'는 벽 타일 · 시트지(필름)에도 써서 넣지 않아요. 헤링본 마루 · PVC 장판은 '마루' · '장판'으로 잡혀요
WORDS = (
    r"바닥재|강마루|강화마루|원목마루|합판마루|온돌마루|마루|장판|모노륨|데코타일|"
    r"(?:PVC|비닐)\s*타일|LVT|셀프\s*레벨링|폴리싱|층간소음|바닥(?!\s*타일)"
)


def build(spec_type: type[TradeSpec], slot_type: type[Slot]) -> TradeSpec:
    return spec_type(
        "floor",
        "바닥",
        "knowledge",
        WORDS,
        ("바닥재",),
        8,
        cautions=("바닥재는 도배가 끝난 뒤에 깔아요.",),
        survey=(
            "바닥 수평 · 들뜸",
            "기존 바닥 종류 · 습기",
            "문턱 · 걸레받이 높이",
            "난방 배관 위치",
        ),
        prep=("바닥에 둔 짐 옮기기", "살면서 공사하면 방을 나눠 비우기"),
        slots=(
            slot_type(
                "floor.kind",
                "바닥은 무엇으로 깔까요?",
                ("마루", "장판", "데코타일", "아직 몰라요"),
            ),
            slot_type(
                "floor.maru_type",
                "마루는 어떤 종류로 보세요?",
                ("강마루", "강화마루", "원목마루", "아직 몰라요"),
            ),
            slot_type(
                "floor.sheet_thick",
                "장판은 어느 두께로 볼까요?",
                ("얇은 편(2.2T)", "보통(3T 안팎)", "두꺼운 쿠션(4.5~5T)", "아직 몰라요"),
            ),
            slot_type(
                "floor.existing",
                "지금 바닥에는 무엇이 깔려 있어요?",
                ("장판", "강마루", "강화마루", "타일", "잘 몰라요"),
            ),
            slot_type(
                "floor.remove",
                "기존 바닥은 걷어내고 새로 까세요?",
                ("걷어내요", "기존 바닥 위에 깔아요", "아직 몰라요"),
            ),
            slot_type(
                "floor.baseboard",
                "걸레받이도 새로 하세요?",
                ("새로 해요", "그대로 둬요", "아직 몰라요"),
            ),
            slot_type(
                "floor.threshold",
                "방 문턱은 없애실 건가요?",
                ("없애요", "그대로 둬요", "아직 몰라요"),
            ),
        ),
        check_where="실측 때 바닥 업체",
    )
