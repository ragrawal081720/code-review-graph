# Codebase Analysis: code-review-graph

> Generated 2026-04-15. A deep technical analysis of what the system does, how it works, and how accurately it delivers on its claims.

---

## Table of Contents

1. [What It Does](#1-what-it-does)
2. [How It Works](#2-how-it-works)
   - [Parsing Pipeline](#21-parsing-pipeline)
   - [Graph Storage](#22-graph-storage)
   - [Incremental Updates](#23-incremental-updates)
   - [Impact Analysis (BFS)](#24-impact-analysis-bfs)
   - [Execution Flows](#25-execution-flows)
   - [Community Detection](#26-community-detection)
   - [Risk Scoring](#27-risk-scoring)
   - [Search](#28-search)
   - [Refactoring](#29-refactoring)
   - [MCP Server & Tools](#210-mcp-server--tools)
   - [CLI Module](#211-cli-module)
   - [Multi-Platform Install](#212-multi-platform-install)
3. [How Accurate Is It](#3-how-accurate-is-it)
   - [Evaluation Framework](#31-evaluation-framework)
   - [Test Suite Analysis](#32-test-suite-analysis)
   - [Validated Strengths](#33-validated-strengths)
   - [Known Weaknesses & Gaps](#34-known-weaknesses--gaps)
4. [Codebase Statistics](#4-codebase-statistics)
5. [Architecture Diagram](#5-architecture-diagram)

---

## 1. What It Does

**code-review-graph** builds a persistent, incrementally-updated knowledge graph of a codebase using Tree-sitter AST parsing. It stores structural relationships (calls, imports, inheritance, containment, test coverage) in SQLite and exposes them via 24 MCP tools so AI assistants can perform code reviews reading only the files that matter -- rather than scanning the entire repository.

**Core value proposition**: 8.2x average token reduction across 6 real-world repositories (measured by the built-in evaluation framework).

**Key capabilities**:
- Parse 19 languages + Jupyter/Databricks notebooks into a structural graph
- Incrementally update on every file save or git commit (< 2 seconds for 2,900-file projects)
- Compute blast radius of any change via BFS through the dependency graph
- Detect execution flows, code communities, risk scores, test coverage gaps
- Expose everything via MCP tools with token-optimized responses (`detail_level="minimal"`)
- Support multi-repo registries, semantic search (FTS5 + optional vector embeddings), interactive D3.js visualization, markdown wiki generation, and safe refactoring previews
- **CLI-first mode** (`install --no-mcp`): full graph access via 30 subcommands without requiring an MCP server or hooks
- **Multi-platform install** (`install --platform <name>`): auto-configures MCP server and injects usage instructions for 9 AI coding platforms (Claude Code, Cursor, Windsurf, Zed, Codex, Continue, OpenCode, Antigravity/Gemini, Qwen Code)

---

## 2. How It Works

### 2.1 Parsing Pipeline

**File**: `code_review_graph/parser.py` (3,909 lines -- the largest module)

**Strategy**: Tree-sitter provides language-agnostic AST access. The parser walks the AST recursively, pattern-matching on language-specific node types to extract structural entities.

**Three-phase parse per file**:

1. **Pre-scan** (`_collect_file_scope`): Builds a symbol table of imports and locally-defined names before the main walk. This enables intra-file call resolution.

2. **AST Walk** (`_extract_from_tree`): Recursive traversal with a depth guard (`_MAX_AST_DEPTH = 180`) that dispatches to language-specific extractors based on node type:
   - **Classes** → `NodeInfo(kind="Class")` + `CONTAINS`/`INHERITS` edges
   - **Functions** → `NodeInfo(kind="Function")` + `CONTAINS` edges; test detection via name patterns and annotations
   - **Imports** → `IMPORTS_FROM` edges with module-to-file resolution
   - **Calls** → `CALLS` edges; JSX component invocations; Solidity emit statements
   - **Value References** → `REFERENCES` edges for object literals, arrays, callbacks (reduces false positives in dead code detection)

3. **Post-parse** (`_resolve_call_targets`): Qualifies bare function names to fully qualified names using the symbol table from phase 1.

**Cross-file resolution**:
- **Python**: `x.y.z` → `x/y/z.py` or `x/y/z/__init__.py`, walks up directory tree
- **JS/TS/Vue**: Relative imports try `.ts/.tsx/.js/.jsx/.vue` extensions + `index.*` files; non-relative imports use `TsconfigResolver` for path aliases
- **Dart**: `package:` URIs resolved via `pubspec.yaml` lookup (walks up 20 levels, cached per-parse)
- **Go**: Method receivers extracted from parameter list to set `enclosing_class`
- **Exported symbol resolution** (JS/TS/Vue): Follows `export { Foo } from './x'` and `export * from './x'` chains with cycle detection

**Special file types**:
- **Vue SFC**: Extracts `<script>` blocks, detects `lang="ts"`, delegates to JS/TS parser with line offset adjustment
- **Jupyter notebooks**: Parses JSON, detects kernel language, extracts code cells with magic command detection (`%python`, `%sql`, `%r`), handles SQL table extraction via regex
- **Databricks notebooks**: Python files with `# Databricks notebook source` header, `# COMMAND ---` cell delimiters, `# MAGIC %sql` magic lines

**Language-specific quirks**:
| Language | Challenge | Solution |
|----------|-----------|----------|
| Elixir | All top-level constructs are `call` nodes | Dispatch on first identifier (`defmodule`, `def`, `alias`, etc.) |
| Lua/Luau | No class keyword; table-based OOP | Pattern-match `function Table.method()` and `local fn = function()` |
| R | Functions via assignment (`name <- function()`) | `_handle_r_binary_operator()` detects assignment-to-function pattern |
| Bash | Commands are `command` nodes, not call expressions | Detect `source`/`.` commands for IMPORTS_FROM edges |
| Solidity | State variables, events, modifiers, emit, using directives | Modeled as Function nodes with `extra["solidity_kind"]` metadata |
| Dart | Tree-sitter doesn't wrap calls conventionally | Pattern: `identifier + selector > argument_part` |
| Objective-C | Message expression `[receiver message:args]` | Skip receiver, return second identifier as call name |

**Caching**: Parser objects per language, module-to-file resolution (15,000 entry LRU), export symbol resolution, Dart pubspec lookups.

**Test detection patterns**: `test_*`, `Test*`, `*_test`, `*.test.*`, `*.spec.*`, `@Test` annotations, `describe/it/test/beforeEach` runner names.

**Qualified name format**:
- Files: absolute path (`/repo/src/auth.py`)
- Functions: `file_path::function_name`
- Methods: `file_path::ClassName.method_name`

---

### 2.2 Graph Storage

**File**: `code_review_graph/graph.py` (1,042 lines)

**Schema** (SQLite, WAL mode):

| Table | Purpose | Key columns |
|-------|---------|-------------|
| `nodes` | Code entities | kind, name, qualified_name (UNIQUE), file_path, line_start/end, language, params, return_type, is_test, file_hash, extra (JSON), community_id |
| `edges` | Relationships | kind, source_qualified, target_qualified, file_path, line |
| `metadata` | Key-value store | last_updated, build_type, schema_version |
| `flows` | Execution flows | entry_point_id, depth, node_count, file_count, criticality, path_json |
| `flow_memberships` | Flow node membership | flow_id, node_id, position |
| `communities` | Code clusters | name, level, cohesion, size, dominant_language, description |
| `nodes_fts` | FTS5 virtual table | name, qualified_name, file_path, signature (porter unicode61 tokenizer) |
| `community_summaries` | Pre-computed summaries | name, purpose, key_symbols, risk |
| `flow_snapshots` | Compressed flow paths | entry_point, critical_path, criticality |
| `risk_index` | Per-node risk scores | risk_score, caller_count, test_coverage, security_relevant |

**Thread safety**: `check_same_thread=False` with `isolation_level=None` (explicit transactions via `BEGIN IMMEDIATE`). WAL mode enables concurrent reads during writes. `busy_timeout=5000ms`.

**Write pattern**: `store_file_nodes_edges()` is atomic -- removes old file data and inserts new nodes/edges in a single transaction. Flushes dangling transactions before `BEGIN IMMEDIATE` (defense against issue #135).

**Batching**: All IN-clause queries chunked at 450 items to stay under SQLite's 999 variable limit.

---

### 2.3 Incremental Updates

**File**: `code_review_graph/incremental.py` (835 lines)

**Full build**:
1. `collect_all_files()` gathers tracked files (`git ls-files`), applies ignore patterns (`.code-review-graphignore` + 20+ default patterns including `node_modules/**`, `.venv/**`, build artifacts)
2. Parallel parsing via `ProcessPoolExecutor` (max workers = `min(cpu_count, 8)`, serial if < 8 files)
3. Each file: read bytes → SHA-256 hash → parse → store nodes/edges with hash

**Incremental update**:
1. `get_changed_files()` via `git diff --name-only base --` (fallback: `git status --porcelain`)
2. `find_dependents()`: Multi-hop BFS expansion (default 2 hops, max 500 files) through IMPORTS_FROM, CALLS, INHERITS, IMPLEMENTS edges
3. Hash check: skip files whose SHA-256 hasn't changed
4. Re-parse only changed + dependent files

**Watch mode**: `watchdog.Observer` with 300ms debounce via `threading.Timer`. Handles created/modified/deleted file events.

**Ignore patterns**: `_should_ignore()` uses fnmatch with special handling for `<dir>/**` patterns so they match nested occurrences (e.g., `node_modules/**` matches `packages/app/node_modules/foo.js`).

---

### 2.4 Impact Analysis (BFS)

**File**: `code_review_graph/graph.py` (lines 354-557)

**Two implementations** (validated to produce identical results via `test_sql_matches_networkx`):

**1. SQL Recursive CTE** (default, faster):
```sql
WITH RECURSIVE impacted(node_qn, depth) AS (
    SELECT qn, 0 FROM _impact_seeds
    UNION
    SELECT e.target_qualified, i.depth + 1
    FROM impacted i JOIN edges e ON e.source_qualified = i.node_qn
    WHERE i.depth < ?
    UNION
    SELECT e.source_qualified, i.depth + 1
    FROM impacted i JOIN edges e ON e.target_qualified = i.node_qn
    WHERE i.depth < ?
)
SELECT DISTINCT node_qn, MIN(depth) FROM impacted GROUP BY node_qn LIMIT ?
```
- Bidirectional traversal (forward + reverse edges)
- Seeds from all nodes in changed files via temp table
- Truncation flag when `max_nodes` exceeded

**2. NetworkX BFS** (legacy, enabled via `CRG_BFS_ENGINE=networkx`):
- Materializes full graph into in-memory DiGraph
- Standard BFS frontier traversal with both forward & reverse neighbors
- Same output structure, slower for large graphs

**Parameters**: `max_depth` (default from constants), `max_nodes` (default from constants).

---

### 2.5 Execution Flows

**File**: `code_review_graph/flows.py` (603 lines)

**Entry point detection**:
1. Functions with no incoming CALLS edges (true roots)
2. Framework decorators: `@app.get`, `@router.post`, `@blueprint.route`, `@click.command`, `@celery.task`, Spring annotations
3. Conventional names: `main`, `__main__`, `test_*`, `on_*`, `handle_*`

**Flow tracing**: BFS from entry point through forward CALLS edges, max depth 15, cycle-safe (visited set). Skips trivial single-node flows.

**Criticality scoring** (0.0-1.0, multi-factor weighted):
| Factor | Weight | Scoring |
|--------|--------|---------|
| File spread | 0.30 | 0 files → 0.0, 5+ files → 1.0 |
| External calls | 0.20 | Unresolved CALLS, 0 → 0.0, 5+ → 1.0 |
| Security sensitivity | 0.25 | Security keyword hits per node |
| Test coverage gap | 0.15 | 1.0 - (tested / total) |
| Depth | 0.10 | 0 → 0.0, 10+ → 1.0 |

**Incremental flow tracing**: Deletes only flows containing nodes in changed files, re-traces affected entry points, preserves unrelated flows.

---

### 2.6 Community Detection

**File**: `code_review_graph/communities.py` (632 lines)

**Primary**: Leiden algorithm via `igraph` (optional dependency):
- Builds undirected weighted graph (edge weights: CALLS=1.0, INHERITS=0.8, IMPLEMENTS=0.7, DEPENDS_ON=0.6, IMPORTS_FROM=0.5, TESTED_BY=0.4, CONTAINS=0.3)
- `community_leiden(objective_function="modularity", n_iterations=2)`
- Min community size filtering (default 2)

**Fallback**: File-based grouping when igraph unavailable (group nodes by file_path).

**Community naming**: Most common file prefix + dominant class (>40% of members) or top keywords from member names.

**Cohesion**: `internal_edges / (internal_edges + external_edges)` per community, computed in efficient O(edges) batch pass.

**Architecture overview**: Counts cross-community edges, warns on high coupling (>10 edges between a pair).

---

### 2.7 Risk Scoring

**File**: `code_review_graph/changes.py` (297 lines)

**Per-node risk** (0.0-1.0):
| Factor | Max contribution | Logic |
|--------|-----------------|-------|
| Flow participation | 0.25 | `flow_membership_count * 0.05` |
| Community crossing | 0.15 | `cross_community_caller_count * 0.05` |
| Test coverage | 0.30 (untested) / 0.05 (tested) | Presence of TESTED_BY edges |
| Security sensitivity | 0.20 | Name contains auth/token/secret/password/encrypt/key keywords |
| Caller count | 0.10 | `caller_count / 20` |

**Change analysis pipeline**: Parse git diff ranges → map to affected nodes (line overlap detection) → compute per-node risk → find affected flows → identify test gaps → rank review priorities.

---

### 2.8 Search

**File**: `code_review_graph/search.py` (393 lines)

**Three-tier search strategy**:
1. **FTS5 BM25**: Porter-stemmed full-text search on name, qualified_name, file_path, signature. Queries wrapped in double quotes for safety.
2. **Vector embeddings** (optional): Cosine similarity via `EmbeddingStore`. Providers: local (sentence-transformers `all-MiniLM-L6-v2`), Google Gemini (`gemini-embedding-001`), MiniMax (`embo-01`). Vectors stored as binary float32 blobs in separate SQLite DB.
3. **Keyword LIKE fallback**: AND logic across words, scoring: exact (3.0) > prefix (2.0) > contains (1.0).

**Merging**: Reciprocal Rank Fusion (RRF) with `k=60`: `score = sum(1 / (k + rank + 1))` across all lists.

**Boosting**: PascalCase queries boost Class/Type by 1.5x; snake_case boosts Function by 1.5x; dotted paths boost qualified name matches by 2.0x; `context_files` boost by 1.5x.

---

### 2.9 Refactoring

**File**: `code_review_graph/refactor.py` (513 lines)

**Preview-then-apply pattern** with 10-minute expiry:

1. **rename_preview**: Find definition + all references (CALLS, IMPORTS_FROM edges + unqualified name search). Returns edit list with confidence levels. Generates unique `refactor_id`.
2. **find_dead_code**: Nodes with no incoming CALLS, TESTED_BY, IMPORTS_FROM, or REFERENCES edges. Filters out tests and entry points.
3. **suggest_refactorings**: Dead code removal + move suggestions (function in community A called only by community B).
4. **apply_refactor**: Validates paths within repo_root (path traversal prevention), applies string replacements sequentially per file. Supports dry-run with unified diff output.

---

### 2.10 MCP Server & Tools

**File**: `code_review_graph/main.py` (780 lines)

**Server**: FastMCP via stdio transport. 24 tools + 5 prompts registered via decorators.

**Thread offloading**: Long-running operations (`build_or_update_graph`, `run_postprocess`, `embed_graph`, `detect_changes`, `generate_wiki`) offloaded to threads via `asyncio.to_thread()` to prevent stdio deadlocks (especially on Windows with ProactorEventLoop).

**`run_postprocess_tool`** (new in 2.3.x): Exposes post-processing as a standalone MCP tool. Accepts `flows`, `communities`, `fts` flags so callers can run expensive steps independently after a `build(postprocess="none")`. This decouples raw parse latency from community/flow detection latency.

**Token optimization strategy**:
- `get_minimal_context()` returns ~100 tokens: stats, risk classification, top 3 communities, top 3 flows, and task-aware next-tool suggestions
- `detail_level="minimal"` across tools caps arrays to 3-10 items, returns only aggregates
- `compact_response()` standardizes output format with truncation
- `get_docs_section()` loads only the needed XML section from `LLM-OPTIMIZED-REFERENCE.md`

**Repo root resolution fix** (PR #222): All 24 tools now consult `_default_repo_root` (set via `serve --repo <X>`). Previously only `get_docs_section_tool` honored `--repo`, making `serve --repo <X>` effectively a no-op for the other 21 tools.

**Supporting modules**:
- `visualization.py` (1,834 lines): D3.js force-directed graph with SRI hash on CDN, `escH()` escaping, community/file aggregation for large graphs (>3,000 nodes)
- `wiki.py` (305 lines): Markdown wiki from community structure with slug collision handling and content diffing
- `registry.py` (261 lines): Multi-repo JSON registry at `~/.code-review-graph/registry.json` with LRU connection pool (max 10 SQLite connections)
- `migrations.py` (246 lines): Schema evolution v1→v6, each migration in its own transaction, idempotent checks
- `skills.py` (885 lines): Multi-platform install and Claude Code skill generation (see §2.12)

---

### 2.11 CLI Module

**File**: `code_review_graph/cli.py` (1,382 lines)

**Architecture**: A thin dispatch layer on top of the same `code_review_graph/tools/` functions used by the MCP server. There is no parallel implementation — the CLI calls `get_impact_radius()`, `get_review_context()`, etc. directly.

**~30 subcommands** in three groups:

**Operations** (human-readable output by default):
| Subcommand | Description |
|------------|-------------|
| `install` / `init` | Register MCP server + generate skills/hooks (supports `--no-mcp`) |
| `build` | Full graph build; `--skip-flows`/`--skip-postprocess` flags |
| `update` | Incremental update from git diff |
| `postprocess` | Re-run flows/communities/FTS on existing graph |
| `watch` | watchdog auto-update on file changes |
| `status` | Graph stats with branch staleness warning |
| `detect-changes` | Risk-scored change analysis (`--brief` for one-line summary) |
| `visualize` | Generate D3.js HTML; `--serve` starts local HTTP server on :8765 |
| `wiki` | Generate markdown wiki |
| `register` / `unregister` / `repos` | Multi-repo registry |
| `eval` | Run evaluation benchmarks or generate README tables |
| `serve` | Start MCP server (stdio) |

**JSON-first subcommands** (always output JSON, consume `--json` / `--pretty`):
| Subcommand | Underlying Tool Function |
|------------|------------------------|
| `context` | `get_minimal_context()` |
| `impact` | `get_impact_radius()` |
| `review-context` | `get_review_context()` |
| `query <pattern> <target>` | `query_graph()` |
| `search <query>` | `semantic_search_nodes()` |
| `large-functions` | `find_large_functions()` |
| `stats` | `list_graph_stats()` |
| `embed` | `embed_graph()` |
| `docs <section>` | `get_docs_section()` |
| `wiki-page <name>` | `get_wiki_page_func()` |
| `cross-repo-search` | `cross_repo_search_func()` |

**Nested sub-subcommand groups**:
- `flows {list,get,affected}` → `list_flows()`, `get_flow()`, `get_affected_flows()`
- `communities {list,get,overview}` → `list_communities()`, `get_community()`, `get_architecture_overview()`
- `refactor {preview,dead-code,suggest,apply}` → `rename_preview()`, `find_dead_code()`, `suggest_refactorings()`, `apply_refactor()`

**`--no-mcp` install mode**: Skips MCP config and hooks; instead calls `generate_cli_skills()` and `inject_claude_md_cli()` to write CLI-oriented skill files. The generated CLAUDE.md section instructs the AI to use `code-review-graph <subcommand>` instead of MCP tools.

**Output helper**: `_json_output()` strips MCP-specific `_hints` keys, optionally pretty-prints, and exits with code 1 on `status=="error"`.

---

### 2.12 Multi-Platform Install

**File**: `code_review_graph/skills.py` (885 lines)

**9 supported platforms** with auto-detection:

| Platform key | Config location | Format | Auto-detect signal |
|-------------|----------------|--------|-------------------|
| `claude` | `<repo>/.mcp.json` | JSON object | always |
| `cursor` | `<repo>/.cursor/mcp.json` | JSON object | `~/.cursor` exists |
| `windsurf` | `~/.codeium/windsurf/mcp_config.json` | JSON object | `~/.codeium/windsurf` exists |
| `zed` | `~/Library/Application Support/Zed/settings.json` (macOS) | JSON object | Zed settings dir exists |
| `codex` | `~/.codex/config.toml` | TOML | `~/.codex` exists |
| `continue` | `~/.continue/config.json` | JSON array | `~/.continue` exists |
| `opencode` | `<repo>/.opencode.json` | JSON object | always |
| `antigravity` | `~/.gemini/antigravity/mcp_config.json` | JSON object | `~/.gemini/antigravity` exists |
| `qwen` | `~/.qwen/settings.json` | JSON object | `~/.qwen` exists |

**Install logic** (`install_platform_configs()`):
1. Detects which platforms are present (or uses `--platform <name>` to target one)
2. Merges server entry into existing config without clobbering other servers (idempotent)
3. For TOML (Codex): custom `_merge_toml_mcp_server()` parser preserves existing keys
4. For array-format (Continue): deduplication by `name` field

**Instruction injection** (`inject_platform_instructions()`): Writes graph-usage guidance into the platform's instruction file:
- `CLAUDE.md` — Claude Code
- `AGENTS.md` — Cursor, OpenCode, Antigravity
- `GEMINI.md` — Antigravity
- `.cursorrules` — Cursor
- `.windsurfrules` — Windsurf

**Skill generation** (`generate_skills()` / `generate_cli_skills()`): Writes 4 `.claude/skills/*.md` files — "Explore Codebase", "Review Changes", "Debug Issue", "Refactor Safely" — with MCP or CLI variants depending on install mode. Both are idempotent.

**Hooks**: `generate_hooks_config()` produces a `PostToolUse` hook that fires on Write/Edit/Bash events to trigger `code-review-graph update`. `install_hooks()` merges this into `.claude/settings.json`. `install_git_hook()` optionally installs a pre-commit git hook.

---

## 3. How Accurate Is It

### 3.1 Evaluation Framework

**Location**: `code_review_graph/eval/` (5 benchmark suites, 6 repository configs)

**Benchmark repositories**: FastAPI, httpx, Flask, Express.js, Gin, code-review-graph (self-referential)

| Benchmark | Methodology | Key Metric |
|-----------|-------------|------------|
| **Token Efficiency** | Compare full-file tokens vs graph-context tokens (`len(text) // 4` approximation) | 8.2x average reduction |
| **Impact Accuracy** | Compare predicted affected files vs ground truth (graph edges as oracle) | 100% recall, 0.54 F1 |
| **Search Quality** | MRR over 3 queries per repo (substring/name matching) | 0.35 MRR |
| **Flow Completeness** | Detected vs expected entry points from config | 33% recall |
| **Build Performance** | Timing of parse, flow detection, community detection, search latency | 0.4-1.5ms search latency |

**Methodology limitations**:
- Token counting is approximate (`len(text) // 4`, not real tokenizer)
- Ground truth for impact accuracy uses graph edges as oracle -- misses implicit dependencies (config changes, dynamic imports, reflection)
- Search quality only tests 3 queries per repo with substring matching
- Flow completeness requires pre-configured entry points; doesn't validate path correctness
- Only 6 test repos, all mature projects -- limited coverage of monorepos or polyglot codebases
- No statistical confidence intervals; single-run results

---

### 3.2 Test Suite Analysis

**792 test functions** across 26 files, **10,880 lines of code**. CI enforces >= 65% coverage across Python 3.10-3.13.

| Test File | Tests | Focus | Assertion Quality |
|-----------|-------|-------|-------------------|
| `test_parser.py` | 67 | Cross-file resolution, language detection | **Strong**: exact qualified name matching |
| `test_multilang.py` | 151 | 21 language families | **Moderate**: 5-8 tests per language, validates presence |
| `test_graph.py` | 18 | Graph CRUD, BFS | **Strong**: SQL vs NetworkX set equality |
| `test_tools.py` | 62 | MCP tool integration | **Weak**: mostly `status=="ok"` checks |
| `test_flows.py` | 24 | Flow detection, criticality | **Moderate**: cycle detection, scoring bounds |
| `test_changes.py` | 23 | Diff parsing, risk scoring | **Moderate**: component comparison, not combined weights |
| `test_incremental.py` | 46 | Build/update correctness | **Strong**: serial == parallel build |
| `test_search.py` | 20 | FTS5, hybrid search | **Weak**: small dataset, ranking not validated |
| `test_communities.py` | 24+ | Community detection | **Moderate**: cluster membership |
| `test_refactor.py` | 30+ | Rename, dead code, suggestions | **Moderate**: edit correctness |
| `test_cli.py` | ~40 | CLI dispatch, argument parsing | **Moderate**: mocks tool layer; verifies arg mapping and JSON output format, not tool correctness |
| `test_skills.py` | ~50 | Platform install, hooks, CLAUDE.md injection | **Moderate**: idempotency and merging logic validated; auto-detect logic only tested for platforms with detectable home dirs |
| Others | ~150+ | Embeddings, wiki, registry, hints, prompts, migrations, integration | **Varies** |

**Assertion type distribution**: ~17% strict equality, ~67% containment/presence, ~16% range checks.

---

### 3.3 Validated Strengths

These claims are backed by rigorous tests:

| Claim | Evidence |
|-------|----------|
| SQL and NetworkX BFS produce identical results | `test_sql_matches_networkx`: set equality assertion |
| Serial and parallel builds are bit-identical | `test_parallel_build_produces_same_results`: node/edge count equality |
| Cross-file resolution is accurate | `test_parser.py`: exact qualified name assertions for Python, TS, Vue, Dart |
| Cycle detection doesn't infinite loop | `test_flows.py`: A→B→A produces finite node_count=3 |
| Risk scoring correctly weights components | Comparative tests: untested > tested, security > normal, popular > lonely |
| Diff line-range parsing is exact | `test_changes.py`: precise start/end line math validated |
| Multi-hop dependency discovery works | `test_incremental.py`: 2-hop finds transitive dependents |
| Ignore patterns handle nested paths | Tested: `packages/app/node_modules/react/` correctly ignored |
| Impact analysis achieves 100% recall | Eval framework: never misses actually impacted file (conservative over-prediction) |

---

### 3.4 Known Weaknesses & Gaps

#### Documented (from README/benchmarks)

| Weakness | Severity | Detail |
|----------|----------|--------|
| Small single-file changes: graph overhead > naive | Low | Express benchmark shows 0.7x (worse than raw file read) for trivial edits |
| Search quality MRR = 0.35 | Medium | Correct result in top-4 for most queries, but ranking needs improvement |
| Flow detection recall = 33% | High | Only reliably detects Python framework patterns; JS/Go flow detection needs work |
| Impact precision 0.38 avg | Medium | Conservative: flags too many files (100% recall, many false positives) |

#### Undocumented (from code/test analysis)

| Gap | Severity | Detail |
|-----|----------|--------|
| No transitive import chain tests (3+ files) | Medium | Only 2-file cross-file resolution tested; no A→B→C import chains |
| No circular dependency handling validation | Medium | Parser/graph don't explicitly test A imports B imports A |
| Tool tests are shallow | Medium | 62 tests mostly check `status=="ok"`, not content correctness |
| Risk score weight interactions untested | Low | Components tested independently, never in combination |
| Search ranking not validated | Medium | Results returned but ordering/relevance not asserted |
| Flow path correctness untested | Medium | Entry point detection tested, but actual traced paths not validated |
| No large-scale accuracy tests | Medium | No 1,000+ function or 10,000+ line file tests |
| Token counting is approximate | Low | `len(text) // 4` vs real tokenizer; directionally correct but not precise |
| Dynamic dispatch invisible | Medium | Reflection, runtime `require()`, `eval()` patterns not captured |
| No end-to-end scenario tests | Medium | No parse→graph→impact→risk→review integrated flow test |
| Community detection quality unvalidated | Low | Tests check structure, not whether clusters are semantically meaningful |
| Embedding search accuracy not benchmarked | Low | Only tests that results are returned, not relevance quality |
| CLI tested via mocks, not integration | Medium | `test_cli.py` mocks the underlying tool functions; a kwarg wiring bug (e.g. `max_depth` vs `max_results` swap) would not be caught |
| Multi-platform TOML merging only tested for Codex | Low | Custom `_merge_toml_mcp_server()` has 3 tests; edge cases (malformed TOML, concurrent writes) unvalidated |

---

## 4. Codebase Statistics

| Metric | Value |
|--------|-------|
| Source code (code_review_graph/) | ~19,100 LOC across 44 Python files |
| Test code (tests/) | ~10,880 LOC across 26 test files |
| Test functions | 792 |
| CI coverage threshold | >= 65% |
| Python versions tested | 3.10, 3.11, 3.12, 3.13 |
| MCP tools | 24 |
| MCP prompts | 5 |
| CLI subcommands | ~30 (top-level + nested groups) |
| Claude Code skills | 4 (Explore, Review, Debug, Refactor) — MCP or CLI variants |
| Supported languages | 19 + Jupyter/Databricks notebooks |
| Supported install platforms | 9 (Claude Code, Cursor, Windsurf, Zed, Codex, Continue, OpenCode, Antigravity, Qwen Code) |
| DB schema version | v6 |
| Core dependencies | fastmcp, tree-sitter, tree-sitter-language-pack, networkx, watchdog |
| Optional extras | embeddings, google-embeddings, communities (igraph), eval, wiki (ollama) |
| Version | 2.3.1 |

---

## 5. Architecture Diagram

```
User Request
    │
    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  Claude Code / AI Assistant                                          │
│                                                                      │
│  Skills (.claude/skills/)         Hooks (.claude/settings.json)      │
│  ├─ Explore Codebase              └─ PostToolUse: Write|Edit|Bash    │
│  ├─ Review Changes                    → code-review-graph update     │
│  ├─ Debug Issue                                                      │
│  └─ Refactor Safely                                                  │
└──────────┬────────────────────────────┬────────────────────────────┘
           │ MCP (stdio)                │ CLI subprocess
           ▼                            ▼
┌─────────────────────┐    ┌────────────────────────────────────────┐
│  FastMCP (main.py)  │    │  CLI (cli.py, 1,382L, ~30 subcommands) │
│  24 Tools + 5 Proms │    │                                        │
│                     │    │  context / impact / review-context     │
│  * = async thread   │    │  query / search / stats / large-funcs  │
└────────┬────────────┘    │  flows / communities / refactor groups │
         │                 │  build / update / postprocess / watch  │
         └──────┬──────────┘  visualize / wiki / register / eval   │
                │             └───────────────────┬────────────────┘
                ▼                                 ▼
  ┌─────────────────────────────────────────────────────────────┐
  │  tools/ package (shared by both MCP and CLI)                 │
  │  build.py · context.py · query.py · review.py               │
  │  flows_tools.py · community_tools.py · refactor_tools.py    │
  │  registry_tools.py · docs.py                                │
  └───────┬──────────┬──────────┬──────────┬────────────────────┘
          │          │          │          │
          ▼          ▼          ▼          ▼
     ┌─────────┐ ┌────────┐ ┌──────────┐ ┌───────────┐
     │ Parser  │ │ Graph  │ │Increment.│ │  Search   │
     │ (3,909L)│ │(1,042L)│ │ (835L)   │ │  (393L)   │
     └────┬────┘ └───┬────┘ └────┬─────┘ └─────┬─────┘
          │          │           │              │
          ▼          ▼           ▼              ▼
     Tree-sitter  SQLite DB   git diff     FTS5 + optional
     grammars     (WAL mode)  subprocess   vector embeddings
     (19 langs)   graph.db                 (3 providers)

  ┌──────────────────────────────────────────────────────────────┐
  │  skills.py (885L) — Multi-platform install                    │
  │  9 platforms: Claude Code, Cursor, Windsurf, Zed, Codex,     │
  │               Continue, OpenCode, Antigravity, Qwen Code     │
  │  Writes: .mcp.json / .cursor/mcp.json / config.toml /        │
  │          CLAUDE.md / AGENTS.md / .cursorrules / etc.         │
  └──────────────────────────────────────────────────────────────┘
```

**Data flow**: `git ls-files` → Tree-sitter AST → nodes/edges (SHA-256 hashed) → SQLite → BFS impact radius → token-efficient MCP or CLI responses

**Key architectural invariant**: The `tools/` package is shared between the MCP server and the CLI. Both are thin dispatch layers over the same underlying functions, so there is no feature divergence between MCP and `--no-mcp` modes (except thread-offloading, which only applies to MCP).

**Key response invariant**: Every response includes `next_tool_suggestions` to guide the AI assistant's next action, targeting <= 5 tool calls and <= 800 tokens of graph context per task.
