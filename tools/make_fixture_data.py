"""合成测试数据生成器：一切 fixture 都是编造的，绝不来自真实个人数据。

- wechat_bill_synthetic.csv：合成账单（含 2 行故意造坏的记录，验证拒绝即丢弃）
- chat_export_synthetic.json：合成聊天导出（含 2 条故意造坏的记录）
- generate_events(n)：基准测试用的合成事件流

商户名、昵称均为"商户X001/朋友甲"这类占位符，任何真实数据衍生物都不得入库。
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from connectors.base import Event  # noqa: E402

MERCHANTS = [f"商户{ch}{i:03d}" for ch in "甲乙丙丁" for i in range(1, 6)]
PEERS = ["朋友甲", "朋友乙", "同事丙", "家人丁", "邻居戊"]
PAY_METHODS = ["零钱", "储蓄卡A", "信用卡B"]
TRADE_TYPES = ["消费", "转账", "红包"]
REMARKS = ["测试备注", "合成数据", "样本记录"]
CHAT_TYPES = ["text", "text", "image", "link"]
CHAT_CONTENTS = [
    "合成的聊天内容",
    "今晚吃什么",
    "周末去爬山吗",
    "收到，谢谢",
    "这是一条测试消息",
]

FIXTURE_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def synth_bill_rows(rng: random.Random, n: int = 30) -> list[dict]:
    base = datetime(2024, 1, 1, 8, 0, 0)
    rows = []
    for i in range(n):
        dt = base + timedelta(days=i % 90, hours=i % 11, minutes=i % 50)
        direction = rng.choices(["支出", "收入", "不计收支"], weights=[70, 20, 10])[0]
        rows.append(
            {
                "交易时间": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "交易类型": rng.choice(TRADE_TYPES),
                "交易对方": rng.choice(MERCHANTS + PEERS),
                "收/支": direction,
                "金额(元)": f"{rng.uniform(1, 500):.2f}",
                "支付方式": rng.choice(PAY_METHODS),
                "备注": rng.choice(REMARKS),
            }
        )
    return rows


def write_bill_csv(path: Path, rng: random.Random) -> None:
    rows = synth_bill_rows(rng, n=30)
    fieldnames = ["交易时间", "交易类型", "交易对方", "收/支", "金额(元)", "支付方式", "备注"]
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        # 两行故意造坏：时间格式非法、金额非法，验证"拒绝即丢弃"
        writer.writerow(
            {
                "交易时间": "2024年1月1日",
                "交易类型": "消费",
                "交易对方": "商户甲001",
                "收/支": "支出",
                "金额(元)": "12.00",
                "支付方式": "零钱",
                "备注": "坏行-时间",
            }
        )
        writer.writerow(
            {
                "交易时间": "2024-03-01 12:00:00",
                "交易类型": "消费",
                "交易对方": "商户甲001",
                "收/支": "支出",
                "金额(元)": "不是数字",
                "支付方式": "零钱",
                "备注": "坏行-金额",
            }
        )


def write_chat_json(path: Path, rng: random.Random) -> None:
    base = datetime(2024, 2, 1, 9, 0, 0)
    messages = []
    for i in range(25):
        dt = base + timedelta(hours=i % 72, minutes=i % 45)
        messages.append(
            {
                "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "sender": rng.choice(PEERS),
                "type": rng.choice(CHAT_TYPES),
                "content": rng.choice(CHAT_CONTENTS) + f" #{i}",
            }
        )
    # 两条故意造坏：时间非法、sender 为空
    messages.append({"time": "2024/2/1", "sender": "朋友甲", "type": "text", "content": "坏-时间"})
    messages.append(
        {"time": "2024-02-02 10:00:00", "sender": "", "type": "text", "content": "坏-人"}
    )
    data = {"conversation": "合成群聊A", "messages": messages}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def generate_events(n: int, seed: int = 42) -> list[Event]:
    """基准测试用合成事件流：三种 kind 混合，金额带少量波动。"""
    rng = random.Random(seed)
    base = datetime(2024, 1, 1)
    events = []
    for i in range(n):
        dt = base + timedelta(seconds=int(rng.uniform(0, 300 * 24 * 3600)))
        kind = rng.choices(["expense", "income", "transfer", "message"], weights=[60, 20, 10, 10])[
            0
        ]
        amount = None if kind == "message" else round(rng.uniform(1, 800), 2)
        events.append(
            Event(
                event_time=dt.strftime("%Y-%m-%d %H:%M:%S"),
                source="bench",
                actor=rng.choice(MERCHANTS + PEERS),
                kind=kind,
                amount=amount,
                payload={"seq": i, "synthetic": True},
            )
        )
    return events


def main() -> None:
    parser = argparse.ArgumentParser(description="生成合成测试数据（全部为编造数据）")
    parser.add_argument("--out", default=str(FIXTURE_DIR), help="输出目录")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    bill = out / "wechat_bill_synthetic.csv"
    chat = out / "chat_export_synthetic.json"
    write_bill_csv(bill, rng)
    write_chat_json(chat, rng)
    print(f"已生成合成 fixture：{bill}、{chat}（全部为编造数据）")


if __name__ == "__main__":
    main()
