"""콘솔 용돈 기입장(budget_app).

계층 구조
- errors.py     : 사용자에게 보여 줄 오류(원인 + 해결 힌트)와 종료 코드
- models.py     : 데이터 구조(dataclass)와 입력 검증 함수
- storage.py    : JSONL 파일 입출력(제너레이터 스트리밍, 원자적 교체)
- services.py   : 업무 규칙(추가/수정/삭제/검색/요약/예산/CSV)
- decorators.py : 공통 관심사(예외 처리, 실행 로그, 시간 측정)
- formatters.py : 표 정렬 등 출력 형식
- cli.py        : 명령어 해석과 입출력(input/print)
"""

__version__ = "1.0.0"
