"""Text2SQL 管线：问题 → LLM → SQL → sqlguard → 执行 → 图表数据。

LLM 生成的 SQL 在这条管线里永远不过闸不执行——这是全项目最重要的
不变量，管线里没有任何绕过 SqlGuard 的通道。
"""

from __future__ import annotations

from dataclasses import dataclass

from .charting import to_chart
from .llm import LLMClient, default_client
from .sqlguard import QueryResult, SqlGuard


@dataclass
class Answer:
    question: str
    sql: str
    result: QueryResult
    chart: dict
    explanation: str


def ask(
    question: str,
    storage,
    llm: LLMClient | None = None,
    guard: SqlGuard | None = None,
    confirmed: bool = False,
) -> Answer:
    """自然语言提问。confirmed 用于扫描行数超阈值时的二次确认。"""
    llm = llm or default_client()
    guard = guard or SqlGuard(storage)
    sql = llm.generate_sql(question, storage.dialect)
    result = guard.run(sql, confirmed=confirmed)
    chart = to_chart(result.columns, result.rows)
    return Answer(
        question=question,
        sql=result.sql,
        result=result,
        chart=chart,
        explanation="离线规则 Text2SQL"
        if llm.__class__.__name__ == "OfflineRuleClient"
        else "LLM Text2SQL",
    )
