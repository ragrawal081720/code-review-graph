"""MCP tool: get_sql_impact — cross-repo consumer callsite lookup for a Sybase proc."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..cross_repo_link import get_impact

logger = logging.getLogger(__name__)


def get_sql_impact(
    proc_name: str,
    registry_path: str | None = None,
    links_db: str | None = None,
) -> dict[str, Any]:
    """Return all consumer callsites for a Sybase proc across registered repos.

    Args:
        proc_name: Bare name (usp_GetUser) or schema-qualified (dbo.usp_GetUser).
        registry_path: Override path to registry.json
            (default: ~/.code-review-graph/registry.json).
        links_db: Override path to links.db (default: ~/.code-review-graph/links.db).

    Returns:
        dict with keys:
            status: "ok" | "not_found" | "error"
            proc_name: the queried name
            consumers: list of {source_repo, source_qualified, file_path, line, extra}
            total: count of consumers
            message: human-readable summary
            next_tool_suggestions: list of follow-up tool hints
    """
    try:
        results = get_impact(
            proc_name=proc_name,
            registry_path=Path(registry_path) if registry_path else None,
            links_db=Path(links_db) if links_db else None,
        )
        if not results:
            return {
                "status": "not_found",
                "proc_name": proc_name,
                "consumers": [],
                "total": 0,
                "message": (
                    f"No cross-repo consumers found for '{proc_name}'. "
                    "Run 'code-review-graph link-cross-repo' to populate links."
                ),
                "next_tool_suggestions": ["link-cross-repo CLI", "get_impact_radius"],
            }
        return {
            "status": "ok",
            "proc_name": proc_name,
            "consumers": results,
            "total": len(results),
            "message": f"Found {len(results)} consumer callsite(s) for '{proc_name}'.",
            "next_tool_suggestions": ["get_impact_radius", "query_graph"],
        }
    except Exception:
        logger.warning("get_sql_impact failed for '%s'", proc_name, exc_info=True)
        return {
            "status": "error",
            "proc_name": proc_name,
            "consumers": [],
            "total": 0,
            "message": "Cross-repo lookup failed. Check that links.db exists and is readable.",
            "next_tool_suggestions": [],
        }
