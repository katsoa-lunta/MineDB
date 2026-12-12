# MineDB · 个人数据仓库 + Text2SQL

[English](README.md) | **简体中文**

![Python 3.10+](https://img.shields.io/badge/Python-%3E%3D3.10-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellowgreen.svg)](LICENSE)
![local-first](https://img.shields.io/badge/local--first-offline%20by%20default-0A7E8C)

> **你的个人数据仓库。DuckDB + Text2SQL + 硬性 SQL 安全闸——数据不出本机。**

MineDB 是**单机自用**的本地工具：把聊天、账单、健康、听歌等多源导出数据统一抽象成事件流，
存进本机 DuckDB（装不上时回退 sqlite3），用自然语言提问、生成 SQL 出图表。

**数据不出本机。** 默认的 Text2SQL 是离线规则实现（不联网、零依赖）；只有你显式配置的
LLM 接口会看到**表结构和你写的问题**——不是数据本身。

## Local Privacy Toolbox 系列项目

| 项目 | 用途 |
| --- | --- |
| [ChatScope](https://github.com/katsoa-lunta/ChatScope) | 聊天导出的语义搜索 |
| [VoiceTrail](https://github.com/katsoa-lunta/VoiceTrail) | 本地语音消息转写与分析 |
| **[MineDB](https://github.com/katsoa-lunta/MineDB)** | **个人数据仓库 + 带硬性 SQL 安全闸的 Text2SQL（本项目）** |
| [GroupGraph](https://github.com/katsoa-lunta/GroupGraph) | 群聊社交关系图分析 |
| [PhotoNest](https://github.com/katsoa-lunta/PhotoNest) | 本地智能相册 |
| [MiniMe](https://github.com/katsoa-lunta/MiniMe) | 微调一个模仿你聊天风格的数字分身 |

![MineDB 使用合成数据运行真实离线 Text2SQL 查询，并在执行前拦截注入 SQL](docs/demo.png)

*图片由离线规则引擎在合成 fixture 上真实查询生成，并包含一次真实的 `sqlguard` 拦截。安装 Pillow 后运行 `python tools/make_demo_image.py` 可复现。*

## 安装

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -e ".[dev,duckdb]"  # duckdb 可选：装不上自动回退 sqlite3
```

- 最低支持 Python 3.10。
- 不需要 Docker、不需要服务进程，嵌入式存储开箱即用。

## 快速开始

```bash
# 生成合成测试数据（全部为编造数据）
python tools/make_fixture_data.py

# 导入数据源（幂等：同一文件导入两次 = 导入一次）
python -m minedb import wechat-bill-csv tests/fixtures/wechat_bill_synthetic.csv
python -m minedb import chat-export-json tests/fixtures/chat_export_synthetic.json

# 自然语言提问（默认离线规则 Text2SQL，SQL 过安全闸后执行）
python -m minedb ask "每月支出汇总"
python -m minedb ask "TOP 10 交易对方" --html report.html

# 显式使用真实 LLM（需先按下文配置；SQL 同样必须过安全闸）
python -m minedb ask "每月支出汇总" --engine llm

# SQL 编辑器（只读，过安全闸）
python -m minedb sql
python -m minedb sql --sql "SELECT kind, sum(amount) FROM events GROUP BY kind"

# 本地 Web 界面（仅 127.0.0.1）
python -m minedb serve --port 8765

# 升级后应用 schema 迁移
python -m minedb migrate
```

支持的离线问法：每月支出/收入汇总、转账汇总、支出占比、TOP N 交易对方、
最近 N 天支出、趋势、谁发消息最多、总数统计。

## Connector 列表

| Connector | 输入 | 统一事件类型 |
| --- | --- | --- |
| `wechat-bill-csv` | 微信账单 CSV 导出 | `expense`、`income`、`transfer` |
| `chat-export-json` | 聊天导出 JSON | `message` |

所有 connector 只写入[统一事件 schema](schema/events.md)，源特有字段进入 `payload_json`；
按文件内容哈希和事件内容幂等导入，坏行记录后跳过，不中断整批。

## 安全闸（最重要的不变量）

LLM 生成的 SQL **永远不许直接执行**，必须过 [`minedb/sqlguard.py`](minedb/sqlguard.py)：

- 只允许单条 SELECT；写操作、DDL、ATTACH/COPY 一律拒绝；
- 强制追加 `LIMIT`（默认 1000），`LIMIT -1` / 表达式等绕过手法一律拒绝；
- 只读事务执行（sqlite 用 `query_only`，DuckDB 用显式事务 + 回滚兜底）；
- 执行前 EXPLAIN 估算扫描行数，超阈值要求用户确认；
- 禁止读 `information_schema` 之外的系统表；
- [对抗测试](tests/test_sqlguard_adversarial.py)覆盖 24 组注入、越权、元数据访问和 LIMIT 绕过场景（另有执行层写拦截用例）。

无论 SQL 来自离线规则、真实 LLM 还是手工输入，都只有 `sqlguard` 这一条执行通道，没有 LLM 绕过路径。

## 配置真实 LLM（可选）

默认引擎是 `rules`，即使配置了 Key 也不会自动联网。只有提问时显式加
`--engine llm` 才会调用 OpenAI 兼容的 `/chat/completions` 接口。

在当前目录 `.env` 中配置（该文件已被 `.gitignore` 排除）：

```dotenv
MINEDB_LLM_API_KEY=sk-xxx
MINEDB_LLM_BASE_URL=https://api.openai.com/v1
MINEDB_LLM_MODEL=gpt-4o-mini
MINEDB_LLM_TIMEOUT=30
```

也可以使用同名环境变量；环境变量优先于 `.env`。兼容 `OPENAI_API_KEY`、
`OPENAI_BASE_URL`、`OPENAI_MODEL`，同项的 `MINEDB_LLM_*` 优先。自定义网关把
`MINEDB_LLM_BASE_URL` 配到 `/v1` 一层即可。`MINEDB_ENV_FILE` 可指定其它配置文件路径。

未配置 Key 却选择 `--engine llm` 时，会明确打印“未配置 LLM，已回退规则引擎”，
再按离线规则处理；网络、HTTP 或响应格式错误会清楚报错，不会静默改用其它引擎。

### 会发送什么，不会发送什么

- **会发送**：`events` 表的列名、类型和 `kind` 枚举等 schema 说明、SQL 方言、
  你输入的问题，以及请求必需的模型名；API Key 仅作为到所配置接口的认证请求头。
- **绝不发送**：事件/账单/聊天等数据行、SQL 查询结果、导入文件内容、仓库文件或路径。
  客户端根本不接收 `Storage` 对象，构造提示词的函数也没有读取数据库的入口。
- API Key 只驻留内存，不写 DuckDB/sqlite、不写日志；调用错误信息会先脱敏。
- LLM 返回的任何 SQL 都仍要经过 `sqlguard`，被拒绝时不会执行，也没有绕过通道。

## 测试

```bash
python -m unittest discover -s tests -v     # 离线全绿为硬标准
python -m ruff check .
python -m ruff format --check .
python tools/benchmark.py --small           # 小规模基准
python tools/benchmark.py                   # 100 万行全量基准
```

63 项离线测试覆盖 Text2SQL 端到端、connector 幂等、schema 迁移、隐私护栏与 SQL 对抗用例。

测试护栏（`tests/_bootstrap.py`）：数据目录指向进程独占临时目录；
默认禁止真实 LLM 与外部网络调用，仅允许回环 mock；真实 API 集成测试还必须显式设
`MINEDB_TESTS_ALLOW_REAL_LLM=1` 且检测到 Key 才会运行，否则跳过。

## 实测性能（开发机，DuckDB 后端，100 万行合成事件）

- 按月汇总 ≈ 0.10s，按 kind 汇总 ≈ 0.02s，TOP 10 交易对方 ≈ 0.06s，
  近日汇总 ≈ 0.36s，全量计数 ≈ 0.01s——常用聚合全部在 500ms 内。
- 100 万行首次导入（含内容哈希去重与 CSV 批量装载）约 3~10 分钟，
  属一次性成本，之后查询不受影响。

## 隐私红线

仓库里只允许**编造的测试数据**（`tests/fixtures/`）。真实个人数据及其衍生物
（总额、行数、查询结果截图）一律不得入库、不得出现在提交信息里。详见
[CONTRIBUTING.md](CONTRIBUTING.md) 与 [SECURITY.md](SECURITY.md)。

## License

MineDB 使用 [MIT License](LICENSE)。Copyright © 2026 katsoa-lunta。
