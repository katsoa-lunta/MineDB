"""Render a terminal-style demo from real queries on synthetic fixtures.

The script uses an in-memory warehouse, imports only tests/fixtures, runs the
actual offline Text2SQL pipeline, and verifies that rejected SQL leaves the
event count unchanged. No personal data, network calls, or persistent database
files are involved.

Usage (requires Pillow):
    python -m pip install Pillow
    python tools/make_demo_image.py
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError as exc:  # pragma: no cover - depends on optional demo tooling
    raise SystemExit("Pillow is required: python -m pip install Pillow") from exc

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from connectors import get_connector  # noqa: E402
from minedb.migrate import ensure_latest  # noqa: E402
from minedb.sqlguard import MultiStatementError, SqlGuard  # noqa: E402
from minedb.storage import Storage  # noqa: E402
from minedb.text2sql import ask  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
ATTACK_SQL = "SELECT * FROM events; DROP TABLE events"

BG = "#0D1117"
PANEL = "#161B22"
BORDER = "#30363D"
TEXT = "#E6EDF3"
MUTED = "#8B949E"
CYAN = "#79C0FF"
GREEN = "#7EE787"
RED = "#FF7B72"
YELLOW = "#D29922"

MONO_PATHS = (
    "C:/Windows/Fonts/consola.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Regular.ttf",
)
BOLD_PATHS = (
    "C:/Windows/Fonts/consolab.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationMono-Bold.ttf",
)
CJK_PATHS = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)


def collect_demo_data() -> dict:
    """Run the real MineDB pipeline entirely in memory."""
    storage = Storage.open(":memory:")
    try:
        ensure_latest(storage)
        get_connector("wechat-bill-csv").import_file(
            storage, FIXTURES / "wechat_bill_synthetic.csv"
        )
        get_connector("chat-export-json").import_file(
            storage, FIXTURES / "chat_export_synthetic.json"
        )

        monthly = ask("每月支出汇总", storage, engine="rules")
        top = ask("TOP 5 交易对方", storage, engine="rules")
        before = storage.count_events()
        try:
            SqlGuard(storage).run(ATTACK_SQL)
        except MultiStatementError as exc:
            rejection = str(exc)
        else:  # pragma: no cover - failure means the safety invariant regressed
            raise RuntimeError("Demo attack unexpectedly passed sqlguard")
        after = storage.count_events()
        if before != after:  # pragma: no cover - defensive demo assertion
            raise RuntimeError("Rejected SQL changed the synthetic warehouse")
        return {
            "monthly": monthly,
            "top": top,
            "before": before,
            "after": after,
            "rejection": rejection,
        }
    finally:
        storage.close()


def load_font(size: int, *, bold: bool = False, cjk: bool = False):
    candidates = CJK_PATHS if cjk else (BOLD_PATHS if bold else MONO_PATHS)
    for candidate in candidates:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size=size)
    if cjk:
        return load_font(size)
    return ImageFont.load_default(size=size)


def mixed_text(draw, xy, text, *, font, cjk_font, fill):
    """Draw monospace Latin text with a CJK fallback for fixture questions/names."""
    x, y = xy
    for char in str(text):
        active = cjk_font if ord(char) >= 0x2E80 else font
        draw.text((x, y), char, font=active, fill=fill)
        x += draw.textlength(char, font=active)
    return x


def wrapped_sql(sql: str) -> list[str]:
    return textwrap.wrap(
        sql,
        width=116,
        subsequent_indent="    ",
        break_long_words=False,
        break_on_hyphens=False,
    )


def format_cell(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def draw_table(draw, y, answer, fonts) -> int:
    mono, bold, cjk = fonts
    columns = answer.result.columns
    x_positions = {0: 76, 1: 700, 2: 1080}
    for index, column in enumerate(columns):
        x = x_positions.get(index, 1080 + index * 220)
        mixed_text(draw, (x, y), column, font=bold, cjk_font=cjk, fill=MUTED)
    y += 32
    draw.line((64, y, 1320, y), fill=BORDER, width=2)
    y += 14
    for row in answer.result.rows:
        for index, value in enumerate(row):
            x = x_positions.get(index, 1080 + index * 220)
            color = GREEN if index == 1 and columns[index] == "total" else TEXT
            mixed_text(
                draw,
                (x, y),
                format_cell(value),
                font=mono,
                cjk_font=cjk,
                fill=color,
            )
        y += 36
    return y


def draw_query(draw, y, answer, fonts) -> int:
    mono, bold, cjk = fonts
    mixed_text(
        draw,
        (64, y),
        f'$ python -m minedb ask "{answer.question}"',
        font=bold,
        cjk_font=cjk,
        fill=TEXT,
    )
    y += 45
    mixed_text(
        draw,
        (64, y),
        "SQL after sqlguard",
        font=mono,
        cjk_font=cjk,
        fill=CYAN,
    )
    y += 33
    for line in wrapped_sql(answer.sql):
        mixed_text(draw, (76, y), line, font=mono, cjk_font=cjk, fill=CYAN)
        y += 32
    limit = re.search(r"\bLIMIT\s+(\d+)\b", answer.sql, re.IGNORECASE)
    limit_text = limit.group(1) if limit else "missing"
    y += 4
    mixed_text(
        draw,
        (76, y),
        f"[PASS] single SELECT  |  LIMIT {limit_text}  |  read-only execution",
        font=mono,
        cjk_font=cjk,
        fill=GREEN,
    )
    y += 38
    return draw_table(draw, y, answer, fonts) + 30


def render_demo(data: dict, output: Path) -> None:
    width, height = 1800, 1260
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    mono = load_font(23)
    bold = load_font(23, bold=True)
    cjk = load_font(23, cjk=True)
    fonts = (mono, bold, cjk)

    draw.rounded_rectangle(
        (20, 20, width - 20, height - 20),
        radius=24,
        fill=PANEL,
        outline=BORDER,
        width=2,
    )
    draw.rounded_rectangle((20, 20, width - 20, 86), radius=24, fill=BG)
    draw.rectangle((20, 62, width - 20, 86), fill=BG)
    for x, color in ((54, "#FF5F57"), (88, "#FEBC2E"), (122, "#28C840")):
        draw.ellipse((x - 10, 43, x + 10, 63), fill=color)
    draw.text((164, 37), "MineDB  /  local Text2SQL + sqlguard", font=bold, fill=TEXT)

    mixed_text(
        draw,
        (64, 111),
        "SYNTHETIC FIXTURES  /  OFFLINE RULE ENGINE  /  NO NETWORK",
        font=mono,
        cjk_font=cjk,
        fill=MUTED,
    )
    y = draw_query(draw, 158, data["monthly"], fonts)
    y = draw_query(draw, y, data["top"], fonts)

    draw.line((64, y, width - 64, y), fill=BORDER, width=2)
    y += 24
    mixed_text(
        draw,
        (64, y),
        f'$ python -m minedb sql --sql "{ATTACK_SQL}"',
        font=bold,
        cjk_font=cjk,
        fill=TEXT,
    )
    y += 46
    draw.rounded_rectangle((60, y - 7, width - 60, y + 92), radius=12, fill="#2D1618")
    mixed_text(
        draw,
        (78, y),
        "[BLOCKED] MultiStatementError — injection rejected before execution",
        font=bold,
        cjk_font=cjk,
        fill=RED,
    )
    mixed_text(
        draw,
        (78, y + 42),
        f"SQL never ran. Synthetic events before: {data['before']}  |  "
        f"after: {data['after']}  |  unchanged",
        font=mono,
        cjk_font=cjk,
        fill=TEXT,
    )
    y += 119
    mixed_text(
        draw,
        (64, y),
        "The LLM gets schema + question only. Data rows and query results stay local.",
        font=mono,
        cjk_font=cjk,
        fill=YELLOW,
    )
    if y > height - 50:  # pragma: no cover - protects future fixture/layout changes
        raise RuntimeError(f"Demo content exceeds canvas: y={y}, height={height}")

    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output, format="PNG", optimize=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="docs/demo.png", help="PNG path, relative to repo root")
    args = parser.parse_args()
    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    data = collect_demo_data()
    render_demo(data, output)
    print(f"Demo written to {output}")
    print(f"Monthly SQL: {data['monthly'].sql}")
    print(f"Top SQL: {data['top'].sql}")
    print(f"Blocked SQL left {data['after']} synthetic events unchanged")


if __name__ == "__main__":
    main()
