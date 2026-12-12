# MineDB

**English** | [简体中文](README.zh-CN.md)

![Python 3.10+](https://img.shields.io/badge/Python-%3E%3D3.10-3776AB?logo=python&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellowgreen.svg)](LICENSE)
![local-first](https://img.shields.io/badge/local--first-offline%20by%20default-0A7E8C)

> **Your personal data warehouse. DuckDB + Text2SQL with a hard SQL safety gate — data never leaves your machine.**

## Part of the Local Privacy Toolbox

| Project | What it does |
| --- | --- |
| [ChatScope](https://github.com/katsoa-lunta/ChatScope) | Semantic search for chat exports |
| [VoiceTrail](https://github.com/katsoa-lunta/VoiceTrail) | Local voice-message transcription & analysis |
| **[MineDB](https://github.com/katsoa-lunta/MineDB)** | **Personal data warehouse + Text2SQL with a hard SQL safety gate** |
| [GroupGraph](https://github.com/katsoa-lunta/GroupGraph) | Group-chat social graph analysis |
| [PhotoNest](https://github.com/katsoa-lunta/PhotoNest) | Local smart photo album |
| [MiniMe](https://github.com/katsoa-lunta/MiniMe) | Fine-tune a digital twin of your texting style |

MineDB turns exports such as bills and chats into one local event stream, stores them in embedded DuckDB (with a standard-library SQLite fallback), and lets you ask questions in natural language. It is a single-user, local-first tool: no Docker, no server process, and no account required.

![MineDB runs real offline Text2SQL queries on synthetic fixtures and rejects injected SQL before execution](docs/demo.png)

*Real output from the offline rule engine on synthetic fixtures, plus a real `sqlguard` rejection. [Regenerate the demo](tools/make_demo_image.py) with `python tools/make_demo_image.py` (requires Pillow).*

## Why MineDB?

- **A hard SQL safety gate, not a prompt suggestion.** Every generated query—whether written by a person, produced by offline rules, or returned by an LLM—must pass [`sqlguard`](minedb/sqlguard.py) before execution. There is no LLM bypass path.
- **Offline by default.** The built-in rule engine performs Text2SQL locally with zero runtime dependencies and no network calls. Configuring an API key never enables network access by itself.
- **Local, embedded analytics.** DuckDB is the default analytical store; SQLite is an automatic fallback when DuckDB is unavailable.
- **One event model for many sources.** The [unified event schema](schema/events.md) normalizes `event_time`, `source`, `actor`, `kind`, `amount`, and `payload_json`, keeping source-specific fields in JSON.
- **Idempotent connectors.** Content hashes and per-event identities make re-importing the same file safe: importing twice has the same result as importing once.
- **Useful local interfaces.** Ask questions, inspect read-only SQL, generate HTML charts, or use the minimal Web UI bound to `127.0.0.1` only.

## The SQL safety gate

The pipeline is always:

```text
question → rules or explicitly selected LLM → SQL → sqlguard → read-only execution
                                                       ↓
                                             rejected SQL never runs
```

`sqlguard` enforces the following invariants:

- Only one `SELECT` statement (including a `WITH` CTE) is accepted. Multi-statement input, writes, DDL, `ATTACH`, `COPY`, `UNION`, and other dangerous constructs are rejected.
- A top-level `LIMIT` is always present. Missing limits are appended, oversized limits are capped to 1,000 by default, and bypasses such as `LIMIT -1`, `LIMIT ALL`, or expressions are rejected.
- File-reading functions and system catalogs other than `information_schema` are blocked.
- `EXPLAIN` estimates scan size before execution; scans above the threshold require explicit confirmation.
- Queries run under read-only constraints: SQLite uses `query_only`; DuckDB uses an explicit transaction with rollback as a second line of defense.
- The dedicated [adversarial suite](tests/test_sqlguard_adversarial.py) covers 24 injection, privilege-escalation, metadata-access, and limit-bypass scenarios, plus an execution-layer write-blocking test.

The project treats an incorrect answer as a product bug, but an LLM query that modifies data as a security incident.

## Quick start

Requires **Python 3.10 or newer**.

```bash
git clone https://github.com/katsoa-lunta/MineDB.git
cd MineDB
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux: source .venv/bin/activate

python -m pip install -e ".[duckdb]"
# DuckDB is optional: use `python -m pip install -e .` for SQLite fallback.
```

Run against the included **synthetic** bill and chat fixtures:

```bash
# Optional: regenerate entirely synthetic fixture data
python tools/make_fixture_data.py

# Import sources (safe to repeat: imports are idempotent)
python -m minedb import wechat-bill-csv tests/fixtures/wechat_bill_synthetic.csv
python -m minedb import chat-export-json tests/fixtures/chat_export_synthetic.json

# Ask with the default offline rule engine; generated SQL passes through sqlguard
python -m minedb ask "每月支出汇总"
python -m minedb ask "TOP 10 交易对方" --html report.html

# Explicitly opt in to an OpenAI-compatible LLM after configuring it below
python -m minedb ask "每月支出汇总" --engine llm

# Read-only SQL editor, also protected by sqlguard
python -m minedb sql
python -m minedb sql --sql "SELECT kind, sum(amount) FROM events GROUP BY kind"

# Local-only Web UI: http://127.0.0.1:8765
python -m minedb serve --port 8765

# Apply schema migrations after an upgrade
python -m minedb migrate
```

The built-in offline rules currently recognize Chinese question patterns for monthly expenses/income, transfers, category shares, top counterparties, recent spending, trends, chat activity, and totals. Use `--engine llm` for broader language coverage.

## Connectors

| Connector | Input | Normalized events |
| --- | --- | --- |
| `wechat-bill-csv` | WeChat bill CSV export | `expense`, `income`, `transfer` |
| `chat-export-json` | Chat export JSON | `message` |

Connectors share the same contract: parse into the unified event schema, skip and report malformed rows without aborting the batch, deduplicate by content, and remember file-level import hashes. See [`connectors/`](connectors/) and the [contribution guide](CONTRIBUTING.md) for adding a source.

## Optional OpenAI-compatible LLM

The default engine is `rules`; MineDB does not make external LLM calls unless you explicitly pass `--engine llm`. Put settings in a local `.env` file (already ignored by Git) or use environment variables:

```dotenv
MINEDB_LLM_API_KEY=sk-xxx
MINEDB_LLM_BASE_URL=https://api.openai.com/v1
MINEDB_LLM_MODEL=gpt-4o-mini
MINEDB_LLM_TIMEOUT=30
```

Environment variables take precedence over `.env`. `OPENAI_API_KEY`, `OPENAI_BASE_URL`, and `OPENAI_MODEL` are also recognized, with `MINEDB_LLM_*` taking priority for the same setting. Point `MINEDB_LLM_BASE_URL` at the `/v1` layer of a compatible gateway; `MINEDB_ENV_FILE` can select another config file.

### Schema-only privacy promise

- **Sent to your explicitly selected endpoint:** the `events` column names/types and `kind` values, SQL dialect, your question, and the model name required by the request. The API key is used only in the authentication header for that endpoint.
- **Never sent:** event, bill, or chat rows; query results; imported file contents; repository files or paths. The LLM client does not receive a `Storage` object, and prompt construction has no database access.
- API keys remain in memory, are not written to DuckDB/SQLite or logs, and are redacted from errors.
- LLM-produced SQL still goes through `sqlguard`; rejected SQL is never executed.
- Selecting `--engine llm` without a key prints a visible warning and falls back to offline rules. Network, HTTP, and response-format failures are reported clearly rather than silently changing engines.

## Tests and quality checks

```bash
python -m pip install -e ".[dev,duckdb]"
python -m unittest discover -s tests -v
python -m ruff check .
python -m ruff format --check .

python tools/benchmark.py --small   # small synthetic benchmark
python tools/benchmark.py           # full 1,000,000-row benchmark
```

The 63-test offline suite includes end-to-end Text2SQL, connector idempotency, migrations, privacy guardrails, and adversarial SQL cases. Tests isolate data directories and block external network calls by default, allowing only loopback mocks. Real API integration tests run only when explicitly enabled with `MINEDB_TESTS_ALLOW_REAL_LLM=1` and a key is present; otherwise they are skipped.

## Benchmark snapshot

Measured on a development machine with DuckDB and **1,000,000 synthetic events**; these are indicative local measurements, not a service-level guarantee.

| Query | Approximate time |
| --- | ---: |
| Monthly aggregate | 0.10 s |
| Aggregate by `kind` | 0.02 s |
| Top 10 counterparties | 0.06 s |
| Recent-days aggregate | 0.36 s |
| Full-table count | 0.01 s |

Common aggregates complete within 500 ms in this snapshot. The first one-million-row import, including content-hash deduplication and bulk CSV loading, takes roughly 3–10 minutes; this is a one-time cost and does not affect subsequent queries.

## Privacy and security

Only fabricated fixtures belong in this repository. Never commit real personal exports, real names, warehouse files, secrets, or aggregates/screenshots derived from real personal data. See [CONTRIBUTING.md](CONTRIBUTING.md) for the privacy red lines and [SECURITY.md](SECURITY.md) for private vulnerability reporting.

## License

MineDB is released under the [MIT License](LICENSE). Copyright © 2026 katsoa-lunta.
