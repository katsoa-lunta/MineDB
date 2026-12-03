# MineDB · 个人数据仓库 + Text2SQL

MineDB 是**单机自用**的本地工具：把聊天、账单、健康、听歌等多源导出数据统一抽象成事件流，
存进本机 DuckDB（装不上时回退 sqlite3），用自然语言提问、生成 SQL 出图表。

**数据不出本机。** 默认的 Text2SQL 是离线规则实现（不联网、零依赖）；只有你显式配置的
LLM 接口会看到**表结构和你写的问题**——不是数据本身。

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

# 自然语言提问（离线规则 Text2SQL，SQL 过安全闸后执行）
python -m minedb ask "每月支出汇总"
python -m minedb ask "TOP 10 交易对方" --html report.html

# SQL 编辑器（只读，过安全闸）
python -m minedb sql
python -m minedb sql --sql "SELECT kind, sum(amount) FROM events GROUP BY kind"

# 本地 Web 界面（仅 127.0.0.1）
python -m minedb serve --port 8765
```

支持的离线问法：每月支出/收入汇总、转账汇总、支出占比、TOP N 交易对方、
最近 N 天支出、趋势、谁发消息最多、总数统计。

## 安全闸（最重要的不变量）

LLM 生成的 SQL **永远不许直接执行**，必须过 `minedb/sqlguard.py`：

- 只允许单条 SELECT；写操作、DDL、ATTACH/COPY 一律拒绝；
- 强制追加 `LIMIT`（默认 1000），`LIMIT -1` / 表达式等绕过手法一律拒绝；
- 只读事务执行（sqlite 用 `query_only`，DuckDB 用显式事务 + 回滚兜底）；
- 执行前 EXPLAIN 估算扫描行数，超阈值要求用户确认；
- 禁止读 `information_schema` 之外的系统表。

## 配置真实 LLM（可选）

```bash
set MINEDB_LLM_API_KEY=sk-xxx
set MINEDB_LLM_BASE_URL=https://api.openai.com/v1
set MINEDB_LLM_MODEL=gpt-4o-mini
set MINEDB_LLM_ENABLED=1
```

不配 Key 时所有功能照常可用（离线规则路径）。

## 测试

```bash
python -m unittest discover -s tests -v     # 离线全绿为硬标准
python -m ruff check .
python -m ruff format --check .
python tools/benchmark.py --small           # 小规模基准
python tools/benchmark.py                   # 100 万行全量基准
```

## 实测性能（开发机，DuckDB 后端，100 万行合成事件）

- 按月汇总 ≈ 0.10s，按 kind 汇总 ≈ 0.02s，TOP 10 交易对方 ≈ 0.06s，
  近日汇总 ≈ 0.36s，全量计数 ≈ 0.01s——常用聚合全部在 500ms 内。
- 100 万行首次导入（含内容哈希去重与 CSV 批量装载）约 3~10 分钟，
  属一次性成本，之后查询不受影响。

测试护栏（`tests/_bootstrap.py`）：数据目录指向进程独占临时目录；
默认无条件禁止真实 LLM 与网络调用，只有显式设 `MINEDB_TESTS_ALLOW_REAL_LLM=1` 才放行。

## 隐私红线

仓库里只允许**编造的测试数据**（`tests/fixtures/`）。真实个人数据及其衍生物
（总额、行数、查询结果截图）一律不得入库、不得出现在提交信息里。详见
[CONTRIBUTING.md](CONTRIBUTING.md) 与 [SECURITY.md](SECURITY.md)。
