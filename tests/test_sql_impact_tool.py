"""Unit tests for the get_sql_impact MCP tool."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from code_review_graph.tools.sql_impact import get_sql_impact

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SAMPLE_CONSUMERS = [
    {
        "source_repo": "java-app",
        "source_qualified": "java-app::/app/src/UserService.java::getUserById",
        "file_path": "/app/src/UserService.java",
        "line": 42,
    },
    {
        "source_repo": "dotnet-app",
        "source_qualified": "dotnet-app::/app/UserRepo.cs::FetchUser",
        "file_path": "/app/UserRepo.cs",
        "line": 17,
    },
]

_TARGET = "code_review_graph.tools.sql_impact.get_impact"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_get_sql_impact_ok():
    """When get_impact returns results, status should be 'ok'."""
    with patch(_TARGET, return_value=_SAMPLE_CONSUMERS) as mock_get:
        result = get_sql_impact("usp_GetUser")

    mock_get.assert_called_once_with(proc_name="usp_GetUser", registry_path=None, links_db=None)

    assert result["status"] == "ok"
    assert result["proc_name"] == "usp_GetUser"
    assert result["consumers"] == _SAMPLE_CONSUMERS
    assert result["total"] == 2
    assert "usp_GetUser" in result["message"]
    assert isinstance(result["next_tool_suggestions"], list)
    assert len(result["next_tool_suggestions"]) > 0


def test_get_sql_impact_not_found():
    """When get_impact returns an empty list, status should be 'not_found'."""
    with patch(_TARGET, return_value=[]) as mock_get:
        result = get_sql_impact("usp_Missing")

    mock_get.assert_called_once_with(proc_name="usp_Missing", registry_path=None, links_db=None)

    assert result["status"] == "not_found"
    assert result["proc_name"] == "usp_Missing"
    assert result["consumers"] == []
    assert result["total"] == 0
    assert "usp_Missing" in result["message"]
    assert isinstance(result["next_tool_suggestions"], list)


def test_get_sql_impact_error():
    """When get_impact raises an exception, status should be 'error'."""

    def raise_error(*args, **kwargs):
        raise RuntimeError("links.db is corrupted")

    with patch(_TARGET, side_effect=raise_error) as mock_get:
        result = get_sql_impact("usp_Broken")

    mock_get.assert_called_once()

    assert result["status"] == "error"
    assert result["proc_name"] == "usp_Broken"
    assert result["consumers"] == []
    assert result["total"] == 0
    assert result["message"] == "Cross-repo lookup failed. Check that links.db exists and is readable."
    assert result["next_tool_suggestions"] == []


def test_get_sql_impact_passes_optional_paths():
    """registry_path and links_db strings are converted to Path objects and forwarded."""
    from pathlib import Path

    with patch(_TARGET, return_value=[]) as mock_get:
        get_sql_impact(
            "usp_GetUser",
            registry_path="/tmp/registry.json",
            links_db="/tmp/links.db",
        )

    call_kwargs = mock_get.call_args.kwargs
    assert call_kwargs["registry_path"] == Path("/tmp/registry.json")
    assert call_kwargs["links_db"] == Path("/tmp/links.db")


def test_get_sql_impact_schema_qualified():
    """Schema-qualified proc name (dbo.usp_GetUser) is forwarded as-is to get_impact."""
    with patch(_TARGET, return_value=_SAMPLE_CONSUMERS) as mock_get:
        result = get_sql_impact("dbo.usp_GetUser")

    mock_get.assert_called_once_with(
        proc_name="dbo.usp_GetUser", registry_path=None, links_db=None
    )
    assert result["status"] == "ok"
    assert result["proc_name"] == "dbo.usp_GetUser"
