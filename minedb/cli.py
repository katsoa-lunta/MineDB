"""MineDB 命令行入口：导入 / 提问 / SQL 编辑器 / 迁移 / Web 界面。

所有面向用户的文案一律中文；涉及密钥的输出先脱敏再打印。
"""

from __future__ import annotations

import argparse
import sys

from connectors import get_connector, list_connectors

from .charting import chart_to_json, render_html
from .llm import CannotTranslateError, LLMError, select_client
from .migrate import current_version, ensure_latest, migrate_down, migrate_up
from .redact import redact
from .sqlguard import ConfirmationRequired, SqlGuard, SqlGuardError
from .storage import Storage
from .text2sql import ask


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="minedb", description="MineDB 个人数据仓库 + Text2SQL")
    parser.add_argument("--db", default=None, help="仓库文件路径（默认取数据目录下的 warehouse）")
    parser.add_argument("--backend", default=None, choices=["duckdb", "sqlite"], help="存储后端")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_import = sub.add_parser("import", help="导入数据源文件")
    p_import.add_argument("connector", help=f"connector 名，可选：{'、'.join(list_connectors())}")
    p_import.add_argument("file", help="源文件路径")

    p_ask = sub.add_parser("ask", help="自然语言提问（Text2SQL）")
    p_ask.add_argument("question", help="问题，如「每月支出汇总」")
    p_ask.add_argument("--json", action="store_true", help="输出图表 JSON")
    p_ask.add_argument("--html", default=None, help="输出 HTML 图表到指定文件")
    p_ask.add_argument("--yes", action="store_true", help="扫描行数超阈值时直接确认")
    p_ask.add_argument(
        "--engine",
        choices=["rules", "llm"],
        default="rules",
        help="Text2SQL 引擎：rules 为离线规则（默认），llm 为 OpenAI 兼容接口",
    )

    p_sql = sub.add_parser("sql", help="SQL 编辑器（过安全闸）")
    p_sql.add_argument("--sql", default=None, help="一次性执行的 SQL；缺省进入交互模式")
    p_sql.add_argument("--yes", action="store_true", help="扫描行数超阈值时直接确认")

    p_migrate = sub.add_parser("migrate", help="schema 迁移")
    p_migrate.add_argument("--down", type=int, default=0, help="回滚步数（缺省前滚到最新）")

    p_serve = sub.add_parser("serve", help="启动本地 Web 界面（仅 127.0.0.1）")
    p_serve.add_argument("--port", type=int, default=8765)
    return parser


def _open_storage(args) -> Storage:
    storage = Storage.open(path=args.db, backend=args.backend)
    ensure_latest(storage)
    return storage


def _print_table(columns, rows) -> None:
    widths = [len(str(c)) for c in columns]
    str_rows = [["" if v is None else str(v) for v in r] for r in rows]
    for r in str_rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(cell))
    header = " | ".join(str(c).ljust(widths[i]) for i, c in enumerate(columns))
    print(header)
    print("-+-".join("-" * w for w in widths))
    for r in str_rows:
        print(" | ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)))


def cmd_import(args) -> int:
    storage = _open_storage(args)
    connector = get_connector(args.connector)
    report = connector.import_file(storage, args.file)
    storage.close()
    print(f"导入完成：{report.file}")
    print(f"  connector：{report.connector}")
    print(
        f"  总行数：{report.rows_total}，新增 {report.rows_imported}，"
        f"重复 {report.rows_duplicated}，拒绝 {report.rows_rejected}"
    )
    if report.skipped_already_imported:
        print("  该文件此前已导入过（内容哈希一致），本次整文件跳过。")
    for r in report.rejects_sample:
        print(f"  [拒绝] 第 {r.line_no} 行：{r.reason}")
    return 0


def cmd_ask(args) -> int:
    storage = _open_storage(args)
    try:
        selection = select_client(args.engine)
        if selection.warning:
            print(redact(selection.warning), file=sys.stderr)
        answer = ask(args.question, storage, llm=selection.client, confirmed=args.yes)
    except CannotTranslateError as exc:
        print(redact(str(exc)), file=sys.stderr)
        return 2
    except ConfirmationRequired as exc:
        print(redact(str(exc)), file=sys.stderr)
        print("如需执行请加 --yes 确认。", file=sys.stderr)
        return 3
    except SqlGuardError as exc:
        print(f"安全闸拦截，SQL 未执行：{redact(str(exc))}", file=sys.stderr)
        return 4
    except LLMError as exc:
        print(f"LLM 调用失败：{redact(str(exc))}", file=sys.stderr)
        return 5
    except Exception as exc:
        print(f"执行失败：{redact(str(exc))}", file=sys.stderr)
        return 6
    finally:
        storage.close()
    print(f"SQL：{answer.sql}")
    _print_table(answer.result.columns, answer.result.rows)
    if args.json:
        print(chart_to_json(answer.chart))
    if args.html:
        with open(args.html, "w", encoding="utf-8") as f:
            f.write(render_html(answer.chart, title=args.question))
        print(f"HTML 图表已写入：{args.html}")
    return 0


def _run_sql(storage, sql: str, confirmed: bool) -> bool:
    guard = SqlGuard(storage)
    try:
        result = guard.run(sql, confirmed=confirmed)
    except ConfirmationRequired as exc:
        print(str(exc))
        if confirmed:
            return False
        choice = input("确认执行？[y/N] ").strip().lower()
        if choice != "y":
            print("已取消。")
            return False
        return _run_sql(storage, sql, confirmed=True)
    except SqlGuardError as exc:
        print(f"安全闸拦截：{exc}")
        return False
    except Exception as exc:  # 后端语法错误等
        print(f"执行失败：{redact(str(exc))}")
        return False
    _print_table(result.columns, result.rows)
    print(f"（{len(result.rows)} 行，LIMIT {result.enforced_limit}）")
    return True


def cmd_sql(args) -> int:
    storage = _open_storage(args)
    if args.sql is not None:
        ok = _run_sql(storage, args.sql, confirmed=args.yes)
        storage.close()
        return 0 if ok else 4
    print("MineDB SQL 编辑器（只读，过安全闸）。输入 exit 退出。")
    while True:
        try:
            line = input("minedb> ").strip()
        except EOFError:
            break
        if line.lower() in {"exit", "quit"}:
            break
        if not line:
            continue
        _run_sql(storage, line, confirmed=args.yes)
    storage.close()
    return 0


def cmd_migrate(args) -> int:
    storage = Storage.open(path=args.db, backend=args.backend)
    if args.down > 0:
        rolled = migrate_down(storage, steps=args.down)
        print(f"已回滚：{', '.join(rolled) if rolled else '（无可回滚迁移）'}")
    else:
        executed = migrate_up(storage)
        print(f"已前滚：{', '.join(executed) if executed else '（已是最新）'}")
    print(f"当前版本：{current_version(storage)}")
    storage.close()
    return 0


def cmd_serve(args) -> int:
    from .web import run_server

    print(f"MineDB Web 界面启动：http://127.0.0.1:{args.port}（仅本机访问）")
    run_server(port=args.port, db=args.db, backend=args.backend)
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "import": cmd_import,
        "ask": cmd_ask,
        "sql": cmd_sql,
        "migrate": cmd_migrate,
        "serve": cmd_serve,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
