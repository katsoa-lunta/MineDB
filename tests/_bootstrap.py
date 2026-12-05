"""测试护栏：任何测试模块被导入前，先把运行环境锁死。

两件事必须在最早的时机完成：
1. 数据目录指向进程独占的临时目录——测试进程绝不触碰真实数据目录；
2. 默认禁止真实 LLM 与外部网络调用（socket 级补丁），只有显式设
   MINEDB_TESTS_ALLOW_REAL_LLM=1 才放行（可能产生费用）。回环地址仅用于
   本地 mock HTTP 服务，不会把请求发往外部接口。

护栏的验收方式是"把修复还原后哪条用例会变红"：tests/test_privacy.py
里的用例就是为此准备的。
"""

from __future__ import annotations

import atexit
import ipaddress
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
    """测试环境禁止外部网络调用（含真实 LLM）。"""


def _is_loopback_address(address) -> bool:
    """只信任字面回环 IP，不允许域名借 DNS/hosts 解析绕过外网禁令。"""
    if not isinstance(address, tuple) or not address:
        return False
    try:
        return ipaddress.ip_address(address[0]).is_loopback
    except ValueError:
        return False


def _blocked_message() -> str:
    return (
        "测试环境默认禁止外部网络调用（含真实 LLM），仅允许本地回环 mock。"
        "确需评测真实接口时请显式设 MINEDB_TESTS_ALLOW_REAL_LLM=1"
    )


if not ALLOW_REAL_LLM:
    _orig_socket_class = socket.socket
    _orig_create_connection = socket.create_connection

    class _BlockedSocket(_orig_socket_class):
        def connect(self, address, *args, **kwargs):
            if _is_loopback_address(address):
                return super().connect(address, *args, **kwargs)
            raise NetworkBlockedError(_blocked_message())

        def connect_ex(self, address, *args, **kwargs):
            if _is_loopback_address(address):
                return super().connect_ex(address, *args, **kwargs)
            raise NetworkBlockedError(_blocked_message())

    socket.socket = _BlockedSocket

    def _guarded_create_connection(address, *args, **kwargs):
        if _is_loopback_address(address):
            return _orig_create_connection(address, *args, **kwargs)
        raise NetworkBlockedError(_blocked_message())

    socket.create_connection = _guarded_create_connection

NETWORK_BLOCKED = not ALLOW_REAL_LLM
