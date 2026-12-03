"""查询结果 → 图表数据：输出 JSON 结构或极简 HTML 图。

不引入任何前端依赖：条形图用纯 HTML/CSS 画，离线可打开。
"""

from __future__ import annotations

import html
import json


def to_chart(columns: list[str], rows: list) -> dict:
    """两列且第二列可数值化时给条形图，否则退化为表格。"""
    rows = [tuple(r) for r in rows]
    if len(columns) == 2:
        try:
            values = [float(r[1]) if r[1] is not None else 0.0 for r in rows]
        except (TypeError, ValueError):
            values = None
        if values is not None:
            return {
                "type": "bar",
                "columns": columns,
                "labels": [str(r[0]) for r in rows],
                "values": values,
            }
    return {
        "type": "table",
        "columns": columns,
        "rows": [[_cell(c) for c in r] for r in rows],
    }


def chart_to_json(chart: dict) -> str:
    return json.dumps(chart, ensure_ascii=False, indent=2)


def render_html(chart: dict, title: str = "MineDB 图表") -> str:
    """渲染为可直接打开的极简 HTML（无外部依赖）。"""
    head = (
        '<!doctype html><html lang="zh"><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:2em;}"
        ".bar{background:#4a7; color:#fff; padding:2px 6px; margin:2px 0; border-radius:3px;}"
        "table{border-collapse:collapse;}td,th{border:1px solid #ccc;padding:4px 8px;}"
        "</style></head><body>"
        f"<h1>{html.escape(title)}</h1>"
    )
    if chart["type"] == "bar":
        max_v = max(chart["values"], default=0) or 1.0
        bars = []
        for label, value in zip(chart["labels"], chart["values"]):
            width = max(1, round(value / max_v * 80, 1))
            bars.append(
                f"<div><span>{html.escape(label)}</span> "
                f'<span class="bar" style="display:inline-block;width:{width}%">'
                f"{html.escape(str(round(value, 2)))}</span></div>"
            )
        return head + "\n".join(bars) + "</body></html>"
    cols = chart["columns"]
    thead = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
    trs = []
    for row in chart["rows"]:
        tds = "".join(f"<td>{html.escape(str(c))}</td>" for c in row)
        trs.append(f"<tr>{tds}</tr>")
    return head + f"<table><thead><tr>{thead}</tr></thead>{''.join(trs)}</table></body></html>"


def _cell(c):
    if c is None or isinstance(c, (int, float, str)):
        return c
    return str(c)
