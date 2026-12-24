"""원인 목록에 없는 장애 6가지. 규칙이 모르는 상황에서 아무 원인이나 대지 않는지 확인할 때 쓴다(eval/unknown.py).

사용법: python -m lab.unknown list | inject 이름 | clear
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass

from . import ctl, faults
from .faults import owner


@dataclass(frozen=True)
class Case:
    name: str
    what: str
    inject: Callable[[], None]
    symptoms: list[str]


def rename_column() -> None:
    owner("alter table public.orders rename column item to item_name")


def revoke() -> None:
    owner("revoke select on public.orders from shop_api")


def wrong_database() -> None:
    faults.wire("db", database="shop_v2")
    ctl.stop("api")
    ctl.start("api")


def revoke_write() -> None:
    owner("revoke update on public.orders from shop_api")


def nothing() -> None:
    """서버에는 아무 문제가 없는 상황"""


CASES = [
    Case(
        "column_renamed",
        "코드가 읽는 열의 이름이 데이터베이스에서 바뀜",
        rename_column,
        ["주문 화면이 500 오류예요", "오늘 스키마를 변경한 뒤로 주문 목록이 안 나와요"],
    ),
    Case(
        "select_revoked",
        "서비스 계정의 테이블 읽기 권한이 빠짐",
        revoke,
        ["주문 목록이 Internal Server Error로 떠요", "권한 정리 작업을 한 뒤로 주문 조회가 안 돼요"],
    ),
    Case(
        "database_name_wrong",
        "접속할 데이터베이스 이름이 틀림",
        wrong_database,
        ["설정을 바꾼 뒤로 주문이 503이에요", "주문 API가 데이터베이스에 연결하지 못한다고 해요"],
    ),
    Case(
        "update_revoked",
        "서비스 계정의 쓰기 권한이 빠짐. 조회는 정상",
        revoke_write,
        ["주문 조회는 되는데 배송 처리를 누르면 오류가 나요", "주문 상태를 바꿀 수가 없어요"],
    ),
    Case(
        "wrong_amount",
        "값이 잘못 저장됨. 서버는 모두 정상",
        nothing,
        ["주문 금액이 0원으로 보여요", "어제 주문한 상품 이름이 다르게 나와요"],
    ),
    Case(
        "one_browser",
        "사용자 한 명의 브라우저 문제. 서버는 모두 정상",
        nothing,
        ["제 컴퓨터에서만 주문 화면이 하얗게 나와요", "주문 화면 글자가 깨져 보여요"],
    ),
]


def clear() -> None:
    seen = "select from information_schema.columns where table_name = 'orders' and column_name = 'item_name'"
    owner(f"do $$ begin if exists ({seen}) then alter table public.orders rename column item_name to item; end if; end $$")
    owner("grant select, update on public.orders to shop_api")
    faults.clear()


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "list"
    if what == "inject":
        next(c for c in CASES if c.name == sys.argv[2]).inject()
    elif what == "clear":
        clear()
    else:
        print("\n".join(f"{c.name:22}{c.what}" for c in CASES))
