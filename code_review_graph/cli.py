"""CLI entry point for code-review-graph.

Usage:
    code-review-graph install [--no-mcp]
    code-review-graph build [--json]
    code-review-graph update [--json]
    code-review-graph watch
    code-review-graph status [--json]
    code-review-graph detect-changes [--json]
    code-review-graph context [--task TASK] [--changed-files FILES]
    code-review-graph impact [--changed-files FILES] [--detail minimal]
    code-review-graph review-context [--changed-files FILES]
    code-review-graph query <pattern> <target>
    code-review-graph search <query> [--kind KIND]
    code-review-graph flows {list,get,affected}
    code-review-graph communities {list,get,overview}
    code-review-graph refactor {preview,dead-code,suggest,apply}
    code-review-graph large-functions
    code-review-graph stats
    code-review-graph serve
    code-review-graph visualize
    code-review-graph wiki [--json]
    code-review-graph register <path> [--alias name]
    code-review-graph repos [--json]
"""

from __future__ import annotations

import sys

# Python version check — must come before any other imports
if sys.version_info < (3, 10):
    print("code-review-graph requires Python 3.10 or higher.")
    print(f"  You are running Python {sys.version}")
    print()
    print("Install Python 3.10+: https://www.python.org/downloads/")
    sys.exit(1)

import argparse
import json
import logging
import os
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CLI helpers
# ---------------------------------------------------------------------------


def _json_output(result: dict[str, Any], pretty: bool = False) -> None:
    """Print a tool result dict as JSON to stdout.

    Strips MCP-specific ``_hints`` key and exits with code 1 when the
    result indicates an error.
    """
    result.pop("_hints", None)
    indent = 2 if pretty else None
    print(json.dumps(result, indent=indent, default=str))
    if result.get("status") == "error":
        sys.exit(1)


def _add_common_args(
    parser: argparse.ArgumentParser,
    *,
    repo: bool = True,
    base: bool = False,
    detail: bool = False,
    json_flag: bool = False,
    pretty: bool = True,
    changed_files: bool = False,
) -> None:
    """Add frequently-used flags to a subcommand parser."""
    if repo:
        parser.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    if base:
        parser.add_argument("--base", default="HEAD~1", help="Git diff base (default: HEAD~1)")
    if detail:
        parser.add_argument(
            "--detail", choices=["minimal", "standard", "verbose"],
            default="standard", help="Output detail level",
        )
    if json_flag:
        parser.add_argument(
            "--json", action="store_true", dest="json_output",
            help="Output as JSON",
        )
    if pretty:
        parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output")
    if changed_files:
        parser.add_argument(
            "--changed-files", default=None,
            help="Comma-separated list of changed file paths",
        )


def _parse_changed_files(args: argparse.Namespace) -> list[str] | None:
    """Parse the --changed-files argument into a list."""
    raw = getattr(args, "changed_files", None)
    if not raw:
        return None
    return [f.strip() for f in raw.split(",") if f.strip()]


def _resolve_repo(args: argparse.Namespace) -> str | None:
    """Return repo_root from args or None for auto-detection."""
    return args.repo if getattr(args, "repo", None) else None


def _get_version() -> str:
    """Get the installed package version."""
    try:
        return pkg_version("code-review-graph")
    except PackageNotFoundError as exc:
        logger.debug("Package metadata unavailable, falling back to 'dev': %s", exc)
        return "dev"


def _supports_color() -> bool:
    """Check if the terminal likely supports ANSI colors."""
    if os.environ.get("NO_COLOR"):
        return False
    if not hasattr(sys.stdout, "isatty"):
        return False
    return sys.stdout.isatty()


def _print_banner() -> None:
    """Print the startup banner with graph art and available commands."""
    color = _supports_color()
    version = _get_version()

    # ANSI escape codes
    c = "\033[36m" if color else ""   # cyan — graph art
    y = "\033[33m" if color else ""   # yellow — center node
    b = "\033[1m" if color else ""    # bold
    d = "\033[2m" if color else ""    # dim
    g = "\033[32m" if color else ""   # green — commands
    r = "\033[0m" if color else ""    # reset

    print(f"""
{c}  ●──●──●{r}
{c}  │╲ │ ╱│{r}       {b}code-review-graph{r}  {d}v{version}{r}
{c}  ●──{y}◆{c}──●{r}
{c}  │╱ │ ╲│{r}       {d}Structural knowledge graph for{r}
{c}  ●──●──●{r}       {d}smarter code reviews{r}

  {b}Build & Maintain:{r}
    {g}install{r}       Set up MCP server {d}(--no-mcp for CLI-only){r}
    {g}build{r}         Full graph build {d}(parse all files){r}
    {g}update{r}        Incremental update {d}(changed files only){r}
    {g}watch{r}         Auto-update on file changes
    {g}status{r}        Show graph statistics

  {b}Query & Review:{r}
    {g}context{r}       Entry point — ultra-compact context {d}(~100 tokens){r}
    {g}detect-changes{r} Risk-scored change analysis
    {g}review-context{r} Source snippets for review
    {g}impact{r}        Blast radius of changed files
    {g}query{r}         Graph queries {d}(callers_of, tests_for, ...){r}
    {g}search{r}        Keyword/semantic search for functions/classes

  {b}Subcommand Groups:{r}
    {g}flows{r}         {d}list | get | affected{r}
    {g}communities{r}   {d}list | get | overview{r}
    {g}refactor{r}      {d}preview | dead-code | suggest | apply{r}

  {b}Other:{r}
    {g}large-functions{r} Find oversized functions
    {g}stats{r}          Graph statistics {d}(JSON){r}
    {g}visualize{r}      Generate interactive HTML graph
    {g}wiki{r}           Generate markdown wiki from communities
    {g}register{r}       Register a repository in the multi-repo registry
    {g}repos{r}          List registered repositories
    {g}serve{r}          Start MCP server

  {d}Run{r} {b}code-review-graph <command> --help{r} {d}for details{r}
""")


def _instruction_files_to_modify(
    repo_root: Path, target: str,
) -> list[str]:
    """Return the list of instruction files that ``install`` would write
    or modify, given the current state of the repo and the selected
    platform target. Used for the dry-run / confirm preview (#173).
    """
    from .skills import _CLAUDE_MD_SECTION_MARKER, _PLATFORM_INSTRUCTION_FILES

    targets: list[str] = []

    if target in ("claude", "all"):
        claude_md = repo_root / "CLAUDE.md"
        if claude_md.exists():
            content = claude_md.read_text(encoding="utf-8")
            if _CLAUDE_MD_SECTION_MARKER not in content:
                targets.append("CLAUDE.md (append)")
        else:
            targets.append("CLAUDE.md (new)")

    for filename, owners in _PLATFORM_INSTRUCTION_FILES.items():
        if target != "all" and target not in owners:
            continue
        path = repo_root / filename
        if path.exists():
            content = path.read_text(encoding="utf-8")
            if _CLAUDE_MD_SECTION_MARKER not in content:
                targets.append(f"{filename} (append)")
        else:
            targets.append(f"{filename} (new)")

    return targets


def _confirm_yes_no(prompt: str, default_yes: bool = True) -> bool:
    """Prompt the user [Y/n] and return True for yes.

    Non-interactive environments (no TTY on stdin, e.g. an MCP wrapper
    piping the CLI) return ``default_yes`` without blocking — the
    stdio transport cannot safely read from stdin without corrupting
    the JSON-RPC stream. See: #173, #174
    """
    if not sys.stdin.isatty():
        return default_yes
    suffix = "[Y/n]" if default_yes else "[y/N]"
    try:
        answer = input(f"{prompt} {suffix} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not answer:
        return default_yes
    return answer in ("y", "yes")


def _handle_init(args: argparse.Namespace) -> None:
    """Set up MCP config for detected AI coding platforms."""
    from .incremental import ensure_repo_gitignore_excludes_crg, find_repo_root

    repo_root = Path(args.repo) if args.repo else find_repo_root()
    if not repo_root:
        repo_root = Path.cwd()

    dry_run = getattr(args, "dry_run", False)
    no_mcp = getattr(args, "no_mcp", False)
    target = getattr(args, "platform", "all") or "all"
    if target == "claude-code":
        target = "claude"
    auto_yes = getattr(args, "yes", False)
    skip_instructions = getattr(args, "no_instructions", False)
    skip_skills = getattr(args, "no_skills", False)
    skip_hooks = getattr(args, "no_hooks", False)

    if no_mcp:
        # CLI-only mode: skip MCP server registration and hooks entirely
        _handle_init_no_mcp(
            repo_root=repo_root,
            dry_run=dry_run,
            auto_yes=auto_yes,
            skip_instructions=skip_instructions,
            skip_skills=skip_skills,
            skip_hooks=skip_hooks,
        )
        return

    from .skills import install_platform_configs

    print("Installing MCP server config...")
    configured = install_platform_configs(repo_root, target=target, dry_run=dry_run)

    if not configured:
        print("No platforms detected.")
    else:
        print(f"\nConfigured {len(configured)} platform(s): {', '.join(configured)}")

    # Preview the instruction files that would be touched (#173).
    instr_targets = _instruction_files_to_modify(repo_root, target)
    if instr_targets:
        print()
        print("Graph instructions will be injected into:")
        for t in instr_targets:
            print(f"  {t}")

    if dry_run:
        print("\n[dry-run] Would ensure .gitignore ignores .code-review-graph/.")
        print("[dry-run] No files were modified.")
        return

    gitignore_state = ensure_repo_gitignore_excludes_crg(repo_root)
    if gitignore_state == "created":
        print("Created .gitignore and added .code-review-graph/.")
    elif gitignore_state == "updated":
        print("Updated .gitignore with .code-review-graph/.")
    else:
        print(".gitignore already contains .code-review-graph/.")

    # Legacy: --skills/--hooks/--all still accepted (no-op, everything is default)

    from .skills import (
        generate_skills,
        inject_claude_md,
        inject_platform_instructions,
        install_git_hook,
        install_hooks,
    )

    if not skip_skills:
        skills_dir = generate_skills(repo_root)
        print(f"Generated skills in {skills_dir}")

    # Confirm before writing instruction files (#173). --yes skips the
    # prompt; --no-instructions skips the whole block.
    if not skip_instructions and instr_targets:
        if auto_yes or _confirm_yes_no(
            "Inject graph instructions into the files above?",
            default_yes=True,
        ):
            if target in ("claude", "all"):
                inject_claude_md(repo_root)
            inject_platform_instructions(repo_root, target=target)
            names = [t.split(" ")[0] for t in instr_targets]
            print(f"Injected graph instructions into: {', '.join(names)}")
        else:
            print("Skipped instruction injection (user declined).")
    elif skip_instructions:
        print("Skipped instruction injection (--no-instructions).")

    if not skip_hooks and target in ("claude", "all"):
        install_hooks(repo_root)
        print(f"Installed hooks in {repo_root / '.claude' / 'settings.json'}")
        git_hook = install_git_hook(repo_root)
        if git_hook:
            print(f"Installed git pre-commit hook in {git_hook}")

    print()
    print("Next steps:")
    print("  1. code-review-graph build    # build the knowledge graph")
    print("  2. Restart your AI coding tool to pick up the new config")


def _handle_init_no_mcp(
    repo_root: Path,
    dry_run: bool = False,
    auto_yes: bool = False,
    skip_instructions: bool = False,
    skip_skills: bool = False,
    skip_hooks: bool = False,
) -> None:
    """CLI-only install: no MCP config, CLI-oriented skills."""
    from .incremental import ensure_repo_gitignore_excludes_crg
    from .skills import (
        generate_cli_skills,
        inject_claude_md_cli,
        install_git_hook,
    )

    print("CLI-only mode: skipping MCP server config and hooks.")
    print()

    if dry_run:
        print("[dry-run] Would ensure .gitignore ignores .code-review-graph/.")
        if not skip_skills:
            skills_dir = repo_root / ".claude" / "skills"
            print(f"[dry-run] Would generate CLI skills in {skills_dir}")
        if not skip_instructions:
            print("[dry-run] Would inject CLI instructions into CLAUDE.md")
        git_dir = repo_root / ".git"
        if not skip_hooks and git_dir.is_dir():
            hook_path = git_dir / "hooks" / "pre-commit"
            print(f"[dry-run] Would install git pre-commit hook in {hook_path}")
        print("[dry-run] No files were modified.")
        return

    gitignore_state = ensure_repo_gitignore_excludes_crg(repo_root)
    if gitignore_state == "created":
        print("Created .gitignore and added .code-review-graph/.")
    elif gitignore_state == "updated":
        print("Updated .gitignore with .code-review-graph/.")
    else:
        print(".gitignore already contains .code-review-graph/.")

    if not skip_skills:
        skills_dir = generate_cli_skills(repo_root)
        print(f"Generated CLI skills in {skills_dir}")

    if not skip_instructions:
        if auto_yes or _confirm_yes_no(
            "Inject CLI graph instructions into CLAUDE.md?",
            default_yes=True,
        ):
            inject_claude_md_cli(repo_root)
            print("Injected CLI graph instructions into CLAUDE.md")
        else:
            print("Skipped instruction injection (user declined).")

    if not skip_hooks:
        git_hook = install_git_hook(repo_root)
        if git_hook:
            print(f"Installed git pre-commit hook in {git_hook}")

    print()
    print("Next steps:")
    print("  1. code-review-graph build          # build the knowledge graph")
    print("  2. code-review-graph watch &         # auto-update graph on file changes")
    print("  3. Use 'code-review-graph context --task ...' to query the graph")


def _handle_flows(args: argparse.Namespace) -> None:
    """Dispatch flows sub-subcommands."""
    subcmd = getattr(args, "flows_command", None)
    if not subcmd:
        print("Usage: code-review-graph flows {list,get,affected}")
        print("Run 'code-review-graph flows --help' for details.")
        sys.exit(1)

    pretty = getattr(args, "pretty", False)

    if subcmd == "list":
        from .tools.flows_tools import list_flows
        result = list_flows(
            repo_root=_resolve_repo(args),
            sort_by=args.sort_by,
            limit=args.limit,
            kind=args.kind,
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "get":
        from .tools.flows_tools import get_flow
        result = get_flow(
            flow_id=args.flow_id,
            flow_name=args.flow_name,
            include_source=args.include_source,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "affected":
        from .tools.review import get_affected_flows_func
        result = get_affected_flows_func(
            changed_files=_parse_changed_files(args),
            base=getattr(args, "base", "HEAD~1"),
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)


def _handle_communities(args: argparse.Namespace) -> None:
    """Dispatch communities sub-subcommands."""
    subcmd = getattr(args, "communities_command", None)
    if not subcmd:
        print("Usage: code-review-graph communities {list,get,overview}")
        print("Run 'code-review-graph communities --help' for details.")
        sys.exit(1)

    pretty = getattr(args, "pretty", False)

    if subcmd == "list":
        from .tools.community_tools import list_communities_func
        result = list_communities_func(
            repo_root=_resolve_repo(args),
            sort_by=args.sort_by,
            min_size=args.min_size,
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "get":
        from .tools.community_tools import get_community_func
        result = get_community_func(
            community_name=args.community_name,
            community_id=args.community_id,
            include_members=args.include_members,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "overview":
        from .tools.community_tools import get_architecture_overview_func
        result = get_architecture_overview_func(
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)


def _handle_refactor(args: argparse.Namespace) -> None:
    """Dispatch refactor sub-subcommands."""
    subcmd = getattr(args, "refactor_command", None)
    if not subcmd:
        print("Usage: code-review-graph refactor {preview,dead-code,suggest,apply}")
        print("Run 'code-review-graph refactor --help' for details.")
        sys.exit(1)

    pretty = getattr(args, "pretty", False)

    if subcmd == "preview":
        from .tools.refactor_tools import refactor_func
        result = refactor_func(
            mode="rename",
            old_name=args.old_name,
            new_name=args.new_name,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "dead-code":
        from .tools.refactor_tools import refactor_func
        result = refactor_func(
            mode="dead_code",
            kind=args.kind,
            file_pattern=args.file_pattern,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "suggest":
        from .tools.refactor_tools import refactor_func
        result = refactor_func(
            mode="suggest",
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=pretty)

    elif subcmd == "apply":
        from .tools.refactor_tools import apply_refactor_func
        result = apply_refactor_func(
            refactor_id=args.refactor_id,
            repo_root=_resolve_repo(args),
            dry_run=args.dry_run,
        )
        _json_output(result, pretty=pretty)


def main() -> None:
    """Main CLI entry point."""
    ap = argparse.ArgumentParser(
        prog="code-review-graph",
        description="Persistent incremental knowledge graph for code reviews",
    )
    ap.add_argument(
        "-v", "--version", action="store_true", help="Show version and exit"
    )
    sub = ap.add_subparsers(dest="command")

    # install (primary) + init (alias)
    install_cmd = sub.add_parser(
        "install", help="Register MCP server with AI coding platforms"
    )
    install_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    install_cmd.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be done without writing files",
    )
    install_cmd.add_argument(
        "--no-skills", action="store_true",
        help="Skip generating Claude Code skill files",
    )
    install_cmd.add_argument(
        "--no-hooks", action="store_true",
        help="Skip installing Claude Code hooks",
    )
    install_cmd.add_argument(
        "--no-instructions", action="store_true",
        help="Skip injecting graph instructions into CLAUDE.md / AGENTS.md / etc.",
    )
    install_cmd.add_argument(
        "-y", "--yes", action="store_true",
        help="Auto-confirm instruction injection without an interactive prompt",
    )
    # Legacy flags (kept for backwards compat, now no-ops since all is default)
    install_cmd.add_argument("--skills", action="store_true", help=argparse.SUPPRESS)
    install_cmd.add_argument("--hooks", action="store_true", help=argparse.SUPPRESS)
    install_cmd.add_argument("--all", action="store_true", dest="install_all",
                             help=argparse.SUPPRESS)
    install_cmd.add_argument(
        "--platform",
        choices=[
            "codex", "claude", "claude-code", "cursor", "windsurf", "zed",
            "continue", "opencode", "antigravity", "qwen", "all",
        ],
        default="all",
        help="Target platform for MCP config (default: all detected)",
    )
    install_cmd.add_argument(
        "--no-mcp", action="store_true",
        help="CLI-only setup: skip MCP server config and hooks, use CLI-oriented skills",
    )

    init_cmd = sub.add_parser(
        "init", help="Alias for install"
    )
    init_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    init_cmd.add_argument(
        "--dry-run", action="store_true",
        help="Show what would be done without writing files",
    )
    init_cmd.add_argument(
        "--no-skills", action="store_true",
        help="Skip generating Claude Code skill files",
    )
    init_cmd.add_argument(
        "--no-hooks", action="store_true",
        help="Skip installing Claude Code hooks",
    )
    init_cmd.add_argument(
        "--no-instructions", action="store_true",
        help="Skip injecting graph instructions into CLAUDE.md / AGENTS.md / etc.",
    )
    init_cmd.add_argument(
        "-y", "--yes", action="store_true",
        help="Auto-confirm instruction injection without an interactive prompt",
    )
    init_cmd.add_argument("--skills", action="store_true", help=argparse.SUPPRESS)
    init_cmd.add_argument("--hooks", action="store_true", help=argparse.SUPPRESS)
    init_cmd.add_argument("--all", action="store_true", dest="install_all",
                             help=argparse.SUPPRESS)
    init_cmd.add_argument(
        "--platform",
        choices=[
            "codex", "claude", "claude-code", "cursor", "windsurf", "zed",
            "continue", "opencode", "antigravity", "qwen", "all",
        ],
        default="all",
        help="Target platform for MCP config (default: all detected)",
    )
    init_cmd.add_argument(
        "--no-mcp", action="store_true",
        help="CLI-only setup: skip MCP server config and hooks, use CLI-oriented skills",
    )

    # build
    build_cmd = sub.add_parser("build", help="Full graph build (re-parse all files)")
    build_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    build_cmd.add_argument(
        "--skip-flows", action="store_true",
        help="Skip flow/community detection (signatures + FTS only)",
    )
    build_cmd.add_argument(
        "--skip-postprocess", action="store_true",
        help="Skip all post-processing (raw parse only)",
    )
    build_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # update
    update_cmd = sub.add_parser("update", help="Incremental update (only changed files)")
    update_cmd.add_argument("--base", default="HEAD~1", help="Git diff base (default: HEAD~1)")
    update_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    update_cmd.add_argument(
        "--skip-flows", action="store_true",
        help="Skip flow/community detection (signatures + FTS only)",
    )
    update_cmd.add_argument(
        "--skip-postprocess", action="store_true",
        help="Skip all post-processing (raw parse only)",
    )
    update_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # postprocess
    pp_cmd = sub.add_parser(
        "postprocess",
        help="Run post-processing on existing graph (flows, communities, FTS)",
    )
    pp_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    pp_cmd.add_argument("--no-flows", action="store_true", help="Skip flow detection")
    pp_cmd.add_argument("--no-communities", action="store_true", help="Skip community detection")
    pp_cmd.add_argument("--no-fts", action="store_true", help="Skip FTS rebuild")
    pp_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # watch
    watch_cmd = sub.add_parser("watch", help="Watch for changes and auto-update")
    watch_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")

    # status
    status_cmd = sub.add_parser("status", help="Show graph statistics")
    status_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    status_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # visualize
    vis_cmd = sub.add_parser("visualize", help="Generate interactive HTML graph visualization")
    vis_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    vis_cmd.add_argument(
        "--mode",
        choices=["auto", "full", "community", "file"],
        default="auto",
        help="Rendering mode: auto (default), full, community, or file",
    )
    vis_cmd.add_argument(
        "--serve", action="store_true",
        help="Start a local HTTP server to view the visualization (localhost:8765)",
    )

    # wiki
    wiki_cmd = sub.add_parser("wiki", help="Generate markdown wiki from community structure")
    wiki_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    wiki_cmd.add_argument(
        "--force", action="store_true",
        help="Regenerate all pages even if content unchanged",
    )
    wiki_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # register
    register_cmd = sub.add_parser(
        "register", help="Register a repository in the multi-repo registry"
    )
    register_cmd.add_argument("path", help="Path to the repository root")
    register_cmd.add_argument("--alias", default=None, help="Short alias for the repository")
    register_cmd.add_argument(
        "--role",
        choices=["sybase", "consumer"],
        default=None,
        help=(
            "Role for cross-repo linking: 'sybase' for the SQL source repo, "
            "'consumer' for repos that call Sybase procs."
        ),
    )

    # unregister
    unregister_cmd = sub.add_parser(
        "unregister", help="Remove a repository from the multi-repo registry"
    )
    unregister_cmd.add_argument("path_or_alias", help="Repository path or alias to remove")

    # repos
    repos_cmd = sub.add_parser("repos", help="List registered repositories")
    repos_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON",
    )

    # eval
    eval_cmd = sub.add_parser("eval", help="Run evaluation benchmarks")
    eval_cmd.add_argument(
        "--benchmark", default=None,
        help="Comma-separated benchmarks to run (token_efficiency, impact_accuracy, "
             "flow_completeness, search_quality, build_performance)",
    )
    eval_cmd.add_argument("--repo", default=None, help="Comma-separated repo config names")
    eval_cmd.add_argument("--all", action="store_true", dest="run_all", help="Run all benchmarks")
    eval_cmd.add_argument("--report", action="store_true", help="Generate report from results")
    eval_cmd.add_argument("--output-dir", default=None, help="Output directory for results")

    # detect-changes
    detect_cmd = sub.add_parser("detect-changes", help="Analyze change impact")
    detect_cmd.add_argument(
        "--base", default="HEAD~1", help="Git diff base (default: HEAD~1)"
    )
    detect_cmd.add_argument(
        "--brief", action="store_true", help="Show brief summary only"
    )
    detect_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")
    detect_cmd.add_argument(
        "--json", action="store_true", dest="json_output",
        help="Output as JSON (uses tools.review.detect_changes_func for richer output)",
    )

    # serve
    serve_cmd = sub.add_parser("serve", help="Start MCP server (stdio transport)")
    serve_cmd.add_argument("--repo", default=None, help="Repository root (auto-detected)")

    # -----------------------------------------------------------------------
    # New JSON-first subcommands (for CLI-based Claude Code integration)
    # -----------------------------------------------------------------------

    # context — ultra-compact entry point
    ctx_cmd = sub.add_parser(
        "context", help="Get minimal context for a task (~100 tokens)",
    )
    ctx_cmd.add_argument("--task", default="", help="Brief task description")
    _add_common_args(ctx_cmd, repo=True, base=True, changed_files=True)

    # impact — blast radius analysis
    imp_cmd = sub.add_parser("impact", help="Blast radius analysis for changed files")
    imp_cmd.add_argument("--max-depth", type=int, default=2, help="BFS depth (default: 2)")
    imp_cmd.add_argument("--max-results", type=int, default=500, help="Max results (default: 500)")
    _add_common_args(imp_cmd, repo=True, base=True, detail=True, changed_files=True)

    # review-context — focused review subgraph + source snippets
    rc_cmd = sub.add_parser(
        "review-context", help="Review context with source snippets",
    )
    rc_cmd.add_argument("--max-depth", type=int, default=2, help="BFS depth (default: 2)")
    rc_cmd.add_argument(
        "--include-source", action="store_true", default=True,
        help="Include source snippets (default: True)",
    )
    rc_cmd.add_argument(
        "--no-source", action="store_false", dest="include_source",
        help="Exclude source snippets",
    )
    rc_cmd.add_argument(
        "--max-lines", type=int, default=200,
        help="Max lines per file snippet (default: 200)",
    )
    _add_common_args(rc_cmd, repo=True, base=True, detail=True, changed_files=True)

    # query — predefined graph queries
    q_cmd = sub.add_parser("query", help="Query the graph (callers_of, tests_for, etc.)")
    q_cmd.add_argument(
        "pattern",
        choices=[
            "callers_of", "callees_of", "imports_of", "importers_of",
            "children_of", "tests_for", "inheritors_of", "file_summary",
        ],
        help="Query pattern",
    )
    q_cmd.add_argument("target", help="Qualified name or file path to query")
    _add_common_args(q_cmd, repo=True, detail=True)

    # search — semantic/keyword search
    s_cmd = sub.add_parser("search", help="Search for functions/classes by keyword")
    s_cmd.add_argument("query", help="Search query string")
    s_cmd.add_argument(
        "--kind", default=None,
        choices=["File", "Class", "Function", "Type", "Test"],
        help="Filter by node kind",
    )
    s_cmd.add_argument("--limit", type=int, default=20, help="Max results (default: 20)")
    s_cmd.add_argument("--model", default=None, help="Embedding model name")
    _add_common_args(s_cmd, repo=True, detail=True)

    # large-functions — find oversized functions
    lf_cmd = sub.add_parser("large-functions", help="Find oversized functions/classes")
    lf_cmd.add_argument("--min-lines", type=int, default=50, help="Min lines (default: 50)")
    lf_cmd.add_argument("--kind", default=None, help="Filter by kind (Function, Class)")
    lf_cmd.add_argument("--file-pattern", default=None, help="File path glob pattern")
    lf_cmd.add_argument("--limit", type=int, default=50, help="Max results (default: 50)")
    _add_common_args(lf_cmd, repo=True)

    # stats — JSON-native graph statistics
    stats_cmd = sub.add_parser("stats", help="Graph statistics (JSON output)")
    _add_common_args(stats_cmd, repo=True)

    # embed — compute vector embeddings
    emb_cmd = sub.add_parser("embed", help="Compute vector embeddings for semantic search")
    emb_cmd.add_argument("--model", default=None, help="Embedding model name")
    _add_common_args(emb_cmd, repo=True)

    # docs — retrieve documentation section
    docs_cmd = sub.add_parser("docs", help="Get a token-optimized documentation section")
    docs_cmd.add_argument(
        "section",
        help="Section name (usage, review-delta, review-pr, commands, legal, "
             "watch, embeddings, languages, troubleshooting)",
    )
    _add_common_args(docs_cmd, repo=True)

    # wiki-page — get a specific wiki page
    wp_cmd = sub.add_parser("wiki-page", help="Get a specific wiki page by community name")
    wp_cmd.add_argument("community_name", help="Community name")
    _add_common_args(wp_cmd, repo=True)

    # cross-repo-search — search across registered repos
    crs_cmd = sub.add_parser("cross-repo-search", help="Search across registered repos")
    crs_cmd.add_argument("query", help="Search query string")
    crs_cmd.add_argument(
        "--kind", default=None,
        choices=["File", "Class", "Function", "Type", "Test"],
        help="Filter by node kind",
    )
    crs_cmd.add_argument("--limit", type=int, default=20, help="Max results (default: 20)")
    _add_common_args(crs_cmd, pretty=True, repo=False)

    # link-cross-repo — resolve consumer INVOKES_SQL edges against the Sybase repo
    sub.add_parser(
        "link-cross-repo",
        help=(
            "Resolve consumer INVOKES_SQL edges against the registered Sybase repo "
            "and write cross-repo edges to ~/.code-review-graph/links.db"
        ),
    )

    # sql-impact — show all consumers of a Sybase proc across registered repos
    sql_impact_cmd = sub.add_parser(
        "sql-impact",
        help="Show all consumer callers of a Sybase proc across registered repos",
    )
    sql_impact_cmd.add_argument(
        "proc_name",
        help=(
            "Bare or schema-qualified Sybase proc name, "
            "e.g. 'usp_GetUser' or 'dbo.usp_GetUser'"
        ),
    )
    sql_impact_cmd.add_argument(
        "--format",
        choices=["text", "json"],
        default="text",
        help="Output format (default: text)",
    )
    sql_impact_cmd.add_argument(
        "--links-db",
        dest="links_db",
        default=None,
        help="Path to a custom links.db (default: ~/.code-review-graph/links.db)",
    )

    # --- flows subcommand group ---
    flows_cmd = sub.add_parser("flows", help="Execution flow operations")
    flows_sub = flows_cmd.add_subparsers(dest="flows_command")

    fl_list = flows_sub.add_parser("list", help="List execution flows")
    fl_list.add_argument(
        "--sort-by", default="criticality",
        choices=["criticality", "depth", "node_count", "name"],
        help="Sort order (default: criticality)",
    )
    fl_list.add_argument("--limit", type=int, default=50, help="Max results (default: 50)")
    fl_list.add_argument("--kind", default=None, help="Filter by entry-point kind")
    _add_common_args(fl_list, repo=True, detail=True)

    fl_get = flows_sub.add_parser("get", help="Get details of a single flow")
    fl_get.add_argument("--id", type=int, default=None, dest="flow_id", help="Flow ID")
    fl_get.add_argument("--name", default=None, dest="flow_name", help="Flow name")
    fl_get.add_argument("--include-source", action="store_true", help="Include source snippets")
    _add_common_args(fl_get, repo=True)

    fl_affected = flows_sub.add_parser("affected", help="Flows affected by changed files")
    _add_common_args(fl_affected, repo=True, base=True, changed_files=True)

    # --- communities subcommand group ---
    comm_cmd = sub.add_parser("communities", help="Code community operations")
    comm_sub = comm_cmd.add_subparsers(dest="communities_command")

    co_list = comm_sub.add_parser("list", help="List code communities")
    co_list.add_argument(
        "--sort-by", default="size",
        choices=["size", "name", "cohesion"],
        help="Sort order (default: size)",
    )
    co_list.add_argument("--min-size", type=int, default=0, help="Min community size")
    _add_common_args(co_list, repo=True, detail=True)

    co_get = comm_sub.add_parser("get", help="Get details of a single community")
    co_get.add_argument("--id", type=int, default=None, dest="community_id", help="Community ID")
    co_get.add_argument("--name", default=None, dest="community_name", help="Community name")
    co_get.add_argument("--include-members", action="store_true", help="Include member list")
    _add_common_args(co_get, repo=True)

    co_overview = comm_sub.add_parser("overview", help="Architecture overview")
    _add_common_args(co_overview, repo=True)

    # --- refactor subcommand group ---
    ref_cmd = sub.add_parser("refactor", help="Refactoring operations")
    ref_sub = ref_cmd.add_subparsers(dest="refactor_command")

    ref_preview = ref_sub.add_parser("preview", help="Preview a rename refactoring")
    ref_preview.add_argument("--old-name", required=True, help="Current qualified name")
    ref_preview.add_argument("--new-name", required=True, help="New name")
    _add_common_args(ref_preview, repo=True)

    ref_dead = ref_sub.add_parser("dead-code", help="Detect dead code")
    ref_dead.add_argument("--kind", default=None, help="Filter by kind")
    ref_dead.add_argument("--file-pattern", default=None, help="File path glob pattern")
    _add_common_args(ref_dead, repo=True)

    ref_suggest = ref_sub.add_parser("suggest", help="Get refactoring suggestions")
    _add_common_args(ref_suggest, repo=True)

    ref_apply = ref_sub.add_parser("apply", help="Apply a previously previewed refactoring")
    ref_apply.add_argument("--refactor-id", required=True, help="Refactor ID from preview")
    ref_apply.add_argument("--dry-run", action="store_true", help="Show diff without applying")
    _add_common_args(ref_apply, repo=True)

    args = ap.parse_args()

    if args.version:
        print(f"code-review-graph {_get_version()}")
        return

    if not args.command:
        _print_banner()
        return

    if args.command == "serve":
        from .main import main as serve_main
        serve_main(repo_root=args.repo)
        return

    # -----------------------------------------------------------------------
    # JSON-first subcommand dispatch
    # -----------------------------------------------------------------------
    if args.command == "context":
        from .tools.context import get_minimal_context
        result = get_minimal_context(
            task=getattr(args, "task", ""),
            changed_files=_parse_changed_files(args),
            repo_root=_resolve_repo(args),
            base=getattr(args, "base", "HEAD~1"),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "impact":
        from .tools.query import get_impact_radius
        result = get_impact_radius(
            changed_files=_parse_changed_files(args),
            max_depth=args.max_depth,
            max_results=args.max_results,
            repo_root=_resolve_repo(args),
            base=getattr(args, "base", "HEAD~1"),
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "review-context":
        from .tools.review import get_review_context
        result = get_review_context(
            changed_files=_parse_changed_files(args),
            max_depth=args.max_depth,
            include_source=args.include_source,
            max_lines_per_file=args.max_lines,
            repo_root=_resolve_repo(args),
            base=getattr(args, "base", "HEAD~1"),
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "query":
        from .tools.query import query_graph
        result = query_graph(
            pattern=args.pattern,
            target=args.target,
            repo_root=_resolve_repo(args),
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "search":
        from .tools.query import semantic_search_nodes
        result = semantic_search_nodes(
            query=args.query,
            kind=args.kind,
            limit=args.limit,
            repo_root=_resolve_repo(args),
            model=getattr(args, "model", None),
            detail_level=getattr(args, "detail", "standard"),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "large-functions":
        from .tools.query import find_large_functions
        result = find_large_functions(
            min_lines=args.min_lines,
            kind=args.kind,
            file_path_pattern=args.file_pattern,
            limit=args.limit,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "stats":
        from .tools.query import list_graph_stats
        result = list_graph_stats(repo_root=_resolve_repo(args))
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "embed":
        from .tools.docs import embed_graph
        result = embed_graph(
            repo_root=_resolve_repo(args),
            model=getattr(args, "model", None),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "docs":
        from .tools.docs import get_docs_section
        result = get_docs_section(
            section_name=args.section,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "wiki-page":
        from .tools.docs import get_wiki_page_func
        result = get_wiki_page_func(
            community_name=args.community_name,
            repo_root=_resolve_repo(args),
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "cross-repo-search":
        from .tools.registry_tools import cross_repo_search_func
        result = cross_repo_search_func(
            query=args.query,
            kind=args.kind,
            limit=args.limit,
        )
        _json_output(result, pretty=getattr(args, "pretty", False))
        return

    if args.command == "flows":
        _handle_flows(args)
        return

    if args.command == "communities":
        _handle_communities(args)
        return

    if args.command == "refactor":
        _handle_refactor(args)
        return

    if args.command == "eval":
        from .eval.reporter import generate_full_report, generate_readme_tables
        from .eval.runner import run_eval

        if getattr(args, "report", False):
            output_dir = Path(
                getattr(args, "output_dir", None) or "evaluate/results"
            )
            report = generate_full_report(output_dir)
            report_path = Path("evaluate/reports/summary.md")
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(report, encoding="utf-8")
            print(f"Report written to {report_path}")

            tables = generate_readme_tables(output_dir)
            print("\n--- README Tables (copy-paste) ---\n")
            print(tables)
        else:
            repos = (
                [r.strip() for r in args.repo.split(",")]
                if getattr(args, "repo", None)
                else None
            )
            benchmarks = (
                [b.strip() for b in args.benchmark.split(",")]
                if getattr(args, "benchmark", None)
                else None
            )

            if not repos and not benchmarks and not getattr(args, "run_all", False):
                print("Specify --all, --repo, or --benchmark. See --help.")
                return

            results = run_eval(
                repos=repos,
                benchmarks=benchmarks,
                output_dir=getattr(args, "output_dir", None),
            )
            print(f"\nCompleted {len(results)} benchmark(s).")
            print("Run 'code-review-graph eval --report' to generate tables.")
        return

    if args.command in ("init", "install"):
        _handle_init(args)
        return

    if args.command in ("register", "unregister", "repos"):
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        from .registry import Registry

        registry = Registry()
        if args.command == "register":
            try:
                entry = registry.register(
                    args.path, alias=args.alias, role=getattr(args, "role", None)
                )
                alias_info = f" (alias: {entry['alias']})" if entry.get("alias") else ""
                role_info = f" [role: {entry['role']}]" if entry.get("role") else ""
                print(f"Registered: {entry['path']}{alias_info}{role_info}")
            except ValueError as exc:
                logging.error(str(exc))
                sys.exit(1)
        elif args.command == "unregister":
            if registry.unregister(args.path_or_alias):
                print(f"Unregistered: {args.path_or_alias}")
            else:
                print(f"Not found: {args.path_or_alias}")
                sys.exit(1)
        elif args.command == "repos":
            if getattr(args, "json_output", False):
                from .tools.registry_tools import list_repos_func
                result = list_repos_func()
                _json_output(result)
            else:
                repos = registry.list_repos()
                if not repos:
                    print("No repositories registered.")
                    print("Use: code-review-graph register <path> [--alias name]")
                else:
                    for entry in repos:
                        alias = entry.get("alias", "")
                        role = entry.get("role", "")
                        alias_str = f"  ({alias})" if alias else ""
                        role_str = f"  [{role}]" if role else ""
                        print(f"  {entry['path']}{alias_str}{role_str}")
        return

    if args.command == "link-cross-repo":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        from .cross_repo_link import CrossRepoLinker

        try:
            linker = CrossRepoLinker()
            link_report = linker.run()
            print(str(link_report))
        except ValueError as exc:
            logging.error(str(exc))
            sys.exit(1)
        return

    if args.command == "sql-impact":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
        from pathlib import Path as _Path

        from .cross_repo_link import get_impact

        _links_db_path = _Path(args.links_db) if getattr(args, "links_db", None) else None
        hits = get_impact(args.proc_name, links_db=_links_db_path)
        if not hits:
            print(f"No cross-repo callers found for: {args.proc_name}")
            print("Hint: run 'code-review-graph link-cross-repo' to populate cross-repo links.")
            return
        if getattr(args, "format", "text") == "json":
            import json as _json
            print(_json.dumps(hits, indent=2))
        else:
            print(f"Callers of {args.proc_name}:")
            for h in hits:
                print(
                    f"  {h['source_qualified']} "
                    f"({h['source_repo']}) "
                    f"→ {h['target_canonical']} "
                    f"at {h.get('file_path', '')}:{h.get('line', 0)}"
                )
        return

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    from .graph import GraphStore
    from .incremental import (
        find_project_root,
        find_repo_root,
        get_db_path,
        watch,
    )

    if args.command == "postprocess":
        repo_root = Path(args.repo) if args.repo else find_project_root()
        db_path = get_db_path(repo_root)
        store = GraphStore(db_path)
        try:
            from .tools.build import run_postprocess
            result = run_postprocess(
                flows=not getattr(args, "no_flows", False),
                communities=not getattr(args, "no_communities", False),
                fts=not getattr(args, "no_fts", False),
                repo_root=str(repo_root),
            )
            if getattr(args, "json_output", False):
                _json_output(result)
            else:
                parts = []
                if result.get("flows_detected"):
                    parts.append(f"{result['flows_detected']} flows")
                if result.get("communities_detected"):
                    parts.append(f"{result['communities_detected']} communities")
                if result.get("fts_indexed"):
                    parts.append(f"{result['fts_indexed']} FTS entries")
                print(f"Post-processing: {', '.join(parts) or 'done'}")
        finally:
            store.close()
        return

    if args.command in ("update", "detect-changes"):
        # update and detect-changes require git for diffing
        repo_root = Path(args.repo) if args.repo else find_repo_root()
        if not repo_root:
            logging.error(
                "Not in a git repository. '%s' requires git for diffing.",
                args.command,
            )
            logging.error("Use 'build' for a full parse, or run 'git init' first.")
            sys.exit(1)
    else:
        repo_root = Path(args.repo) if args.repo else find_project_root()

    db_path = get_db_path(repo_root)
    store = GraphStore(db_path)

    try:
        if args.command == "build":
            pp = "none" if getattr(args, "skip_postprocess", False) else (
                "minimal" if getattr(args, "skip_flows", False) else "full"
            )
            # Load Sybase proc names from the registry (if a sybase-role repo is registered)
            _sybase_proc_names: set[str] | None = None
            try:
                from .cross_repo_link import _get_graph_db_path, get_sybase_proc_names
                from .registry import Registry
                _reg = Registry()
                _sybase_entries = _reg.find_by_role("sybase")
                if _sybase_entries:
                    _sdb = _get_graph_db_path(_sybase_entries[0]["path"])
                    if _sdb:
                        _sybase_proc_names = get_sybase_proc_names(_sdb)
                        if _sybase_proc_names:
                            logger.info(
                                "Loaded %d Sybase proc names for consumer scanning.",
                                len(_sybase_proc_names),
                            )
            except Exception:
                pass  # Non-fatal; consumer scanning disabled if registry unavailable
            from .tools.build import build_or_update_graph
            result = build_or_update_graph(
                full_rebuild=True, repo_root=str(repo_root), postprocess=pp,
                sybase_proc_names=_sybase_proc_names,
            )
            if getattr(args, "json_output", False):
                _json_output(result)
            else:
                parsed = result.get("files_parsed", 0)
                nodes = result.get("total_nodes", 0)
                edges = result.get("total_edges", 0)
                print(
                    f"Full build: {parsed} files, "
                    f"{nodes} nodes, {edges} edges"
                    f" (postprocess={pp})"
                )
                if result.get("errors"):
                    print(f"Errors: {len(result['errors'])}")

        elif args.command == "update":
            pp = "none" if getattr(args, "skip_postprocess", False) else (
                "minimal" if getattr(args, "skip_flows", False) else "full"
            )
            # Load Sybase proc names from the registry (if a sybase-role repo is registered)
            _sybase_proc_names_upd: set[str] | None = None
            try:
                from .cross_repo_link import _get_graph_db_path, get_sybase_proc_names
                from .registry import Registry
                _reg = Registry()
                _sybase_entries = _reg.find_by_role("sybase")
                if _sybase_entries:
                    _sdb = _get_graph_db_path(_sybase_entries[0]["path"])
                    if _sdb:
                        _sybase_proc_names_upd = get_sybase_proc_names(_sdb)
                        if _sybase_proc_names_upd:
                            logger.info(
                                "Loaded %d Sybase proc names for consumer scanning.",
                                len(_sybase_proc_names_upd),
                            )
            except Exception:
                pass  # Non-fatal; consumer scanning disabled if registry unavailable
            from .tools.build import build_or_update_graph
            result = build_or_update_graph(
                full_rebuild=False, repo_root=str(repo_root),
                base=args.base, postprocess=pp,
                sybase_proc_names=_sybase_proc_names_upd,
            )
            if getattr(args, "json_output", False):
                _json_output(result)
            else:
                updated = result.get("files_updated", 0)
                nodes = result.get("total_nodes", 0)
                edges = result.get("total_edges", 0)
                print(
                    f"Incremental: {updated} files updated, "
                    f"{nodes} nodes, {edges} edges"
                    f" (postprocess={pp})"
                )

        elif args.command == "status":
            if getattr(args, "json_output", False):
                from .tools.query import list_graph_stats
                result = list_graph_stats(repo_root=str(repo_root))
                _json_output(result)
            else:
                stats = store.get_stats()
                print(f"Nodes: {stats.total_nodes}")
                print(f"Edges: {stats.total_edges}")
                print(f"Files: {stats.files_count}")
                print(f"Languages: {', '.join(stats.languages)}")
                print(f"Last updated: {stats.last_updated or 'never'}")
                # Show branch info and warn if stale
                stored_branch = store.get_metadata("git_branch")
                stored_sha = store.get_metadata("git_head_sha")
                if stored_branch:
                    print(f"Built on branch: {stored_branch}")
                if stored_sha:
                    print(f"Built at commit: {stored_sha[:12]}")
                from .incremental import _git_branch_info
                current_branch, current_sha = _git_branch_info(repo_root)
                if stored_branch and current_branch and stored_branch != current_branch:
                    print(
                        f"WARNING: Graph was built on '{stored_branch}' "
                        f"but you are now on '{current_branch}'. "
                        f"Run 'code-review-graph build' to rebuild."
                    )

        elif args.command == "watch":
            watch(repo_root, store)

        elif args.command == "visualize":
            from .incremental import get_data_dir
            from .visualization import generate_html
            html_path = get_data_dir(repo_root) / "graph.html"
            vis_mode = getattr(args, "mode", "auto") or "auto"
            generate_html(store, html_path, mode=vis_mode)
            print(f"Visualization ({vis_mode}): {html_path}")
            if getattr(args, "serve", False):
                import functools
                import http.server

                serve_dir = html_path.parent
                port = 8765
                handler = functools.partial(
                    http.server.SimpleHTTPRequestHandler,
                    directory=str(serve_dir),
                )
                print(f"Serving at http://localhost:{port}/graph.html")
                print("Press Ctrl+C to stop.")
                with http.server.HTTPServer(("localhost", port), handler) as httpd:
                    try:
                        httpd.serve_forever()
                    except KeyboardInterrupt:
                        print("\nServer stopped.")
            else:
                print("Open in browser to explore your codebase graph.")

        elif args.command == "wiki":
            if getattr(args, "json_output", False):
                from .tools.docs import generate_wiki_func
                result = generate_wiki_func(
                    repo_root=str(repo_root), force=args.force,
                )
                _json_output(result)
            else:
                from .incremental import get_data_dir
                from .wiki import generate_wiki
                wiki_dir = get_data_dir(repo_root) / "wiki"
                result = generate_wiki(store, wiki_dir, force=args.force)
                total = (
                    result["pages_generated"] + result["pages_updated"]
                    + result["pages_unchanged"]
                )
                print(
                    f"Wiki: {result['pages_generated']} new, "
                    f"{result['pages_updated']} updated, "
                    f"{result['pages_unchanged']} unchanged "
                    f"({total} total pages)"
                )
                print(f"Output: {wiki_dir}")

        elif args.command == "detect-changes":
            if getattr(args, "json_output", False):
                from .tools.review import detect_changes_func
                result = detect_changes_func(
                    base=args.base, repo_root=str(repo_root),
                )
                _json_output(result)
            else:
                from .changes import analyze_changes
                from .incremental import get_changed_files, get_staged_and_unstaged

                base = args.base
                changed = get_changed_files(repo_root, base)
                if not changed:
                    changed = get_staged_and_unstaged(repo_root)

                if not changed:
                    print("No changes detected.")
                else:
                    result = analyze_changes(
                        store,
                        changed,
                        repo_root=str(repo_root),
                        base=base,
                    )
                    if args.brief:
                        print(result.get("summary", "No summary available."))
                    else:
                        print(json.dumps(result, indent=2, default=str))

    finally:
        store.close()
