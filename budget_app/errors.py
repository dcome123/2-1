"""사용자에게 보여 줄 오류 정의.

모든 오류는 '원인(message)'과 '해결 힌트(hint)'를 함께 가진다.
스택트레이스 대신 이 두 가지만 화면에 출력한다.
"""

from __future__ import annotations

UNEXPECTED_EXIT_CODE = 4


class BudgetError(Exception):
    """앱이 예상하고 있는 오류의 공통 부모."""

    exit_code: int = 1

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(BudgetError):
    """입력값이 규칙에 맞지 않을 때."""

    exit_code = 1


class NotFoundError(BudgetError):
    """없는 id/카테고리/예산을 가리킬 때."""

    exit_code = 1


class UsageError(BudgetError):
    """명령어 사용법이 틀렸을 때."""

    exit_code = 2


class StorageError(BudgetError):
    """저장 파일을 읽거나 쓸 수 없을 때."""

    exit_code = 3
