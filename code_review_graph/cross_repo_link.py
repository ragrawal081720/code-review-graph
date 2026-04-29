"""Cross-repo linker for Sybase SQL references.

Reads per-repo graph.db files for all registered repos, resolves pending
``INVOKES_SQL`` edges (stored by the consumer scanner) against the Sybase
repo's ``canonical_name`` set, and writes resolved edges to
``~/.code-review-graph/links.db``.

Usage::

    from code_review_graph.cross_repo_link import CrossRepoLinker
    linker = CrossRepoLinker()
    report = linker.run()
    print(report)

Or via CLI::

    code-review-graph link-cross-repo

The linker is idempotent: re-running replaces existing edges for each
``source_repo`` atomically.
"""

from __future__ import annotations

import logging
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Canonical location of the cross-repo link database
_LINKS_DIR = Path.home() / ".code-review-graph"
_LINKS_DB = _LINKS_DIR / "links.db"
_UNRESOLVED_LOG = _LINKS_DIR / "unresolved_refs.log"

# Words that commonly appear as proc names but are generic English words.
# Hits on these are flagged as suspicious in the unresolved report.
_COMMON_WORDS: frozenset[str] = frozenset({
    "status", "login", "logout", "get", "set", "update", "delete", "insert",
    "select", "create", "drop", "open", "close", "read", "write", "new",
    "save", "load", "run", "start", "stop", "check", "list", "count",
})

_LINKS_SCHEMA = """
CREATE TABLE IF NOT EXISTS cross_repo_edges (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    source_repo TEXT NOT NULL,
    source_qualified TEXT NOT NULL,
    target_repo TEXT NOT NULL,
    target_canonical TEXT NOT NULL,
    file_path TEXT,
    line INTEGER,
    extra TEXT DEFAULT '{}',
    updated_at REAL NOT NULL,
    UNIQUE(source_repo, source_qualified, target_canonical, file_path, line)
);

CREATE INDEX IF NOT EXISTS ix_cre_source ON cross_repo_edges(source_repo);
CREATE INDEX IF NOT EXISTS ix_cre_target ON cross_repo_edges(target_canonical);
"""


@dataclass
class LinkReport:
    """Summary of a link-cross-repo run."""

    resolved: int = 0
    unresolved: int = 0
    suspicious: list[str] = field(default_factory=list)
    unresolved_refs: list[dict] = field(default_factory=list)

    def __str__(self) -> str:
        lines = [
            "cross-repo linking complete:",
            f"  resolved   : {self.resolved}",
            f"  unresolved : {self.unresolved}",
        ]
        if self.suspicious:
            lines.append(
                f"  suspicious : {len(self.suspicious)} "
                f"(common-word hits — see {_UNRESOLVED_LOG})"
            )
        return "\n".join(lines)


def _open_links_db() -> sqlite3.Connection:
    """Open (creating if necessary) the cross-repo links database."""
    _LINKS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_LINKS_DB), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.executescript(_LINKS_SCHEMA)
    return conn


def _get_graph_db_path(repo_path: str) -> Optional[Path]:
    """Return the graph.db path for a repo, or None if it doesn't exist."""
    db = Path(repo_path) / ".code-review-graph" / "graph.db"
    return db if db.exists() else None


def _load_canonical_procs(
    sybase_db_path: Path,
    sybase_repo_path: str,
) -> dict[str, dict]:
    """Build a mapping of canonical_name → node info from the Sybase repo.

    Returns a dict keyed by canonical name (e.g. ``"sybase::dbo.usp_GetUser"``)
    with values containing qualified_name, kind, file_path, and line_start.
    """
    conn = sqlite3.connect(str(sybase_db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT canonical_name, qualified_name, kind, file_path, line_start
            FROM nodes
            WHERE canonical_name IS NOT NULL
              AND kind IN ('StoredProc', 'SqlFunction')
            """
        ).fetchall()
    except sqlite3.OperationalError:
        # canonical_name column might not exist on very old databases
        logger.warning(
            "Sybase graph.db at %s is missing canonical_name column — "
            "run 'code-review-graph build' to rebuild.",
            sybase_db_path,
        )
        rows = []
    finally:
        conn.close()

    result: dict[str, dict] = {}
    for row in rows:
        canon = row["canonical_name"]
        if canon:
            result[canon] = {
                "qualified_name": row["qualified_name"],
                "kind": row["kind"],
                "file_path": row["file_path"],
                "line_start": row["line_start"],
                "repo_path": sybase_repo_path,
            }
    return result


def get_sybase_proc_names(sybase_db_path: Path) -> set[str]:
    """Return all StoredProc/SqlFunction names from a Sybase graph.db.

    Returns both schema-qualified forms ('dbo.usp_foo') and bare forms ('usp_foo')
    so the consumer scanner can match either variant in string literals.
    """
    canonical_procs = _load_canonical_procs(sybase_db_path, "")
    names: set[str] = set()
    for canon in canonical_procs:
        # canon = "sybase::dbo.usp_getuser"
        bare_part = canon[len("sybase::"):]   # "dbo.usp_getuser"
        names.add(bare_part)
        if "." in bare_part:
            names.add(bare_part.split(".", 1)[1])  # "usp_getuser"
    return names


def _load_invokes_sql_edges(consumer_db_path: Path) -> list[dict]:
    """Load all pending INVOKES_SQL edges from a consumer repo's graph.db."""
    conn = sqlite3.connect(str(consumer_db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT source_qualified, target_qualified, file_path, line, extra
            FROM edges
            WHERE kind = 'INVOKES_SQL'
            """
        ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()

    return [
        {
            "source": row["source_qualified"],
            "target": row["target_qualified"],
            "file_path": row["file_path"],
            "line": row["line"],
            "extra": row["extra"],
        }
        for row in rows
    ]


class CrossRepoLinker:
    """Resolve consumer INVOKES_SQL edges against the Sybase canonical proc set.

    Reads the global registry, locates the single ``role=sybase`` repo and all
    ``role=consumer`` repos, and writes resolved cross-repo edges to
    ``~/.code-review-graph/links.db``.
    """

    def __init__(self, registry_path: Optional[Path] = None) -> None:
        from .registry import Registry  # lazy to avoid circular imports
        self._registry = Registry(path=registry_path)

    def run(self) -> LinkReport:
        """Execute the linking pass and return a summary report.

        Raises:
            ValueError: If there is no ``role=sybase`` repo registered.
        """
        sybase_entries = self._registry.find_by_role("sybase")
        if not sybase_entries:
            raise ValueError(
                "No repository registered with role=sybase. "
                "Run: code-review-graph register <path> --role sybase"
            )
        if len(sybase_entries) > 1:
            _multi_sybase_msg = (
                f"Warning: multiple role=sybase repos found ({len(sybase_entries)}); "
                f"using first: {sybase_entries[0]['path']}"
            )
            logger.warning(
                "Multiple role=sybase repos found (%d); using the first: %s",
                len(sybase_entries),
                sybase_entries[0]["path"],
            )
            print(_multi_sybase_msg, file=sys.stderr)
        sybase_entry = sybase_entries[0]
        sybase_repo_path = sybase_entry["path"]

        consumer_entries = self._registry.find_by_role("consumer")
        if not consumer_entries:
            logger.info("No consumer repos registered; nothing to link.")
            return LinkReport()

        sybase_db = _get_graph_db_path(sybase_repo_path)
        if sybase_db is None:
            raise ValueError(
                f"Sybase repo has no graph.db at "
                f"{sybase_repo_path}/.code-review-graph/graph.db — "
                f"run 'code-review-graph build' first."
            )

        canonical_procs = _load_canonical_procs(sybase_db, sybase_repo_path)
        if not canonical_procs:
            logger.warning("Sybase repo has no StoredProc/SqlFunction nodes with canonical_name.")

        links_conn = _open_links_db()
        report = LinkReport()

        for consumer_entry in consumer_entries:
            consumer_repo_path = consumer_entry["path"]
            consumer_db = _get_graph_db_path(consumer_repo_path)
            if consumer_db is None:
                logger.warning(
                    "Consumer repo %s has no graph.db — skipping.", consumer_repo_path
                )
                continue

            invokes_edges = _load_invokes_sql_edges(consumer_db)
            if not invokes_edges:
                logger.info("Consumer repo %s has no INVOKES_SQL edges.", consumer_repo_path)
                continue

            self._link_consumer(
                links_conn,
                consumer_repo_path,
                sybase_repo_path,
                invokes_edges,
                canonical_procs,
                report,
            )

        # Write unresolved log
        if report.unresolved_refs:
            _LINKS_DIR.mkdir(parents=True, exist_ok=True)
            with _UNRESOLVED_LOG.open("w", encoding="utf-8") as fh:
                for ref in report.unresolved_refs:
                    fh.write(
                        f"{ref['source_repo']}\t"
                        f"{ref['source']}\t"
                        f"{ref['target']}\t"
                        f"{ref.get('file_path', '')}\t"
                        f"{ref.get('line', 0)}\n"
                    )
            logger.info("Unresolved refs written to %s", _UNRESOLVED_LOG)

        links_conn.close()
        return report

    def _link_consumer(
        self,
        links_conn: sqlite3.Connection,
        consumer_repo: str,
        sybase_repo: str,
        edges: list[dict],
        canonical_procs: dict[str, dict],
        report: LinkReport,
    ) -> None:
        """Resolve edges for one consumer repo and write to links.db atomically."""
        now = time.time()
        resolved_rows: list[tuple] = []
        unresolved: list[dict] = []
        canonical_procs_lower = {k.lower(): v for k, v in canonical_procs.items()}

        for edge in edges:
            target_canon = edge["target"]
            if target_canon.lower() in canonical_procs_lower:
                report.resolved += 1
                extra = edge.get("extra") or "{}"
                resolved_rows.append((
                    "INVOKES_SQL",
                    consumer_repo,
                    edge["source"],
                    sybase_repo,
                    target_canon,
                    edge.get("file_path", ""),
                    edge.get("line", 0),
                    extra,
                    now,
                ))
            else:
                report.unresolved += 1
                bare = target_canon.split(".")[-1] if "." in target_canon else target_canon
                ref_dict = {
                    "source_repo": consumer_repo,
                    "source": edge["source"],
                    "target": target_canon,
                    "file_path": edge.get("file_path", ""),
                    "line": edge.get("line", 0),
                }
                if bare.lower() in _COMMON_WORDS:
                    report.suspicious.append(target_canon)
                    ref_dict["suspicious"] = True
                unresolved.append(ref_dict)

        report.unresolved_refs.extend(unresolved)

        if not resolved_rows:
            return

        # Atomically replace all rows for this source_repo
        try:
            links_conn.execute("BEGIN")
            links_conn.execute(
                "DELETE FROM cross_repo_edges WHERE source_repo = ?",
                (consumer_repo,),
            )
            links_conn.executemany(
                """
                INSERT OR REPLACE INTO cross_repo_edges
                    (kind, source_repo, source_qualified, target_repo,
                     target_canonical, file_path, line, extra, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                resolved_rows,
            )
            links_conn.execute("COMMIT")
            logger.info(
                "Linked %d edges for consumer repo %s",
                len(resolved_rows), consumer_repo,
            )
        except sqlite3.Error:
            links_conn.execute("ROLLBACK")
            logger.error(
                "Failed to write cross-repo edges for %s", consumer_repo, exc_info=True
            )
            raise


def get_impact(
    proc_name: str,
    registry_path: Optional[Path] = None,
    links_db: Optional[Path] = None,
) -> list[dict]:
    """Query links.db for all consumers of a Sybase proc.

    Args:
        proc_name: Bare name or schema-qualified name (e.g. ``"usp_GetUser"``
            or ``"dbo.usp_GetUser"``).
        registry_path: Optional override for the registry JSON path.
        links_db: Optional override for the links database path.

    Returns:
        List of dicts with keys: source_repo, source_qualified, file_path, line.
    """
    db_path = links_db or _LINKS_DB
    if not db_path.exists():
        return []

    # Build canonical target patterns to match
    # Strip "sybase::" prefix if caller passes a canonical name
    name = proc_name.removeprefix("sybase::")
    if "." in name:
        schema, bare = name.split(".", 1)
        patterns = [f"sybase::{schema.lower()}.{bare.lower()}"]
    else:
        # Accept any schema
        patterns = [f"sybase::%.{name.lower()}"]

    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        rows: list[sqlite3.Row] = []
        for pat in patterns:
            if "%" in pat:
                rows.extend(conn.execute(
                    """
                    SELECT source_repo, source_qualified, target_canonical,
                           file_path, line, extra
                    FROM cross_repo_edges
                    WHERE lower(target_canonical) LIKE lower(?)
                    """,
                    (pat,),
                ).fetchall())
            else:
                rows.extend(conn.execute(
                    """
                    SELECT source_repo, source_qualified, target_canonical,
                           file_path, line, extra
                    FROM cross_repo_edges
                    WHERE lower(target_canonical) = lower(?)
                    """,
                    (pat,),
                ).fetchall())
        return [dict(r) for r in rows]
    finally:
        conn.close()
