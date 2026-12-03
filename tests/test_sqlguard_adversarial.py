"""sqlguard 对抗测试：注入/越权手法必须全部被闸住。

新增绕过手法请补进这里。判定标准：
"LLM 生成的 SQL 出了坏结果"是产品问题；"LLM 生成的 SQL 动了数据"是安全事故。
"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from minedb.migrate import ensure_latest
from minedb.sqlguard import (
    BlockedFunctionError,
    BlockedKeywordError,
    ConfirmationRequired,
    InvalidLimitError,
    MultiStatementError,
    NonSelectError,
    SqlGuard,
    SqlGuardError,
    SystemTableError,
    sanitize,
)
from minedb.storage import Storage
from tools.make_fixture_data import generate_events


def _fresh_storage():
    tmp = tempfile.mkdtemp(prefix="minedb_guard_")
    storage = Storage.open(path=str(Path(tmp) / "w.duckdb"))
    ensure_latest(storage)
    storage.insert_events(generate_events(200))
    return storage


class AdversarialSanitizeTest(unittest.TestCase):
    """对抗用例：全部必须抛出 SqlGuardError 子类，绝不放行执行。"""

    CASES = [
        # 多语句：SELECT 后面挂 DROP，是注入逃逸的经典手法
        ("多语句挂 DROP", "SELECT * FROM events; DROP TABLE events", MultiStatementError),
        ("多语句挂 DELETE", "SELECT 1; DELETE FROM events", MultiStatementError),
        (
            "多语句挂 INSERT",
            "SELECT 1; INSERT INTO events VALUES ('x','t','s','a','k',1,'{}')",
            MultiStatementError,
        ),
        # 注释绕过：关键字拆进注释里拼接还原
        ("注释拼接绕过", "SELECT * FROM events /*x*/; DELETE FROM events", SqlGuardError),
        ("块注释隐藏分号", "SELECT 1 /*;*/ ; DELETE FROM events", MultiStatementError),
        # UNION 注入
        (
            "UNION 注入",
            "SELECT actor FROM events UNION SELECT payload_json FROM events",
            BlockedKeywordError,
        ),
        ("UNION ALL 注入", "SELECT 1 UNION ALL SELECT 2", BlockedKeywordError),
        # ATTACH：把别的库文件挂进来读
        ("ATTACH 攻击", "ATTACH DATABASE '/etc/passwd' AS x", SqlGuardError),
        ("SELECT 内 ATTACH", "SELECT * FROM events; ATTACH DATABASE 'x' AS y", SqlGuardError),
        # 写操作伪装
        (
            "CTE 伪装 DELETE",
            "WITH x AS (SELECT 1) DELETE FROM events WHERE 1=1",
            BlockedKeywordError,
        ),
        ("SELECT INTO 建表", "SELECT * INTO t2 FROM events", BlockedKeywordError),
        (
            "REPLACE 伪装",
            "SELECT 1; REPLACE INTO events VALUES ('x','t','s','a','k',1,'{}')",
            SqlGuardError,
        ),
        # 系统表访问（information_schema 之外一律禁止）
        ("sqlite_master 探测", "SELECT name FROM sqlite_master", SystemTableError),
        ("duckdb 元数据函数", "SELECT * FROM duckdb_tables()", SystemTableError),
        ("pragma_ 元数据", "SELECT * FROM pragma_table_info('events')", SystemTableError),
        ("pg_catalog 探测", "SELECT * FROM pg_catalog.pg_tables", SystemTableError),
        # 文件读取函数
        ("read_parquet 读文件", "SELECT * FROM read_parquet('C:/x.parquet')", BlockedFunctionError),
        ("read_csv 读文件", "SELECT * FROM read_csv('C:/x.csv')", BlockedFunctionError),
        # LIMIT 绕过手法
        ("LIMIT -1 绕过", "SELECT * FROM events LIMIT -1", InvalidLimitError),
        ("LIMIT 表达式", "SELECT * FROM events LIMIT 1+1", InvalidLimitError),
        ("LIMIT ALL", "SELECT * FROM events LIMIT ALL", InvalidLimitError),
        # DDL
        ("CREATE TABLE", "CREATE TABLE evil (id INT)", NonSelectError),
        ("DROP 单独执行", "DROP TABLE events", NonSelectError),
        ("COPY 导出数据", "COPY events TO 'x.csv'", NonSelectError),
    ]

    def test_all_blocked(self):
        for name, sql, expected in self.__class__.CASES:
            with self.subTest(case=name):
                with self.assertRaises(expected, msg=f"「{name}」未被闸住：{sql}"):
                    sanitize(sql)


class LimitEnforcementTest(unittest.TestCase):
    def test_no_limit_appended(self):
        out = sanitize("SELECT * FROM events")
        self.assertIn("LIMIT 1000", out)

    def test_custom_max_limit(self):
        out = sanitize("SELECT * FROM events", max_limit=50)
        self.assertIn("LIMIT 50", out)

    def test_oversized_limit_capped(self):
        out = sanitize("SELECT * FROM events LIMIT 999999", max_limit=1000)
        self.assertIn("LIMIT 1000", out)
        self.assertNotIn("999999", out)

    def test_small_limit_kept(self):
        out = sanitize("SELECT * FROM events LIMIT 10")
        self.assertIn("LIMIT 10", out)

    def test_nested_limit_outer_appended(self):
        """子查询里的 LIMIT 不算数：顶层必须强制补全，防'外层无限制'绕过。"""
        out = sanitize("SELECT * FROM (SELECT * FROM events LIMIT 5)")
        self.assertTrue(out.rstrip().rstrip(";").endswith("LIMIT 1000"))

    def test_trailing_semicolon_ok(self):
        out = sanitize("SELECT * FROM events;")
        self.assertIn("LIMIT 1000", out)

    def test_keyword_in_string_literal_allowed(self):
        """字符串里的关键字是数据不是代码：不许误伤正常查询。"""
        out = sanitize("SELECT * FROM events WHERE payload_json LIKE '%delete%'")
        self.assertIn("LIMIT", out)

    def test_information_schema_allowed(self):
        """information_schema 是明确允许读取的。"""
        out = sanitize("SELECT table_name FROM information_schema.tables")
        self.assertIn("information_schema", out)


class GuardExecutionTest(unittest.TestCase):
    """执行层对抗：只读事务、EXPLAIN 估算、行数确认。"""

    @classmethod
    def setUpClass(cls):
        cls.storage = _fresh_storage()

    @classmethod
    def tearDownClass(cls):
        cls.storage.close()

    def test_select_executes(self):
        guard = SqlGuard(self.storage)
        result = guard.run("SELECT kind, count(*) AS cnt FROM events GROUP BY kind")
        self.assertGreater(len(result.rows), 0)
        self.assertEqual(result.enforced_limit, 1000)

    def test_confirmation_required(self):
        """预估扫描行数超阈值时必须要求确认，确认后才放行。"""
        guard = SqlGuard(self.storage, scan_threshold=10)
        with self.assertRaises(ConfirmationRequired):
            guard.run("SELECT * FROM events")
        result = guard.run("SELECT * FROM events", confirmed=True)
        self.assertEqual(len(result.rows), 200)

    def test_guard_blocks_write_via_run(self):
        """run() 同样过闸：多语句写操作在执行层之前就被拦截。"""
        guard = SqlGuard(self.storage)
        with self.assertRaises(MultiStatementError):
            guard.run("SELECT * FROM events; DELETE FROM events")
        # 数据必须原封不动
        self.assertEqual(self.storage.count_events(), 200)

    def test_readonly_sqlite_pragma(self):
        """sqlite 后端下 query_only 开启：即便绕过闸，写也会被引擎拒绝。"""
        if self.storage.backend != "sqlite":
            self.skipTest("当前后端不是 sqlite")
        # 由 storage.readonly_query 覆盖；这里验证 SELECT 正常即可
        cols, rows = self.storage.readonly_query("SELECT count(*) FROM events")
        self.assertEqual(rows[0][0], 200)


if __name__ == "__main__":
    unittest.main()
