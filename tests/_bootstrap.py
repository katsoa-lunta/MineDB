"""测试护栏：任何测试模块被导入前，先把运行环境锁死。

两件事必须在最早的时机完成：
1. 数据目录指向进程独占的临时目录——测试进程绝不触碰真实数据目录；
2. 默认无条件禁止真实 LLM 调用与一切网络调用（socket 级补丁），
   只有显式设 MINEDB_TESTS_ALLOW_REAL_LLM=1 才放行（可能产生费用）。

护栏的验收方式是"把修复还原后哪条用例会变红"：tests/test_privacy.py
里的用例就是为此准备的。
"""

from __future__ import annotations

import atexit
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_TMP_DIR = tempfile.mkdtemp(prefix="minedb_tests_")
os.environ["MINEDB_DATA_DIR"] = _TMP_DIR

DATA_DIR = _TMP_DIR

ALLOW_REAL_LLM = os.environ.get("MINEDB_TESTS_ALLOW_REAL_LLM") == "1"


def _cleanup() -> None:
    shutil.rmtree(_TMP_DIR, ignore_errors=True)


atexit.register(_cleanup)


class NetworkBlockedError(RuntimeError):
    """测试环境禁止真实网络调用（含真实 LLM）。"""


if not ALLOW_REAL_LLM:
    _orig_socket_class = socket.socket

    class _BlockedSocket(_orig_socket_class):
        def connect(self, *args, **kwargs):
            raise NetworkBlockedError(
                "测试环境默认禁止真实网络调用（含真实 LLM）。"
                "确需评测真实接口时请显式设 MINEDB_TESTS_ALLOW_REAL_LLM=1"
            )

        def connect_ex(self, *args, **kwargs):
            raise NetworkBlockedError(
                "测试环境默认禁止真实网络调用（含真实 LLM）。"
                "确需评测真实接口时请显式设 MINEDB_TESTS_ALLOW_REAL_LLM=1"
            )

    socket.socket = _BlockedSocket

    def _blocked_create_connection(*args, **kwargs):
        raise NetworkBlockedError(
            "测试环境默认禁止真实网络调用（含真实 LLM）。"
            "确需评测真实接口时请显式设 MINEDB_TESTS_ALLOW_REAL_LLM=1"
        )

    socket.create_connection = _blocked_create_connection

NETWORK_BLOCKED = not ALLOW_REAL_LLM
