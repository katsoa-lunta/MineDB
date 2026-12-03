"""sqlguard 安全闸：LLM 生成的 SQL 永不直接执行，必须过闸。

这是本项目最重要的不变量：
- 只允许单条 SELECT（含 WITH 开头的 CTE）；
- 写操作、DDL、ATTACH/COPY、系统表（information_schema 除外）一律拒绝；
- 强制追加/收紧 LIMIT；
- 只读事务执行，执行前 EXPLAIN 估算扫描行数，超阈值要求用户确认。

"LLM 生成的 SQL 出了坏结果"是产品问题；"LLM 生成的 SQL 动了数据"是安全事故。
所有拦截规则的理由都写在对应注释里，改动必须补对抗用例。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# ---------- 异常 ----------


class SqlGuardError(Exception):
    """安全闸拦截基类：被闸住的 SQL 一律视为不可执行。"""


class EmptyQueryError(SqlGuardError):
    pass


class MultiStatementError(SqlGuardError):
    """多语句是注入逃逸的经典手法，只放行单条 SELECT。"""


class NonSelectError(SqlGuardError):
    pass


class BlockedKeywordError(SqlGuardError):
    pass


class SystemTableError(SqlGuardError):
    """information_schema 之外的系统表/元数据接口一律禁止读取。"""


class BlockedFunctionError(SqlGuardError):
    pass


class InvalidLimitError(SqlGuardError):
    """LIMIT 只允许非负整数：'LIMIT -1'、表达式等都是绕过限额的常见手法。"""


class ConfirmationRequired(Exception):
    """预估扫描行数超阈值：需要用户显式确认后才放行。"""

    def __init__(self, estimated_rows: int, threshold: int):
        self.estimated_rows = estimated_rows
        self.threshold = threshold
        super().__init__(f"预计扫描约 {estimated_rows} 行，超过阈值 {threshold}，需要确认后执行")


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    sql: str
    estimated_rows: int | None
    enforced_limit: int


# ---------- 拦截词表 ----------

# 写操作与 DDL：任何一条出现都直接拒绝，没有例外场景。
_BLOCKED_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "CREATE",
    "ALTER",
    "ATTACH",
    "DETACH",
    "COPY",
    "PRAGMA",
    "REPLACE",
    "TRUNCATE",
    "VACUUM",
    "GRANT",
    "REVOKE",
    "CALL",
    "EXEC",
    "EXECUTE",
    "INSTALL",
    "LOAD",
    "IMPORT",
    "EXPORT",
    "MERGE",
    "UPSERT",
    "USE",
    "SET",
    "SHOW",
    "DESCRIBE",
    "HANDLER",
    "LOCK",
    "UNLOCK",
    "ANALYZE",
    "EXPLAIN",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "TRANSACTION",
    "CHECKPOINT",
    "SUMMARIZE",
    "UNION",  # UNION 注入是 SQL 注入头号载荷；生成的查询从不需要它
    "INTO",  # SELECT ... INTO 会建表，是伪装成查询的写操作
)

# information_schema 是允许读取的；除此之外的系统表/目录接口全部禁止。
_SYSTEM_TOKENS = (
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "pg_catalog",
    "pg_tables",
    "duckdb_",
    "pragma_",
    "sys.",
)

# 文件读取类函数可以从库里把任意文件读出来，必须禁止。
_BLOCKED_FUNCTIONS = (
    "read_csv",
    "read_parquet",
    "read_json",
    "read_csv_auto",
    "read_json_auto",
    "parquet_scan",
    "csv_scan",
    "json_scan",
    "parquet_metadata",
    "parquet_schema",
    "parquet_file_metadata",
    "glob",
)

_BLOCKED_RE = re.compile(r"\b(" + "|".join(_BLOCKED_KEYWORDS) + r")\b", re.IGNORECASE)
_FUNCTION_RE = re.compile(r"\b(" + "|".join(_BLOCKED_FUNCTIONS) + r")\s*\(", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\blimit\b", re.IGNORECASE)
_FIRST_KEYWORD_RE = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)


def _mask_strings_and_comments(sql: str) -> str:
    """把字符串字面量与注释替换成空格（保留位置与换行）。

    之后所有关键字扫描都在掩码文本上进行：注释里的关键字是真实可执行的
    （攻击者常用 SEL/**/ECT、DR/**/OP 这类手法绕过朴素扫描），而字符串里
    的关键字只是数据。掩码后两段拼接还原，两类都能被正确识别。
    """
    chars = list(sql)
    n = len(chars)
    i = 0

    def blank(start: int, end: int) -> None:
        for k in range(start, end):
            if chars[k] not in " \t\r\n":
                chars[k] = " "

    while i < n:
        c = chars[i]
        if c == "-" and i + 1 < n and chars[i + 1] == "-":
            j = i
            while j < n and chars[j] != "\n":
                j += 1
            blank(i, j)
            i = j
        elif c == "/" and i + 1 < n and chars[i + 1] == "*":
            end = sql.find("*/", i + 2)
            end = n if end == -1 else end + 2
            blank(i, end)
            i = end
        elif c == "'":
            j = i + 1
            while j < n:
                if chars[j] == "'":
                    if j + 1 < n and chars[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            end = min(j + 1, n)
            blank(i, end)
            i = end
        else:
            i += 1
    return "".join(chars)


def _depth_map(masked: str) -> list[int]:
    """每个字符处的括号深度，用于识别顶层（非子查询内）的 LIMIT。"""
    depth = 0
    out = []
    for c in masked:
        if c == "(":
            out.append(depth)
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
            out.append(depth)
        else:
            out.append(depth)
    return out


def sanitize(sql: str, max_limit: int = 1000) -> str:
    """校验并加固 SQL：返回可安全执行的 SELECT（带强制 LIMIT）。

    任何拦截都以 SqlGuardError 子类抛出，调用方绝不允许捕获后继续执行。
    """
    if not sql or not sql.strip():
        raise EmptyQueryError("空 SQL")
    masked = _mask_strings_and_comments(sql)

    statements = [s for s in masked.split(";") if s.strip()]
    if len(statements) > 1:
        raise MultiStatementError("只允许单条 SELECT 语句，检测到多条语句")
    if not statements:
        raise EmptyQueryError("SQL 只有注释/空白")
    if not _FIRST_KEYWORD_RE.search(statements[0]):
        raise NonSelectError("只允许 SELECT 查询（含 WITH 开头的 CTE）")

    hit = _BLOCKED_RE.search(masked)
    if hit:
        raise BlockedKeywordError(f"检测到被禁止的关键字：{hit.group(0).upper()}")

    lowered = masked.lower()
    for token in _SYSTEM_TOKENS:
        if token in lowered:
            raise SystemTableError(f"禁止读取系统表/元数据接口：{token}")

    hit = _FUNCTION_RE.search(masked)
    if hit:
        raise BlockedFunctionError(f"禁止使用文件读取函数：{hit.group(1)}")

    depth = _depth_map(masked)
    limit_pos = None
    for m in _LIMIT_RE.finditer(masked):
        if depth[m.start()] == 0:
            limit_pos = m.start()
            break
    if limit_pos is None:
        stripped = sql.rstrip().rstrip(";").rstrip()
        return f"{stripped} LIMIT {max_limit}"
    m = re.match(r"(?i)limit\s+(\d+)", sql[limit_pos:])
    if not m:
        raise InvalidLimitError("LIMIT 只允许非负整数（拒绝表达式与 -1 等绕过手法）")
    value = int(m.group(1))
    # "LIMIT 1+1"：正则吃掉数字后尾巴是 +1，必须拒绝；只允许空/;/OFFSET 续接
    tail = sql[limit_pos + m.end() :].strip()
    if tail and not re.match(r"(?i)^(\;|offset\b)", tail):
        raise InvalidLimitError(f"LIMIT 子句非法：{sql[limit_pos:]!r}")
    if value > max_limit:
        sql = sql[:limit_pos] + f"LIMIT {max_limit}" + sql[limit_pos + m.end() :]
    return sql


def estimate_rows(storage, sql: str) -> int | None:
    """执行前 EXPLAIN 估算扫描行数。估算不出来时返回 None，不阻塞执行。"""
    try:
        plan = storage.explain(sql)
    except Exception:
        return None
    if storage.backend == "duckdb":
        nums = [int(x.replace(",", "")) for x in re.findall(r"~([\d,]+)\s*rows?", plan)]
        return max(nums) if nums else None
    # sqlite：按执行计划里出现的表累加当前行数，作为保守估计
    tables = {t for t in re.findall(r"(?:SCAN|SEARCH)\s+([A-Za-z_][\w]*)", plan)}
    total = 0
    found = False
    for table in tables:
        if storage.table_exists(table):
            found = True
            total += storage.query(f"SELECT count(*) FROM {table}")[1][0][0]
    return total if found else None


class SqlGuard:
    """安全闸入口：sanitize → EXPLAIN 估算 → 只读事务执行。"""

    def __init__(self, storage, max_limit: int = 1000, scan_threshold: int = 200_000):
        self.storage = storage
        self.max_limit = max_limit
        self.scan_threshold = scan_threshold

    def run(self, sql: str, confirmed: bool = False) -> QueryResult:
        safe_sql = sanitize(sql, self.max_limit)
        estimated = estimate_rows(self.storage, safe_sql)
        if estimated is not None and estimated > self.scan_threshold and not confirmed:
            raise ConfirmationRequired(estimated, self.scan_threshold)
        columns, rows = self.storage.readonly_query(safe_sql)
        return QueryResult(
            columns=columns,
            rows=rows,
            sql=safe_sql,
            estimated_rows=estimated,
            enforced_limit=self.max_limit,
        )
