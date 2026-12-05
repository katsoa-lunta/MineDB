"""Text2SQL 引擎：默认离线规则，可选真实 OpenAI 兼容接口。

真实接口只接收 events 表结构、SQL 方言和用户问题。客户端不接收 Storage，
因此没有读取或发送数据行的能力；生成 SQL 后仍必须由 text2sql 管线过 sqlguard。
API Key 只用于 Authorization 请求头，绝不写库、写日志或包含在错误文本中。
"""

from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .config import load_llm_settings
from .dialect import Dialect
from .redact import redact

SCHEMA_HINT = """events(
  event_id VARCHAR PRIMARY KEY,
  event_time VARCHAR,
  source VARCHAR,
  actor VARCHAR,
  kind VARCHAR,
  amount DOUBLE NULL,
  payload_json VARCHAR NULL,
  month VARCHAR NULL
)
kind 枚举：expense（支出）、income（收入）、transfer（转账）、message（消息）。
event_time 格式：YYYY-MM-DD HH:MM:SS；month 格式：YYYY-MM。"""

LLM_CONFIG_HINT = (
    "请在环境变量或当前目录 .env 中配置 MINEDB_LLM_API_KEY"
    "（也兼容 OPENAI_API_KEY），并按需配置 MINEDB_LLM_BASE_URL、MINEDB_LLM_MODEL"
)


class LLMError(Exception):
    """LLM 调用或响应处理失败。"""


class LLMUnavailableError(LLMError):
    """真实 LLM 接口未配置、网络不通或返回 HTTP 错误。"""


class CannotTranslateError(LLMError):
    """当前引擎无法翻译该问题。"""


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
            "或使用 --engine llm 并配置 LLM 接口"
        )


def build_messages(question: str, dialect: Dialect) -> list[dict[str, str]]:
    """构造 schema-only 请求；此函数故意没有 Storage 参数，杜绝读取数据行。"""
    question = question.strip()
    if not question:
        raise CannotTranslateError("问题是空的")
    system = (
        "你是 MineDB 的 Text2SQL 助手。只输出一条 SELECT SQL，不要解释或输出 Markdown。\n"
        "只能查询下面给出的 events 表；禁止写操作、多语句、系统表和文件读取函数。\n"
        f"SQL 方言：{dialect.name}\n"
        f"表结构（不包含任何数据行）：\n{SCHEMA_HINT}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": question},
    ]


def _strip_code_fence(content: str) -> str:
    """兼容常见 ```sql ... ``` 包裹；其余内容原样交给 sqlguard 判定。"""
    sql = content.strip()
    match = re.fullmatch(r"```(?:sql)?\s*\n?(.*?)\n?```", sql, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else sql


class OpenAICompatibleClient(LLMClient):
    """OpenAI chat completions 兼容客户端，仅用标准库发起一次 HTTP 请求。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        env_file: str | Path | None = None,
    ):
        settings = load_llm_settings(env_file)
        self.api_key = api_key.strip() if api_key is not None else settings.api_key
        self.base_url = (
            (base_url if base_url is not None else settings.base_url).strip().rstrip("/")
        )
        self.model = (model if model is not None else settings.model).strip()
        self.timeout = timeout if timeout is not None else settings.timeout
        if self.timeout <= 0:
            raise ValueError("LLM 超时时间必须是正数（秒）")

    def _safe_error_text(self, exc: BaseException) -> str:
        text = str(exc)
        if self.api_key:
            text = text.replace(self.api_key, "***API_KEY***")
        return redact(text)

    def generate_sql(self, question: str, dialect: Dialect) -> str:
        if not self.api_key:
            raise LLMUnavailableError(f"未配置 LLM API Key。{LLM_CONFIG_HINT}")
        if not self.base_url or not self.model:
            raise LLMUnavailableError("LLM base_url 与 model 均不能为空")

        body = json.dumps(
            {
                "model": self.model,
                "messages": build_messages(question, dialect),
                "temperature": 0,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise LLMUnavailableError(
                f"LLM 接口返回 HTTP {status}；请检查接口地址、模型和 API Key"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            detail = self._safe_error_text(getattr(exc, "reason", exc))
            raise LLMUnavailableError(f"LLM 接口调用失败：{detail}") from None

        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            raise LLMError("LLM 返回格式无效：缺少 choices[0].message.content") from None
        if not isinstance(content, str) or not content.strip():
            raise LLMError("LLM 返回格式无效：SQL 内容为空或不是字符串")
        sql = _strip_code_fence(content)
        if not sql:
            raise LLMError("LLM 未返回 SQL")
        return sql


@dataclass(frozen=True)
class ClientSelection:
    client: LLMClient
    warning: str | None = None


def select_client(engine: str = "rules", env_file: str | Path | None = None) -> ClientSelection:
    """选择引擎；只有显式选择 llm 且缺 Key 时才回退，并返回可见警告。"""
    if engine == "rules":
        return ClientSelection(OfflineRuleClient())
    if engine != "llm":
        raise ValueError(f"未知 Text2SQL 引擎：{engine}")
    client = OpenAICompatibleClient(env_file=env_file)
    if not client.api_key:
        return ClientSelection(
            OfflineRuleClient(),
            f"未配置 LLM，已回退规则引擎。{LLM_CONFIG_HINT}",
        )
    return ClientSelection(client)


def default_client() -> LLMClient:
    """默认始终离线；真实接口只能由 --engine llm 或显式 client 启用。"""
    return OfflineRuleClient()
