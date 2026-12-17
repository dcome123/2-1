"""표준 라이브러리 unittest 로 핵심 흐름을 검증한다.

실행: python -m unittest discover -s tests -v   (프로젝트 폴더에서)
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from budget_app import models  # noqa: E402
from budget_app.cli import main  # noqa: E402
from budget_app.errors import ValidationError  # noqa: E402
from budget_app.storage import TransactionRepository, rewrite_jsonl  # noqa: E402


class AppTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name) / "data"

    def run_cli(self, *argv: str, stdin: list[str] | None = None) -> tuple[int, str, str]:
        """main() 을 호출하고 (종료코드, stdout, stderr) 를 돌려준다."""
        out, err = io.StringIO(), io.StringIO()
        inputs = iter(stdin or [])

        def fake_input(prompt: str = "") -> str:
            try:
                return next(inputs)
            except StopIteration:
                raise EOFError from None

        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("builtins.input", fake_input):
            code = main([*argv, "-data-dir", str(self.dir)])
        return code, out.getvalue(), err.getvalue()

    def add(self, date: str, type_: str, category: str, amount: str, memo: str = "", tags: str = "") -> str:
        code, out, _ = self.run_cli("add", stdin=[date, type_, category, amount, memo, tags])
        self.assertEqual(code, 0, out)
        return out


class ValidationTests(unittest.TestCase):
    def test_date(self) -> None:
        self.assertEqual(models.parse_date("2024-01-15"), "2024-01-15")
        for bad in ("2024-13-40", "2024-1-5", "20240115", "abc", "2024-02-30"):
            with self.assertRaises(ValidationError, msg=bad):
                models.parse_date(bad)

    def test_amount(self) -> None:
        self.assertEqual(models.parse_amount("15,000"), 15000)
        for bad in ("0", "-5", "1.5", "abc", "", "1_000"):
            with self.assertRaises(ValidationError, msg=bad):
                models.parse_amount(bad)

    def test_type_and_month_and_id(self) -> None:
        self.assertEqual(models.parse_type("Expense"), "expense")
        with self.assertRaises(ValidationError):
            models.parse_type("saving")
        with self.assertRaises(ValidationError):
            models.parse_month("2024-13")
        self.assertEqual(models.parse_tx_id("12"), "TX-000012")
        self.assertEqual(models.parse_tx_id("tx-000012"), "TX-000012")

    def test_tags(self) -> None:
        self.assertEqual(models.parse_tags(" a, b ,,a"), ["a", "b"])


class CrudTests(AppTestCase):
    def test_first_run_creates_three_files_and_default_categories(self) -> None:
        code, out, _ = self.run_cli("category", "list")
        self.assertEqual(code, 0)
        self.assertIn("- food", out)
        for name in ("transactions.jsonl", "categories.jsonl", "budgets.jsonl"):
            self.assertTrue((self.dir / name).exists(), name)

    def test_add_returns_id_and_retries_on_bad_input(self) -> None:
        code, out, err = self.run_cli(
            "add",
            stdin=["2024-13-40", "2024-01-15", "saving", "expense", "nothing", "food", "-100", "15000", "점심", "meal"],
        )
        self.assertEqual(code, 0)
        self.assertIn("[저장 완료] id=TX-000001", out)
        self.assertIn("날짜 형식이 올바르지 않습니다", err)
        self.assertIn("허용되지 않는 타입", err)
        self.assertIn("등록되지 않은 카테고리", err)
        self.assertIn("0보다 커야", err)

    def test_list_is_newest_first_and_respects_limit(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000", "a")
        self.add("2024-01-20", "expense", "food", "2000", "b")
        self.add("2024-01-15", "expense", "food", "3000", "c")
        _, out, _ = self.run_cli("list", "-limit", "2")
        lines = [ln for ln in out.splitlines() if ln.startswith("TX-")]
        self.assertEqual([ln.split(" | ")[1].strip() for ln in lines], ["2024-01-20", "2024-01-15"])

    def test_update_and_delete(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000", "a")
        code, out, _ = self.run_cli("update", "-id", "TX-000001", "-amount", "2500", "-memo", "수정")
        self.assertEqual(code, 0)
        self.assertIn("amount: 1000 → 2500", out)
        _, listing, _ = self.run_cli("list")
        self.assertIn("2,500", listing)

        code, _, err = self.run_cli("update", "-id", "TX-000099", "-amount", "1")
        self.assertEqual(code, 1)
        self.assertIn("찾을 수 없습니다", err)

        code, _, err = self.run_cli("update", "-id", "TX-000001")
        self.assertEqual(code, 2)
        self.assertIn("수정할 항목", err)

        code, out, _ = self.run_cli("delete", "-id", "TX-000001")
        self.assertEqual(code, 0)
        self.assertIn("[삭제 완료]", out)
        code, _, err = self.run_cli("delete", "-id", "TX-000001")
        self.assertEqual(code, 1)
        self.assertIn("찾을 수 없습니다", err)

    def test_failed_update_keeps_original_file(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000", "a")
        path = self.dir / "transactions.jsonl"
        before = path.read_text(encoding="utf-8")
        code, _, err = self.run_cli("update", "-id", "1", "-category", "nope")
        self.assertEqual(code, 1)
        self.assertIn("등록되지 않은 카테고리", err)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.dir.glob("*.tmp")], [])

    def test_search_filters(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000", "점심 김밥", "meal")
        self.add("2024-01-12", "expense", "snack", "500", "과자", "")
        self.add("2024-02-01", "income", "allowance", "20000", "용돈", "monthly")
        _, out, _ = self.run_cli("search", "-from", "2024-01-01", "-to", "2024-01-31")
        self.assertEqual(out.count("TX-"), 2)
        _, out, _ = self.run_cli("search", "-type", "income")
        self.assertIn("용돈", out)
        self.assertEqual(out.count("TX-"), 1)
        _, out, _ = self.run_cli("search", "-q", "김밥")
        self.assertEqual(out.count("TX-"), 1)
        _, out, _ = self.run_cli("search", "-tag", "meal", "-category", "food")
        self.assertEqual(out.count("TX-"), 1)
        _, out, _ = self.run_cli("search", "-q", "없는말")
        self.assertIn("조건에 맞는 거래가 없습니다", out)


class SummaryBudgetTests(AppTestCase):
    def test_summary_budget_and_warning(self) -> None:
        self.add("2024-01-01", "income", "allowance", "30000")
        self.add("2024-01-02", "expense", "food", "4500")
        self.add("2024-01-03", "expense", "snack", "2000")
        self.add("2024-01-04", "expense", "food", "1500")
        code, out, _ = self.run_cli("budget", "set", "-month", "2024-01", "-amount", "10000")
        self.assertEqual(code, 0)
        self.assertIn("2024-01 예산 10000원", out)

        _, out, _ = self.run_cli("summary", "-month", "2024-01", "-top", "1")
        self.assertIn("총 수입: 30,000원", out)
        self.assertIn("총 지출: 8,000원", out)
        self.assertIn("잔액: 22,000원", out)
        self.assertIn("사용률 80.0%", out)
        self.assertIn("1) food 6,000원", out)
        self.assertNotIn("2)", out)
        self.assertNotIn("[경고]", out)

        self.run_cli("budget", "set", "-month", "2024-01", "-amount", "5000")  # 덮어쓰기
        _, out, _ = self.run_cli("summary", "-month", "2024-01")
        self.assertIn("사용률 160.0%", out)
        self.assertIn("[경고] 예산을 3,000원 초과", out)
        _, out, _ = self.run_cli("budget", "show")
        self.assertEqual(out.strip(), "2024-01 예산: 5,000원")

    def test_summary_no_data(self) -> None:
        _, out, _ = self.run_cli("summary", "-month", "2030-05")
        self.assertIn("[데이터 없음]", out)


class CategoryTests(AppTestCase):
    def test_add_list_remove(self) -> None:
        code, out, _ = self.run_cli("category", "add", "-name", "Game")
        self.assertEqual(code, 0)
        self.assertIn("category=game", out)
        code, _, err = self.run_cli("category", "add", "-name", "game")
        self.assertEqual(code, 1)
        self.assertIn("이미 있는", err)
        code, out, _ = self.run_cli("category", "remove", "-name", "game")
        self.assertEqual(code, 0)
        self.assertNotIn("- game", self.run_cli("category", "list")[1])

    def test_remove_used_category_needs_replacement(self) -> None:
        self.add("2024-01-10", "expense", "snack", "700")
        code, _, err = self.run_cli("category", "remove", "-name", "snack")
        self.assertEqual(code, 1)
        self.assertIn("쓰는 거래가 있어", err)
        self.assertIn("-replace", err)
        code, out, _ = self.run_cli("category", "remove", "-name", "snack", "-replace", "etc")
        self.assertEqual(code, 0)
        self.assertIn("거래 1건", out)
        self.assertIn("etc", self.run_cli("list")[1])

    def test_cannot_remove_last_category(self) -> None:
        for name in ("allowance", "food", "snack", "transport", "study"):
            self.run_cli("category", "remove", "-name", name)
        code, _, err = self.run_cli("category", "remove", "-name", "etc")
        self.assertEqual(code, 1)
        self.assertIn("마지막 카테고리", err)


class CsvTests(AppTestCase):
    def test_export_requires_period_and_roundtrip(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000", "김밥, 라면", "meal,lunch")
        self.add("2024-02-10", "income", "allowance", "5000")
        out_csv = Path(self._tmp.name) / "out" / "jan.csv"

        code, _, err = self.run_cli("export", "-out", str(out_csv))
        self.assertEqual(code, 2)
        self.assertIn("기간", err)

        code, out, _ = self.run_cli("export", "-out", str(out_csv), "-month", "2024-01")
        self.assertEqual(code, 0)
        self.assertIn("(1 records)", out)
        text = out_csv.read_text(encoding="utf-8-sig")
        self.assertTrue(text.startswith("date,type,category,amount,memo,tags"))

        code, out, _ = self.run_cli("import", "-from", str(out_csv))
        self.assertEqual(code, 0)
        self.assertIn("imported=1, skipped=0", out)
        _, listing, _ = self.run_cli("search", "-tag", "lunch")
        self.assertEqual(listing.count("TX-"), 2)  # 원본 + 가져온 것

    def test_import_skips_bad_rows(self) -> None:
        src = Path(self._tmp.name) / "in.csv"
        src.write_text(
            "date,type,category,amount,memo,tags\n"
            "2024-03-01,expense,food,1200,빵,\n"
            "2024-13-01,expense,food,1200,날짜오류,\n"
            "2024-03-02,expense,nope,1200,카테고리오류,\n"
            "2024-03-03,expense,food,-5,금액오류,\n"
            "2024-03-04,income,allowance,3000,용돈,a,b\n",
            encoding="utf-8",
        )
        code, out, err = self.run_cli("import", "-from", str(src))
        self.assertEqual(code, 0)
        self.assertIn("imported=2, skipped=3", out)
        self.assertIn("3행", err)
        self.assertEqual(self.run_cli("list")[1].count("TX-"), 2)

    def test_import_bad_header_and_missing_file(self) -> None:
        src = Path(self._tmp.name) / "bad.csv"
        src.write_text("날짜,분류\n2024-01-01,food\n", encoding="utf-8")
        code, _, err = self.run_cli("import", "-from", str(src))
        self.assertEqual(code, 1)
        self.assertIn("필수 열", err)
        code, _, err = self.run_cli("import", "-from", str(Path(self._tmp.name) / "none.csv"))
        self.assertEqual(code, 1)
        self.assertIn("찾을 수 없습니다", err)

    def test_import_cp949_gives_hint(self) -> None:
        src = Path(self._tmp.name) / "cp949.csv"
        src.write_bytes("date,type,category,amount,memo,tags\n2024-01-01,expense,food,100,점심,\n".encode("cp949"))
        code, _, err = self.run_cli("import", "-from", str(src))
        self.assertEqual(code, 1)
        self.assertIn("UTF-8", err)


class StorageTests(AppTestCase):
    def test_backup_creates_timestamped_zip(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000")
        code, out, _ = self.run_cli("backup")
        self.assertEqual(code, 0)
        zips = list((self.dir / "backups").glob("backup_*.zip"))
        self.assertEqual(len(zips), 1)
        self.assertIn(zips[0].name, out)

    def test_corrupted_line_reports_line_number_without_traceback(self) -> None:
        self.add("2024-01-10", "expense", "food", "1000")
        with (self.dir / "transactions.jsonl").open("a", encoding="utf-8") as fh:
            fh.write("{깨진 줄\n")
        code, _, err = self.run_cli("list")
        self.assertEqual(code, 3)
        self.assertIn("2번째 줄", err)
        self.assertNotIn("Traceback", err)

    def test_streaming_reader_is_generator(self) -> None:
        repo = TransactionRepository(self.dir / "t.jsonl")
        self.dir.mkdir(parents=True)
        (self.dir / "t.jsonl").write_text(
            json.dumps({"id": "TX-000001", "type": "income", "date": "2024-01-01", "amount": 1, "category": "etc"}) + "\n",
            encoding="utf-8",
        )
        gen = repo.iter_all()
        self.assertTrue(hasattr(gen, "__next__"))
        self.assertEqual(next(gen).id, "TX-000001")

    def test_rewrite_missing_file_is_noop(self) -> None:
        self.assertEqual(rewrite_jsonl(self.dir / "none.jsonl", lambda r: r), 0)


class UsageTests(AppTestCase):
    def test_unknown_option_and_bad_number_are_friendly(self) -> None:
        code, _, err = self.run_cli("list", "-bogus")
        self.assertEqual(code, 2)
        self.assertIn("[힌트]", err)
        code, _, err = self.run_cli("list", "-limit", "abc")
        self.assertEqual(code, 1)
        self.assertIn("숫자가 필요", err)
        code, _, err = self.run_cli("summary", "-month", "2024-99")
        self.assertEqual(code, 1)
        self.assertIn("월 형식", err)

    def test_eof_during_add_exits_nonzero(self) -> None:
        code, _, err = self.run_cli("add", stdin=["2024-01-01"])
        self.assertEqual(code, 2)
        self.assertIn("입력이 중간에 끝났습니다", err)

    def test_help_for_every_command_exits_zero(self) -> None:
        for argv in (["-help"], ["add", "-help"], ["list", "-help"], ["search", "-help"], ["update", "-help"],
                     ["delete", "-help"], ["summary", "-help"], ["budget", "-help"], ["budget", "set", "-help"],
                     ["category", "-help"], ["category", "add", "-help"], ["import", "-help"], ["export", "-help"]):
            with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()) as buf:
                with self.assertRaises(SystemExit) as ctx:
                    main(argv)
                self.assertEqual(ctx.exception.code, 0)
                self.assertIn("usage", buf.getvalue())


class SubprocessTests(unittest.TestCase):
    def test_real_process_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = [sys.executable, "-m", "budget_app"]
            ok = subprocess.run([*base, "category", "list", "-data-dir", tmp], cwd=PROJECT_ROOT,
                                capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(ok.returncode, 0)
            bad = subprocess.run([*base, "delete", "-id", "TX-000001", "-data-dir", tmp], cwd=PROJECT_ROOT,
                                 capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(bad.returncode, 1)
            self.assertIn("[오류]", bad.stderr)
            self.assertNotIn("Traceback", bad.stderr)


if __name__ == "__main__":
    unittest.main()
