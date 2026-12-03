"""Text2SQL 端到端回归：问题 → 离线规则 → SQL → sqlguard → 执行 → 图表。

全部走离线规则路径，不联网；生成的 SQL 必须过闸才算数。
"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from connectors import get_connector
from minedb.charting import render_html
from minedb.llm import CannotTranslateError, OfflineRuleClient
from minedb.migrate import ensure_latest
from minedb.storage import Storage
from minedb.text2sql import ask

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"


def _storage_with_fixtures():
    tmp = tempfile.mkdtemp(prefix="minedb_e2e_")
    storage = Storage.open(path=str(Path(tmp) / "w.duckdb"))
    ensure_latest(storage)
    get_connector("wechat-bill-csv").import_file(storage, FIXTURE_DIR / "wechat_bill_synthetic.csv")
    get_connector("chat-export-json").import_file(
        storage, FIXTURE_DIR / "chat_export_synthetic.json"
    )
    return storage


class Text2SqlE2ETest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = _storage_with_fixtures()

    @classmethod
    def tearDownClass(cls):
        cls.storage.close()

    def test_monthly_expense(self):
        """「每月支出汇总」端到端：结果与 fixture 解析值独立核对。"""
        answer = ask("每月支出汇总", self.storage)
        self.assertTrue(answer.sql.upper().startswith("SELECT"))
        self.assertGreater(len(answer.result.rows), 0)
        # 独立核对：直接从 fixture 侧算一遍总额
        outcome = get_connector("wechat-bill-csv").parse_file(
            FIXTURE_DIR / "wechat_bill_synthetic.csv"
        )
        expected_total = round(sum(e.amount for e in outcome.events if e.kind == "expense"), 2)
        got_total = round(sum(r[1] for r in answer.result.rows), 2)
        self.assertEqual(got_total, expected_total)

    def test_top_counterparties(self):
        answer = ask("TOP 3 交易对方", self.storage)
        self.assertLessEqual(len(answer.result.rows), 3)
        totals = [r[1] for r in answer.result.rows]
        self.assertEqual(totals, sorted(totals, reverse=True))

    def test_kind_share(self):
        answer = ask("支出占比", self.storage)
        kinds = {r[0] for r in answer.result.rows}
        # fixture 里必有 expense 与 income；transfer 取决于合成样本抽样
        self.assertTrue({"expense", "income"}.issubset(kinds))

    def test_chat_questions(self):
        answer = ask("谁发消息最多", self.storage)
        self.assertGreater(len(answer.result.rows), 0)
        cnts = [r[1] for r in answer.result.rows]
        self.assertEqual(cnts, sorted(cnts, reverse=True))

    def test_count_question(self):
        answer = ask("一共有多少条记录", self.storage)
        total = sum(r[2] for r in answer.result.rows)
        self.assertEqual(total, 55)

    def test_cannot_translate(self):
        with self.assertRaises(CannotTranslateError):
            ask("今天天气怎么样", self.storage)

    def test_generated_sql_passes_guard(self):
        """离线规则生成的每一条 SQL 都必须能过闸（不许生成违禁形态）。"""
        client = OfflineRuleClient()
        questions = [
            "每月支出汇总",
            "每月收入汇总",
            "转账汇总",
            "支出占比",
            "TOP 5 交易对方",
            "最近 30 天支出",
            "支出趋势",
            "谁发消息最多",
            "一共有多少条记录",
        ]
        for q in questions:
            with self.subTest(question=q):
                sql = client.generate_sql(q, self.storage.dialect)
                answer = ask(q, self.storage)
                self.assertIn("LIMIT", answer.sql.upper())
                self.assertIsInstance(sql, str)

    def test_chart_and_html(self):
        answer = ask("每月支出汇总", self.storage)
        self.assertIn(answer.chart["type"], {"bar", "table"})
        html_text = render_html(answer.chart, title="每月支出汇总")
        self.assertIn("<html", html_text)
        self.assertIn("每月支出汇总", html_text)

    def test_offline_no_network(self):
        """离线规则路径全程不触网（禁网补丁生效中任何网络调用都会抛错）。"""
        if _bootstrap.ALLOW_REAL_LLM:
            self.skipTest("已显式放行真实网络")
        answer = ask("每月支出汇总", self.storage)
        self.assertEqual(answer.explanation, "离线规则 Text2SQL")


class CliSmokeTest(unittest.TestCase):
    def test_cli_ask(self):
        from minedb.cli import main

        tmp = tempfile.mkdtemp(prefix="minedb_cli_")
        db = str(Path(tmp) / "w.duckdb")
        code = main(
            [
                "--db",
                db,
                "import",
                "wechat-bill-csv",
                str(FIXTURE_DIR / "wechat_bill_synthetic.csv"),
            ]
        )
        self.assertEqual(code, 0)
        code = main(["--db", db, "ask", "每月支出汇总"])
        self.assertEqual(code, 0)
        code = main(["--db", db, "ask", "今天天气怎么样"])
        self.assertEqual(code, 2)

    def test_cli_sql_guard(self):
        from minedb.cli import main

        tmp = tempfile.mkdtemp(prefix="minedb_cli2_")
        db = str(Path(tmp) / "w.duckdb")
        code = main(["--db", db, "sql", "--sql", "SELECT count(*) FROM events"])
        self.assertEqual(code, 0)
        code = main(["--db", db, "sql", "--sql", "DROP TABLE events"])
        self.assertEqual(code, 4)


if __name__ == "__main__":
    unittest.main()
