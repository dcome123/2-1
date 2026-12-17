"""공통 관심사를 분리한 데코레이터.

- handle_errors : 예외를 '[오류] 원인 / [힌트] 해결 방법'으로 바꾸고 종료 코드를 돌려준다.
- log_call      : 함수 시작/종료/실패를 로그에 남긴다.
- timed         : 함수 실행 시간을 측정해 로그에 남긴다.

로그는 data 폴더의 budget_app.log 에 기록되고, -verbose 를 주면 화면(stderr)에도 나온다.
"""

from __future__ import annotations

import logging
import sys
import time
from functools import wraps
from typing import Callable, ParamSpec, TypeVar

from .errors import UNEXPECTED_EXIT_CODE, BudgetError

P = ParamSpec("P")
R = TypeVar("R")

LOGGER = logging.getLogger("budget_app")
LOGGER.addHandler(logging.NullHandler())  # 로그 설정 전에 남긴 기록이 화면으로 새지 않게 한다


def print_error(message: str, hint: str = "", *, file=None) -> None:
    """오류를 '원인 + 해결 힌트' 두 줄로 출력한다."""
    stream = file or sys.stderr
    print(f"[오류] {message}", file=stream)
    if hint:
        print(f"[힌트] {hint}", file=stream)


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 사용자 메시지와 종료 코드로 바꾼다. 스택트레이스는 화면에 출력하지 않는다."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except BudgetError as exc:
            LOGGER.warning("%s: %s", type(exc).__name__, exc.message)
            print_error(exc.message, exc.hint)
            return exc.exit_code
        except KeyboardInterrupt:
            print("\n[중단] 사용자가 실행을 중단했습니다. 저장된 데이터는 그대로입니다.", file=sys.stderr)
            return 130
        except OSError as exc:
            LOGGER.error("OSError: %s", exc)
            print_error(f"파일을 처리하는 중 문제가 생겼습니다: {exc.strerror or exc}", "경로와 권한, 디스크 공간을 확인하세요.")
            return 3
        except Exception as exc:  # 예상하지 못한 오류도 스택트레이스 없이 안내
            LOGGER.error("예상하지 못한 오류: %s: %s", type(exc).__name__, exc, exc_info=True)
            print_error(
                f"예상하지 못한 문제가 발생했습니다 ({type(exc).__name__}).",
                "같은 문제가 반복되면 데이터 폴더의 budget_app.log 를 확인하세요.",
            )
            return UNEXPECTED_EXIT_CODE
        finally:
            close_log_handlers()  # Windows 는 열려 있는 로그 파일을 지울 수 없으므로 끝날 때 닫는다

    return wrapper


def log_call(func: Callable[P, R]) -> Callable[P, R]:
    """함수의 시작과 결과를 기록한다."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        LOGGER.info("시작: %s", func.__name__)
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            LOGGER.info("실패: %s (%s)", func.__name__, type(exc).__name__)
            raise
        LOGGER.info("종료: %s", func.__name__)
        return result

    return wrapper


def timed(func: Callable[P, R]) -> Callable[P, R]:
    """함수 실행 시간을 측정해 기록한다."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed = time.perf_counter() - start
            LOGGER.debug("%s 실행 시간: %.4f초", func.__name__, elapsed)

    return wrapper


class _NoTraceFormatter(logging.Formatter):
    """화면 출력용 포맷터: 스택트레이스를 붙이지 않는다."""

    def formatException(self, ei) -> str:  # noqa: N802 (logging API 이름)
        return ""


def close_log_handlers() -> None:
    """로그 핸들러를 모두 닫고 떼어 낸다(로그 파일 잠금 해제)."""
    for handler in list(LOGGER.handlers):
        LOGGER.removeHandler(handler)
        handler.close()
    LOGGER.addHandler(logging.NullHandler())


def configure_logging(log_path, verbose: bool = False) -> None:
    """파일 로그(항상) + 화면 로그(-verbose)를 설정한다. 여러 번 호출해도 핸들러가 중복되지 않는다."""
    close_log_handlers()
    LOGGER.setLevel(logging.DEBUG)
    LOGGER.propagate = False
    try:
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        LOGGER.addHandler(file_handler)
    except OSError:
        pass  # 로그를 못 남겨도 가계부 기능은 계속 동작한다
    if verbose:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setLevel(logging.DEBUG)
        stream_handler.setFormatter(_NoTraceFormatter("[로그] %(message)s"))
        LOGGER.addHandler(stream_handler)
