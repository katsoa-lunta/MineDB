# 统一事件 schema

MineDB 把所有数据源（账单、聊天、健康、听歌……）折叠成一张 `events` 表。
源特有字段只允许进 `payload_json`，**不许为单一源加顶层列**——这样
安全闸只需守护一张表，Text2SQL 的表结构提示也保持稳定。

| 列 | 类型 | 说明 |
| --- | --- | --- |
| event_id | VARCHAR 主键 | 内容哈希（sha256），幂等导入靠它去重 |
| event_time | VARCHAR | ISO 时间 `YYYY-MM-DD HH:MM:SS` |
| source | VARCHAR | 数据源标识，如 `wechat-bill`、`chat-export` |
| actor | VARCHAR | 参与者（交易对方 / 消息发送者等） |
| kind | VARCHAR | 事件类型，词表：`expense` / `income` / `transfer` / `message` |
| amount | DOUBLE 可空 | 金额（元）；非交易类事件为 NULL |
| payload_json | VARCHAR | 源特有字段的 JSON（排序键序列化，哈希稳定） |
| month | VARCHAR | 派生列 `YYYY-MM`（入库时预计算，供按月汇总直接引用） |

## kind 词表

- `expense`：支出（amount 为正数）
- `income`：收入（amount 为正数）
- `transfer`：转账/不计收支（amount 为正数）
- `message`：消息类事件（amount 恒为 NULL）

新增 kind 必须先扩展词表并写进本文档，再改 connector。

## 迁移

`schema/migrations/` 下是顺序迁移脚本（`m0001_init`、`m0002_imports_log`、
`m0003_month_column`），每条都可前滚、可回滚；执行机制见 `minedb/migrate.py`。
