"""微信账单 CSV（合成数据）connector。

只面向 tools/make_fixture_data.py 生成的编造账单，列格式为：
交易时间,交易类型,交易对方,收/支,金额(元),支付方式,备注
解析失败的行计入 rejected 并跳过，绝不中断整批导入。
"""

from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

from .base import Connector, Event, ParseOutcome, RejectRecord

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# 收/支 → 统一事件 kind。kind 词表是全局的，不许为单一源造顶层列。
KIND_MAP = {
    "支出": "expense",
    "收入": "income",
    "不计收支": "transfer",
}


class WechatBillCsvConnector(Connector):
    name = "wechat-bill-csv"
    source = "wechat-bill"

    def parse_file(self, path: str | Path) -> ParseOutcome:
        path = Path(path)
        events: list[Event] = []
        rejected: list[RejectRecord] = []
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader, start=2):  # 第 1 行是表头
                raw = ",".join(str(v) for v in row.values())
                try:
                    event = self._row_to_event(row)
                except ValueError as exc:
                    rejected.append(RejectRecord(line_no=idx, raw=raw, reason=str(exc)))
                    continue
                events.append(event)
        return ParseOutcome(events=events, rejected=rejected)

    def _row_to_event(self, row: dict) -> Event:
        time_raw = (row.get("交易时间") or "").strip()
        try:
            event_time = datetime.strptime(time_raw, TIME_FORMAT)
        except ValueError:
            raise ValueError(f"交易时间格式非法：{time_raw!r}") from None
        direction = (row.get("收/支") or "").strip()
        if direction not in KIND_MAP:
            raise ValueError(f"收/支取值非法：{direction!r}")
        try:
            amount = float((row.get("金额(元)") or "").strip())
        except ValueError:
            raise ValueError(f"金额非法：{row.get('金额(元)')!r}") from None
        if amount < 0:
            raise ValueError("金额为负数")
        actor = (row.get("交易对方") or "").strip()
        if not actor:
            raise ValueError("交易对方为空")
        return Event(
            event_time=event_time.strftime(TIME_FORMAT),
            source=self.source,
            actor=actor,
            kind=KIND_MAP[direction],
            amount=amount,
            payload={
                "direction": direction,
                "trade_type": (row.get("交易类型") or "").strip(),
                "pay_method": (row.get("支付方式") or "").strip(),
                "remark": (row.get("备注") or "").strip(),
            },
        )
