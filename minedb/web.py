"""可选极简本地 Web 界面：http.server，仅绑定 127.0.0.1。

只做提问与 SQL 查询两件事，全部走安全闸；不提供任何写入口。
"""

from __future__ import annotations

import html
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from .charting import chart_to_json, render_html, to_chart
from .llm import CannotTranslateError
from .migrate import ensure_latest
from .redact import redact
from .sqlguard import ConfirmationRequired, SqlGuard, SqlGuardError
from .storage import Storage
from .text2sql import ask

_PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>MineDB</title>
<style>body{font-family:system-ui,sans-serif;margin:2em;max-width:900px;}
input[type=text]{width:70%;padding:6px;font-size:1em;}
table{border-collapse:collapse;}td,th{border:1px solid #ccc;padding:4px 8px;}
pre{background:#f4f4f4;padding:1em;}</style></head><body>
<h1>MineDB 个人数据仓库</h1>
<form method="get" action="/ask">
<p>提问：<input type="text" name="q" placeholder="每月支出汇总 / TOP 10 交易对方 ..." autofocus></p>
<p><button type="submit">提问</button></p>
</form>
<form method="get" action="/sql">
<p>SQL：<input type="text" name="sql"
placeholder="SELECT kind, sum(amount) FROM events GROUP BY kind"></p>
<p><button type="submit">执行（只读，过安全闸）</button></p>
</form>
</body></html>"""


def _table_html(columns, rows) -> str:
    thead = "".join(f"<th>{html.escape(str(c))}</th>" for c in columns)
    trs = []
    for row in rows:
        tds = "".join(f"<td>{html.escape('' if v is None else str(v))}</td>" for v in row)
        trs.append(f"<tr>{tds}</tr>")
    return f"<table><thead><tr>{thead}</tr></thead>{''.join(trs)}</table>"


def make_handler(db, backend):
    class Handler(BaseHTTPRequestHandler):
        def _send(
            self, text: str, status: int = 200, ctype: str = "text/html; charset=utf-8"
        ) -> None:
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # 静默访问日志，避免泄露问题内容到 stdout 日志
            return

        def do_GET(self):
            parsed = urlparse(self.path)
            params = parse_qs(parsed.query)
            storage = Storage.open(path=db, backend=backend)
            ensure_latest(storage)
            try:
                if parsed.path == "/":
                    self._send(_PAGE)
                    return
                if parsed.path == "/ask":
                    question = (params.get("q") or [""])[0].strip()
                    if not question:
                        self._send(_PAGE)
                        return
                    try:
                        answer = ask(question, storage, confirmed=True)
                    except CannotTranslateError as exc:
                        self._send(
                            f"<html><body><p>{html.escape(str(exc))}</p>"
                            f"<p><a href='/'>返回</a></p></body></html>",
                            status=400,
                        )
                        return
                    except ConfirmationRequired as exc:
                        self._send(
                            f"<html><body><p>{html.escape(str(exc))}</p></body></html>", status=413
                        )
                        return
                    chart_html = render_html(answer.chart, title=question)
                    sql_block = f"<pre>{html.escape(answer.sql)}</pre>"
                    self._send(chart_html.replace("</body>", f"{sql_block}</body>"))
                    return
                if parsed.path == "/sql":
                    sql_text = (params.get("sql") or [""])[0].strip()
                    if not sql_text:
                        self._send(_PAGE)
                        return
                    guard = SqlGuard(storage)
                    try:
                        result = guard.run(sql_text, confirmed=True)
                    except SqlGuardError as exc:
                        self._send(
                            f"<html><body><p>安全闸拦截：{html.escape(str(exc))}</p>"
                            f"<p><a href='/'>返回</a></p></body></html>",
                            status=403,
                        )
                        return
                    except Exception as exc:
                        self._send(
                            f"<html><body><p>执行失败：{html.escape(redact(str(exc)))}</p>"
                            f"</body></html>",
                            status=400,
                        )
                        return
                    chart = to_chart(result.columns, result.rows)
                    page = (
                        "<html><body>"
                        + _table_html(result.columns, result.rows)
                        + f"<pre>{html.escape(chart_to_json(chart))}</pre>"
                        + "<p><a href='/'>返回</a></p></body></html>"
                    )
                    self._send(page)
                    return
                self._send("<html><body>404</body></html>", status=404)
            finally:
                storage.close()

    return Handler


def run_server(port: int = 8765, db=None, backend=None) -> None:
    # 只绑定 127.0.0.1：数据不出本机，局域网也不可访问
    server = HTTPServer(("127.0.0.1", port), make_handler(db, backend))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
