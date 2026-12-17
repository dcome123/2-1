"""python -m budget_app <command> [options]"""

import sys

from .cli import main


def _use_utf8_output() -> None:
    """Windows 에서 리다이렉트해도 한글이 깨지지 않도록 출력 인코딩을 UTF-8 로 맞춘다."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


if __name__ == "__main__":
    _use_utf8_output()
    raise SystemExit(main())
