"""LLM 客户端抽象：只用于 Text2SQL，绝不接触数据本身。

默认实现是离线规则式 Text2SQL（模板/关键词 → SQL，不联网、零依赖）。
真实 OpenAI 兼容接口留作可选路径：不配 Key 时一切功能照常，
配了 Key 也只有"表结构 + 问题"会出本机——这正是隐私设计的一部分。
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from .dialect import Dialect

SCHEMA_HINT = (
    "事件表 events(event_time 时间, source 数据源, actor 参与者, "
    "kind 类型(expense/income/transfer/message), amount 金额, payload_json 源特有字段)"
)


class LLMError(Exception):
    pass


class LLMUnavailableError(LLMError):
    """真实 LLM 接口不可用（未配置或网络不通），离线规则路径照常可用。"""


class CannotTranslateError(LLMError):
    """离线规则无法翻译该问题。"""


class LLMClient:
    def generate_sql(self, question: str, dialect: Dialect) -> str:
        raise NotImplementedError


class OfflineRuleClient(LLMClient):
    """离线规则式 Text2SQL：模板/关键词 → SQL。不联网、零依赖、可回归测试。"""

    def generate_sql(self, question: str, dialect: Dialect) -> str:
        q = question.strip()
        if not q:
            raise CannotTranslateError("问题是空的")
        month = dialect.month_expr("event_time")
        day = dialect.day_expr("event_time")

        # 每月/按月支出
        if re.search(r"(每月|按月|月度).*(支出|消费|花费)", q):
            return (
                f"SELECT {month} AS month, sum(amount) AS total, count(*) AS cnt "
                f"FROM events WHERE kind = 'expense' GROUP BY month ORDER BY month"
            )
        # 每月/按月收入
        if re.search(r"(每月|按月|月度).*收入", q):
            return (
                f"SELECT {month} AS month, sum(amount) AS total, count(*) AS cnt "
                f"FROM events WHERE kind = 'income' GROUP BY month ORDER BY month"
            )
        # 转账汇总
        if "转账" in q:
            return (
                f"SELECT {month} AS month, sum(amount) AS total, count(*) AS cnt "
                f"FROM events WHERE kind = 'transfer' GROUP BY month ORDER BY month"
            )
        # 占比 / 构成
        if re.search(r"占比|构成|分布", q):
            return (
                "SELECT kind, sum(amount) AS total, count(*) AS cnt "
                "FROM events GROUP BY kind ORDER BY total DESC"
            )
        # TOP N 交易对方（支出）
        m = re.search(r"(?:top|TOP|前)\s*(\d+)?\s*(?:个|名|家)?\s*(?:交易对方|商户|商家|对方)", q)
        if m:
            n = int(m.group(1) or 10)
            return (
                f"SELECT actor, sum(amount) AS total, count(*) AS cnt FROM events "
                f"WHERE kind = 'expense' GROUP BY actor ORDER BY total DESC LIMIT {n}"
            )
        # 最近 N 天支出趋势
        m = re.search(r"最近\s*(\d+)\s*天", q)
        if m:
            days = int(m.group(1))
            where = dialect.recent_days_where("event_time", days)
            return (
                f"SELECT {day} AS day, sum(amount) AS total FROM events "
                f"WHERE kind = 'expense' AND {where} GROUP BY day ORDER BY day"
            )
        # 趋势（兜底：月度全量）
        if "趋势" in q:
            return (
                f"SELECT {month} AS month, sum(amount) AS total, count(*) AS cnt "
                f"FROM events GROUP BY month ORDER BY month"
            )
        # 聊天相关
        if re.search(r"聊天|消息|说话", q):
            if re.search(r"谁|最多|活跃", q):
                return (
                    "SELECT actor, count(*) AS cnt FROM events WHERE kind = 'message' "
                    "GROUP BY actor ORDER BY cnt DESC"
                )
            return (
                f"SELECT {month} AS month, count(*) AS cnt FROM events "
                f"WHERE kind = 'message' GROUP BY month ORDER BY month"
            )
        # 总数
        if re.search(r"多少条|总数|共多少|有多少", q):
            return "SELECT source, kind, count(*) AS cnt FROM events GROUP BY source, kind"
        raise CannotTranslateError(
            "离线规则无法翻译该问题，请换个问法（如「每月支出汇总」「TOP 10 交易对方」）"
            "或配置 LLM 接口"
        )


class OpenAICompatibleClient(LLMClient):
    """可选的真实 LLM 路径：OpenAI 兼容接口。

    只有配置了 MINEDB_LLM_API_KEY 才会启用；发送内容只有表结构与问题，
    绝不包含任何事件数据。测试环境默认无条件禁止真实调用。
    """

    def __init__(
        self, api_key: str | None = None, base_url: str | None = None, model: str | None = None
    ):
        self.api_key = api_key or os.environ.get("MINEDB_LLM_API_KEY")
        self.base_url = (
            base_url or os.environ.get("MINEDB_LLM_BASE_URL", "https://api.openai.com/v1")
        ).rstrip("/")
        self.model = model or os.environ.get("MINEDB_LLM_MODEL", "gpt-4o-mini")

    def generate_sql(self, question: str, dialect: Dialect) -> str:
        if not self.api_key:
            raise LLMUnavailableError("未配置 MINEDB_LLM_API_KEY，真实 LLM 接口不可用")
        prompt = (
            "你是 Text2SQL 助手。只输出一条 SELECT SQL，不要解释。\n"
            f"表结构：{SCHEMA_HINT}\n方言：{dialect.name}\n问题：{question}"
        )
        body = json.dumps(
            {
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except OSError as exc:
            raise LLMUnavailableError(f"LLM 接口调用失败：{exc}") from None
        sql = data["choices"][0]["message"]["content"].strip()
        sql = re.sub(r"^```(?:sql)?|```$", "", sql, flags=re.MULTILINE).strip()
        return sql


def default_client() -> LLMClient:
    """默认离线规则；显式配置 Key 且开启开关时才走真实 LLM。"""
    if os.environ.get("MINEDB_LLM_API_KEY") and os.environ.get("MINEDB_LLM_ENABLED") == "1":
        return OpenAICompatibleClient()
    return OfflineRuleClient()
