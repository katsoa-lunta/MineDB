"""connector 插件基类与统一事件模型。

所有数据源（账单、聊天、健康……）接入前都必须折叠成统一事件 schema：
源特有字段一律塞进 payload_json，不许为单一源加顶层列。这样安全闸
只需要守护一张表，Text2SQL 的表结构提示也保持稳定。
"""

from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Event:
    """统一事件。event_time 为 ISO 字符串 'YYYY-MM-DD HH:MM:SS'。"""

    event_time: str
    source: str
    actor: str
    kind: str
    amount: float | None
    payload: dict

    @property
    def payload_json(self) -> str:
        return json.dumps(self.payload, ensure_ascii=False, sort_keys=True)

    @property
    def event_id(self) -> str:
        """内容哈希：同一事件重复导入时靠它去重，实现幂等导入。"""
        canonical = "|".join(
            [
                self.event_time,
                self.source,
                self.actor,
                self.kind,
                str(self.amount),
                self.payload_json,
            ]
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class RejectRecord:
    """解析失败行的留档：拒绝即丢弃，但计入报告可回溯。"""

    line_no: int
    raw: str
    reason: str


@dataclass
class ParseOutcome:
    events: list[Event]
    rejected: list[RejectRecord]


@dataclass
class ImportReport:
    connector: str
    file: str
    rows_total: int
    rows_imported: int
    rows_duplicated: int
    rows_rejected: int
    skipped_already_imported: bool = False
    rejects_sample: list[RejectRecord] = field(default_factory=list)


class Connector(ABC):
    """数据源插件基类。子类只需实现 parse_file 与 source 名。"""

    name: str = "base"
    source: str = "base"

    @abstractmethod
    def parse_file(self, path: str | Path) -> ParseOutcome:
        """解析源文件为统一事件；解析失败行进入 rejected 并跳过。"""

    def import_file(self, storage, path: str | Path) -> ImportReport:
        """幂等导入：同一文件内容再次导入时整文件跳过。"""
        path = Path(path)
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        outcome = self.parse_file(path)
        if storage.get_import(file_hash):
            return ImportReport(
                connector=self.name,
                file=str(path),
                rows_total=len(outcome.events) + len(outcome.rejected),
                rows_imported=0,
                rows_duplicated=len(outcome.events),
                rows_rejected=len(outcome.rejected),
                skipped_already_imported=True,
                rejects_sample=outcome.rejected[:10],
            )
        inserted, duplicated = storage.insert_events(outcome.events)
        storage.record_import(
            file_hash,
            self.name,
            len(outcome.events) + len(outcome.rejected),
            inserted,
            len(outcome.rejected),
        )
        return ImportReport(
            connector=self.name,
            file=str(path),
            rows_total=len(outcome.events) + len(outcome.rejected),
            rows_imported=inserted,
            rows_duplicated=duplicated,
            rows_rejected=len(outcome.rejected),
            skipped_already_imported=False,
            rejects_sample=outcome.rejected[:10],
        )
