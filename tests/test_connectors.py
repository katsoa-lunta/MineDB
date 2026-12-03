"""connector 回归测试：幂等导入、拒绝即丢弃、schema 合规。"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import json
import tempfile
import unittest
from pathlib import Path

from connectors import get_connector
from minedb.migrate import ensure_latest
from minedb.storage import Storage

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
BILL_CSV = FIXTURE_DIR / "wechat_bill_synthetic.csv"
CHAT_JSON = FIXTURE_DIR / "chat_export_synthetic.json"

ALLOWED_KINDS = {"expense", "income", "transfer", "message"}


def _fresh_storage():
    tmp = tempfile.mkdtemp(prefix="minedb_conn_")
    storage = Storage.open(path=str(Path(tmp) / "w.duckdb"))
    ensure_latest(storage)
    return storage


def _assert_schema_compliance(testcase, events):
    """只进统一事件 schema：源特有字段只允许在 payload 里。"""
    for e in events:
        testcase.assertIsInstance(e.event_time, str)
        testcase.assertIsInstance(e.source, str)
        testcase.assertIsInstance(e.actor, str)
        testcase.assertIn(e.kind, ALLOWED_KINDS)
        payload = json.loads(e.payload_json)
        testcase.assertIsInstance(payload, dict)


class WechatBillConnectorTest(unittest.TestCase):
    def setUp(self):
        self.storage = _fresh_storage()
        self.connector = get_connector("wechat-bill-csv")

    def tearDown(self):
        self.storage.close()

    def test_parse_fixture(self):
        outcome = self.connector.parse_file(BILL_CSV)
        self.assertEqual(len(outcome.events), 30)
        # 2 行造坏数据必须被拒绝并留档
        self.assertEqual(len(outcome.rejected), 2)
        reasons = " ".join(r.reason for r in outcome.rejected)
        self.assertIn("时间", reasons)
        self.assertIn("金额", reasons)
        _assert_schema_compliance(self, outcome.events)

    def test_reject_is_discard(self):
        """拒绝即丢弃：坏行跳过，好行照常入库，整批不中断。"""
        report = self.connector.import_file(self.storage, BILL_CSV)
        self.assertEqual(report.rows_imported, 30)
        self.assertEqual(report.rows_rejected, 2)
        self.assertEqual(self.storage.count_events(), 30)

    def test_idempotent_import(self):
        """同一文件导入两次 = 导入一次：文件级哈希 + 行级内容哈希双重幂等。"""
        first = self.connector.import_file(self.storage, BILL_CSV)
        self.assertEqual(first.rows_imported, 30)
        second = self.connector.import_file(self.storage, BILL_CSV)
        self.assertTrue(second.skipped_already_imported)
        self.assertEqual(second.rows_imported, 0)
        self.assertEqual(self.storage.count_events(), 30)

    def test_row_level_dedupe(self):
        """即使绕过 imports 日志逐行重放，内容哈希也能保证幂等。"""
        outcome = self.connector.parse_file(BILL_CSV)
        ins1, dup1 = self.storage.insert_events(outcome.events)
        ins2, dup2 = self.storage.insert_events(outcome.events)
        self.assertEqual((ins1, dup1), (30, 0))
        self.assertEqual((ins2, dup2), (0, 30))
        self.assertEqual(self.storage.count_events(), 30)


class ChatExportConnectorTest(unittest.TestCase):
    def setUp(self):
        self.storage = _fresh_storage()
        self.connector = get_connector("chat-export-json")

    def tearDown(self):
        self.storage.close()

    def test_parse_fixture(self):
        outcome = self.connector.parse_file(CHAT_JSON)
        self.assertEqual(len(outcome.events), 25)
        self.assertEqual(len(outcome.rejected), 2)
        _assert_schema_compliance(self, outcome.events)
        kinds = {e.kind for e in outcome.events}
        self.assertEqual(kinds, {"message"})
        self.assertTrue(all(e.amount is None for e in outcome.events))

    def test_idempotent_import(self):
        first = self.connector.import_file(self.storage, CHAT_JSON)
        self.assertEqual(first.rows_imported, 25)
        second = self.connector.import_file(self.storage, CHAT_JSON)
        self.assertTrue(second.skipped_already_imported)
        self.assertEqual(self.storage.count_events(), 25)

    def test_broken_file_rejected(self):
        """整文件解析失败也是拒绝即丢弃：返回报告而不是抛异常中断。"""
        broken = Path(tempfile.mkdtemp(prefix="minedb_broken_")) / "bad.json"
        broken.write_text("{ 这不是合法 JSON", encoding="utf-8")
        outcome = self.connector.parse_file(broken)
        self.assertEqual(len(outcome.events), 0)
        self.assertEqual(len(outcome.rejected), 1)


class CrossConnectorSchemaTest(unittest.TestCase):
    def test_two_sources_same_table(self):
        """两个 connector 进同一张 events 表、同一套 kind 词表。"""
        storage = _fresh_storage()
        try:
            get_connector("wechat-bill-csv").import_file(storage, BILL_CSV)
            get_connector("chat-export-json").import_file(storage, CHAT_JSON)
            self.assertEqual(storage.count_events(), 55)
            cols, rows = storage.query("SELECT DISTINCT source FROM events")
            self.assertEqual({r[0] for r in rows}, {"wechat-bill", "chat-export"})
        finally:
            storage.close()


if __name__ == "__main__":
    unittest.main()
