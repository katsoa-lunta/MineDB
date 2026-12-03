"""MineDB 存储层：统一事件表落库与常用聚合查询。

优先使用 DuckDB（嵌入式列存，分析型聚合更快）；pip 装不上 DuckDB 时
回退到标准库 sqlite3，两者共用同一份建表 SQL 与事件接口，保证离线环境
也能全量跑通测试。
"""

from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from . import config
from .dialect import DUCKDB, SQLITE, Dialect

EVENT_COLUMNS = [
    "event_id",
    "event_time",
    "source",
    "actor",
    "kind",
    "amount",
    "payload_json",
    "month",
]


class StorageError(Exception):
    """存储层统一异常。"""


def _detect_backend(preferred: str | None) -> str:
    if preferred:
        return preferred
    try:
        import duckdb  # noqa: F401

        return "duckdb"
    except ImportError:
        return "sqlite"


class Storage:
    """仓库连接封装。事件表结构由 schema/migrations 管理，这里只管读写。"""

    def __init__(self, conn, backend: str, path: str):
        self._conn = conn
        self.backend = backend
        self.path = path
        self.dialect: Dialect = DUCKDB if backend == "duckdb" else SQLITE

    @classmethod
    def open(cls, path: str | None = None, backend: str | None = None) -> Storage:
        backend = _detect_backend(backend)
        if path is None:
            default = config.warehouse_path(backend)
            default.parent.mkdir(parents=True, exist_ok=True)
            path = str(default)
        if backend == "duckdb":
            import duckdb

            conn = duckdb.connect(path)
        elif backend == "sqlite":
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path)
        else:
            raise StorageError(f"未知后端：{backend}")
        return cls(conn, backend, path)

    # ---------- 基础读写 ----------

    def execute(self, sql: str, params: tuple | None = None) -> None:
        self._conn.execute(sql, params or ())

    def query(self, sql: str, params: tuple | None = None) -> tuple[list[str], list[tuple]]:
        cur = self._conn.execute(sql, params or ())
        columns = [d[0] for d in cur.description] if cur.description else []
        return columns, cur.fetchall()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Storage:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ---------- 事件写入（幂等） ----------

    def insert_events(self, events) -> tuple[int, int]:
        """按内容哈希去重插入，返回 (新增条数, 重复条数)。

        幂等性靠每行事件的内容哈希：先取出已有 event_id 集合，在 Python 侧
        过滤（含批内去重）后批量写入。DuckDB 大批量时走 CSV 暂存 + COPY 快速
        通道——实测逐行参数绑定比 COPY 慢两个数量级。
        """
        events = list(events)
        if not events:
            return 0, 0
        existing = {row[0] for row in self.query("SELECT event_id FROM events")[1]}
        fresh: list[tuple] = []
        seen: set[str] = set()
        for event in events:
            event_id = event.event_id
            if event_id in existing or event_id in seen:
                continue
            seen.add(event_id)
            fresh.append(
                (
                    event_id,
                    event.event_time,
                    event.source,
                    event.actor,
                    event.kind,
                    event.amount,
                    event.payload_json,
                    event.event_time[:7],
                )
            )
        if not fresh:
            return 0, len(events)
        if self.backend == "duckdb" and len(fresh) >= 500:
            self._insert_via_csv(fresh)
        else:
            one = "(" + ", ".join(["?"] * len(EVENT_COLUMNS)) + ")"
            chunk = 500
            for start in range(0, len(fresh), chunk):
                part = fresh[start : start + chunk]
                placeholders = ", ".join([one] * len(part))
                flat = tuple(value for row in part for value in row)
                self._conn.execute(f"INSERT INTO events VALUES {placeholders}", flat)
        return len(fresh), len(events) - len(fresh)

    def _insert_via_csv(self, rows: list[tuple]) -> None:
        """duckdb 大批量写入：CSV 暂存 + read_csv 批量装载。"""
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", newline="", encoding="utf-8", delete=False
        ) as fh:
            csv.writer(fh).writerows(rows)
            csv_path = Path(fh.name)
        try:
            sql_path = str(csv_path).replace("\\", "/").replace("'", "''")
            self._conn.execute(
                f"INSERT INTO events SELECT * FROM read_csv('{sql_path}', header=false, "
                "columns={'event_id':'VARCHAR','event_time':'VARCHAR','source':'VARCHAR',"
                "'actor':'VARCHAR','kind':'VARCHAR','amount':'DOUBLE',"
                "'payload_json':'VARCHAR','month':'VARCHAR'})"
            )
        finally:
            csv_path.unlink(missing_ok=True)

    def count_events(self) -> int:
        if not self.table_exists("events"):
            return 0
        return self.query("SELECT count(*) FROM events")[1][0][0]

    # ---------- 导入日志（文件级幂等记忆） ----------

    def record_import(
        self,
        file_sha256: str,
        connector: str,
        rows_total: int,
        rows_imported: int,
        rows_rejected: int,
    ) -> None:
        sql = self.dialect.insert_or_ignore(
            "imports",
            [
                "file_sha256",
                "connector",
                "imported_at",
                "rows_total",
                "rows_imported",
                "rows_rejected",
            ],
        )
        self._conn.execute(
            sql,
            (
                file_sha256,
                connector,
                datetime.now().isoformat(timespec="seconds"),
                rows_total,
                rows_imported,
                rows_rejected,
            ),
        )

    def get_import(self, file_sha256: str) -> tuple | None:
        if not self.table_exists("imports"):
            return None
        rows = self.query(
            "SELECT file_sha256, connector, imported_at FROM imports WHERE file_sha256 = ?",
            (file_sha256,),
        )[1]
        return rows[0] if rows else None

    # ---------- 只读执行（供 sqlguard 调用） ----------

    def readonly_query(self, sql: str) -> tuple[list[str], list[tuple]]:
        """在只读约束下执行查询。

        sqlite 用 PRAGMA query_only 硬性禁止写入；DuckDB 没有等价开关，
        用显式事务 + 回滚兜底：即使安全闸被绕过，任何写效果也不会落盘。
        """
        if self.backend == "sqlite":
            self._conn.execute("PRAGMA query_only = ON")
            try:
                cur = self._conn.execute(sql)
                columns = [d[0] for d in cur.description] if cur.description else []
                rows = cur.fetchall()
            finally:
                self._conn.execute("PRAGMA query_only = OFF")
            return columns, rows
        cur = self._conn.cursor()
        cur.execute("BEGIN TRANSACTION")
        try:
            cur.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchall()
        finally:
            cur.execute("ROLLBACK")
        return columns, rows

    def explain(self, sql: str) -> str:
        """返回执行计划文本，供安全闸估算扫描行数。"""
        if self.backend == "duckdb":
            rows = self._conn.execute(f"EXPLAIN {sql}").fetchall()
            return "\n".join(str(cell) for row in rows for cell in row)
        rows = self._conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
        return "\n".join(str(row[-1]) for row in rows)

    # ---------- 形状断言辅助（迁移测试用） ----------

    def table_exists(self, table: str) -> bool:
        if self.backend == "duckdb":
            rows = self.query(
                "SELECT table_name FROM information_schema.tables WHERE table_name = ?",
                (table,),
            )[1]
            return bool(rows)
        rows = self.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = ?", (table,)
        )[1]
        return bool(rows)

    def columns_of(self, table: str) -> list[str]:
        if self.backend == "duckdb":
            rows = self.query(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = ? ORDER BY ordinal_position",
                (table,),
            )[1]
            return [r[0] for r in rows]
        rows = self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        return [r[1] for r in rows]

    def monthly_totals(self, kind: str | None = None) -> list[tuple]:
        where = "WHERE kind = ?" if kind else ""
        params = (kind,) if kind else None
        month = self.dialect.month_expr("event_time")
        sql = (
            f"SELECT {month} AS month, sum(amount) AS total, count(*) AS cnt "
            f"FROM events {where} GROUP BY month ORDER BY month"
        )
        return self.query(sql, params)[1]


def event_payload(payload: dict) -> str:
    """payload 序列化统一入口：排序键保证内容哈希稳定。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)
