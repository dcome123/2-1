"""파일 저장소 계층 (JSONL).

- 읽기: 제너레이터로 한 줄씩 읽어서 전체 파일을 메모리에 올리지 않는다.
- 추가: 파일 끝에 한 줄만 덧붙이고 디스크까지 flush 한다.
- 수정/삭제: 임시 파일에 새로 쓰고 os.replace 로 한 번에 교체한다(원자적 교체).
  쓰는 도중 오류가 나도 원본 파일은 그대로 남는다.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional

from .errors import NotFoundError, StorageError, ValidationError
from .models import Budget, Transaction, format_tx_id

JsonDict = dict[str, Any]

DEFAULT_CATEGORIES: tuple[str, ...] = ("allowance", "food", "snack", "transport", "study", "etc")

TRANSACTIONS_FILE = "transactions.jsonl"
CATEGORIES_FILE = "categories.jsonl"
BUDGETS_FILE = "budgets.jsonl"
DATA_FILES: tuple[str, ...] = (TRANSACTIONS_FILE, CATEGORIES_FILE, BUDGETS_FILE)


# --------------------------------------------------------------------------- #
# JSONL 입출력 함수
# --------------------------------------------------------------------------- #
def iter_jsonl(path: Path) -> Iterator[JsonDict]:
    """JSONL 파일을 한 줄씩 읽어 dict 로 내보내는 제너레이터."""
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    record = json.loads(text)
                except json.JSONDecodeError:
                    raise StorageError(
                        f"{path.name} 파일의 {lineno}번째 줄을 읽을 수 없습니다.",
                        hint="해당 줄을 고치거나 지운 뒤 다시 실행하세요. (backup 으로 복구한 파일을 써도 됩니다)",
                    ) from None
                if not isinstance(record, dict):
                    raise StorageError(
                        f"{path.name} 파일의 {lineno}번째 줄 형식이 올바르지 않습니다.",
                        hint='각 줄은 {"키": 값} 형태의 JSON 이어야 합니다.',
                    )
                yield record
    except UnicodeDecodeError:
        raise StorageError(
            f"{path.name} 파일을 UTF-8 로 읽을 수 없습니다.", hint="파일을 UTF-8 로 다시 저장하세요."
        ) from None
    except OSError as exc:
        raise StorageError(f"{path.name} 파일을 읽지 못했습니다: {exc.strerror}", hint="파일 권한과 경로를 확인하세요.") from exc


def append_jsonl(path: Path, records: Iterable[JsonDict]) -> int:
    """파일 끝에 레코드를 덧붙인다. 덧붙인 개수를 돌려준다."""
    count = 0
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            for record in records:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                count += 1
            fh.flush()
            os.fsync(fh.fileno())
    except OSError as exc:
        raise StorageError(f"{path.name} 파일에 저장하지 못했습니다: {exc.strerror}", hint="디스크 공간과 폴더 권한을 확인하세요.") from exc
    return count


def rewrite_jsonl(path: Path, mapper: Callable[[JsonDict], Optional[JsonDict]]) -> int:
    """모든 레코드에 mapper 를 적용해 파일을 안전하게 다시 쓴다.

    mapper 가 같은 dict 를 돌려주면 그대로, 다른 dict 면 수정, None 이면 삭제.
    바뀐 레코드 수를 돌려준다. 바뀐 게 없으면 원본 파일을 건드리지 않는다.
    """
    if not path.exists():
        return 0
    changed = 0
    tmp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False
        ) as tmp:
            tmp_name = tmp.name
            for record in iter_jsonl(path):
                result = mapper(record)
                if result != record:
                    changed += 1
                if result is not None:
                    tmp.write(json.dumps(result, ensure_ascii=False) + "\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        if changed:
            os.replace(tmp_name, path)  # 같은 폴더 안에서 한 번에 교체
            tmp_name = None
    except OSError as exc:
        raise StorageError(f"{path.name} 파일을 갱신하지 못했습니다: {exc.strerror}", hint="다른 프로그램이 파일을 열고 있지 않은지 확인하세요.") from exc
    finally:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)
    return changed


# --------------------------------------------------------------------------- #
# 저장소 클래스
# --------------------------------------------------------------------------- #
class TransactionRepository:
    """transactions.jsonl 담당."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def iter_all(self) -> Iterator[Transaction]:
        """저장된 순서대로 거래를 하나씩 내보내는 제너레이터."""
        for record in iter_jsonl(self._path):
            try:
                yield Transaction.from_dict(record)
            except ValidationError as exc:
                raise StorageError(
                    f"{self._path.name} 에 올바르지 않은 거래가 있습니다: {exc.message}",
                    hint="파일 내용을 확인하거나 backup 파일로 복구하세요.",
                ) from None

    def next_seq(self) -> int:
        """다음에 쓸 id 번호(현재 최대 번호 + 1). 파일을 스트리밍으로 한 번 훑는다."""
        return max((tx.seq for tx in self.iter_all()), default=0) + 1

    def append(self, tx: Transaction) -> None:
        append_jsonl(self._path, [tx.to_dict()])

    def append_many(self, txs: Iterable[Transaction]) -> int:
        return append_jsonl(self._path, (tx.to_dict() for tx in txs))

    def update(
        self, tx_id: str, apply: Callable[[Transaction], Transaction]
    ) -> tuple[Transaction, Transaction]:
        """id 에 해당하는 거래를 apply 로 고친다. (이전, 이후)를 돌려준다."""
        found: list[tuple[Transaction, Transaction]] = []

        def mapper(record: JsonDict) -> Optional[JsonDict]:
            if record.get("id") != tx_id:
                return record
            old = Transaction.from_dict(record)
            new = apply(old)  # 검증 실패 시 예외 -> 임시 파일 폐기, 원본 유지
            found.append((old, new))
            return new.to_dict()

        rewrite_jsonl(self._path, mapper)
        if not found:
            raise NotFoundError(f"{tx_id} 거래를 찾을 수 없습니다.", hint="list 명령으로 존재하는 id 를 확인하세요.")
        return found[0]

    def delete(self, tx_id: str) -> Transaction:
        removed: list[Transaction] = []

        def mapper(record: JsonDict) -> Optional[JsonDict]:
            if record.get("id") == tx_id:
                removed.append(Transaction.from_dict(record))
                return None
            return record

        rewrite_jsonl(self._path, mapper)
        if not removed:
            raise NotFoundError(f"{tx_id} 거래를 찾을 수 없습니다.", hint="list 명령으로 존재하는 id 를 확인하세요.")
        return removed[0]

    def replace_category(self, old: str, new: str) -> int:
        """카테고리 이름을 일괄 변경한다. 바뀐 거래 수를 돌려준다."""

        def mapper(record: JsonDict) -> Optional[JsonDict]:
            if record.get("category") == old:
                return {**record, "category": new}
            return record

        return rewrite_jsonl(self._path, mapper)

    def is_category_used(self, name: str) -> bool:
        return any(tx.category == name for tx in self.iter_all())


class CategoryStore:
    """categories.jsonl 담당. 한 줄에 {"name": "food"} 하나."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def names(self) -> list[str]:
        return [str(rec["name"]) for rec in iter_jsonl(self._path) if "name" in rec]

    def exists(self, name: str) -> bool:
        return name in self.names()

    def add(self, name: str) -> None:
        if self.exists(name):
            raise ValidationError(f"이미 있는 카테고리입니다: {name}", hint="category list 로 목록을 확인하세요.")
        append_jsonl(self._path, [{"name": name}])

    def remove(self, name: str) -> None:
        removed = rewrite_jsonl(self._path, lambda rec: None if rec.get("name") == name else rec)
        if not removed:
            raise NotFoundError(f"없는 카테고리입니다: {name}", hint="category list 로 목록을 확인하세요.")


class BudgetStore:
    """budgets.jsonl 담당. 한 줄에 {"month": "2024-01", "amount": 500000} 하나."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def iter_all(self) -> Iterator[Budget]:
        for rec in iter_jsonl(self._path):
            yield Budget(month=str(rec["month"]), amount=int(rec["amount"]))

    def get(self, month: str) -> Optional[int]:
        for budget in self.iter_all():
            if budget.month == month:
                return budget.amount
        return None

    def set(self, month: str, amount: int) -> None:
        found = False

        def mapper(record: JsonDict) -> Optional[JsonDict]:
            nonlocal found
            if record.get("month") == month:
                found = True
                return {"month": month, "amount": amount}
            return record

        rewrite_jsonl(self._path, mapper)
        if not found:
            append_jsonl(self._path, [{"month": month, "amount": amount}])


# --------------------------------------------------------------------------- #
# 초기화 / 백업 보조
# --------------------------------------------------------------------------- #
def initialize_data_dir(data_dir: Path) -> list[str]:
    """데이터 폴더와 파일을 준비하고, 새로 만든 항목의 설명을 돌려준다(첫 실행 안내용).

    카테고리 파일이 없거나 비어 있으면 기본 카테고리를 자동으로 만든다(안 A).
    """
    notes: list[str] = []
    try:
        if not data_dir.exists():
            data_dir.mkdir(parents=True)
            notes.append(f"데이터 폴더를 만들었습니다: {data_dir}")
        for name in (TRANSACTIONS_FILE, BUDGETS_FILE):
            target = data_dir / name
            if not target.exists():
                target.touch()
                notes.append(f"{name} 파일을 만들었습니다.")
    except OSError as exc:
        raise StorageError(f"데이터 폴더를 준비하지 못했습니다: {exc.strerror}", hint="-data-dir 로 쓸 수 있는 폴더를 지정하세요.") from exc

    category_path = data_dir / CATEGORIES_FILE
    if not any(True for _ in iter_jsonl(category_path)):
        append_jsonl(category_path, [{"name": name} for name in DEFAULT_CATEGORIES])
        notes.append("기본 카테고리를 만들었습니다: " + ", ".join(DEFAULT_CATEGORIES))
    return notes


__all__ = [
    "BudgetStore",
    "CategoryStore",
    "DATA_FILES",
    "DEFAULT_CATEGORIES",
    "TransactionRepository",
    "append_jsonl",
    "format_tx_id",
    "initialize_data_dir",
    "iter_jsonl",
    "rewrite_jsonl",
]
