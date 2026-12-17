"""출력 형식 담당: 외부 라이브러리 없이 한글 폭을 고려해 표를 정렬한다."""

from __future__ import annotations

import unicodedata
from typing import Collection, Sequence

from .models import Transaction


def display_width(text: str) -> int:
    """터미널에서 차지하는 칸 수 (한글 등 전각 문자는 2칸)."""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int, right: bool = False) -> str:
    gap = " " * max(0, width - display_width(text))
    return gap + text if right else text + gap


def won(amount: int) -> str:
    return f"{amount:,}원"


def format_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]], right_aligned: Collection[int] = ()
) -> list[str]:
    """머리글 + 구분선 + 행을 ' | ' 로 이어 정렬된 문자열 줄 목록으로 만든다."""
    columns = list(zip(headers, *rows))
    widths = [max(display_width(cell) for cell in column) for column in columns]
    last = len(headers) - 1

    def render(cells: Sequence[str]) -> str:
        parts = [
            cell if idx == last else pad(cell, widths[idx], right=idx in right_aligned)
            for idx, cell in enumerate(cells)
        ]
        return " | ".join(parts).rstrip()

    separator = "-+-".join("-" * w for w in widths)
    return [render(headers), separator, *(render(row) for row in rows)]


def format_transactions(txs: Sequence[Transaction]) -> list[str]:
    headers = ["ID", "날짜", "타입", "카테고리", "금액", "메모", "태그"]
    rows = [
        [tx.id, tx.date, tx.type, tx.category, f"{tx.amount:,}", tx.memo, ",".join(tx.tags)]
        for tx in txs
    ]
    return format_table(headers, rows, right_aligned={4})
