"""基准冒烟测试：小规模合成数据上验证 benchmark 可运行且输出结构正确。

性能底线（100 万行 P95 < 500ms）由 tools/benchmark.py 在开发机上验证；
测试环境只跑小规模，保证离线全绿且快。
"""

try:
    from tests import _bootstrap  # noqa: F401
except ImportError:
    import _bootstrap  # noqa: F401

import unittest

from tools.benchmark import run_benchmark


class BenchmarkSmokeTest(unittest.TestCase):
    def test_small_run(self):
        result = run_benchmark(rows=2000)
        self.assertEqual(result["rows"], 2000)
        self.assertIn(result["backend"], {"duckdb", "sqlite"})
        for name, secs in result["timings"].items():
            with self.subTest(query=name):
                self.assertGreaterEqual(secs, 0)
                self.assertLess(secs, 60, f"{name} 耗时异常：{secs}s")


if __name__ == "__main__":
    unittest.main()
