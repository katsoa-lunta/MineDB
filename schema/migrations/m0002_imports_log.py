"""m0002_imports_log：创建导入日志表与常用索引。

imports 表记录文件级哈希，支撑"同一文件再导入=整文件跳过"的快速幂等；
索引为高频的 kind 过滤加速。回滚时全部原样删除，不动 events 数据。
"""

VERSION = "m0002_imports_log"

DDL_IMPORTS = """
CREATE TABLE IF NOT EXISTS imports (
    file_sha256 VARCHAR PRIMARY KEY,
    connector VARCHAR NOT NULL,
    imported_at VARCHAR NOT NULL,
    rows_total INTEGER,
    rows_imported INTEGER,
    rows_rejected INTEGER
)
"""


def up(storage) -> None:
    storage.execute(DDL_IMPORTS.strip())
    storage.execute("CREATE INDEX idx_events_kind ON events(kind)")
    storage.execute("CREATE INDEX idx_events_time ON events(event_time)")


def down(storage) -> None:
    storage.execute("DROP INDEX idx_events_time")
    storage.execute("DROP INDEX idx_events_kind")
    storage.execute("DROP TABLE imports")
