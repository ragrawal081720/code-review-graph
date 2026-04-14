"""Tests for CLI helpers."""

import argparse
import json
import logging
import sys
from importlib.metadata import PackageNotFoundError
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from code_review_graph import cli


def test_get_version_logs_and_falls_back_to_dev(monkeypatch, caplog):
    def _raise_package_not_found(_dist_name: str) -> str:
        raise PackageNotFoundError("code-review-graph")

    monkeypatch.setattr(cli, "pkg_version", _raise_package_not_found)

    with caplog.at_level(logging.DEBUG, logger="code_review_graph.cli"):
        version = cli._get_version()

    assert version == "dev"
    assert "Package metadata unavailable" in caplog.text


# ---------------------------------------------------------------------------
# _json_output helper
# ---------------------------------------------------------------------------


class TestJsonOutput:
    def test_prints_json(self, capsys):
        cli._json_output({"status": "ok", "data": 42})
        out = capsys.readouterr().out
        parsed = json.loads(out)
        assert parsed["status"] == "ok"
        assert parsed["data"] == 42

    def test_strips_hints_key(self, capsys):
        cli._json_output({"status": "ok", "_hints": "some hint"})
        out = capsys.readouterr().out
        parsed = json.loads(out)
        assert "_hints" not in parsed

    def test_pretty_flag_adds_indent(self, capsys):
        cli._json_output({"status": "ok"}, pretty=True)
        out = capsys.readouterr().out
        # Pretty-printed JSON has newlines
        assert "\n" in out

    def test_error_status_exits_1(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            cli._json_output({"status": "error", "message": "fail"})
        assert exc_info.value.code == 1

    def test_ok_status_does_not_exit(self, capsys):
        # Should not raise
        cli._json_output({"status": "ok"})


# ---------------------------------------------------------------------------
# _parse_changed_files helper
# ---------------------------------------------------------------------------


class TestParseChangedFiles:
    def test_none_when_not_set(self):
        args = argparse.Namespace(changed_files=None)
        assert cli._parse_changed_files(args) is None

    def test_empty_string_returns_none(self):
        args = argparse.Namespace(changed_files="")
        assert cli._parse_changed_files(args) is None

    def test_single_file(self):
        args = argparse.Namespace(changed_files="foo.py")
        assert cli._parse_changed_files(args) == ["foo.py"]

    def test_multiple_files(self):
        args = argparse.Namespace(changed_files="a.py,b.py, c.py")
        assert cli._parse_changed_files(args) == ["a.py", "b.py", "c.py"]

    def test_strips_whitespace(self):
        args = argparse.Namespace(changed_files=" a.py , b.py ")
        result = cli._parse_changed_files(args)
        assert result == ["a.py", "b.py"]

    def test_missing_attribute(self):
        args = argparse.Namespace()
        assert cli._parse_changed_files(args) is None


# ---------------------------------------------------------------------------
# Argument parsing for new subcommands
# ---------------------------------------------------------------------------


def _parse(argv: list[str]) -> argparse.Namespace:
    """Parse args using the real argparse setup in main()."""
    import argparse as _ap

    # We need to call the parser setup. The cleanest way is to drive main()
    # up to parse_args, but we can do it by building the parser via a private
    # shim. Instead, just call the real entry: patch sys.argv and rely on the
    # fact that ap.parse_args() is called at the top of main().
    # Actually the easiest approach is to just call ap.parse_known_args() —
    # let's build a minimal parser mirror for the specific commands we test.
    # For full coverage, we actually invoke main() with sys.exit caught.
    #
    # The simplest approach: since all dispatch returns before reaching the
    # store-dependent code, we can mock the tool functions and call main().
    raise NotImplementedError("Use _invoke instead")


def _invoke(argv: list[str], mock_func: str, return_value: dict) -> dict:
    """Invoke main() with mocked tool function, capturing JSON stdout."""
    with patch(mock_func, return_value=return_value) as _m:
        with patch("sys.argv", ["code-review-graph"] + argv):
            out = StringIO()
            with patch("sys.stdout", out):
                try:
                    cli.main()
                except SystemExit as e:
                    if e.code not in (0, None):
                        raise
    return json.loads(out.getvalue())


class TestContextSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["context", "--task", "test task"],
            "code_review_graph.tools.context.get_minimal_context",
            {"status": "ok", "summary": "test"},
        )
        assert result["status"] == "ok"

    def test_with_changed_files(self):
        with patch(
            "code_review_graph.tools.context.get_minimal_context",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "context", "--changed-files", "a.py,b.py"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
            args_called = m.call_args
            assert args_called.kwargs.get("changed_files") == ["a.py", "b.py"]


class TestImpactSubcommand:
    def test_basic(self):
        result = _invoke(
            ["impact"],
            "code_review_graph.tools.query.get_impact_radius",
            {"status": "ok", "changed_nodes": []},
        )
        assert result["status"] == "ok"

    def test_max_depth_passed(self):
        with patch(
            "code_review_graph.tools.query.get_impact_radius",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "impact", "--max-depth", "5"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
            assert m.call_args.kwargs["max_depth"] == 5


class TestQuerySubcommand:
    def test_callers_of(self):
        result = _invoke(
            ["query", "callers_of", "some_func"],
            "code_review_graph.tools.query.query_graph",
            {"status": "ok", "nodes": []},
        )
        assert result["status"] == "ok"

    def test_pattern_passed(self):
        with patch(
            "code_review_graph.tools.query.query_graph",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "query", "tests_for", "my_func"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
            assert m.call_args.kwargs["pattern"] == "tests_for"
            assert m.call_args.kwargs["target"] == "my_func"


class TestSearchSubcommand:
    def test_basic(self):
        result = _invoke(
            ["search", "authenticate"],
            "code_review_graph.tools.query.semantic_search_nodes",
            {"status": "ok", "nodes": []},
        )
        assert result["status"] == "ok"

    def test_kind_filter(self):
        with patch(
            "code_review_graph.tools.query.semantic_search_nodes",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "search", "auth", "--kind", "Function"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
            assert m.call_args.kwargs["kind"] == "Function"


class TestStatsSubcommand:
    def test_basic(self):
        result = _invoke(
            ["stats"],
            "code_review_graph.tools.query.list_graph_stats",
            {"status": "ok", "total_nodes": 100},
        )
        assert result["total_nodes"] == 100


class TestFlowsSubcommand:
    def test_list(self):
        result = _invoke(
            ["flows", "list"],
            "code_review_graph.tools.flows_tools.list_flows",
            {"status": "ok", "flows": []},
        )
        assert result["status"] == "ok"

    def test_affected(self):
        result = _invoke(
            ["flows", "affected"],
            "code_review_graph.tools.review.get_affected_flows_func",
            {"status": "ok", "flows": []},
        )
        assert result["status"] == "ok"

    def test_missing_subcommand_exits(self):
        with patch("sys.argv", ["crg", "flows"]):
            out = StringIO()
            with patch("sys.stdout", out):
                with pytest.raises(SystemExit) as exc_info:
                    cli.main()
        assert exc_info.value.code == 1


class TestCommunitiesSubcommand:
    def test_list(self):
        result = _invoke(
            ["communities", "list"],
            "code_review_graph.tools.community_tools.list_communities_func",
            {"status": "ok", "communities": []},
        )
        assert result["status"] == "ok"

    def test_overview(self):
        result = _invoke(
            ["communities", "overview"],
            "code_review_graph.tools.community_tools.get_architecture_overview_func",
            {"status": "ok", "communities": []},
        )
        assert result["status"] == "ok"

    def test_missing_subcommand_exits(self):
        with patch("sys.argv", ["crg", "communities"]):
            out = StringIO()
            with patch("sys.stdout", out):
                with pytest.raises(SystemExit) as exc_info:
                    cli.main()
        assert exc_info.value.code == 1


class TestRefactorSubcommand:
    def test_suggest(self):
        result = _invoke(
            ["refactor", "suggest"],
            "code_review_graph.tools.refactor_tools.refactor_func",
            {"status": "ok", "suggestions": []},
        )
        assert result["status"] == "ok"

    def test_dead_code(self):
        result = _invoke(
            ["refactor", "dead-code"],
            "code_review_graph.tools.refactor_tools.refactor_func",
            {"status": "ok", "dead_code": []},
        )
        assert result["status"] == "ok"

    def test_missing_subcommand_exits(self):
        with patch("sys.argv", ["crg", "refactor"]):
            out = StringIO()
            with patch("sys.stdout", out):
                with pytest.raises(SystemExit) as exc_info:
                    cli.main()
        assert exc_info.value.code == 1


class TestReviewContextSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["review-context"],
            "code_review_graph.tools.review.get_review_context",
            {"status": "ok", "context": []},
        )
        assert result["status"] == "ok"

    def test_max_depth_passed(self):
        with patch(
            "code_review_graph.tools.review.get_review_context",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "review-context", "--max-depth", "3"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
        assert m.call_args.kwargs["max_depth"] == 3


class TestLargeFunctionsSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["large-functions"],
            "code_review_graph.tools.query.find_large_functions",
            {"status": "ok", "functions": []},
        )
        assert result["status"] == "ok"

    def test_min_lines_passed(self):
        with patch(
            "code_review_graph.tools.query.find_large_functions",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "large-functions", "--min-lines", "50"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
        assert m.call_args.kwargs["min_lines"] == 50


class TestEmbedSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["embed"],
            "code_review_graph.tools.docs.embed_graph",
            {"status": "ok", "embedded": 10},
        )
        assert result["status"] == "ok"


class TestDocsSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["docs", "introduction"],
            "code_review_graph.tools.docs.get_docs_section",
            {"status": "ok", "content": "intro text"},
        )
        assert result["status"] == "ok"

    def test_section_passed(self):
        with patch(
            "code_review_graph.tools.docs.get_docs_section",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "docs", "architecture"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
        assert m.call_args.kwargs["section_name"] == "architecture"


class TestWikiPageSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["wiki-page", "AuthModule"],
            "code_review_graph.tools.docs.get_wiki_page_func",
            {"status": "ok", "page": "content"},
        )
        assert result["status"] == "ok"

    def test_community_name_passed(self):
        with patch(
            "code_review_graph.tools.docs.get_wiki_page_func",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "wiki-page", "CoreModule"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
        assert m.call_args.kwargs["community_name"] == "CoreModule"


class TestCrossRepoSearchSubcommand:
    def test_basic_invocation(self):
        result = _invoke(
            ["cross-repo-search", "authenticate"],
            "code_review_graph.tools.registry_tools.cross_repo_search_func",
            {"status": "ok", "results": []},
        )
        assert result["status"] == "ok"

    def test_kind_filter_passed(self):
        with patch(
            "code_review_graph.tools.registry_tools.cross_repo_search_func",
            return_value={"status": "ok"},
        ) as m:
            with patch("sys.argv", ["crg", "cross-repo-search", "auth", "--kind", "Function"]):
                out = StringIO()
                with patch("sys.stdout", out):
                    cli.main()
        assert m.call_args.kwargs["kind"] == "Function"


# ---------------------------------------------------------------------------
# --json flag on existing subcommands
# ---------------------------------------------------------------------------


class TestJsonFlagOnExistingCommands:
    def test_status_json(self):
        result = _invoke(
            ["status", "--json"],
            "code_review_graph.tools.query.list_graph_stats",
            {"status": "ok", "total_nodes": 50},
        )
        assert result["total_nodes"] == 50

    def test_detect_changes_json(self):
        result = _invoke(
            ["detect-changes", "--json"],
            "code_review_graph.tools.review.detect_changes_func",
            {"status": "ok", "risk": "low"},
        )
        assert result["risk"] == "low"


# ---------------------------------------------------------------------------
# --no-mcp install mode
# ---------------------------------------------------------------------------


class TestNoMcpInstall:
    def test_no_mcp_generates_cli_skills(self, tmp_path):
        from code_review_graph.skills import generate_cli_skills
        skills_dir = generate_cli_skills(tmp_path)
        files = sorted(f.name for f in skills_dir.iterdir())
        assert "explore-codebase-cli.md" in files
        assert "review-changes-cli.md" in files
        assert "debug-issue-cli.md" in files
        assert "refactor-safely-cli.md" in files

    def test_cli_skill_files_have_frontmatter(self, tmp_path):
        from code_review_graph.skills import generate_cli_skills
        skills_dir = generate_cli_skills(tmp_path)
        for path in skills_dir.iterdir():
            content = path.read_text()
            assert content.startswith("---\n")
            assert "name:" in content
            assert "description:" in content

    def test_cli_skill_content_references_cli_commands(self, tmp_path):
        from code_review_graph.skills import generate_cli_skills
        skills_dir = generate_cli_skills(tmp_path)
        for path in skills_dir.iterdir():
            content = path.read_text()
            assert "code-review-graph" in content

    def test_inject_claude_md_cli_creates_file(self, tmp_path):
        from code_review_graph.skills import inject_claude_md_cli
        inject_claude_md_cli(tmp_path)
        claude_md = tmp_path / "CLAUDE.md"
        assert claude_md.exists()
        content = claude_md.read_text()
        assert "code-review-graph" in content
        assert "CLI" in content or "cli" in content.lower()

    def test_inject_claude_md_cli_is_idempotent(self, tmp_path):
        from code_review_graph.skills import inject_claude_md_cli
        inject_claude_md_cli(tmp_path)
        inject_claude_md_cli(tmp_path)
        claude_md = tmp_path / "CLAUDE.md"
        content = claude_md.read_text()
        # Marker should appear only once
        from code_review_graph.skills import _CLAUDE_MD_CLI_SECTION_MARKER
        assert content.count(_CLAUDE_MD_CLI_SECTION_MARKER) == 1

    def test_no_mcp_install_skips_mcp_config(self, tmp_path):
        """--no-mcp should not create .mcp.json."""
        from unittest.mock import patch as _patch
        import argparse as _ap
        args = _ap.Namespace(
            repo=str(tmp_path),
            dry_run=False,
            no_mcp=True,
            yes=True,
            no_instructions=False,
            no_skills=False,
        )
        with _patch("code_review_graph.cli._confirm_yes_no", return_value=True):
            cli._handle_init(args)
        # No MCP config should be created
        assert not (tmp_path / ".mcp.json").exists()
        # CLI skills should be created
        skills_dir = tmp_path / ".claude" / "skills"
        assert skills_dir.is_dir()

    def test_no_mcp_dry_run_modifies_nothing(self, tmp_path):
        import argparse as _ap
        args = _ap.Namespace(
            repo=str(tmp_path),
            dry_run=True,
            no_mcp=True,
            yes=True,
            no_instructions=False,
            no_skills=False,
        )
        cli._handle_init(args)
        # Nothing should have been created
        assert not (tmp_path / ".mcp.json").exists()
        assert not (tmp_path / ".claude").exists()
        assert not (tmp_path / "CLAUDE.md").exists()
