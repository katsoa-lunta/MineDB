"""真实 LLM 客户端的离线回归与显式真实接口集成测试。"""

try:
    from tests import _bootstrap
except ImportError:
    import _bootstrap

import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from minedb.cli import main
from minedb.config import load_llm_settings
from minedb.dialect import DUCKDB
from minedb.llm import (
    LLMError,
    LLMUnavailableError,
    OfflineRuleClient,
    OpenAICompatibleClient,
    select_client,
)
from minedb.migrate import ensure_latest
from minedb.sqlguard import sanitize
from minedb.storage import Storage
from minedb.text2sql import ask

_LLM_ENV_KEYS = (
    "MINEDB_ENV_FILE",
    "MINEDB_LLM_API_KEY",
    "MINEDB_LLM_BASE_URL",
    "MINEDB_LLM_MODEL",
    "MINEDB_LLM_TIMEOUT",
    "MINEDB_LLM_ENABLED",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
)


class MockLLMServer:
    """仅绑定回环地址的 OpenAI chat completions 最小 mock。"""

    def __init__(self, response, status: int = 200):
        self.response = response
        self.status = status
        self.requests = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                owner.requests.append(
                    {
                        "path": self.path,
                        "authorization": self.headers.get("Authorization"),
                        "content_type": self.headers.get("Content-Type"),
                        "raw": raw.decode("utf-8"),
                    }
                )
                if isinstance(owner.response, str):
                    body = owner.response.encode("utf-8")
                else:
                    body = json.dumps(owner.response, ensure_ascii=False).encode("utf-8")
                self.send_response(owner.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt, *_args):
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def completion(sql: str) -> dict:
    return {"choices": [{"message": {"content": sql}}]}


class LLMTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="minedb_llm_test_")
        self.addCleanup(self.tempdir.cleanup)
        self.missing_env = Path(self.tempdir.name) / "missing.env"
        env_patch = patch.dict(os.environ, {}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        for key in _LLM_ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["MINEDB_ENV_FILE"] = str(self.missing_env)

    def client(self, base_url: str = "http://127.0.0.1:9/v1", **kwargs):
        return OpenAICompatibleClient(
            api_key="sk-fake-test-key-123456",
            base_url=base_url,
            model="test-model",
            env_file=self.missing_env,
            **kwargs,
        )


class LLMConfigTest(LLMTestCase):
    def test_dotenv_configuration(self):
        env_file = Path(self.tempdir.name) / "custom.env"
        env_file.write_text(
            "MINEDB_LLM_API_KEY='sk-from-dotenv-123456'\n"
            "MINEDB_LLM_BASE_URL=https://llm.example.test/v1\n"
            "MINEDB_LLM_MODEL=synthetic-model\n"
            "MINEDB_LLM_TIMEOUT=12.5\n",
            encoding="utf-8",
        )
        settings = load_llm_settings(env_file)
        self.assertEqual(settings.api_key, "sk-from-dotenv-123456")
        self.assertEqual(settings.base_url, "https://llm.example.test/v1")
        self.assertEqual(settings.model, "synthetic-model")
        self.assertEqual(settings.timeout, 12.5)
        self.assertNotIn("sk-from-dotenv-123456", repr(settings))

    def test_openai_environment_compatibility_and_minedb_precedence(self):
        os.environ["OPENAI_API_KEY"] = "sk-openai-compatible-123456"
        os.environ["OPENAI_BASE_URL"] = "https://openai-compatible.example.test/v1"
        os.environ["OPENAI_MODEL"] = "compatible-model"
        settings = load_llm_settings(self.missing_env)
        self.assertEqual(settings.api_key, "sk-openai-compatible-123456")
        self.assertEqual(settings.base_url, "https://openai-compatible.example.test/v1")
        self.assertEqual(settings.model, "compatible-model")

        os.environ["MINEDB_LLM_API_KEY"] = "sk-minedb-preferred-123456"
        os.environ["MINEDB_LLM_MODEL"] = "minedb-model"
        settings = load_llm_settings(self.missing_env)
        self.assertEqual(settings.api_key, "sk-minedb-preferred-123456")
        self.assertEqual(settings.model, "minedb-model")

    def test_invalid_timeout_is_clear(self):
        os.environ["MINEDB_LLM_TIMEOUT"] = "not-a-number"
        with self.assertRaisesRegex(ValueError, "正数"):
            load_llm_settings(self.missing_env)


class OpenAICompatibleClientTest(LLMTestCase):
    def test_request_contains_schema_and_question_but_never_data_rows(self):
        """即使库里有可识别行，HTTP 请求也只能包含 schema、方言与问题。"""
        private_row_marker = "SYNTHETIC_PRIVATE_ROW_NEVER_SEND_7F3A"
        storage = Storage.open(":memory:", backend="sqlite")
        self.addCleanup(storage.close)
        ensure_latest(storage)
        storage.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "synthetic-event-id",
                "2024-01-01 00:00:00",
                "synthetic-source",
                private_row_marker,
                "message",
                None,
                "{}",
                "2024-01",
            ),
        )
        with MockLLMServer(completion("SELECT actor FROM events")) as server:
            answer = ask(
                "查询消息发送者",
                storage,
                llm=self.client(server.base_url),
            )

        self.assertEqual(answer.result.rows[0][0], private_row_marker)
        self.assertEqual(answer.explanation, "LLM Text2SQL")
        self.assertIn("LIMIT 1000", answer.sql)
        self.assertEqual(len(server.requests), 1)
        request = server.requests[0]
        self.assertEqual(request["path"], "/v1/chat/completions")
        self.assertEqual(request["authorization"], "Bearer sk-fake-test-key-123456")
        self.assertEqual(request["content_type"], "application/json")
        self.assertNotIn(private_row_marker, request["raw"])

        body = json.loads(request["raw"])
        self.assertEqual(set(body), {"model", "messages", "temperature"})
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(
            body["messages"][1],
            {"role": "user", "content": "查询消息发送者"},
        )
        self.assertEqual(body["messages"][0]["role"], "system")
        self.assertIn("event_id VARCHAR PRIMARY KEY", body["messages"][0]["content"])
        self.assertIn("SQL 方言：sqlite", body["messages"][0]["content"])
        self.assertNotIn(private_row_marker, json.dumps(body, ensure_ascii=False))

    def test_code_fence_is_removed_before_guard(self):
        storage = Storage.open(":memory:", backend="sqlite")
        self.addCleanup(storage.close)
        ensure_latest(storage)
        with MockLLMServer(completion("```sql\nSELECT count(*) FROM events\n```")) as server:
            answer = ask("总数", storage, llm=self.client(server.base_url))
        self.assertTrue(answer.sql.startswith("SELECT count(*)"))
        self.assertNotIn("```", answer.sql)
        self.assertEqual(answer.result.rows[0][0], 0)

    def test_http_error_is_friendly_and_does_not_leak_key(self):
        with MockLLMServer({"error": "synthetic error"}, status=401) as server:
            with self.assertRaises(LLMUnavailableError) as caught:
                self.client(server.base_url).generate_sql("每月支出", DUCKDB)
        self.assertIn("HTTP 401", str(caught.exception))
        self.assertNotIn("sk-fake-test-key-123456", str(caught.exception))

    def test_invalid_json_and_response_shape_are_rejected(self):
        responses = ["not-json", {"choices": []}, {"choices": [{"message": {"content": []}}]}]
        for response in responses:
            with self.subTest(response=response):
                with MockLLMServer(response) as server:
                    with self.assertRaises(LLMError):
                        self.client(server.base_url).generate_sql("每月支出", DUCKDB)

    def test_timeout_and_network_errors_are_wrapped_and_redacted(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaisesRegex(LLMUnavailableError, "timed out"):
                self.client().generate_sql("每月支出", DUCKDB)

        error = urllib.error.URLError("failed for sk-fake-test-key-123456")
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(LLMUnavailableError) as caught:
                self.client().generate_sql("每月支出", DUCKDB)
        self.assertNotIn("sk-fake-test-key-123456", str(caught.exception))
        self.assertIn("***API_KEY***", str(caught.exception))

    def test_direct_client_without_key_explains_configuration(self):
        client = OpenAICompatibleClient(api_key="", env_file=self.missing_env)
        with self.assertRaises(LLMUnavailableError) as caught:
            client.generate_sql("每月支出", DUCKDB)
        self.assertIn("MINEDB_LLM_API_KEY", str(caught.exception))


class EngineSelectionAndGuardTest(LLMTestCase):
    def test_missing_key_falls_back_to_rules_with_visible_warning(self):
        selection = select_client("llm", env_file=self.missing_env)
        self.assertIsInstance(selection.client, OfflineRuleClient)
        self.assertIn("未配置 LLM，已回退规则引擎", selection.warning)

        storage = Storage.open(":memory:", backend="sqlite")
        self.addCleanup(storage.close)
        ensure_latest(storage)
        answer = ask("每月支出汇总", storage, engine="llm")
        self.assertEqual(answer.explanation, "离线规则 Text2SQL")
        self.assertIn("已回退规则引擎", answer.warning)

    def test_cli_missing_key_fallback_is_not_silent(self):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(
                [
                    "--backend",
                    "sqlite",
                    "--db",
                    ":memory:",
                    "ask",
                    "每月支出汇总",
                    "--engine",
                    "llm",
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("未配置 LLM，已回退规则引擎", stderr.getvalue())
        self.assertIn("SQL：", stdout.getvalue())

    def test_default_engine_stays_offline_even_when_key_exists(self):
        os.environ["MINEDB_LLM_API_KEY"] = "sk-must-not-be-used-123456"
        os.environ["MINEDB_LLM_ENABLED"] = "1"
        storage = Storage.open(":memory:", backend="sqlite")
        self.addCleanup(storage.close)
        ensure_latest(storage)
        answer = ask("每月支出汇总", storage)
        self.assertEqual(answer.explanation, "离线规则 Text2SQL")

    def test_llm_bad_sql_is_blocked_by_sqlguard_and_cli(self):
        with MockLLMServer(completion("DELETE FROM events")) as server:
            os.environ["MINEDB_LLM_API_KEY"] = "sk-fake-test-key-123456"
            os.environ["MINEDB_LLM_BASE_URL"] = server.base_url
            os.environ["MINEDB_LLM_MODEL"] = "test-model"
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                code = main(
                    [
                        "--backend",
                        "sqlite",
                        "--db",
                        ":memory:",
                        "ask",
                        "删除全部事件",
                        "--engine",
                        "llm",
                    ]
                )
        self.assertEqual(code, 4)
        self.assertIn("安全闸拦截", stderr.getvalue())
        self.assertIn("SQL 未执行", stderr.getvalue())


_REAL_SETTINGS = load_llm_settings() if _bootstrap.ALLOW_REAL_LLM else None
_REAL_LLM_READY = bool(_REAL_SETTINGS and _REAL_SETTINGS.api_key)


@unittest.skipUnless(
    _REAL_LLM_READY,
    "真实 LLM 集成测试需 MINEDB_TESTS_ALLOW_REAL_LLM=1 且配置 API Key",
)
class RealLLMIntegrationTest(unittest.TestCase):
    def test_real_chat_completion_generates_guardable_sql(self):
        client = OpenAICompatibleClient()
        sql = client.generate_sql("查询 events 表总记录数", DUCKDB)
        guarded = sanitize(sql)
        self.assertTrue(guarded.lstrip().upper().startswith(("SELECT", "WITH")))
        self.assertIn("LIMIT", guarded.upper())


if __name__ == "__main__":
    unittest.main()
