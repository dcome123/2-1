

"""CLI 계층: 명령어 해석, 대화형 입력(input), 화면 출력(print)만 담당한다."""

from __future__ import annotations

import argparse
import sys
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional, Sequence, TypeVar

from .decorators import configure_logging, handle_errors, log_call, print_error, timed
from .errors import BudgetError, UsageError
from .formatters import format_transactions, won
from .models import (
    MonthlySummary,
    Transaction,
    parse_amount,
    parse_category_name,
    parse_date,
    parse_month,
    parse_tags,
    parse_type,
    positive_int,
)
from .services import (
    MAX_SHOWN_IMPORT_ERRORS,
    BudgetService,
    CategoryService,
    CsvService,
    SummaryService,
    TransactionService,
    build_filter,
)
from .storage import (
    BUDGETS_FILE,
    CATEGORIES_FILE,
    DATA_FILES,
    TRANSACTIONS_FILE,
    BudgetStore,
    CategoryStore,
    TransactionRepository,
    initialize_data_dir,
)

T = TypeVar("T")
PROG = "python -m budget_app"
DEFAULT_DATA_DIR = Path("data")
DEFAULT_LIST_LIMIT = 10


# --------------------------------------------------------------------------- #
# 앱 구성(의존성 조립)
# --------------------------------------------------------------------------- #
@dataclass
class AppContext:
    data_dir: Path
    categories: CategoryStore
    transactions: TransactionRepository
    budgets: BudgetStore
    tx_service: TransactionService
    category_service: CategoryService
    budget_service: BudgetService
    summary_service: SummaryService
    csv_service: CsvService

@log_call
@timed
def cmd_list(ctx, args):
    ...
def build_context(data_dir: Path, verbose: bool = False) -> AppContext:
    notes = initialize_data_dir(data_dir)
    configure_logging(data_dir / "budget_app.log", verbose=verbose)
    for note in notes:
        print(f"[안내] {note}")

    categories = CategoryStore(data_dir / CATEGORIES_FILE)
    repo = TransactionRepository(data_dir / TRANSACTIONS_FILE)
    budgets = BudgetStore(data_dir / BUDGETS_FILE)
    tx_service = TransactionService(repo, categories)
    return AppContext(
        data_dir=data_dir,
        categories=categories,
        transactions=repo,
        budgets=budgets,
        tx_service=tx_service,
        category_service=CategoryService(categories, repo),
        budget_service=BudgetService(budgets),
        summary_service=SummaryService(repo, budgets),
        csv_service=CsvService(tx_service, repo),
    )


# --------------------------------------------------------------------------- #
# 대화형 입력
# --------------------------------------------------------------------------- #
def ask(label: str, parser: Callable[[str], T]) -> T:
    """검증에 통과할 때까지 같은 질문을 반복한다(재입력 요구)."""
    while True:
        try:
            raw = input(f"{label}: ")
        except EOFError:
            raise UsageError("입력이 중간에 끝났습니다.", hint="값을 모두 입력해야 저장할 수 있어요. 다시 실행해 주세요.") from None
        try:
            return parser(raw)
        except BudgetError as exc:
            print_error(exc.message, exc.hint)


def _date_or_today(text: str) -> str:
    return date.today().isoformat() if not text.strip() else parse_date(text)


# --------------------------------------------------------------------------- #
# 명령 처리 함수  (공통 관심사는 데코레이터로 분리)
# --------------------------------------------------------------------------- #
@log_call
@timed
def cmd_add(ctx: AppContext, args: argparse.Namespace) -> int:
    print("사용 가능한 카테고리:", ", ".join(ctx.categories.names()))
    tx_date = ask("날짜(YYYY-MM-DD, 엔터=오늘)", _date_or_today)
    tx_type = ask("타입(income/expense)", parse_type)
    category = ask("카테고리", ctx.tx_service.require_category)
    amount = ask("금액(양수)", parse_amount)
    memo = ask("메모(선택)", str.strip)
    tags = ask("태그(쉼표로 구분, 없으면 엔터)", parse_tags)
    tx = ctx.tx_service.add(date=tx_date, type=tx_type, category=category, amount=amount, memo=memo, tags=tags)
    print(f"[저장 완료] id={tx.id}")
    return 0


def _print_transactions(txs: Sequence[Transaction], empty_message: str) -> None:
    if not txs:
        print(empty_message)
        return
    for line in format_transactions(txs):
        print(line)
    print(f"({len(txs)}건)")


@log_call
@timed
def cmd_list(ctx: AppContext, args: argparse.Namespace) -> int:
    txs = ctx.tx_service.recent(args.limit)
    _print_transactions(txs, "[안내] 저장된 거래가 없습니다. 'add' 로 첫 거래를 추가해 보세요.")
    return 0


@log_call
@timed
def cmd_search(ctx: AppContext, args: argparse.Namespace) -> int:
    flt = build_filter(
        date_from=args.date_from,
        date_to=args.date_to,
        category=args.category,
        type=args.type,
        keyword=args.q,
        tag=args.tag,
    )
    txs = ctx.tx_service.search(flt, limit=args.limit)
    _print_transactions(txs, "[안내] 조건에 맞는 거래가 없습니다.")
    return 0


@log_call
@timed
def cmd_update(ctx: AppContext, args: argparse.Namespace) -> int:
    changes = {
        "date": args.date,
        "type": args.type,
        "category": args.category,
        "amount": args.amount,
        "memo": args.memo,
        "tags": args.tags,
    }
    if all(value is None for value in changes.values()):
        raise UsageError(
            "수정할 항목이 지정되지 않았습니다.",
            hint="예: update -id TX-000012 -amount 18000 -memo 저녁",
        )
    old, new = ctx.tx_service.update(args.id, **changes)
    shown = []
    for name in ("date", "type", "category", "amount", "memo", "tags"):
        before, after = getattr(old, name), getattr(new, name)
        if before != after:
            shown.append(f"{name}: {before} → {after}")
    print(f"[수정 완료] {new.id}" + (f" ({', '.join(shown)})" if shown else " (바뀐 내용 없음)"))
    return 0


@log_call
@timed
def cmd_delete(ctx: AppContext, args: argparse.Namespace) -> int:
    removed = ctx.tx_service.delete(args.id)
    print(f"[삭제 완료] {removed.id} ({removed.date} {removed.type} {removed.category} {removed.amount:,}원)")
    return 0


def _print_summary(summary: MonthlySummary) -> None:
    print(f"===== {summary.month} 요약 =====")
    if not summary.has_data:
        print(f"[데이터 없음] {summary.month} 에는 등록된 거래가 없습니다.")
    else:
        print(f"총 수입: {won(summary.total_income)}")
        print(f"총 지출: {won(summary.total_expense)}")
        print(f"잔액: {won(summary.balance)}")

    if summary.budget is not None:
        print(f"예산: {won(summary.budget)} (사용률 {summary.usage_percent}%)")
        if summary.over_amount > 0:
            print(f"[경고] 예산을 {won(summary.over_amount)} 초과했습니다!")
        else:
            print(f"남은 예산: {won(summary.budget - summary.total_expense)}")
    else:
        print("예산: 설정되지 않음 (budget set -month YYYY-MM -amount 금액)")

    if summary.top_expenses:
        print()
        print(f"지출 TOP {len(summary.top_expenses)}")
        for rank, (category, amount) in enumerate(summary.top_expenses, start=1):
            print(f"{rank}) {category} {won(amount)}")


@log_call
@timed
def cmd_summary(ctx: AppContext, args: argparse.Namespace) -> int:
    month = args.month or datetime.now().strftime("%Y-%m")
    _print_summary(ctx.summary_service.summarize(month, top=args.top))
    return 0


@log_call
@timed
def cmd_budget_set(ctx: AppContext, args: argparse.Namespace) -> int:
    budget = ctx.budget_service.set(args.month, args.amount)
    print(f"[저장 완료] {budget.month} 예산 {budget.amount}원")
    return 0


@log_call
@timed
def cmd_budget_show(ctx: AppContext, args: argparse.Namespace) -> int:
    if args.month:
        amount = ctx.budget_service.get(args.month)
        if amount is None:
            print(f"[안내] {args.month} 예산이 설정되어 있지 않습니다. (budget set -month {args.month} -amount 금액)")
        else:
            print(f"{args.month} 예산: {won(amount)}")
        return 0
    budgets = ctx.budget_service.list_all()
    if not budgets:
        print("[안내] 설정된 예산이 없습니다. (budget set -month YYYY-MM -amount 금액)")
    for budget in budgets:
        print(f"{budget.month} 예산: {won(budget.amount)}")
    return 0


@log_call
@timed
def cmd_category_add(ctx: AppContext, args: argparse.Namespace) -> int:
    name = args.name if args.name is not None else ask("카테고리명", parse_category_name)
    saved = ctx.category_service.add(name)
    print(f"[저장 완료] category={saved}")
    return 0


@log_call
@timed
def cmd_category_list(ctx: AppContext, args: argparse.Namespace) -> int:
    for name in ctx.category_service.list():
        print(f"- {name}")
    return 0


@log_call
@timed
def cmd_category_remove(ctx: AppContext, args: argparse.Namespace) -> int:
    name = args.name if args.name is not None else ask("삭제할 카테고리명", parse_category_name)
    removed, moved = ctx.category_service.remove(name, replace_with=args.replace)
    suffix = f" (거래 {moved}건을 '{parse_category_name(args.replace)}' 로 옮김)" if moved else ""
    print(f"[삭제 완료] category={removed}{suffix}")
    return 0


@log_call
@timed
def cmd_import(ctx: AppContext, args: argparse.Namespace) -> int:
    result = ctx.csv_service.import_csv(args.source)
    print(f"[완료] imported={result.imported}, skipped={result.skipped}")
    for message in result.errors[:MAX_SHOWN_IMPORT_ERRORS]:
        print(f"  - 건너뜀 {message}", file=sys.stderr)
    hidden = len(result.errors) - MAX_SHOWN_IMPORT_ERRORS
    if hidden > 0:
        print(f"  - ... 외 {hidden}건", file=sys.stderr)
    if result.skipped:
        print("[힌트] 건너뛴 행을 고친 뒤 그 행만 다시 import 하세요. (이미 가져온 행은 다시 넣으면 중복됩니다)")
    return 0


@log_call
@timed
def cmd_export(ctx: AppContext, args: argparse.Namespace) -> int:
    flt = build_filter(month=args.month, date_from=args.date_from, date_to=args.date_to)
    count = ctx.csv_service.export_csv(args.out, flt)
    print(f"[완료] {args.out} ({count} records)")
    return 0


@log_call
@timed
def cmd_backup(ctx: AppContext, args: argparse.Namespace) -> int:
    target_dir = args.out or (ctx.data_dir / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"backup_{datetime.now():%Y%m%d_%H%M%S}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in DATA_FILES:
            source = ctx.data_dir / name
            if source.exists():
                zf.write(source, arcname=name)
    print(f"[완료] 백업 파일: {target}")
    return 0


# --------------------------------------------------------------------------- #
# 인자 파서
# --------------------------------------------------------------------------- #
class KoreanArgumentParser(argparse.ArgumentParser):
    """argparse 오류를 스택트레이스 없이 '원인 + 힌트' 형태로 처리한다."""

    def error(self, message: str):  # type: ignore[override]
        raise UsageError(
            f"명령어 사용법이 올바르지 않습니다: {message}",
            hint=f"'{self.prog} -help' 로 사용 방법을 확인하세요.",
        )


def _add_help(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-h", "-help", "--help", action="help", help="사용 방법을 보여 줍니다.")


def _add_common(parser: argparse.ArgumentParser, *, top_level: bool) -> None:
    """모든 명령이 공유하는 옵션. 하위 명령에서는 기본값을 숨겨 상위 값이 덮이지 않게 한다."""
    parser.add_argument(
        "-data-dir", "--data-dir", dest="data_dir", type=Path,
        default=DEFAULT_DATA_DIR if top_level else argparse.SUPPRESS,
        help=f"데이터 저장 폴더 (기본: {DEFAULT_DATA_DIR})",
    )
    parser.add_argument(
        "-verbose", "--verbose", action="store_true",
        default=False if top_level else argparse.SUPPRESS,
        help="실행 로그와 실행 시간을 화면에도 출력",
    )


def _opt(parser: argparse.ArgumentParser, name: str, **kwargs) -> None:
    """'-name' 과 '--name' 을 모두 받는 옵션을 등록한다."""
    parser.add_argument(f"-{name}", f"--{name}", **kwargs)


def build_parser() -> argparse.ArgumentParser:
    parser = KoreanArgumentParser(
        prog=PROG,
        description="콘솔 용돈 기입장: 수입/지출 기록, 검색, 월별 요약, 예산 관리",
        add_help=False,
        allow_abbrev=False,
    )
    _add_help(parser)
    _add_common(parser, top_level=True)
    commands = parser.add_subparsers(dest="command", metavar="<command>", title="명령어")

    def new(name: str, help_text: str, parent=commands) -> argparse.ArgumentParser:
        sub = parent.add_parser(name, help=help_text, description=help_text, add_help=False, allow_abbrev=False)
        _add_help(sub)
        _add_common(sub, top_level=False)
        return sub

    p = new("add", "거래 추가 (대화형 입력)")
    p.set_defaults(handler=cmd_add)

    p = new("list", "최신순 거래 목록")
    _opt(p, "limit", type=positive_int, default=DEFAULT_LIST_LIMIT, help=f"출력 개수 (기본 {DEFAULT_LIST_LIMIT})")
    p.set_defaults(handler=cmd_list)

    p = new("search", "조건 검색 (최신순)")
    _opt(p, "from", dest="date_from", metavar="YYYY-MM-DD", help="시작일")
    _opt(p, "to", dest="date_to", metavar="YYYY-MM-DD", help="종료일")
    _opt(p, "category", help="카테고리")
    _opt(p, "type", help="income 또는 expense")
    _opt(p, "q", metavar="KEYWORD", help="메모에 포함된 키워드")
    _opt(p, "tag", help="태그")
    _opt(p, "limit", type=positive_int, default=None, help="출력 개수 (기본: 전체)")
    p.set_defaults(handler=cmd_search)

    p = new("update", "거래 수정 (옵션 방식: 바꿀 항목만 지정)")
    _opt(p, "id", required=True, help="수정할 거래 id (예: TX-000012)")
    _opt(p, "date", type=parse_date, default=None, help="날짜 YYYY-MM-DD")
    _opt(p, "type", type=parse_type, default=None, help="income 또는 expense")
    _opt(p, "category", default=None, help="카테고리")
    _opt(p, "amount", type=parse_amount, default=None, help="금액(양수)")
    _opt(p, "memo", default=None, help="메모 (빈 문자열 '' 이면 지움)")
    _opt(p, "tags", default=None, help="태그 쉼표 구분 (빈 문자열 '' 이면 지움)")
    p.set_defaults(handler=cmd_update)

    p = new("delete", "거래 삭제")
    _opt(p, "id", required=True, help="삭제할 거래 id")
    p.set_defaults(handler=cmd_delete)

    p = new("summary", "월별 요약 + 예산 사용률")
    _opt(p, "month", type=parse_month, default=None, help="YYYY-MM (기본: 이번 달)")
    _opt(p, "top", type=positive_int, default=3, help="지출 TOP N (기본 3)")
    p.set_defaults(handler=cmd_summary)

    p = new("budget", "월 예산 설정/조회")
    budget_cmds = p.add_subparsers(dest="action", metavar="<action>", required=True)
    sp = new("set", "월 예산 저장", budget_cmds)
    _opt(sp, "month", type=parse_month, required=True, help="YYYY-MM")
    _opt(sp, "amount", type=parse_amount, required=True, help="예산 금액(양수)")
    sp.set_defaults(handler=cmd_budget_set)
    sp = new("show", "예산 조회 (-month 가 없으면 전체)", budget_cmds)
    _opt(sp, "month", type=parse_month, default=None, help="YYYY-MM")
    sp.set_defaults(handler=cmd_budget_show)

    p = new("category", "카테고리 관리")
    category_cmds = p.add_subparsers(dest="action", metavar="<action>", required=True)
    sp = new("add", "카테고리 추가 (-name 이 없으면 대화형)", category_cmds)
    _opt(sp, "name", default=None, help="카테고리 이름")
    sp.set_defaults(handler=cmd_category_add)
    sp = new("list", "카테고리 목록", category_cmds)
    sp.set_defaults(handler=cmd_category_list)
    sp = new("remove", "카테고리 삭제 (사용 중이면 -replace 필요)", category_cmds)
    _opt(sp, "name", default=None, help="삭제할 카테고리 (없으면 대화형)")
    _opt(sp, "replace", default=None, help="사용 중인 거래를 옮길 대체 카테고리")
    sp.set_defaults(handler=cmd_category_remove)

    p = new("import", "CSV 가져오기")
    _opt(p, "from", dest="source", type=Path, required=True, help="가져올 CSV 파일")
    p.set_defaults(handler=cmd_import)

    p = new("export", "CSV 내보내기 (-month 또는 -from/-to 필수)")
    _opt(p, "out", type=Path, required=True, help="저장할 CSV 파일")
    _opt(p, "month", type=parse_month, default=None, help="YYYY-MM")
    _opt(p, "from", dest="date_from", default=None, help="시작일 YYYY-MM-DD")
    _opt(p, "to", dest="date_to", default=None, help="종료일 YYYY-MM-DD")
    p.set_defaults(handler=cmd_export)

    p = new("backup", "데이터 파일을 타임스탬프가 붙은 zip 으로 백업")
    _opt(p, "out", type=Path, default=None, help="백업 폴더 (기본: <data-dir>/backups)")
    p.set_defaults(handler=cmd_backup)

    return parser


# --------------------------------------------------------------------------- #
# 진입점
# --------------------------------------------------------------------------- #
@handle_errors
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    ctx = build_context(args.data_dir, verbose=args.verbose)
    return args.handler(ctx, args)
