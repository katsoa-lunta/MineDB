"""隐私护栏测试：禁网生效、日志脱敏、数据目录隔离。

每条用例对应一条红线；把修复还原后，对应用例必须变红。
"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import os
import socket
import tempfile
import unittest
from pathlib import Path

from minedb import config
from minedb.redact import redact


class NetworkGuardTest(unittest.TestCase):
    """默认无条件禁止真实 LLM 调用与网络调用，即使环境里配了 Key。"""

    def test_socket_blocked(self):
        if _bootstrap.ALLOW_REAL_LLM:
            self.skipTest("已显式放行真实网络（MINEDB_TESTS_ALLOW_REAL_LLM=1）")
        with self.assertRaises(_bootstrap.NetworkBlockedError):
            socket.create_connection(("example.com", 80))
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            with self.assertRaises(_bootstrap.NetworkBlockedError):
                sock.connect(("example.com", 80))
        finally:
            sock.close()

    def test_real_llm_blocked_even_with_key(self):
        """配了 Key 也必须被禁网补丁拦下。"""
        if _bootstrap.ALLOW_REAL_LLM:
            self.skipTest("已显式放行真实网络")
        from minedb.dialect import DUCKDB
        from minedb.llm import LLMUnavailableError, OpenAICompatibleClient

        client = OpenAICompatibleClient(api_key="sk-fakekey123456789")
        with self.assertRaises((LLMUnavailableError, _bootstrap.NetworkBlockedError)):
            client.generate_sql("每月支出", DUCKDB)


class RedactTest(unittest.TestCase):
    """日志/输出中的密钥形态必须脱敏。"""

    def test_api_key_masked(self):
        text = "Authorization: sk-abcdef1234567890 调用失败"
        self.assertNotIn("abcdef", redact(text))
        self.assertIn("***API_KEY***", redact(text))

    def test_bearer_token_masked(self):
        text = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9abcdef"
        self.assertIn("Bearer ***", redact(text))

    def test_kv_secret_masked(self):
        cases = {
            "api_key=abcdef123456": "abcdef",
            "token: abcdef1234567890": "abcdef",
            "password= hunter2abc": "hunter2",
        }
        for text, leaked in cases.items():
            out = redact(text)
            self.assertNotIn(leaked, out)
            self.assertIn("***", out)

    def test_normal_text_untouched(self):
        text = "每月支出汇总，共 12 个月"
        self.assertEqual(redact(text), text)


class DataDirIsolationTest(unittest.TestCase):
    """测试进程的数据目录必须指向进程独占临时目录，不得是默认真实目录。"""

    def test_data_dir_is_temp(self):
        self.assertEqual(config.data_dir(), Path(_bootstrap.DATA_DIR))
        self.assertTrue(
            tempfile.gettempdir() in str(config.data_dir())
            or "minedb_tests_" in str(config.data_dir())
        )

    def test_data_dir_not_home_default(self):
        self.assertNotEqual(config.data_dir(), Path.home() / config.DEFAULT_DIRNAME)

    def test_env_override(self):
        """护栏就是靠 MINEDB_DATA_DIR 生效的；还原它用例应失败。"""
        self.assertEqual(os.environ.get("MINEDB_DATA_DIR"), _bootstrap.DATA_DIR)


class FixtureIsSyntheticTest(unittest.TestCase):
    """fixture 里只允许编造占位符，不得出现真实商户/昵称形态。"""

    def test_fixtures_are_synthetic(self):
        fixtures = Path(__file__).resolve().parent / "fixtures"
        csv_text = (fixtures / "wechat_bill_synthetic.csv").read_text(encoding="utf-8")
        json_text = (fixtures / "chat_export_synthetic.json").read_text(encoding="utf-8")
        for marker in ["商户甲", "朋友甲", "合成"]:
            self.assertIn(marker, csv_text + json_text)
        # 编造数据不含真实手机号/身份证等形态
        import re

        self.assertIsNone(re.search(r"1[3-9]\d{9}", csv_text + json_text))


if __name__ == "__main__":
    unittest.main()
