"""MineDB 运行时配置。

数据目录解析集中在这里，是为了让测试护栏（tests/_bootstrap.py）只需设置
MINEDB_DATA_DIR 一个环境变量，就能把整个运行时的落盘位置重定向到进程独占的
临时目录——真实个人数据永远不该出现在测试进程里。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ENV_DATA_DIR = "MINEDB_DATA_DIR"
ENV_FILE = "MINEDB_ENV_FILE"

DEFAULT_DIRNAME = ".minedb"
DEFAULT_LLM_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_MODEL = "gpt-4o-mini"
DEFAULT_LLM_TIMEOUT = 30.0

_LLM_CONFIG_KEYS = {
    "MINEDB_LLM_API_KEY",
    "MINEDB_LLM_BASE_URL",
    "MINEDB_LLM_MODEL",
    "MINEDB_LLM_TIMEOUT",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
}


@dataclass(frozen=True)
class LLMSettings:
    """真实 LLM 的瞬时配置；只驻留内存，不写入仓库或日志。"""

    api_key: str | None = field(repr=False)
    base_url: str = DEFAULT_LLM_BASE_URL
    model: str = DEFAULT_LLM_MODEL
    timeout: float = DEFAULT_LLM_TIMEOUT


def data_dir() -> Path:
    """返回数据目录。运行时读取环境变量，不缓存，方便测试隔离。"""
    env = os.environ.get(ENV_DATA_DIR)
    if env:
        return Path(env)
    return Path.home() / DEFAULT_DIRNAME


def warehouse_path(backend: str) -> Path:
    """按后端类型给出仓库文件路径（文件名区分后端，避免混用）。"""
    suffix = "duckdb" if backend == "duckdb" else "sqlite"
    return data_dir() / f"warehouse.{suffix}"


def _read_dotenv(path: Path) -> dict[str, str]:
    """读取本工具认识的 .env 项；不依赖第三方包，也不加载其它配置。"""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return {}

    values: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or key not in _LLM_CONFIG_KEYS:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def load_llm_settings(env_file: str | Path | None = None) -> LLMSettings:
    """解析 LLM 配置，环境变量优先于 .env，MINEDB_LLM_* 优先于 OPENAI_*。

    默认只读取当前工作目录的 .env；可用 MINEDB_ENV_FILE 指定其它路径。
    每次调用都重新解析，避免修改配置后必须重启进程，也便于测试隔离。
    """
    if env_file is None:
        env_file = os.environ.get(ENV_FILE) or (Path.cwd() / ".env")
    file_values = _read_dotenv(Path(env_file))

    def pick(minedb_key: str, openai_key: str | None = None) -> str | None:
        for source in (os.environ, file_values):
            for key in (minedb_key, openai_key):
                if key is None:
                    continue
                value = source.get(key)
                if value and value.strip():
                    return value.strip()
        return None

    timeout_text = pick("MINEDB_LLM_TIMEOUT")
    try:
        timeout = float(timeout_text) if timeout_text else DEFAULT_LLM_TIMEOUT
    except ValueError:
        raise ValueError("MINEDB_LLM_TIMEOUT 必须是正数（秒）") from None
    if timeout <= 0:
        raise ValueError("MINEDB_LLM_TIMEOUT 必须是正数（秒）")

    return LLMSettings(
        api_key=pick("MINEDB_LLM_API_KEY", "OPENAI_API_KEY"),
        base_url=pick("MINEDB_LLM_BASE_URL", "OPENAI_BASE_URL") or DEFAULT_LLM_BASE_URL,
        model=pick("MINEDB_LLM_MODEL", "OPENAI_MODEL") or DEFAULT_LLM_MODEL,
        timeout=timeout,
    )
