"""schema 迁移机制：顺序前滚、逐条回滚，带形状断言。

不许"直接改建表语句让老用户删库重来"——那是人家的全部数据。
每条迁移必须可前滚、可回滚；回滚只动该迁移新增的结构，不动数据。
"""

from __future__ import annotations

from datetime import datetime

from schema.migrations import MIGRATIONS


class MigrationError(Exception):
    pass


def current_versions(storage) -> list[str]:
    """已应用的迁移版本（按版本号顺序）。"""
    if not storage.table_exists("schema_migrations"):
        return []
    rows = storage.query("SELECT version FROM schema_migrations ORDER BY version")[1]
    return [r[0] for r in rows]


def current_version(storage) -> str:
    versions = current_versions(storage)
    return versions[-1] if versions else "0"


def migrate_up(storage) -> list[str]:
    """前滚到最新版本，返回本次实际执行的迁移版本列表。"""
    applied = set(current_versions(storage))
    executed = []
    for migration in MIGRATIONS:
        if migration.VERSION in applied:
            continue
        migration.up(storage)
        _record(storage, migration.VERSION)
        executed.append(migration.VERSION)
    return executed


def _record(storage, version: str) -> None:
    storage.execute(
        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
        (version, datetime.now().isoformat(timespec="seconds")),
    )


def migrate_down(storage, steps: int = 1) -> list[str]:
    """回滚最近 steps 条迁移，返回本次回滚的版本列表。"""
    rolled_back = []
    for _ in range(steps):
        applied = current_versions(storage)
        if not applied:
            break
        latest = applied[-1]
        migration = next((m for m in MIGRATIONS if m.VERSION == latest), None)
        if migration is None:
            raise MigrationError(f"找不到迁移脚本：{latest}")
        migration.down(storage)
        storage.execute("DELETE FROM schema_migrations WHERE version = ?", (latest,))
        rolled_back.append(latest)
    return rolled_back


def ensure_latest(storage) -> None:
    """确保库已迁移到最新版本（CLI/测试入口统一走这里建结构）。"""
    migrate_up(storage)
