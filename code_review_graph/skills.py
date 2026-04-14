"""Claude Code skills and hooks auto-install.

Generates Claude Code agent skill files, hooks configuration, and
CLAUDE.md integration for seamless code-review-graph usage.
Also supports multi-platform MCP server installation.
"""

from __future__ import annotations

import json
import logging
import platform
import shutil
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# --- Multi-platform MCP install ---


def _zed_settings_path() -> Path:
    """Return the Zed settings.json path for the current OS."""
    if platform.system() == "Darwin":
        return Path.home() / "Library" / "Application Support" / "Zed" / "settings.json"
    return Path.home() / ".config" / "zed" / "settings.json"


PLATFORMS: dict[str, dict[str, Any]] = {
    "codex": {
        "name": "Codex",
        "config_path": lambda root: Path.home() / ".codex" / "config.toml",
        "key": "mcp_servers",
        "detect": lambda: (Path.home() / ".codex").exists(),
        "format": "toml",
        "needs_type": True,
    },
    "claude": {
        "name": "Claude Code",
        "config_path": lambda root: root / ".mcp.json",
        "key": "mcpServers",
        "detect": lambda: True,
        "format": "object",
        "needs_type": True,
    },
    "cursor": {
        "name": "Cursor",
        "config_path": lambda root: root / ".cursor" / "mcp.json",
        "key": "mcpServers",
        "detect": lambda: (Path.home() / ".cursor").exists(),
        "format": "object",
        "needs_type": True,
    },
    "windsurf": {
        "name": "Windsurf",
        "config_path": lambda root: Path.home() / ".codeium" / "windsurf" / "mcp_config.json",
        "key": "mcpServers",
        "detect": lambda: (Path.home() / ".codeium" / "windsurf").exists(),
        "format": "object",
        "needs_type": False,
    },
    "zed": {
        "name": "Zed",
        "config_path": lambda root: _zed_settings_path(),
        "key": "context_servers",
        "detect": lambda: _zed_settings_path().parent.exists(),
        "format": "object",
        "needs_type": False,
    },
    "continue": {
        "name": "Continue",
        "config_path": lambda root: Path.home() / ".continue" / "config.json",
        "key": "mcpServers",
        "detect": lambda: (Path.home() / ".continue").exists(),
        "format": "array",
        "needs_type": True,
    },
    "opencode": {
        "name": "OpenCode",
        "config_path": lambda root: root / ".opencode.json",
        "key": "mcpServers",
        "detect": lambda: True,
        "format": "object",
        "needs_type": True,
    },
    "antigravity": {
        "name": "Antigravity",
        "config_path": lambda root: Path.home() / ".gemini" / "antigravity" / "mcp_config.json",
        "key": "mcpServers",
        "detect": lambda: (Path.home() / ".gemini" / "antigravity").exists(),
        "format": "object",
        "needs_type": False,
    },
    "qwen": {
        "name": "Qwen Code",
        "config_path": lambda root: Path.home() / ".qwen" / "settings.json",
        "key": "mcpServers",
        "detect": lambda: (Path.home() / ".qwen").exists(),
        "format": "object",
        "needs_type": True,
    },
}


def _build_server_entry(plat: dict[str, Any], key: str = "") -> dict[str, Any]:
    """Build the MCP server entry for a platform."""
    if shutil.which("uvx"):
        entry: dict[str, Any] = {
            "command": "uvx",
            "args": ["code-review-graph", "serve"],
        }
    else:
        entry = {
            "command": "code-review-graph",
            "args": ["serve"],
        }
    if plat["needs_type"]:
        entry["type"] = "stdio"
    if key == "opencode":
        entry["env"] = []
    return entry


def _format_toml_value(value: Any) -> str:
    """Format a primitive Python value as TOML."""
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(_format_toml_value(item) for item in value) + "]"
    raise TypeError(f"Unsupported TOML value: {type(value)!r}")


def _merge_toml_mcp_server(
    config_path: Path,
    server_name: str,
    server_entry: dict[str, Any],
    dry_run: bool = False,
) -> bool:
    """Append a Codex MCP server section without clobbering the rest of the file."""
    section_header = f"[mcp_servers.{server_name}]"
    existing = ""
    if config_path.exists():
        existing = config_path.read_text(encoding="utf-8")
        if section_header in existing:
            return False

    section_lines = [section_header]
    for key, value in server_entry.items():
        section_lines.append(f"{key} = {_format_toml_value(value)}")
    section = "\n".join(section_lines) + "\n"

    if dry_run:
        return True

    config_path.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if existing:
        prefix = existing if existing.endswith("\n") else existing + "\n"
        if not prefix.endswith("\n\n"):
            prefix += "\n"
    config_path.write_text(prefix + section, encoding="utf-8")
    return True


def install_platform_configs(
    repo_root: Path,
    target: str = "all",
    dry_run: bool = False,
) -> list[str]:
    """Install MCP config for one or all detected platforms.

    Args:
        repo_root: Project root directory.
        target: Platform key or "all".
        dry_run: If True, print what would be done without writing.

    Returns:
        List of platform names that were configured.
    """
    if target == "all":
        platforms_to_install = {k: v for k, v in PLATFORMS.items() if v["detect"]()}
    else:
        if target not in PLATFORMS:
            logger.error("Unknown platform: %s", target)
            return []
        platforms_to_install = {target: PLATFORMS[target]}

    configured: list[str] = []

    for key, plat in platforms_to_install.items():
        config_path: Path = plat["config_path"](repo_root)
        server_key = plat["key"]
        server_entry = _build_server_entry(plat, key=key)

        if plat["format"] == "toml":
            changed = _merge_toml_mcp_server(
                config_path,
                "code-review-graph",
                server_entry,
                dry_run=dry_run,
            )
            if not changed:
                print(f"  {plat['name']}: already configured in {config_path}")
                configured.append(plat["name"])
                continue
            if dry_run:
                print(f"  [dry-run] {plat['name']}: would write {config_path}")
            else:
                print(f"  {plat['name']}: configured {config_path}")
            configured.append(plat["name"])
            continue

        # Read existing config
        existing: dict[str, Any] = {}
        if config_path.exists():
            try:
                existing = json.loads(config_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                logger.warning("Invalid JSON in %s, will overwrite.", config_path)
                existing = {}

        if plat["format"] == "array":
            arr = existing.get(server_key, [])
            if not isinstance(arr, list):
                arr = []
            # Check if already present
            if any(isinstance(s, dict) and s.get("name") == "code-review-graph" for s in arr):
                print(f"  {plat['name']}: already configured in {config_path}")
                configured.append(plat["name"])
                continue
            arr_entry = {"name": "code-review-graph", **server_entry}
            arr.append(arr_entry)
            existing[server_key] = arr
        else:
            servers = existing.get(server_key, {})
            if not isinstance(servers, dict):
                servers = {}
            if "code-review-graph" in servers:
                print(f"  {plat['name']}: already configured in {config_path}")
                configured.append(plat["name"])
                continue
            servers["code-review-graph"] = server_entry
            existing[server_key] = servers

        if dry_run:
            print(f"  [dry-run] {plat['name']}: would write {config_path}")
        else:
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
            print(f"  {plat['name']}: configured {config_path}")

        configured.append(plat["name"])

    return configured


# --- Skill file contents ---

_SKILLS: dict[str, dict[str, str]] = {
    "explore-codebase.md": {
        "name": "Explore Codebase",
        "description": "Navigate and understand codebase structure using the knowledge graph",
        "body": (
            "## Explore Codebase\n\n"
            "Use the code-review-graph MCP tools to explore and understand the codebase.\n\n"
            "### Steps\n\n"
            "1. Run `list_graph_stats` to see overall codebase metrics.\n"
            "2. Run `get_architecture_overview` for high-level community structure.\n"
            "3. Use `list_communities` to find major modules, then `get_community` "
            "for details.\n"
            "4. Use `semantic_search_nodes` to find specific functions or classes.\n"
            "5. Use `query_graph` with patterns like `callers_of`, `callees_of`, "
            "`imports_of` to trace relationships.\n"
            "6. Use `list_flows` and `get_flow` to understand execution paths.\n\n"
            "### Tips\n\n"
            "- Start broad (stats, architecture) then narrow down to specific areas.\n"
            "- Use `children_of` on a file to see all its functions and classes.\n"
            "- Use `find_large_functions` to identify complex code.\n\n"
            "## Token Efficiency Rules\n"
            '- ALWAYS start with `get_minimal_context(task="<your task>")` '
            "before any other graph tool.\n"
            '- Use `detail_level="minimal"` on all calls. Only escalate to '
            '"standard" when minimal is insufficient.\n'
            "- Target: complete any review/debug/refactor task in ≤5 tool calls "
            "and ≤800 total output tokens."
        ),
    },
    "review-changes.md": {
        "name": "Review Changes",
        "description": "Perform a structured code review using change detection and impact",
        "body": (
            "## Review Changes\n\n"
            "Perform a thorough, risk-aware code review using the knowledge graph.\n\n"
            "### Steps\n\n"
            "1. Run `detect_changes` to get risk-scored change analysis.\n"
            "2. Run `get_affected_flows` to find impacted execution paths.\n"
            "3. For each high-risk function, run `query_graph` with "
            'pattern="tests_for" to check test coverage.\n'
            "4. Run `get_impact_radius` to understand the blast radius.\n"
            "5. For any untested changes, suggest specific test cases.\n\n"
            "### Output Format\n\n"
            "Provide findings grouped by risk level (high/medium/low) with:\n"
            "- What changed and why it matters\n"
            "- Test coverage status\n"
            "- Suggested improvements\n"
            "- Overall merge recommendation\n\n"
            "## Token Efficiency Rules\n"
            '- ALWAYS start with `get_minimal_context(task="<your task>")` '
            "before any other graph tool.\n"
            '- Use `detail_level="minimal"` on all calls. Only escalate to '
            '"standard" when minimal is insufficient.\n'
            "- Target: complete any review/debug/refactor task in ≤5 tool calls "
            "and ≤800 total output tokens."
        ),
    },
    "debug-issue.md": {
        "name": "Debug Issue",
        "description": "Systematically debug issues using graph-powered code navigation",
        "body": (
            "## Debug Issue\n\n"
            "Use the knowledge graph to systematically trace and debug issues.\n\n"
            "### Steps\n\n"
            "1. Use `semantic_search_nodes` to find code related to the issue.\n"
            "2. Use `query_graph` with `callers_of` and `callees_of` to trace "
            "call chains.\n"
            "3. Use `get_flow` to see full execution paths through suspected areas.\n"
            "4. Run `detect_changes` to check if recent changes caused the issue.\n"
            "5. Use `get_impact_radius` on suspected files to see what else is affected.\n\n"
            "### Tips\n\n"
            "- Check both callers and callees to understand the full context.\n"
            "- Look at affected flows to find the entry point that triggers the bug.\n"
            "- Recent changes are the most common source of new issues.\n\n"
            "## Token Efficiency Rules\n"
            '- ALWAYS start with `get_minimal_context(task="<your task>")` '
            "before any other graph tool.\n"
            '- Use `detail_level="minimal"` on all calls. Only escalate to '
            '"standard" when minimal is insufficient.\n'
            "- Target: complete any review/debug/refactor task in ≤5 tool calls "
            "and ≤800 total output tokens."
        ),
    },
    "refactor-safely.md": {
        "name": "Refactor Safely",
        "description": "Plan and execute safe refactoring using dependency analysis",
        "body": (
            "## Refactor Safely\n\n"
            "Use the knowledge graph to plan and execute refactoring with confidence.\n\n"
            "### Steps\n\n"
            '1. Use `refactor_tool` with mode="suggest" for community-driven '
            "refactoring suggestions.\n"
            '2. Use `refactor_tool` with mode="dead_code" to find unreferenced code.\n'
            '3. For renames, use `refactor_tool` with mode="rename" to preview all '
            "affected locations.\n"
            "4. Use `apply_refactor_tool` with the refactor_id to apply renames.\n"
            "5. After changes, run `detect_changes` to verify the refactoring impact.\n\n"
            "### Safety Checks\n\n"
            "- Always preview before applying (rename mode gives you an edit list).\n"
            "- Check `get_impact_radius` before major refactors.\n"
            "- Use `get_affected_flows` to ensure no critical paths are broken.\n"
            "- Run `find_large_functions` to identify decomposition targets.\n\n"
            "## Token Efficiency Rules\n"
            '- ALWAYS start with `get_minimal_context(task="<your task>")` '
            "before any other graph tool.\n"
            '- Use `detail_level="minimal"` on all calls. Only escalate to '
            '"standard" when minimal is insufficient.\n'
            "- Target: complete any review/debug/refactor task in ≤5 tool calls "
            "and ≤800 total output tokens."
        ),
    },
}


def generate_skills(repo_root: Path, skills_dir: Path | None = None) -> Path:
    """Generate Claude Code skill files.

    Creates `.claude/skills/` directory with 4 skill markdown files,
    each containing frontmatter and instructions.

    Args:
        repo_root: Repository root directory.
        skills_dir: Custom skills directory. Defaults to repo_root/.claude/skills.

    Returns:
        Path to the skills directory.
    """
    if skills_dir is None:
        skills_dir = repo_root / ".claude" / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    for filename, skill in _SKILLS.items():
        path = skills_dir / filename
        content = (
            "---\n"
            f"name: {skill['name']}\n"
            f"description: {skill['description']}\n"
            "---\n\n"
            f"{skill['body']}\n"
        )
        path.write_text(content, encoding="utf-8")
        logger.info("Wrote skill: %s", path)

    return skills_dir


def generate_hooks_config() -> dict[str, Any]:
    """Return Claude Code hook definitions for .claude/settings.json.

    Hooks use the v1.x+ schema: each entry needs a ``matcher`` and a nested
    ``hooks`` array. Timeouts are in seconds. ``PreCommit`` is not a valid
    Claude Code event — pre-commit checks are handled by ``install_git_hook``.
    """
    return {
        "hooks": {
            "PostToolUse": [
                {
                    "matcher": "Edit|Write|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "code-review-graph update --skip-flows",
                            "timeout": 30,
                        },
                    ],
                },
            ],
            "SessionStart": [
                {
                    "matcher": "",
                    "hooks": [
                        {
                            "type": "command",
                            "command": "code-review-graph status",
                            "timeout": 10,
                        },
                    ],
                },
            ],
        }
    }


def install_git_hook(repo_root: Path) -> Path | None:
    """Install a git pre-commit hook that prints a risk summary before each commit.

    Called automatically by ``code-review-graph install``
    Creates ``.git/hooks/pre-commit`` if it doesn't exist, or appends to an
    existing one — preserving any hooks already there. Returns None when no
    ``.git`` directory is found.
    """
    script = """\
#!/bin/sh
# Installed by code-review-graph. Remove this file to disable pre-commit graph checks.
if command -v code-review-graph >/dev/null 2>&1; then
    code-review-graph detect-changes --brief || true
fi
"""
    marker = "code-review-graph detect-changes"

    git_dir = repo_root / ".git"
    if not git_dir.is_dir():
        logger.warning("No .git directory found at %s — skipping git hook install.", repo_root)
        return None

    hook_path = git_dir / "hooks" / "pre-commit"
    hook_path.parent.mkdir(exist_ok=True)

    if hook_path.exists():
        existing = hook_path.read_text(encoding="utf-8")
        if marker in existing:
            return hook_path
        hook_path.write_text(existing.rstrip("\n") + "\n" + script, encoding="utf-8")
    else:
        hook_path.write_text(script, encoding="utf-8")

    hook_path.chmod(0o755)
    logger.info("Wrote git pre-commit hook: %s", hook_path)
    return hook_path


def install_hooks(repo_root: Path) -> None:
    """Write hooks config to .claude/settings.json.

    Merges with existing settings if present, preserving non-hook
    configuration.

    Args:
        repo_root: Repository root directory.
    """
    settings_dir = repo_root / ".claude"
    settings_dir.mkdir(parents=True, exist_ok=True)
    settings_path = settings_dir / "settings.json"

    existing: dict[str, Any] = {}
    if settings_path.exists():
        try:
            existing = json.loads(settings_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Could not read existing %s: %s", settings_path, exc)

    hooks_config = generate_hooks_config()
    existing.update(hooks_config)

    settings_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    logger.info("Wrote hooks config: %s", settings_path)


_CLAUDE_MD_SECTION_MARKER = "<!-- code-review-graph MCP tools -->"

_CLAUDE_MD_SECTION = f"""{_CLAUDE_MD_SECTION_MARKER}
## MCP Tools: code-review-graph

**IMPORTANT: This project has a knowledge graph. ALWAYS use the
code-review-graph MCP tools BEFORE using Grep/Glob/Read to explore
the codebase.** The graph is faster, cheaper (fewer tokens), and gives
you structural context (callers, dependents, test coverage) that file
scanning cannot.

### When to use graph tools FIRST

- **Exploring code**: `semantic_search_nodes` or `query_graph` instead of Grep
- **Understanding impact**: `get_impact_radius` instead of manually tracing imports
- **Code review**: `detect_changes` + `get_review_context` instead of reading entire files
- **Finding relationships**: `query_graph` with callers_of/callees_of/imports_of/tests_for
- **Architecture questions**: `get_architecture_overview` + `list_communities`

Fall back to Grep/Glob/Read **only** when the graph doesn't cover what you need.

### Key Tools

| Tool | Use when |
|------|----------|
| `detect_changes` | Reviewing code changes — gives risk-scored analysis |
| `get_review_context` | Need source snippets for review — token-efficient |
| `get_impact_radius` | Understanding blast radius of a change |
| `get_affected_flows` | Finding which execution paths are impacted |
| `query_graph` | Tracing callers, callees, imports, tests, dependencies |
| `semantic_search_nodes` | Finding functions/classes by name or keyword |
| `get_architecture_overview` | Understanding high-level codebase structure |
| `refactor_tool` | Planning renames, finding dead code |

### Workflow

1. The graph auto-updates on file changes (via hooks).
2. Use `detect_changes` for code review.
3. Use `get_affected_flows` to understand impact.
4. Use `query_graph` pattern=\"tests_for\" to check coverage.
"""


def _inject_instructions(file_path: Path, marker: str, section: str) -> bool:
    """Append an instruction section to a file if not already present.

    Idempotent: checks if the marker is already present before appending.
    Creates the file if it doesn't exist.

    Returns True if the file was modified.
    """
    existing = ""
    if file_path.exists():
        existing = file_path.read_text(encoding="utf-8")

    if marker in existing:
        logger.info("%s already contains instructions, skipping.", file_path.name)
        return False

    separator = "\n" if existing and not existing.endswith("\n") else ""
    extra_newline = "\n" if existing else ""
    file_path.write_text(existing + separator + extra_newline + section, encoding="utf-8")
    logger.info("Appended MCP tools section to %s", file_path)
    return True


def inject_claude_md(repo_root: Path) -> None:
    """Append MCP tools section to CLAUDE.md."""
    _inject_instructions(
        repo_root / "CLAUDE.md",
        _CLAUDE_MD_SECTION_MARKER,
        _CLAUDE_MD_SECTION,
    )


# Cross-platform instruction files and which platforms own each one.
# Used to filter writes when the user passes --platform <X>: only files
# whose owner set includes the target (or "all") are written.
_PLATFORM_INSTRUCTION_FILES: dict[str, tuple[str, ...]] = {
    "AGENTS.md": ("cursor", "opencode", "antigravity"),
    "GEMINI.md": ("antigravity",),
    ".cursorrules": ("cursor",),
    ".windsurfrules": ("windsurf",),
}


def inject_platform_instructions(repo_root: Path, target: str = "all") -> list[str]:
    """Inject 'use graph first' instructions into platform rule files.

    Writes AGENTS.md, GEMINI.md, .cursorrules, and/or .windsurfrules
    depending on ``target``:

    - ``"all"`` (default): writes every file — matches pre-filter behavior.
    - ``"claude"``: writes nothing (CLAUDE.md is handled by ``inject_claude_md``).
    - any other platform key (``cursor``, ``windsurf``, ``antigravity``,
      ``opencode``): writes only the files associated with that platform.

    Returns list of filenames that were created or updated.
    """
    updated: list[str] = []
    for filename, owners in _PLATFORM_INSTRUCTION_FILES.items():
        if target != "all" and target not in owners:
            continue
        path = repo_root / filename
        if _inject_instructions(path, _CLAUDE_MD_SECTION_MARKER, _CLAUDE_MD_SECTION):
            updated.append(filename)
    return updated


# ---------------------------------------------------------------------------
# CLI-only mode: skills, CLAUDE.md section, and install helpers
# ---------------------------------------------------------------------------

_CLI_SKILLS: dict[str, dict[str, str]] = {
    "explore-codebase-cli.md": {
        "name": "Explore Codebase (CLI)",
        "description": "Navigate and understand codebase structure using the graph CLI commands",
        "body": (
            "## Explore Codebase (CLI)\n\n"
            "Use `code-review-graph` CLI commands to explore and understand the codebase.\n\n"
            "### Steps\n\n"
            "1. Get minimal context for your task:\n"
            "   ```bash\n"
            '   code-review-graph context --task "explore codebase"\n'
            "   ```\n"
            "2. Get architecture overview:\n"
            "   ```bash\n"
            "   code-review-graph communities overview\n"
            "   ```\n"
            "3. List major modules:\n"
            "   ```bash\n"
            "   code-review-graph communities list --detail minimal\n"
            "   ```\n"
            "4. Search for specific functions or classes:\n"
            "   ```bash\n"
            '   code-review-graph search "authentication" --kind Function\n'
            "   ```\n"
            "5. Trace relationships:\n"
            "   ```bash\n"
            "   code-review-graph query callers_of <qualified_name>\n"
            "   code-review-graph query callees_of <qualified_name>\n"
            "   ```\n"
            "6. Understand execution flows:\n"
            "   ```bash\n"
            "   code-review-graph flows list --sort-by criticality\n"
            "   ```\n\n"
            "### Tips\n\n"
            "- Start broad (context, overview) then narrow to specific areas.\n"
            "- Use `query children_of <file_path>` to see all functions in a file.\n"
            "- Use `large-functions` to identify complex code.\n"
            "- Pipe JSON output: `code-review-graph stats | jq '.data'`\n\n"
            "## Token Efficiency Rules\n"
            "- ALWAYS start with `code-review-graph context --task \"<your task>\"` first.\n"
            "- Use `--detail minimal` on all calls. Only escalate when needed.\n"
            "- Target: ≤5 CLI calls and ≤800 total output tokens per task."
        ),
    },
    "review-changes-cli.md": {
        "name": "Review Changes (CLI)",
        "description": "Perform a structured code review using CLI graph commands",
        "body": (
            "## Review Changes (CLI)\n\n"
            "Perform a thorough, risk-aware code review using the CLI graph commands.\n\n"
            "### Steps\n\n"
            "1. Get minimal context:\n"
            "   ```bash\n"
            '   code-review-graph context --task "review changes"\n'
            "   ```\n"
            "2. Get risk-scored change analysis:\n"
            "   ```bash\n"
            "   code-review-graph detect-changes --json\n"
            "   ```\n"
            "3. Find affected execution flows:\n"
            "   ```bash\n"
            "   code-review-graph flows affected\n"
            "   ```\n"
            "4. Check test coverage for high-risk functions:\n"
            "   ```bash\n"
            "   code-review-graph query tests_for <qualified_name>\n"
            "   ```\n"
            "5. Get full blast radius:\n"
            "   ```bash\n"
            "   code-review-graph impact --detail minimal\n"
            "   ```\n\n"
            "### Output Format\n\n"
            "Provide findings grouped by risk level (high/medium/low) with:\n"
            "- What changed and why it matters\n"
            "- Test coverage status\n"
            "- Suggested improvements\n"
            "- Overall merge recommendation\n\n"
            "## Token Efficiency Rules\n"
            "- ALWAYS start with `code-review-graph context --task \"<your task>\"` first.\n"
            "- Use `--detail minimal` on all calls. Only escalate when needed.\n"
            "- Target: ≤5 CLI calls and ≤800 total output tokens per task."
        ),
    },
    "debug-issue-cli.md": {
        "name": "Debug Issue (CLI)",
        "description": "Systematically debug issues using graph CLI commands",
        "body": (
            "## Debug Issue (CLI)\n\n"
            "Use the graph CLI to systematically trace and debug issues.\n\n"
            "### Steps\n\n"
            "1. Search for code related to the issue:\n"
            "   ```bash\n"
            '   code-review-graph search "<issue keyword>" --detail minimal\n'
            "   ```\n"
            "2. Trace call chains:\n"
            "   ```bash\n"
            "   code-review-graph query callers_of <qualified_name>\n"
            "   code-review-graph query callees_of <qualified_name>\n"
            "   ```\n"
            "3. View full execution flow:\n"
            "   ```bash\n"
            "   code-review-graph flows get --name <flow_name>\n"
            "   ```\n"
            "4. Check recent changes for regression:\n"
            "   ```bash\n"
            "   code-review-graph detect-changes --json\n"
            "   ```\n"
            "5. Get blast radius for suspected files:\n"
            "   ```bash\n"
            "   code-review-graph impact --changed-files <file1,file2>\n"
            "   ```\n\n"
            "### Tips\n\n"
            "- Check both callers and callees to understand the full context.\n"
            "- Look at affected flows to find the entry point triggering the bug.\n"
            "- Recent changes are the most common source of new issues.\n\n"
            "## Token Efficiency Rules\n"
            "- ALWAYS start with `code-review-graph context --task \"<your task>\"` first.\n"
            "- Use `--detail minimal` on all calls. Only escalate when needed.\n"
            "- Target: ≤5 CLI calls and ≤800 total output tokens per task."
        ),
    },
    "refactor-safely-cli.md": {
        "name": "Refactor Safely (CLI)",
        "description": "Plan and execute safe refactoring using CLI graph commands",
        "body": (
            "## Refactor Safely (CLI)\n\n"
            "Use the graph CLI to plan and execute refactoring with confidence.\n\n"
            "### Steps\n\n"
            "1. Get refactoring suggestions:\n"
            "   ```bash\n"
            "   code-review-graph refactor suggest\n"
            "   ```\n"
            "2. Find dead code:\n"
            "   ```bash\n"
            "   code-review-graph refactor dead-code\n"
            "   ```\n"
            "3. Preview a rename:\n"
            "   ```bash\n"
            "   code-review-graph refactor preview --old-name <name> --new-name <new_name>\n"
            "   ```\n"
            "4. Apply the rename (dry-run first):\n"
            "   ```bash\n"
            "   code-review-graph refactor apply --refactor-id <id> --dry-run\n"
            "   code-review-graph refactor apply --refactor-id <id>\n"
            "   ```\n"
            "5. Verify impact after refactoring:\n"
            "   ```bash\n"
            "   code-review-graph detect-changes --json\n"
            "   ```\n\n"
            "### Safety Checks\n\n"
            "- Always preview before applying (refactor preview shows all affected locations).\n"
            "- Check `impact` before major refactors.\n"
            "- Use `flows affected` to ensure no critical paths are broken.\n"
            "- Use `large-functions` to identify decomposition targets.\n\n"
            "## Token Efficiency Rules\n"
            "- ALWAYS start with `code-review-graph context --task \"<your task>\"` first.\n"
            "- Use `--detail minimal` on all calls. Only escalate when needed.\n"
            "- Target: ≤5 CLI calls and ≤800 total output tokens per task."
        ),
    },
}


def generate_cli_skills(repo_root: Path, skills_dir: Path | None = None) -> Path:
    """Generate CLI-oriented Claude Code skill files (no MCP required).

    Creates ``.claude/skills/`` directory with 4 CLI skill markdown files.

    Args:
        repo_root: Repository root directory.
        skills_dir: Custom skills directory. Defaults to repo_root/.claude/skills.

    Returns:
        Path to the skills directory.
    """
    if skills_dir is None:
        skills_dir = repo_root / ".claude" / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)

    for filename, skill in _CLI_SKILLS.items():
        path = skills_dir / filename
        content = (
            "---\n"
            f"name: {skill['name']}\n"
            f"description: {skill['description']}\n"
            "---\n\n"
            f"{skill['body']}\n"
        )
        path.write_text(content, encoding="utf-8")
        logger.info("Wrote CLI skill: %s", path)

    return skills_dir


_CLAUDE_MD_CLI_SECTION_MARKER = "<!-- code-review-graph CLI tools -->"

_CLAUDE_MD_CLI_SECTION = f"""{_CLAUDE_MD_CLI_SECTION_MARKER}
## CLI Tools: code-review-graph

**IMPORTANT: This project has a knowledge graph. ALWAYS use the
`code-review-graph` CLI commands BEFORE using Grep/Glob/Read to explore
the codebase.** The graph is faster, cheaper (fewer tokens), and gives
you structural context (callers, dependents, test coverage) that file
scanning cannot.

Run `code-review-graph watch &` in a background terminal to keep the graph
updated automatically as you edit files.

### When to use graph CLI FIRST

- **Exploring code**: `code-review-graph search "<query>"` instead of Grep
- **Understanding impact**: `code-review-graph impact` instead of tracing imports manually
- **Code review**: `code-review-graph detect-changes --json` instead of reading entire files
- **Finding relationships**: `code-review-graph query callers_of <target>`
- **Architecture questions**: `code-review-graph communities overview`

Fall back to Grep/Glob/Read **only** when the graph doesn't cover what you need.

### Key Commands

| Command | Use when |
|---------|----------|
| `code-review-graph context --task "..."` | Start any task — ultra-compact context (~100 tokens) |
| `code-review-graph detect-changes --json` | Reviewing code changes — risk-scored analysis |
| `code-review-graph review-context` | Need source snippets for review |
| `code-review-graph impact` | Understanding blast radius of a change |
| `code-review-graph flows affected` | Finding which execution paths are impacted |
| `code-review-graph query <pattern> <target>` | Tracing callers, callees, imports, tests |
| `code-review-graph search "<query>"` | Finding functions/classes by name or keyword |
| `code-review-graph communities overview` | Understanding high-level codebase structure |
| `code-review-graph refactor suggest` | Planning refactoring |

### Workflow

1. Start: `code-review-graph context --task "<your task>"` (~100 tokens)
2. Review: `code-review-graph detect-changes --json` → `code-review-graph flows affected`
3. Trace: `code-review-graph query tests_for <function>` → check coverage
4. Add `--detail minimal` to all calls; only escalate to `standard` when needed.
5. Target: ≤5 CLI calls, ≤800 total tokens of graph context.

### Query Patterns

```
callers_of     Find all functions that call a given function
callees_of     Find all functions called by a given function
imports_of     Find all imports of a given file
importers_of   Find all files that import a given file
children_of    Find all nodes in a file or class
tests_for      Find all tests for a function or class
inheritors_of  Find all classes inheriting from a given class
file_summary   Get all nodes in a file
```
"""


def inject_claude_md_cli(repo_root: Path) -> None:
    """Append CLI tools section to CLAUDE.md (no-MCP mode)."""
    _inject_instructions(
        repo_root / "CLAUDE.md",
        _CLAUDE_MD_CLI_SECTION_MARKER,
        _CLAUDE_MD_CLI_SECTION,
    )
