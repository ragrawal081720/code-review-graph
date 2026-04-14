---
name: build-graph-cli
description: Build or update the code review knowledge graph using CLI commands (no MCP required).
argument-hint: "[full]"
---

# Build Graph (CLI)

Build or incrementally update the persistent code knowledge graph using CLI commands.

## Steps

1. **Check graph status** by running:
   ```bash
   code-review-graph stats
   ```
   - If `total_nodes` is 0 or `last_updated` is null, proceed with a full build.
   - If the graph exists, do an incremental update.

2. **Build the graph**:
   - For first-time setup:
     ```bash
     code-review-graph build --json
     ```
   - For updates:
     ```bash
     code-review-graph update --json
     ```

3. **Verify** by running `code-review-graph stats` again and report:
   - Number of files parsed
   - Number of nodes and edges created
   - Languages detected
   - Any errors in the JSON output

## When to Use

- First time setting up the graph for a repository
- After major refactoring or branch switches
- If the graph seems stale or out of sync
- Run `code-review-graph watch &` in a background terminal to keep the graph updated automatically

## Notes

- The graph is stored as a SQLite database (`.code-review-graph/graph.db`) in the repo root
- Binary files, generated files, and patterns in `.code-review-graphignore` are skipped
- Supported languages: Python, TypeScript/JavaScript, Vue, Go, Rust, Java, Scala, C#, Ruby, Kotlin, Swift, PHP, Solidity, C/C++
- Use `--skip-flows` for faster updates (skips flow/community detection)
