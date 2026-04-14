# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Deep Analysis

See [CODEBASE_ANALYSIS.md](CODEBASE_ANALYSIS.md) for a comprehensive technical analysis of the parsing pipeline, graph storage, BFS algorithms, accuracy evaluation, known weaknesses, and test coverage gaps.

## Project Overview

**code-review-graph** is a persistent, incrementally-updated knowledge graph for token-efficient code reviews with Claude Code. It parses codebases using Tree-sitter, builds a structural graph in SQLite, and exposes it via MCP tools and prompts.

## Graph Tool Usage (Token-Efficient)
When using code-review-graph MCP tools, follow these rules:
1. First call: `get_minimal_context(task="<description>")` — costs ~100 tokens, gives you the full picture.
2. All subsequent calls: use `detail_level="minimal"` unless you need more.
3. Prefer `query_graph` with a specific target over broad `list_*` calls.
4. The `next_tool_suggestions` field in every response tells you the optimal next step.
5. Target: ≤5 tool calls per task, ≤800 total tokens of graph context.

## Architecture

- **Core Package**: `code_review_graph/` (Python 3.10+) — parser, graph store, MCP tools/prompts, CLI, incremental engine, embeddings, visualization, flows, communities, search, changes, refactor, hints, wiki, registry, migrations, skills
- **VS Code Extension**: `code-review-graph-vscode/` (TypeScript) — separate subproject reading from `.code-review-graph/graph.db` via SQLite
- **Skills**: `skills/` — Claude Code slash commands: `build-graph`, `review-delta`, `review-pr`
- **Database**: `.code-review-graph/graph.db` (SQLite, WAL mode)

### Data Flow

**Full build** (`build`): `git ls-files` → Tree-sitter AST per file → nodes/edges written to SQLite with SHA-256 hash per file.

**Incremental update** (`update`): `git diff --name-only` → BFS in graph to find dependents → re-parse only changed + dependent files (hash-gated).

**Review context**: changed files → BFS impact radius (default depth 2, forward + reverse edges) → token-efficient context with test-gap warnings.

**Auto-update hook**: `hooks.json` fires `PostToolUse` on Write/Edit/Bash events, triggering incremental update automatically during a Claude Code session.

### Qualified Name Format

Nodes are identified by qualified names — critical for graph queries and debugging:
- Files: absolute path (`/repo/src/auth.py`)
- Functions: `file_path::function_name` (`/repo/src/auth.py::authenticate`)
- Methods: `file_path::ClassName.method_name` (`/repo/src/auth.py::AuthService.login`)

## Key Commands

```bash
# Tests
uv run pytest tests/ --tb=short -q                                              # All tests
uv run pytest tests/test_parser.py -v                                           # Single test file
uv run pytest --cov=code_review_graph --cov-report=term-missing --cov-fail-under=50  # With coverage

# Lint & type check
uv run ruff check code_review_graph/
uv run mypy code_review_graph/ --ignore-missing-imports --no-strict-optional

# Graph CLI
uv run code-review-graph build              # Full graph build
uv run code-review-graph update             # Incremental update (changed files only)
uv run code-review-graph watch              # Auto-update on file changes
uv run code-review-graph status             # Show stats
uv run code-review-graph serve              # Start MCP server
uv run code-review-graph visualize          # Generate interactive HTML graph
uv run code-review-graph wiki               # Generate markdown wiki
uv run code-review-graph detect-changes     # Risk-scored change analysis
uv run code-review-graph register <path>    # Register repo in multi-repo registry
uv run code-review-graph unregister <id>    # Remove repo from registry
uv run code-review-graph repos              # List registered repos
uv run code-review-graph eval               # Run evaluation benchmarks
```

## Code Conventions

- **Line length**: 100 chars (ruff)
- **Python target**: 3.10+
- **SQL**: Always use parameterized queries (`?` placeholders), never f-string values
- **Error handling**: Catch specific exceptions, log with `logger.warning/error`
- **Thread safety**: `threading.Lock` for shared caches, `check_same_thread=False` for SQLite
- **Node names**: Always sanitize via `_sanitize_name()` before returning to MCP clients
- **File reads**: Read bytes once, hash, then parse (TOCTOU-safe pattern)

## Security Invariants

- No `eval()`, `exec()`, `pickle`, or `yaml.unsafe_load()`
- No `shell=True` in subprocess calls
- `_validate_repo_root()` prevents path traversal via repo_root parameter
- `_sanitize_name()` strips control characters, caps at 256 chars (prompt injection defense)
- `escH()` in visualization escapes HTML entities including quotes and backticks
- SRI hash on D3.js CDN script tag
- API keys only from environment variables, never hardcoded

## Test Structure

Test files in `tests/` follow a 1:1 mapping with `code_review_graph/` modules (e.g. `test_parser.py`, `test_graph.py`, `test_tools.py`). `tests/fixtures/` contains sample source files for each supported language. `tests/test_integration_v2.py` covers the full build → update → query pipeline end-to-end.

## CI Pipeline

- **lint**: ruff on Python 3.10
- **type-check**: mypy
- **security**: bandit scan
- **test**: pytest matrix (3.10, 3.11, 3.12, 3.13) with 50% coverage minimum
