"""迁移测试：旧库 → 迁移 → 新库的形状断言，以及回滚。

不许"直接改建表语句让老用户删库重来"——每条迁移都必须可前滚、可回滚。
"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import tempfile
import unittest
from pathlib import Path

from minedb.migrate import current_version, migrate_down, migrate_up
from minedb.storage import EVENT_COLUMNS, Storage

EXPECTED_EVENTS_COLUMNS = EVENT_COLUMNS
EXPECTED_IMPORTS_COLUMNS = [
    "file_sha256",
    "connector",
    "imported_at",
    "rows_total",
    "rows_imported",
    "rows_rejected",
]
ALL_MIGRATIONS = ["m0001_init", "m0002_imports_log", "m0003_month_column"]


def _fresh_storage():
    tmp = tempfile.mkdtemp(prefix="minedb_mig_")
    return Storage.open(path=str(Path(tmp) / "w.duckdb"))


class MigrationShapeTest(unittest.TestCase):
    def setUp(self):
        self.storage = _fresh_storage()

    def tearDown(self):
        self.storage.close()

    def test_empty_db_starts_at_version_zero(self):
        self.assertEqual(current_version(self.storage), "0")
        self.assertFalse(self.storage.table_exists("events"))

    def test_migrate_up_creates_expected_shape(self):
        """旧库（空库）→ 迁移 → 新库形状断言。"""
        executed = migrate_up(self.storage)
        self.assertEqual(executed, ALL_MIGRATIONS)
        self.assertEqual(current_version(self.storage), "m0003_month_column")
        self.assertTrue(self.storage.table_exists("events"))
        self.assertTrue(self.storage.table_exists("imports"))
        self.assertEqual(self.storage.columns_of("events"), EXPECTED_EVENTS_COLUMNS)
        self.assertEqual(self.storage.columns_of("imports"), EXPECTED_IMPORTS_COLUMNS)

    def test_rollback_latest(self):
        """回滚只动该迁移新增的结构，不动既有数据。"""
        migrate_up(self.storage)
        rolled = migrate_down(self.storage, steps=1)
        self.assertEqual(rolled, ["m0003_month_column"])
        self.assertTrue(self.storage.table_exists("events"))
        self.assertTrue(self.storage.table_exists("imports"))
        self.assertEqual(
            self.storage.columns_of("events"),
            [c for c in EXPECTED_EVENTS_COLUMNS if c != "month"],
        )
        self.assertEqual(current_version(self.storage), "m0002_imports_log")

    def test_rollback_all(self):
        migrate_up(self.storage)
        rolled = migrate_down(self.storage, steps=len(ALL_MIGRATIONS))
        self.assertEqual(rolled, ALL_MIGRATIONS[::-1])
        self.assertFalse(self.storage.table_exists("events"))
        self.assertEqual(current_version(self.storage), "0")

    def test_data_survives_rollback_of_later_migration(self):
        """老用户的数据在回滚晚迁移时不受影响。"""
        migrate_up(self.storage)
        from tools.make_fixture_data import generate_events

        self.storage.insert_events(generate_events(50))
        migrate_down(self.storage, steps=1)
        self.assertEqual(self.storage.count_events(), 50)

    def test_re_migrate_idempotent(self):
        """前滚-回滚-再前滚，形状必须一致。"""
        migrate_up(self.storage)
        migrate_down(self.storage, steps=len(ALL_MIGRATIONS))
        migrate_up(self.storage)
        self.assertEqual(self.storage.columns_of("events"), EXPECTED_EVENTS_COLUMNS)
        self.assertEqual(self.storage.columns_of("imports"), EXPECTED_IMPORTS_COLUMNS)


if __name__ == "__main__":
    unittest.main()
