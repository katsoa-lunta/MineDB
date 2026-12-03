"""聊天导出 JSON（合成数据）connector。

面向 tools/make_fixture_data.py 生成的编聊天记录，格式：
{"conversation": "...", "messages": [{"time": "...", "sender": "...",
  "type": "text", "content": "..."}]}
每条消息折叠成 kind=message 的统一事件，金额恒为 None。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from .base import Connector, Event, ParseOutcome, RejectRecord

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class ChatExportJsonConnector(Connector):
    name = "chat-export-json"
    source = "chat-export"

    def parse_file(self, path: str | Path) -> ParseOutcome:
        path = Path(path)
        events: list[Event] = []
        rejected: list[RejectRecord] = []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            # 整个文件解析不了也是"拒绝即丢弃"：整文件记一条拒绝，不抛异常中断批处理。
            return ParseOutcome(
                events=[], rejected=[RejectRecord(0, "<file>", f"文件解析失败：{exc}")]
            )
        conversation = str(data.get("conversation", "")).strip() or "未知会话"
        messages = data.get("messages")
        if not isinstance(messages, list):
            return ParseOutcome(
                events=[],
                rejected=[RejectRecord(0, "<file>", "messages 字段缺失或非数组")],
            )
        for idx, msg in enumerate(messages):
            try:
                events.append(self._message_to_event(msg, conversation))
            except (ValueError, TypeError) as exc:
                rejected.append(
                    RejectRecord(
                        line_no=idx + 1, raw=json.dumps(msg, ensure_ascii=False), reason=str(exc)
                    )
                )
        return ParseOutcome(events=events, rejected=rejected)

    def _message_to_event(self, msg: dict, conversation: str) -> Event:
        if not isinstance(msg, dict):
            raise TypeError("消息不是对象")
        time_raw = str(msg.get("time", "")).strip()
        try:
            event_time = datetime.strptime(time_raw, TIME_FORMAT)
        except ValueError:
            raise ValueError(f"time 格式非法：{time_raw!r}") from None
        sender = str(msg.get("sender", "")).strip()
        if not sender:
            raise ValueError("sender 为空")
        msg_type = str(msg.get("type", "text")).strip()
        return Event(
            event_time=event_time.strftime(TIME_FORMAT),
            source=self.source,
            actor=sender,
            kind="message",
            amount=None,
            payload={
                "conversation": conversation,
                "type": msg_type,
                "content": str(msg.get("content", "")),
            },
        )
