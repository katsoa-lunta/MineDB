# 参与开发（MineDB · 个人数据仓库 + Text2SQL）

MineDB 是**单机自用**的本地工具：把聊天、账单、健康、听歌等多源导出数据统一抽象成事件流，
存进本机 DuckDB，用自然语言提问、由 LLM 生成 SQL 出图表。数据不出本机，
只有你自己配置的 LLM 接口会看到**表结构和你写的问题**——不是数据本身。
欢迎 issue 与 PR——但请先读下面几条，能省掉来回。

## 红线：真实个人数据与它的衍生物都不得入库

仓库里只允许出现**编造的测试数据**（`tests/fixtures/` 下的合成账单、合成事件流，
生成脚本见 `tools/make_fixture_data.py`）。以下内容不要出现在提交、截图、日志粘贴或
issue/PR 正文里：

- 真实账单 CSV、健康 XML、聊天 JSON 等任何导出文件；
- 本机仓库文件：`warehouse.duckdb`、`*.parquet`、`logs/` 里的任何内容；
- 真实商户名、真实对方昵称、真实地理位置；
- 由真实数据算出来的数字：收支总额、查询结果行数、某次提问的 SQL 结果截图。
  "月薪多少""某天在哪消费"这类数字足以还原一个人；
- `.env`、任何 Key。

`.gitignore` 覆盖了这些**路径**，但它拦不住你手写进文档、注释、提交信息里的**数字**。自查。

## 环境

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

- 最低支持 Python 3.10，CI 跑 3.10 / 3.12 / 3.13。
- 存储层是 DuckDB（嵌入式，无服务进程），列存文件落 `warehouse.duckdb`；
  开发环境不需要 Docker。
- LLM 走任何 OpenAI 兼容接口，只用于 Text2SQL；不配 Key 时 SQL 编辑器照常可用。

## 提交前请全跑一遍

```bash
python -m unittest discover -s tests -v     # 与 CI 完全一致的跑法
python -m ruff check .
python -m ruff format --check .
```

- 测试护栏（`tests/_bootstrap.py`）：数据目录指向进程独占临时目录；
  **默认禁止真实 LLM 与外部网络调用，即使环境里配了 Key**，仅放开回环 mock。
  真实接口集成测试还需显式设 `MINEDB_TESTS_ALLOW_REAL_LLM=1` 且检测到 Key 才运行
  （可能产生费用），否则跳过；跑过真实接口时必须在 PR 里说明。
- 新增或修改行为都要带回归用例；**隐私相关改动**（数据目录、日志脱敏、缓存保留期）
  请带护栏用例，并说明"把修复还原后哪条用例会变红"。

## 数据源接入（connector）规范

每接一个数据源（如"微信账单 CSV"）是一个 connector 插件，放在 `connectors/`，必须满足：

1. **只进统一事件 schema**（`schema/events.md`）：`event_time / source / actor / kind /
   amount / payload_json`。源特有字段进 `payload_json`，不许为单一源加顶层列；
2. **幂等导入**：同一文件导入两次，结果与导入一次完全相同（按内容哈希去重）；
3. **拒绝即丢弃策略**：解析失败的行计入报告并跳过，不许中断整批；
4. 带至少一个编造 fixture 与导入回归用例。

## Text2SQL 安全闸（本项目最重要的不变量）

LLM 生成的 SQL **永远不许直接执行**，必须过 `sqlguard` 这道闸（`minedb/sqlguard.py`）：

- 只允许单条 SELECT；INSERT/UPDATE/DELETE/DDL/ATTACH/COPY 一律拒绝；
- 强制追加 `LIMIT`（默认 1000）；
- 只读事务执行，执行前 EXPLAIN 估算扫描行数，超阈值要求用户确认；
- 禁止读 `information_schema` 之外的系统表。

改动这道闸的 PR 必须附带攻击面测试（`tests/test_sqlguard_adversarial.py` 里有一组
注入/越权用例，新增绕过手法请补进去）。**"LLM 生成的 SQL 出了坏结果"是产品问题；
"LLM 生成的 SQL 动了数据"是安全事故。**

## schema 演进

`schema/migrations/` 下是顺序迁移脚本。每条迁移必须可前滚、可回滚，并带
`test_migration.py` 用例：旧库 → 迁移 → 新库的形状断言。不允许"直接改建表语句，
让老用户删库重来"——那是人家的全部数据。

## 代码风格

- 注释写**为什么**，不写"做了什么"——schema 取舍、安全闸拦截规则的理由留在注释里。
- 面向用户的文案一律中文，且隐私表述必须与实现一致。
- 提交信息用 `type(scope): 中文摘要`（`feat` / `fix` / `docs` / `test` / `perf` / `refactor`），
  scope 建议 `connector` / `schema` / `sqlguard` / `text2sql` / `web`。

## 性能底线

- 基准：100 万行合成事件，常用聚合查询 P95 < 500ms；基准脚本在 `tools/benchmark.py`。
- 正确性 PR 不允许让基准劣化超过 5%；性能 PR 必须贴基准对比。

## 发布流程

打 tag `vX.Y.Z`（必须与 `pyproject.toml` 的 version 一致）→ CI 跑全量单测、
构建 wheel 与 sdist、生成 SHA256SUMS 并**直接发布** Release。不手工上传附件。

## 安全

漏洞请走**私密通道**，不要开公开 issue——见 [`SECURITY.md`](SECURITY.md)。
sqlguard 的绕过手法属于最高优先级安全事件。
