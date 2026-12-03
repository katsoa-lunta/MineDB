"""日志脱敏：任何可能写进日志/报告输出的文本都先过这里。

脱敏规则只针对密钥形态（Key、Token、口令），不针对业务数据——
业务数据根本不该出现在日志里，那是另一条红线。
"""

from __future__ import annotations

import re

_PATTERNS = [
    (re.compile(r"sk-[A-Za-z0-9_-]{8,}"), "***API_KEY***"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_.~+/=-]{8,}", re.IGNORECASE), "Bearer ***"),
    (
        re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)\s*[=:]\s*\S+"),
        lambda m: f"{m.group(1)}=***",
    ),
]


def redact(text: str) -> str:
    """对文本中的密钥/口令形态做脱敏，返回安全文本。"""
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
