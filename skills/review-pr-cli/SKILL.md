---
name: review-pr-cli
description: Review a PR or branch diff using CLI graph commands (no MCP required). Outputs a structured review with blast-radius analysis.
argument-hint: "[PR number or branch name]"
---

# Review PR (CLI)

Perform a comprehensive code review of a pull request or branch diff using CLI graph commands.

**Token optimization:** Start with `code-review-graph context` for the most compact entry point. Never read full files unless explicitly required.

## Steps

1. **Identify the changes** for the PR:
   - If a branch is provided, use `git diff main...<branch> --name-only` to list changed files
   - Otherwise auto-detect from the current branch vs main/master

2. **Update the graph** to reflect current state:
   ```bash
   code-review-graph update --base main --json
   ```

3. **Get minimal context**:
   ```bash
   code-review-graph context --task "review PR against main" --base main
   ```

4. **Get the full review context**:
   ```bash
   code-review-graph review-context --base main --detail standard
   ```

5. **Analyze impact across the PR**:
   ```bash
   code-review-graph impact --base main --detail minimal
   ```

6. **Find affected execution flows**:
   ```bash
   code-review-graph flows affected --base main
   ```

7. **Deep-dive each high-risk function**:
   ```bash
   code-review-graph query callers_of <qualified_function>
   code-review-graph query tests_for <qualified_function>
   ```

8. **Generate structured review output**:

   ```
   ## PR Review: <title>

   ### Summary
   <1-3 sentence overview>

   ### Risk Assessment
   - **Overall risk**: Low / Medium / High
   - **Blast radius**: X files, Y functions impacted
   - **Test coverage**: N changed functions covered / M total

   ### File-by-File Review
   #### <file_path>
   - Changes: <description>
   - Impact: <who depends on this>
   - Issues: <bugs, style, concerns>

   ### Missing Tests
   - <function_name> in <file> - no test coverage found

   ### Recommendations
   1. <actionable suggestion>
   2. <actionable suggestion>
   ```

## Tips

- For large PRs, focus on the highest-impact files first (most dependents)
- Use `code-review-graph search "<keyword>"` to find related code the PR might have missed
- Check if renamed/moved functions have updated all callers with `query callers_of`

## Token Efficiency Rules

- Use `--detail minimal` on all calls. Escalate to `standard` only for specific entities.
- Target: ≤5 CLI calls, ≤800 total output tokens.
