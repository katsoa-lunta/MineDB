"""MineDB 运行时配置。

数据目录解析集中在这里，是为了让测试护栏（tests/_bootstrap.py）只需设置
MINEDB_DATA_DIR 一个环境变量，就能把整个运行时的落盘位置重定向到进程独占的
临时目录——真实个人数据永远不该出现在测试进程里。
"""

import os
from pathlib import Path

ENV_DATA_DIR = "MINEDB_DATA_DIR"

DEFAULT_DIRNAME = ".minedb"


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
