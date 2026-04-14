---
name: review-delta-cli
description: Review only changes since last commit using CLI graph commands (no MCP required). Token-efficient delta review with automatic blast-radius detection.
argument-hint: "[file or function name]"
---

# Review Delta (CLI)

Perform a focused, token-efficient code review of only the changed code and its blast radius using CLI commands.

**Token optimization:** Start with `code-review-graph context` for the most compact entry point (~100 tokens). Use ONLY changed nodes + 2-hop neighbors in context.

## Steps

1. **Get minimal context** for the task:
   ```bash
   code-review-graph context --task "review recent changes"
   ```

2. **Ensure graph is current**:
   ```bash
   code-review-graph update --json
   ```

3. **Get review context with source snippets**:
   ```bash
   code-review-graph review-context --detail standard
   ```
   This returns changed files (auto-detected from git diff), impacted nodes, source snippets, and test gap warnings.

4. **Analyze blast radius**:
   ```bash
   code-review-graph impact --detail minimal
   ```

5. **Find affected execution flows**:
   ```bash
   code-review-graph flows affected
   ```

6. **Check test coverage** for high-risk functions:
   ```bash
   code-review-graph query tests_for <qualified_function_name>
   ```

7. **Report findings** in a structured format:
   - **Summary**: One-line overview of the changes
   - **Risk level**: Low / Medium / High (based on blast radius)
   - **Issues found**: Bugs, style issues, missing tests
   - **Blast radius**: List of impacted files/functions
   - **Recommendations**: Actionable suggestions

## Advantages Over Full-Repo Review

- Only sends changed + impacted code to the model (5-10x fewer tokens)
- Automatically identifies blast radius without manual file searching
- Provides structural context (who calls what, inheritance chains)
- Flags untested functions automatically

## Token Efficiency Rules

- Use `--detail minimal` on all calls. Escalate to `standard` only for specific entities.
- Target: ≤5 CLI calls, ≤800 total output tokens.
