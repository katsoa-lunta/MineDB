"""迁移 0003：为 events 增加预计算的 month 列（YYYY-MM）。

1M 行量级下，按月汇总若每次都 strftime(CAST(event_time AS TIMESTAMP)) 重算，
在普通笔记本上会逼近 500ms 红线；入库时预计算派生列可把按月聚合压到 100ms 级。
回滚直接 DROP COLUMN（DuckDB 与 sqlite3 均支持）。
"""

VERSION = "m0003_month_column"


def up(storage):
    storage.execute("ALTER TABLE events ADD COLUMN month VARCHAR")
    storage.execute("UPDATE events SET month = substr(event_time, 1, 7) WHERE month IS NULL")


def down(storage):
    # DuckDB 不允许在仍有索引依赖的表上 DROP COLUMN，先暂卸 m0002 的索引，
    # 删列后再原样重建，保证回滚后的形状与 m0002 完成态一致。
    storage.execute("DROP INDEX idx_events_time")
    storage.execute("DROP INDEX idx_events_kind")
    storage.execute("ALTER TABLE events DROP COLUMN month")
    storage.execute("CREATE INDEX idx_events_kind ON events(kind)")
    storage.execute("CREATE INDEX idx_events_time ON events(event_time)")
