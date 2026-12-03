"""性能基准：合成事件流上的常用聚合查询耗时。

性能底线：100 万行合成事件，常用聚合查询 P95 < 500ms。
默认 100 万行；测试里用 --small 小规模快速验证。

注意：基准数据全部由 tools/make_fixture_data.generate_events 合成，
不来自任何真实个人数据。
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from minedb.dialect import Dialect  # noqa: E402
from minedb.migrate import ensure_latest  # noqa: E402
from minedb.storage import Storage  # noqa: E402
from tools.make_fixture_data import generate_events  # noqa: E402


def _bench_queries(dialect: Dialect) -> list[tuple[str, str]]:
    month = dialect.month_expr("event_time")
    day = dialect.day_expr("event_time")
    return [
        ("按月汇总", f"SELECT {month} AS m, sum(amount) FROM events GROUP BY m ORDER BY m"),
        ("按 kind 汇总", "SELECT kind, sum(amount) FROM events GROUP BY kind ORDER BY 2 DESC"),
        (
            "TOP 10 交易对方",
            "SELECT actor, sum(amount) t FROM events WHERE kind='expense' "
            "GROUP BY actor ORDER BY t DESC LIMIT 10",
        ),
        ("按日汇总", f"SELECT {day} AS d, count(*) FROM events GROUP BY d ORDER BY d"),
        ("全表计数", "SELECT count(*) FROM events"),
    ]


def run_benchmark(rows: int = 1_000_000, backend: str | None = None) -> dict:
    """在临时仓库上跑基准，返回每项查询的耗时（秒）与行数信息。"""
    tmp = Path(tempfile.mkdtemp(prefix="minedb_bench_"))
    path = str(tmp / "bench.duckdb" if (backend or "duckdb") == "duckdb" else tmp / "bench.sqlite")
    storage = Storage.open(path=path, backend=backend)
    ensure_latest(storage)
    t0 = time.perf_counter()
    events = generate_events(rows)
    batch = 5000
    for i in range(0, len(events), batch):
        storage.insert_events(events[i : i + batch])
    insert_seconds = time.perf_counter() - t0
    timings: dict[str, float] = {}
    for name, sql in _bench_queries(storage.dialect):
        t0 = time.perf_counter()
        storage.query(sql)
        timings[name] = time.perf_counter() - t0
    storage.close()
    return {
        "rows": rows,
        "backend": storage.backend,
        "insert_seconds": round(insert_seconds, 4),
        "timings": {k: round(v, 4) for k, v in timings.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="MineDB 性能基准（合成数据）")
    parser.add_argument("--rows", type=int, default=1_000_000, help="合成事件行数")
    parser.add_argument("--small", action="store_true", help="小规模快速模式（1 万行）")
    parser.add_argument("--backend", default=None, choices=["duckdb", "sqlite"])
    args = parser.parse_args()
    rows = 10_000 if args.small else args.rows
    result = run_benchmark(rows=rows, backend=args.backend)
    print(f"后端：{result['backend']}，行数：{result['rows']}")
    print(f"写入耗时：{result['insert_seconds']} s")
    for name, secs in result["timings"].items():
        status = "OK" if secs < 0.5 else "超过 500ms 底线！"
        print(f"  {name}: {secs} s  [{status}]")


if __name__ == "__main__":
    main()
