# CHANGELOG

本项目遵循语义化版本。打 tag `vX.Y.Z` 时版本号必须与 `pyproject.toml` 一致。

## [0.2.0] - 2026-12-05

### 新增
- 真实 OpenAI 兼容 Text2SQL 客户端：标准库调用 `/chat/completions`，支持超时、HTTP/网络错误与响应格式校验。
- `ask --engine rules|llm` 引擎选择；默认仍为离线规则，显式选择 LLM 但未配置 Key 时打印提示并回退。
- LLM 配置支持环境变量与 `.env`，兼容 `OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL`；Key 不写库、不写日志。
- schema-only 提示词与回环 mock HTTP 测试：验证请求不含数据行、错误处理、缺 Key 回退及 LLM 坏 SQL 的安全闸拦截。
- 显式真实 API 集成测试：仅在 `MINEDB_TESTS_ALLOW_REAL_LLM=1` 且检测到 Key 时运行，否则跳过。

### 安全
- 真实 LLM 只接收 events 表结构、SQL 方言和用户问题，不接收 Storage，不发送数据行或查询结果。
- LLM 生成的 SQL 继续统一经过 sqlguard；拒绝时 CLI 清楚提示且不执行。

## [0.1.0] - 2024 首个版本

### 新增
- 统一事件 schema（`schema/events.md`）：`event_time / source / actor / kind / amount / payload_json`，源特有字段只进 `payload_json`。
- connector 插件机制：微信账单 CSV（合成）、聊天导出 JSON（合成）两个数据源；内容哈希幂等导入、拒绝即丢弃、各带 fixture 与回归用例。
- 存储层：DuckDB 优先（装不上回退 sqlite3），事件表落库 + 常用聚合查询。
- sqlguard 安全闸：单条 SELECT、写操作/DDL/ATTACH/COPY 拒绝、强制 LIMIT、只读事务、EXPLAIN 扫描行数确认、系统表禁读（information_schema 除外）。
- Text2SQL 管线：默认离线规则实现（不联网、零依赖），真实 OpenAI 兼容接口留作可选路径。
- schema 迁移机制：`m0001_init`、`m0002_imports_log`、`m0003_month_column`（入库预计算 month 派生列），可前滚可回滚，带形状断言测试。
- 大批量写入优化：DuckDB 后端 CSV 暂存 + 批量装载，1M 行导入较逐行参数绑定提速两个数量级。
- 命令行入口（导入/提问/SQL 编辑器/迁移）与极简本地 Web 界面（仅 127.0.0.1）。
- `tools/benchmark.py`：合成事件常用聚合查询基准；`tools/make_fixture_data.py`：合成 fixture 生成器。
- 测试护栏 `tests/_bootstrap.py`：数据目录隔离、默认禁网（含真实 LLM）、`MINEDB_TESTS_ALLOW_REAL_LLM=1` 才放行。
