"""m0001_init：创建统一事件表与迁移记录表。

事件表是全局唯一的顶层结构：源特有字段一律进 payload_json，
不为任何单一数据源加顶层列，这样安全闸只需守护一张表。
"""

VERSION = "m0001_init"

DDL_EVENTS = """
CREATE TABLE IF NOT EXISTS events (
    event_id VARCHAR PRIMARY KEY,
    event_time VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    actor VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    amount DOUBLE,
    payload_json VARCHAR
)
"""

DDL_SCHEMA_MIGRATIONS = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version VARCHAR PRIMARY KEY,
    applied_at VARCHAR NOT NULL
)
"""


def up(storage) -> None:
    storage.execute(DDL_EVENTS.strip())
    storage.execute(DDL_SCHEMA_MIGRATIONS.strip())


def down(storage) -> None:
    storage.execute("DROP TABLE events")
    # schema_migrations 是迁移机制自身的账本，保留不删
