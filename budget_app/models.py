"""데이터 모델과 입력 검증.

parse_* 함수는 '문자열 -> 검증된 값'으로 바꾸며, 이미 검증된 값을 다시 넣어도 같은 값을 돌려준다.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date as _date
from typing import Any, Iterable, Optional

from .errors import ValidationError

TYPE_INCOME = "income"
TYPE_EXPENSE = "expense"
VALID_TYPES: tuple[str, ...] = (TYPE_INCOME, TYPE_EXPENSE)

_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MONTH_RE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
_ID_RE = re.compile(r"(?:TX-)?([0-9]{1,9})", re.IGNORECASE)
_INT_RE = re.compile(r"-?[0-9]+")

MAX_CATEGORY_LENGTH = 30


# --------------------------------------------------------------------------- #
# 검증 함수
# --------------------------------------------------------------------------- #
def parse_date(text: str) -> str:
    """'YYYY-MM-DD' 형식의 실제 존재하는 날짜만 허용한다."""
    value = str(text).strip()
    if not _DATE_RE.fullmatch(value):
        raise ValidationError("날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).", hint="예: 2024-01-15")
    try:
        _date.fromisoformat(value)
    except ValueError:
        raise ValidationError(
            "날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).", hint="실제 있는 날짜인지 확인하세요. 예: 2024-01-15"
        ) from None
    return value


def parse_month(text: str) -> str:
    """'YYYY-MM' 형식의 월만 허용한다."""
    value = str(text).strip()
    if not _MONTH_RE.fullmatch(value):
        raise ValidationError("월 형식이 올바르지 않습니다 (YYYY-MM).", hint="예: 2024-01")
    return value


def parse_type(text: str) -> str:
    value = str(text).strip().lower()
    if value not in VALID_TYPES:
        raise ValidationError(
            f"허용되지 않는 타입입니다: {text!r}", hint="income(수입) 또는 expense(지출) 중 하나를 입력하세요."
        )
    return value


def parse_amount(value: str | int) -> int:
    """0보다 큰 정수만 허용한다. '15,000'처럼 쉼표가 있어도 받아 준다."""
    if isinstance(value, bool):
        raise ValidationError("금액은 숫자여야 합니다.", hint="예: 15000")
    if isinstance(value, int):
        number = value
    else:
        cleaned = str(value).strip().replace(",", "")
        if not _INT_RE.fullmatch(cleaned):
            raise ValidationError("금액은 정수여야 합니다.", hint="예: 15000 (소수점·문자는 입력할 수 없어요)")
        number = int(cleaned)
    if number <= 0:
        raise ValidationError("금액은 0보다 커야 합니다.", hint="예: 15000")
    return number


def parse_category_name(text: str) -> str:
    value = str(text).strip().lower()
    if not value:
        raise ValidationError("카테고리 이름이 비어 있습니다.", hint="예: food")
    if len(value) > MAX_CATEGORY_LENGTH:
        raise ValidationError(
            f"카테고리 이름이 너무 깁니다 ({MAX_CATEGORY_LENGTH}자 이하).", hint="더 짧은 이름을 사용하세요."
        )
    return value


def parse_tags(value: Optional[str | Iterable[str]]) -> list[str]:
    """쉼표로 구분된 문자열(또는 리스트)을 중복 없는 태그 리스트로 바꾼다."""
    if value is None:
        return []
    items = value.split(",") if isinstance(value, str) else list(value)
    tags: list[str] = []
    for item in items:
        tag = str(item).strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def format_tx_id(seq: int) -> str:
    return f"TX-{seq:06d}"


def parse_tx_id(text: str) -> str:
    """'TX-000012', 'tx-12', '12' 모두 'TX-000012'로 맞춘다."""
    match = _ID_RE.fullmatch(str(text).strip())
    if not match:
        raise ValidationError(f"id 형식이 올바르지 않습니다: {text!r}", hint="예: TX-000012 (list 명령으로 확인)")
    return format_tx_id(int(match.group(1)))


def positive_int(text: str) -> int:
    """-limit, -top 같은 개수 옵션용."""
    try:
        number = int(str(text).strip())
    except ValueError:
        raise ValidationError(f"숫자가 필요합니다: {text!r}", hint="1 이상의 정수를 입력하세요. 예: 5") from None
    if number < 1:
        raise ValidationError("1 이상의 정수를 입력하세요.", hint="예: 5")
    return number


# --------------------------------------------------------------------------- #
# 데이터 구조
# --------------------------------------------------------------------------- #
@dataclass
class Transaction:
    """거래 1건. id는 'TX-000001' 형식의 문자열."""

    id: str
    type: str
    date: str
    amount: int
    category: str
    memo: str = ""
    tags: list[str] = field(default_factory=list)

    @property
    def seq(self) -> int:
        return int(self.id.split("-")[1])

    def sort_key(self) -> tuple[str, int]:
        """최신순 정렬 기준: 날짜가 늦을수록, 같은 날이면 나중에 등록한 것이 최신."""
        return (self.date, self.seq)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Transaction":
        try:
            return cls(
                id=parse_tx_id(data["id"]),
                type=parse_type(data["type"]),
                date=parse_date(data["date"]),
                amount=parse_amount(data["amount"]),
                category=parse_category_name(data["category"]),
                memo=str(data.get("memo", "")),
                tags=parse_tags(data.get("tags")),
            )
        except KeyError as exc:
            raise ValidationError(f"거래 데이터에 필수 항목이 없습니다: {exc.args[0]}") from None


@dataclass(frozen=True)
class Budget:
    month: str
    amount: int


@dataclass
class SearchFilter:
    """검색 조건. None인 항목은 조건에서 제외된다."""

    date_from: Optional[str] = None
    date_to: Optional[str] = None
    category: Optional[str] = None
    type: Optional[str] = None
    keyword: Optional[str] = None
    tag: Optional[str] = None

    def matches(self, tx: Transaction) -> bool:
        if self.date_from and tx.date < self.date_from:
            return False
        if self.date_to and tx.date > self.date_to:
            return False
        if self.category and tx.category != self.category:
            return False
        if self.type and tx.type != self.type:
            return False
        if self.keyword and self.keyword.lower() not in tx.memo.lower():
            return False
        if self.tag and self.tag.lower() not in {t.lower() for t in tx.tags}:
            return False
        return True


@dataclass
class MonthlySummary:
    month: str
    record_count: int
    total_income: int
    total_expense: int
    top_expenses: list[tuple[str, int]]
    budget: Optional[int] = None

    @property
    def balance(self) -> int:
        return self.total_income - self.total_expense

    @property
    def has_data(self) -> bool:
        return self.record_count > 0

    @property
    def usage_percent(self) -> Optional[float]:
        if not self.budget:
            return None
        return round(self.total_expense / self.budget * 100, 1)

    @property
    def over_amount(self) -> int:
        """예산을 넘긴 금액(넘기지 않았으면 0)."""
        if self.budget is None:
            return 0
        return max(0, self.total_expense - self.budget)
