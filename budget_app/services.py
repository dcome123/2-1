"""서비스 계층: 업무 규칙. 화면(input/print)을 모르고, 저장소만 사용한다."""

from __future__ import annotations

import csv
import heapq
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterator, Optional

from .decorators import timed
from .errors import NotFoundError, StorageError, UsageError, ValidationError
from .models import (
    Budget,
    MonthlySummary,
    SearchFilter,
    Transaction,
    format_tx_id,
    parse_amount,
    parse_category_name,
    parse_date,
    parse_month,
    parse_tags,
    parse_tx_id,
    parse_type,
)
from .storage import BudgetStore, CategoryStore, TransactionRepository

CSV_REQUIRED = ("date", "type", "category", "amount")
CSV_COLUMNS = ("date", "type", "category", "amount", "memo", "tags")
MAX_SHOWN_IMPORT_ERRORS = 5


# --------------------------------------------------------------------------- #
# 검색 조건 만들기
# --------------------------------------------------------------------------- #
def build_filter(
    *,
    month: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    category: Optional[str] = None,
    type: Optional[str] = None,
    keyword: Optional[str] = None,
    tag: Optional[str] = None,
) -> SearchFilter:
    """옵션 값들을 검증해 SearchFilter 로 합친다. -month 와 -from/-to 가 함께 오면 겹치는 구간만 쓴다."""
    start = parse_date(date_from) if date_from else None
    end = parse_date(date_to) if date_to else None
    if month:
        month = parse_month(month)
        start = max(start, f"{month}-01") if start else f"{month}-01"
        end = min(end, f"{month}-31") if end else f"{month}-31"
    if start and end and start > end:
        raise ValidationError("시작일이 종료일보다 늦습니다.", hint="-from 은 -to 보다 같거나 빨라야 합니다.")
    return SearchFilter(
        date_from=start,
        date_to=end,
        category=parse_category_name(category) if category else None,
        type=parse_type(type) if type else None,
        keyword=keyword.strip() if keyword and keyword.strip() else None,
        tag=tag.strip() if tag and tag.strip() else None,
    )


# --------------------------------------------------------------------------- #
# 거래
# --------------------------------------------------------------------------- #
class TransactionService:
    def __init__(self, repo: TransactionRepository, categories: CategoryStore) -> None:
        self._repo = repo
        self._categories = categories

    def require_category(self, name: str) -> str:
        """등록된 카테고리인지 확인하고 정규화된 이름을 돌려준다."""
        normalized = parse_category_name(name)
        names = self._categories.names()
        if normalized not in names:
            raise ValidationError(
                f"등록되지 않은 카테고리입니다: {normalized}",
                hint=f"사용 가능: {', '.join(names)} / 새로 만들려면 'category add'",
            )
        return normalized

    def normalize(
        self, *, date: str, type: str, category: str, amount: str | int, memo: str = "", tags: Any = None
    ) -> dict[str, Any]:
        """입력값 한 벌을 검증해 저장 가능한 값으로 바꾼다."""
        return {
            "date": parse_date(date),
            "type": parse_type(type),
            "category": self.require_category(category),
            "amount": parse_amount(amount),
            "memo": (memo or "").strip(),
            "tags": parse_tags(tags),
        }

    def add(
        self, *, date: str, type: str, category: str, amount: str | int, memo: str = "", tags: Any = None
    ) -> Transaction:
        fields = self.normalize(date=date, type=type, category=category, amount=amount, memo=memo, tags=tags)
        tx = Transaction(id=format_tx_id(self._repo.next_seq()), **fields)
        self._repo.append(tx)
        return tx

    def iter_matching(self, flt: SearchFilter) -> Iterator[Transaction]:
        """조건에 맞는 거래를 파일에서 하나씩 걸러 내보낸다(제너레이터 파이프라인)."""
        return (tx for tx in self._repo.iter_all() if flt.matches(tx))

    def search(self, flt: SearchFilter, limit: Optional[int] = None) -> list[Transaction]:
        """최신순 결과. limit 이 있으면 heapq 로 상위 N개만 메모리에 유지한다."""
        matches = self.iter_matching(flt)
        if limit:
            return heapq.nlargest(limit, matches, key=Transaction.sort_key)
        return sorted(matches, key=Transaction.sort_key, reverse=True)

    def recent(self, limit: int) -> list[Transaction]:
        return self.search(SearchFilter(), limit=limit)

    def update(
        self,
        tx_id: str,
        *,
        date: Optional[str] = None,
        type: Optional[str] = None,
        category: Optional[str] = None,
        amount: Optional[str | int] = None,
        memo: Optional[str] = None,
        tags: Optional[str] = None,
    ) -> tuple[Transaction, Transaction]:
        tx_id = parse_tx_id(tx_id)

        def apply(old: Transaction) -> Transaction:
            return replace(
                old,
                date=parse_date(date) if date is not None else old.date,
                type=parse_type(type) if type is not None else old.type,
                category=self.require_category(category) if category is not None else old.category,
                amount=parse_amount(amount) if amount is not None else old.amount,
                memo=memo.strip() if memo is not None else old.memo,
                tags=parse_tags(tags) if tags is not None else old.tags,
            )

        return self._repo.update(tx_id, apply)

    def delete(self, tx_id: str) -> Transaction:
        return self._repo.delete(parse_tx_id(tx_id))


# --------------------------------------------------------------------------- #
# 카테고리
# --------------------------------------------------------------------------- #
class CategoryService:
    def __init__(self, store: CategoryStore, repo: TransactionRepository) -> None:
        self._store = store
        self._repo = repo

    def list(self) -> list[str]:
        return self._store.names()

    def add(self, name: str) -> str:
        normalized = parse_category_name(name)
        self._store.add(normalized)
        return normalized

    def remove(self, name: str, replace_with: Optional[str] = None) -> tuple[str, int]:
        """카테고리를 지운다. 사용 중이면 대체 카테고리가 있어야 하며, 그때 거래를 옮긴다.

        (지운 이름, 옮겨진 거래 수)를 돌려준다.
        """
        target = parse_category_name(name)
        names = self._store.names()
        if target not in names:
            raise NotFoundError(f"없는 카테고리입니다: {target}", hint="category list 로 목록을 확인하세요.")
        if len(names) == 1:
            raise ValidationError("마지막 카테고리는 지울 수 없습니다.", hint="먼저 다른 카테고리를 category add 로 추가하세요.")

        moved = 0
        if self._repo.is_category_used(target):
            if not replace_with:
                raise ValidationError(
                    f"'{target}' 카테고리를 쓰는 거래가 있어 지울 수 없습니다.",
                    hint=f"대체 카테고리를 지정하세요. 예: category remove -name {target} -replace etc",
                )
            substitute = parse_category_name(replace_with)
            if substitute == target:
                raise ValidationError("대체 카테고리가 지울 카테고리와 같습니다.", hint="다른 카테고리를 지정하세요.")
            if substitute not in names:
                raise NotFoundError(
                    f"대체 카테고리가 등록되어 있지 않습니다: {substitute}", hint=f"사용 가능: {', '.join(names)}"
                )
            moved = self._repo.replace_category(target, substitute)
        self._store.remove(target)
        return target, moved


# --------------------------------------------------------------------------- #
# 예산
# --------------------------------------------------------------------------- #
class BudgetService:
    def __init__(self, store: BudgetStore) -> None:
        self._store = store

    def set(self, month: str, amount: str | int) -> Budget:
        budget = Budget(month=parse_month(month), amount=parse_amount(amount))
        self._store.set(budget.month, budget.amount)
        return budget

    def get(self, month: str) -> Optional[int]:
        return self._store.get(parse_month(month))

    def list_all(self) -> list[Budget]:
        return sorted(self._store.iter_all(), key=lambda b: b.month)


# --------------------------------------------------------------------------- #
# 월별 요약
# --------------------------------------------------------------------------- #
class SummaryService:
    def __init__(self, repo: TransactionRepository, budgets: BudgetStore) -> None:
        self._repo = repo
        self._budgets = budgets

    @timed
    def summarize(self, month: str, top: int = 3) -> MonthlySummary:
        month = parse_month(month)
        prefix = f"{month}-"
        income = expense = count = 0
        per_category: dict[str, int] = {}
        for tx in self._repo.iter_all():  # 파일을 한 줄씩 흘려 보내며 누적
            if not tx.date.startswith(prefix):
                continue
            count += 1
            if tx.type == "income":
                income += tx.amount
            else:
                expense += tx.amount
                per_category[tx.category] = per_category.get(tx.category, 0) + tx.amount
        ranked = sorted(per_category.items(), key=lambda item: (-item[1], item[0]))[:top]
        return MonthlySummary(
            month=month,
            record_count=count,
            total_income=income,
            total_expense=expense,
            top_expenses=ranked,
            budget=self._budgets.get(month),
        )


# --------------------------------------------------------------------------- #
# CSV 가져오기 / 내보내기
# --------------------------------------------------------------------------- #
@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


class CsvService:
    """CSV 스키마: date,type,category,amount,memo,tags (UTF-8, 헤더 포함)."""

    def __init__(self, transactions: TransactionService, repo: TransactionRepository) -> None:
        self._tx = transactions
        self._repo = repo

    @timed
    def export_csv(self, out_path: Path, flt: SearchFilter) -> int:
        if not (flt.date_from or flt.date_to):
            raise UsageError(
                "내보낼 기간이 지정되지 않았습니다.", hint="-month 2024-01 또는 -from 2024-01-01 -to 2024-01-31 을 지정하세요."
            )
        rows = sorted(self._tx.iter_matching(flt), key=Transaction.sort_key)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            # utf-8-sig: 엑셀에서 한글이 깨지지 않도록 BOM 을 붙인 UTF-8
            with out_path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(CSV_COLUMNS)
                for tx in rows:
                    writer.writerow([tx.date, tx.type, tx.category, tx.amount, tx.memo, ",".join(tx.tags)])
        except OSError as exc:
            raise StorageError(
                f"CSV 파일을 저장하지 못했습니다: {exc.strerror}", hint="저장 경로와 쓰기 권한을 확인하세요."
            ) from exc
        return len(rows)

    @timed
    def import_csv(self, in_path: Path) -> ImportResult:
        if not in_path.is_file():
            raise NotFoundError(f"CSV 파일을 찾을 수 없습니다: {in_path}", hint="경로와 파일 이름을 확인하세요.")
        result = ImportResult()
        valid: list[dict[str, Any]] = []
        try:
            with in_path.open("r", encoding="utf-8-sig", newline="") as fh:
                reader = csv.DictReader(fh)
                headers = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
                missing = [col for col in CSV_REQUIRED if col not in headers]
                if missing:
                    raise ValidationError(
                        f"CSV 헤더에 필수 열이 없습니다: {', '.join(missing)}",
                        hint="첫 줄을 date,type,category,amount,memo,tags 로 맞추세요.",
                    )
                reader.fieldnames = headers
                for row_no, row in enumerate(reader, start=2):  # 1행은 헤더
                    try:
                        valid.append(
                            self._tx.normalize(
                                date=row.get("date") or "",
                                type=row.get("type") or "",
                                category=row.get("category") or "",
                                amount=row.get("amount") or "",
                                memo=row.get("memo") or "",
                                tags=row.get("tags") or "",
                            )
                        )
                    except ValidationError as exc:
                        result.skipped += 1
                        result.errors.append(f"{row_no}행: {exc.message}")
        except UnicodeDecodeError:
            raise ValidationError(
                "CSV 파일을 UTF-8 로 읽을 수 없습니다.",
                hint="엑셀에서 'CSV UTF-8(쉼표로 분리)' 형식으로 다시 저장하세요.",
            ) from None
        except OSError as exc:
            raise StorageError(f"CSV 파일을 읽지 못했습니다: {exc.strerror}", hint="파일 권한을 확인하세요.") from exc

        start = self._repo.next_seq()
        new_txs = [Transaction(id=format_tx_id(start + i), **fields) for i, fields in enumerate(valid)]
        result.imported = self._repo.append_many(new_txs)  # 검증을 모두 통과한 행만 한 번에 저장
        return result
