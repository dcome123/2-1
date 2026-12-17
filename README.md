# 콘솔 용돈 기입장 (budget_app)

파일(JSONL)에 데이터를 저장하는 파이썬 콘솔 용돈 기입장입니다. 수입/지출 기록, 수정·삭제, 검색, 월별 요약, 예산 초과 경고, 카테고리 관리, CSV 가져오기·내보내기를 지원합니다. 표준 라이브러리만 사용합니다.

## 1. 실행 방법

- 필요 환경: Python 3.10 이상 (Windows / macOS / Linux)
- 설치할 것 없음. 프로젝트 폴더(`budget_app` 폴더가 보이는 위치)에서 실행합니다.

```
python -m budget_app <command> [options]
python -m budget_app -help          # 전체 명령어
python -m budget_app add -help      # 명령별 사용법
```

Windows에서 `python`이 안 되면 `py -m budget_app ...` 으로 실행합니다.

옵션은 `-limit`처럼 `-` 하나로 씁니다(`--limit`도 동작). 공통 옵션은 아래 두 가지입니다.

| 옵션 | 설명 |
| --- | --- |
| `-data-dir <폴더>` | 데이터 저장 폴더 (기본 `./data`) |
| `-verbose` | 실행 로그와 실행 시간을 화면에도 출력 |

## 2. 저장 파일 위치와 형식

저장 형식은 **JSONL**(한 줄에 JSON 하나)입니다. 기본 폴더는 `./data` 이고 첫 실행 때 자동으로 만들어집니다.

| 파일 | 내용 | 한 줄 예시 |
| --- | --- | --- |
| `transactions.jsonl` | 거래 | `{"id": "TX-000001", "type": "expense", "date": "2024-01-15", "amount": 15000, "category": "food", "memo": "점심", "tags": ["meal"]}` |
| `categories.jsonl` | 카테고리 | `{"name": "food"}` |
| `budgets.jsonl` | 월 예산 | `{"month": "2024-01", "amount": 500000}` |
| `budget_app.log` | 실행 로그(데코레이터가 기록) | |
| `backups/backup_YYYYMMDD_HHMMSS.zip` | `backup` 명령으로 만든 백업 | |

- 거래 필드: `id`(유일), `type`(income/expense), `date`(YYYY-MM-DD), `amount`(양수 정수), `category`, `memo`(선택), `tags`(선택)
- id는 `TX-` + 6자리 번호이며, 새 거래는 "현재 최대 번호 + 1" 입니다. 가장 마지막 거래를 지우면 그 번호를 다음 거래가 다시 씁니다.

### 초기 실행 정책

- 저장 파일이 없으면 자동으로 만들고 `[안내]` 메시지를 출력합니다.
- 카테고리 파일이 없거나 비어 있으면 **기본 카테고리를 자동 생성**합니다(안 A): `allowance, food, snack, transport, study, etc`
- 마지막 남은 카테고리는 지울 수 없습니다. (카테고리가 0개가 되는 상황 방지)

## 3. 주요 명령 예시

```
$ python -m budget_app add
날짜(YYYY-MM-DD, 엔터=오늘): 2024-01-15
타입(income/expense): expense
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000001

$ python -m budget_app list -limit 3                     # 최신순, 기본 10건
$ python -m budget_app search -from 2024-01-01 -to 2024-01-31 -category food -type expense -q 점심 -tag meal
$ python -m budget_app update -id TX-000001 -amount 18000 -memo 저녁
$ python -m budget_app delete -id TX-000001

$ python -m budget_app budget set -month 2024-01 -amount 500000
$ python -m budget_app budget show -month 2024-01        # -month 없으면 전체 예산
$ python -m budget_app summary -month 2024-01 -top 3     # -month 없으면 이번 달

$ python -m budget_app category add -name snack          # -name 없으면 대화형
$ python -m budget_app category list
$ python -m budget_app category remove -name snack -replace etc

$ python -m budget_app export -out export.csv -month 2024-01
$ python -m budget_app export -out export.csv -from 2024-01-01 -to 2024-01-31
$ python -m budget_app import -from import.csv
$ python -m budget_app backup                            # data/backups/ 에 zip 생성
```

### 명령별 규칙

- **add**: 대화형 입력. 잘못된 값(날짜 형식, 0/음수 금액, 없는 타입·카테고리)은 오류와 힌트를 보여 주고 같은 질문을 다시 합니다. 날짜를 비워 두면 오늘 날짜입니다.
- **list / search**: 최신순(날짜 → 같은 날이면 나중에 등록한 것 먼저). `search`의 `-limit`은 생략하면 전체입니다.
- **update (옵션 방식으로 고정)**: `update -id <id>` 뒤에 바꿀 항목(`-date -type -category -amount -memo -tags`)만 적습니다. `-memo ""` 처럼 빈 값을 주면 메모/태그를 지웁니다. 항목을 하나도 안 적으면 오류입니다.
- **delete**: 없는 id는 `[오류] ... 찾을 수 없습니다` 와 힌트를 출력하고 종료 코드 1로 끝납니다.
- **summary**: 총수입/총지출/잔액, 예산 사용률(%), 카테고리별 지출 TOP N. 예산을 넘으면 `[경고]`가 나옵니다. 거래가 없는 달은 `[데이터 없음]`을 출력합니다.
- **category remove**: 그 카테고리를 쓰는 거래가 있으면 **삭제를 막고**, `-replace <대체 카테고리>`를 주면 거래를 옮긴 뒤 삭제합니다.
- **export**: `-month` 또는 `-from/-to` 중 하나 이상이 필수입니다. 같은 이름의 파일이 있으면 덮어씁니다.
- **import**: 형식이 틀린 행은 건너뛰고(`skipped`) 사유를 출력합니다. 나머지 행만 저장합니다. 같은 파일을 두 번 가져오면 거래가 중복됩니다.

## 4. CSV 스키마 (import / export 공통)

UTF-8, 첫 줄은 헤더입니다.

| column | required | 설명 |
| --- | --- | --- |
| date | Y | YYYY-MM-DD |
| type | Y | income / expense |
| category | Y | 등록된 카테고리 |
| amount | Y | 양수 정수 |
| memo | N | 문자열 |
| tags | N | 쉼표(,) 구분 문자열 (쉼표가 있으면 따옴표로 감쌈) |

```
date,type,category,amount,memo,tags
2024-01-15,expense,food,15000,점심,"meal,lunch"
2024-01-14,income,allowance,3000000,,
```

- `export`는 엑셀에서 한글이 깨지지 않도록 BOM이 붙은 UTF-8(`utf-8-sig`)로 저장하고, `import`는 BOM이 있어도 없어도 읽습니다.
- 엑셀에서 직접 만들 때는 **"CSV UTF-8(쉼표로 분리)"** 로 저장하세요. 일반 "CSV"(CP949)로 저장하면 읽을 수 없다는 안내가 나옵니다.

## 5. 오류 처리와 종료 코드

오류는 스택트레이스 대신 `[오류] 원인` + `[힌트] 해결 방법` 두 줄로 출력합니다.

| 종료 코드 | 의미 |
| --- | --- |
| 0 | 정상 |
| 1 | 입력 오류 / 없는 데이터 |
| 2 | 명령어 사용법 오류 |
| 3 | 저장 파일을 읽거나 쓸 수 없음 |
| 4 | 예상하지 못한 오류 (자세한 내용은 `budget_app.log`) |
| 130 | Ctrl+C 로 중단 |

## 6. 구조 (계층별 책임)

```
budget_app/
  models.py      모델     dataclass(Transaction 등)와 입력 검증(parse_*)
  storage.py     저장소   JSONL 읽기/쓰기, 원자적 교체 (TransactionRepository, CategoryStore, BudgetStore)
  services.py    서비스   업무 규칙 (TransactionService, CategoryService, BudgetService, SummaryService, CsvService)
  cli.py         CLI      명령어 해석, input/print
  decorators.py  공통     handle_errors, log_call, timed
  formatters.py  출력     한글 폭을 고려한 표 정렬
  errors.py      오류     원인 + 힌트를 가진 예외와 종료 코드
tests/           unittest 27개
```

위 계층은 위에서 아래로만 의존합니다(CLI → 서비스 → 저장소 → 모델). 서비스는 `print`/`input`을 쓰지 않아서 화면 없이 테스트할 수 있습니다.

### 제너레이터 스트리밍
`storage.iter_jsonl()`은 `yield`로 파일을 한 줄씩 읽어 내보냅니다. 파일 전체를 리스트로 만들지 않기 때문에 거래가 아주 많아도 메모리 사용량이 거래 수에 비례해 늘지 않습니다. `search`는 `iter_all()` → 조건 필터(제너레이터 식) → `heapq.nlargest(limit)` 으로 이어져 상위 N건만 메모리에 둡니다. `summary`는 한 줄씩 읽으며 합계만 누적합니다. (`search`를 `-limit` 없이 쓰면 최신순 정렬을 위해 조건에 맞는 결과만 모아서 정렬합니다.)

### 데코레이터
- `handle_errors`: 모든 예외를 사용자용 메시지와 종료 코드로 바꿉니다. 각 명령 함수에는 try/except가 없습니다.
- `log_call`, `timed`: 각 명령의 시작/종료/실패와 실행 시간을 `budget_app.log`에 남기고, `-verbose` 때는 화면에도 보여 줍니다. 업무 코드를 건드리지 않고 기능을 붙이고 뗄 수 있습니다.

### 타입 힌트
`def parse_amount(value: str | int) -> int`, `def iter_all(self) -> Iterator[Transaction]` 처럼 입력과 출력의 계약을 코드에 적었습니다. 호출하는 쪽이 무엇을 넘기고 무엇을 받는지 읽기만 해도 알 수 있고, 편집기와 `mypy` 같은 도구가 잘못된 호출을 미리 알려 줍니다. 데코레이터도 `ParamSpec`을 써서 감싼 함수의 인자·반환 타입이 유지됩니다.

### 저장 안정성
추가는 파일 끝에 한 줄만 덧붙이고 `fsync`로 디스크에 반영합니다. 수정/삭제/예산 변경은 같은 폴더의 임시 파일에 새로 쓴 뒤 `os.replace`로 한 번에 교체합니다. 쓰는 도중 검증 오류가 나도 원본 파일은 바뀌지 않습니다(테스트 `test_failed_update_keeps_original_file`).

## 7. 테스트

```
python -m unittest discover -s tests -v
```

## 8. 구현한 보너스

- `backup` 명령 (타임스탬프 zip)
- 한글 폭을 고려한 표 정렬 (외부 라이브러리 없음)
- 임시 파일 + `os.replace` 원자적 교체
- (미구현) 반복 내역 기능
