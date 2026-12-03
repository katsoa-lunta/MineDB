"""MineDB 存储层方言抽象。

DuckDB 与 sqlite3 的日期函数、幂等插入语法不同，全部集中在这里，
其余代码只面向 Dialect 接口，保证两个后端行为一致。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Dialect:
    """SQL 方言：把存储后端差异收敛成少量表达式生成方法。"""

    name: str  # "duckdb" 或 "sqlite"

    def month_expr(self, column: str) -> str:
        """按月汇总用的月份表达式。

        events 入库时预计算了 month 派生列（YYYY-MM，见 schema/migrations/
        m0003_month_column.py），1M 行量级下直接引用它比重算日期函数快得多。
        """
        _ = column
        return "month"

    def day_expr(self, column: str) -> str:
        if self.name == "duckdb":
            return f"strftime(CAST({column} AS TIMESTAMP), '%Y-%m-%d')"
        return f"strftime('%Y-%m-%d', {column})"

    def recent_days_where(self, column: str, days: int) -> str:
        """最近 N 天的过滤条件（基于当前时间）。"""
        if self.name == "duckdb":
            return f"CAST({column} AS TIMESTAMP) >= CAST(now() AS TIMESTAMP) - INTERVAL {days} DAY"
        return f"{column} >= datetime('now', '-{days} days')"

    def insert_or_ignore(self, table: str, columns: list[str], rows: int = 1) -> str:
        """幂等插入：主键冲突时静默跳过，靠内容哈希实现导入去重。

        DuckDB 的 executemany + ON CONFLICT 会逐行走冲突检查，慢两个数量级；
        多行 VALUES 单语句执行是实测可行的替代方案。
        """
        cols = ", ".join(columns)
        one = "(" + ", ".join(["?"] * len(columns)) + ")"
        placeholders = ", ".join([one] * rows)
        if self.name == "duckdb":
            return f"INSERT INTO {table} ({cols}) VALUES {placeholders} ON CONFLICT DO NOTHING"
        return f"INSERT OR IGNORE INTO {table} ({cols}) VALUES {placeholders}"


DUCKDB = Dialect("duckdb")
SQLITE = Dialect("sqlite")
