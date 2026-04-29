"""Integration tests for code_review_graph.cross_repo_link.

Creates two temporary repo structures:
- A Sybase repo (role=sybase) with a built graph containing StoredProc nodes.
- A consumer repo (role=consumer) with INVOKES_SQL edges from string-literal scan.

Then runs the linker and asserts cross-repo edges appear in links.db, with
correct idempotency behavior on a second run.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from code_review_graph.cross_repo_link import CrossRepoLinker, LinkReport, get_impact
from code_review_graph.registry import Registry


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_graph_db(db_path: Path) -> sqlite3.Connection:
    """Create a minimal graph.db with the nodes/edges tables."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            qualified_name TEXT NOT NULL UNIQUE,
            file_path TEXT NOT NULL,
            line_start INTEGER,
            line_end INTEGER,
            language TEXT,
            parent_name TEXT,
            params TEXT,
            return_type TEXT,
            modifiers TEXT,
            is_test INTEGER DEFAULT 0,
            file_hash TEXT,
            extra TEXT DEFAULT '{}',
            canonical_name TEXT,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS edges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            source_qualified TEXT NOT NULL,
            target_qualified TEXT NOT NULL,
            file_path TEXT NOT NULL,
            line INTEGER DEFAULT 0,
            extra TEXT DEFAULT '{}',
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
    """)
    conn.commit()
    return conn


def _insert_proc(conn: sqlite3.Connection, name: str, canonical: str, file_path: str) -> None:
    """Insert a StoredProc node into the graph."""
    conn.execute(
        """
        INSERT INTO nodes
          (kind, name, qualified_name, file_path, line_start, line_end,
           language, canonical_name, updated_at)
        VALUES (?, ?, ?, ?, 1, 10, 'sybase', ?, ?)
        """,
        ("StoredProc", name, f"{file_path}::{name}", file_path, canonical, time.time()),
    )
    conn.commit()


def _insert_invokes_sql(
    conn: sqlite3.Connection,
    source_qualified: str,
    target_canonical: str,
    file_path: str,
    line: int = 1,
) -> None:
    """Insert a pending INVOKES_SQL edge into a consumer graph."""
    conn.execute(
        """
        INSERT INTO edges
          (kind, source_qualified, target_qualified, file_path, line, updated_at)
        VALUES ('INVOKES_SQL', ?, ?, ?, ?, ?)
        """,
        (source_qualified, target_canonical, file_path, line, time.time()),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def sybase_repo(tmp_path: Path) -> Path:
    """Create a temporary Sybase repo directory with a populated graph.db."""
    repo = tmp_path / "sybase_repo"
    (repo / ".git").mkdir(parents=True)
    db_path = repo / ".code-review-graph" / "graph.db"
    conn = _make_graph_db(db_path)
    file_path = str(repo / "procs" / "users.sql")
    _insert_proc(conn, "dbo.usp_getuser", "sybase::dbo.usp_getuser", file_path)
    _insert_proc(conn, "dbo.usp_createorder", "sybase::dbo.usp_createorder", file_path)
    conn.close()
    return repo


@pytest.fixture()
def consumer_repo(tmp_path: Path) -> Path:
    """Create a temporary consumer repo with two INVOKES_SQL edges."""
    repo = tmp_path / "consumer_repo"
    (repo / ".git").mkdir(parents=True)
    db_path = repo / ".code-review-graph" / "graph.db"
    conn = _make_graph_db(db_path)
    java_file = str(repo / "src" / "OrderService.java")
    _insert_invokes_sql(
        conn,
        source_qualified=f"{java_file}::OrderService.getUser",
        target_canonical="sybase::dbo.usp_getuser",
        file_path=java_file,
        line=11,
    )
    _insert_invokes_sql(
        conn,
        source_qualified=f"{java_file}::OrderService.createOrder",
        target_canonical="sybase::dbo.usp_createorder",
        file_path=java_file,
        line=18,
    )
    # An unresolvable edge (proc doesn't exist in Sybase repo)
    _insert_invokes_sql(
        conn,
        source_qualified=f"{java_file}::OrderService.mystery",
        target_canonical="sybase::dbo.usp_nonexistent",
        file_path=java_file,
        line=99,
    )
    conn.close()
    return repo


@pytest.fixture()
def registry_path(tmp_path: Path) -> Path:
    return tmp_path / "registry.json"


@pytest.fixture()
def links_db_path(tmp_path: Path) -> Path:
    return tmp_path / "links.db"


# ---------------------------------------------------------------------------
# Patch CrossRepoLinker to use tmp links.db
# ---------------------------------------------------------------------------

class _PatchedLinker(CrossRepoLinker):
    """CrossRepoLinker that writes to a temp links.db instead of ~/.code-review-graph."""

    def __init__(self, registry_path: Path, links_db: Path) -> None:
        super().__init__(registry_path=registry_path)
        self._links_db = links_db

    def run(self) -> LinkReport:
        # Temporarily monkey-patch the module-level path
        import code_review_graph.cross_repo_link as _m
        original = _m._LINKS_DB
        _m._LINKS_DB = self._links_db
        try:
            return super().run()
        finally:
            _m._LINKS_DB = original


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestCrossRepoLinker:
    def test_resolved_edges_written_to_links_db(
        self,
        sybase_repo: Path,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """Two proc references resolve → two rows in links.db."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        report = linker.run()

        assert report.resolved == 2
        assert report.unresolved == 1  # usp_nonexistent

        # Verify rows in links.db
        conn = sqlite3.connect(str(links_db_path))
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM cross_repo_edges").fetchall()
        conn.close()

        assert len(rows) == 2
        targets = {r["target_canonical"] for r in rows}
        assert "sybase::dbo.usp_getuser" in targets
        assert "sybase::dbo.usp_createorder" in targets

    def test_idempotent_on_second_run(
        self,
        sybase_repo: Path,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """Running the linker twice must not produce duplicate rows."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        linker.run()
        linker.run()  # second run

        conn = sqlite3.connect(str(links_db_path))
        count = conn.execute("SELECT count(*) FROM cross_repo_edges").fetchone()[0]
        conn.close()

        # Still exactly 2 rows (the two resolved procs)
        assert count == 2

    def test_no_sybase_repo_raises(
        self,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """Linker raises ValueError when no role=sybase repo is registered."""
        reg = Registry(path=registry_path)
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        with pytest.raises(ValueError, match="No repository registered with role=sybase"):
            linker.run()

    def test_no_consumer_repos_returns_empty_report(
        self,
        sybase_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """When only the Sybase repo is registered, linker returns empty report."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")

        linker = _PatchedLinker(registry_path, links_db_path)
        report = linker.run()

        assert report.resolved == 0
        assert report.unresolved == 0


class TestGetImpact:
    def test_bare_name_lookup(
        self,
        sybase_repo: Path,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """get_impact with bare proc name returns matching rows."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        linker.run()

        hits = get_impact("usp_getuser", links_db=links_db_path)
        assert len(hits) == 1
        assert hits[0]["target_canonical"] == "sybase::dbo.usp_getuser"

    def test_schema_qualified_lookup(
        self,
        sybase_repo: Path,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """get_impact with schema-qualified name returns matching rows."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        linker.run()

        hits = get_impact("dbo.usp_createorder", links_db=links_db_path)
        assert len(hits) == 1
        assert hits[0]["target_canonical"] == "sybase::dbo.usp_createorder"

    def test_unknown_proc_returns_empty(self, links_db_path: Path) -> None:
        """get_impact for an unregistered proc returns []."""
        hits = get_impact("usp_doesnotexist", links_db=links_db_path)
        assert hits == []

    def test_missing_links_db_returns_empty(self, tmp_path: Path) -> None:
        """get_impact with non-existent links.db returns [] gracefully."""
        hits = get_impact("usp_anything", links_db=tmp_path / "no_such.db")
        assert hits == []


# ---------------------------------------------------------------------------
# Registry role tests
# ---------------------------------------------------------------------------

class TestRegistryRole:
    def test_register_with_role_sybase(self, tmp_path: Path) -> None:
        repo = tmp_path / "my_sybase_repo"
        (repo / ".git").mkdir(parents=True)
        reg = Registry(path=tmp_path / "registry.json")
        entry = reg.register(str(repo), role="sybase")
        assert entry["role"] == "sybase"

    def test_register_with_role_consumer(self, tmp_path: Path) -> None:
        repo = tmp_path / "my_consumer_repo"
        (repo / ".git").mkdir(parents=True)
        reg = Registry(path=tmp_path / "registry.json")
        entry = reg.register(str(repo), role="consumer")
        assert entry["role"] == "consumer"

    def test_invalid_role_raises(self, tmp_path: Path) -> None:
        repo = tmp_path / "my_repo"
        (repo / ".git").mkdir(parents=True)
        reg = Registry(path=tmp_path / "registry.json")
        with pytest.raises(ValueError, match="role must be"):
            reg.register(str(repo), role="invalid_role")

    def test_find_by_role(self, tmp_path: Path) -> None:
        repo1 = tmp_path / "repo1"
        repo2 = tmp_path / "repo2"
        (repo1 / ".git").mkdir(parents=True)
        (repo2 / ".git").mkdir(parents=True)
        reg = Registry(path=tmp_path / "registry.json")
        reg.register(str(repo1), role="sybase")
        reg.register(str(repo2), role="consumer")

        sybase_entries = reg.find_by_role("sybase")
        consumer_entries = reg.find_by_role("consumer")

        assert len(sybase_entries) == 1
        assert sybase_entries[0]["path"] == str(repo1)
        assert len(consumer_entries) == 1
        assert consumer_entries[0]["path"] == str(repo2)

    def test_backward_compat_no_role(self, tmp_path: Path) -> None:
        """Existing entries without role field still load correctly."""
        repo = tmp_path / "old_repo"
        (repo / ".git").mkdir(parents=True)
        reg = Registry(path=tmp_path / "registry.json")
        entry = reg.register(str(repo))  # no role
        assert "role" not in entry

        entries_no_role = reg.find_by_role("sybase")
        assert entries_no_role == []


# ---------------------------------------------------------------------------
# End-to-end pipeline tests
# ---------------------------------------------------------------------------

class TestEndToEndPipeline:
    """Real parse → consumer scan → link → query (no manual edge insertion)."""

    def test_real_parse_produces_invokes_sql_edges(self, tmp_path: Path) -> None:
        """Parsing sybase fixture + java consumer with proc names injected produces INVOKES_SQL edges."""
        import code_review_graph.sybase_parser as _sp
        from code_review_graph.sybase_parser import extract_proc_names
        from code_review_graph.parser import CodeParser

        # 1. Parse Sybase fixture to get proc names
        sql_file = Path(__file__).parent / "fixtures" / "sample_sybase.sql"
        sybase_nodes, _ = _sp.parse_file(sql_file, sql_file.read_bytes())
        proc_names = extract_proc_names(sybase_nodes)
        assert proc_names, "sample_sybase.sql must define at least one proc"

        # 2. Parse Java consumer with proc names injected
        java_file = Path(__file__).parent / "fixtures" / "sybase_consumer.java"
        parser = CodeParser(sybase_proc_names=proc_names)
        _, edges = parser.parse_file(java_file)
        invokes = [e for e in edges if e.kind == "INVOKES_SQL"]
        assert len(invokes) >= 1, "Consumer scanner must detect at least one INVOKES_SQL edge"
        for e in invokes:
            assert e.target.startswith("sybase::"), f"Bad target: {e.target}"

    def test_get_sybase_proc_names_from_db(
        self,
        sybase_repo: Path,
    ) -> None:
        """get_sybase_proc_names returns both schema-qualified and bare-name forms."""
        from code_review_graph.cross_repo_link import get_sybase_proc_names

        db_path = sybase_repo / ".code-review-graph" / "graph.db"
        names = get_sybase_proc_names(db_path)

        # sybase_repo inserts canonical_name "sybase::dbo.usp_getuser" and "sybase::dbo.usp_createorder"
        # get_sybase_proc_names strips "sybase::" prefix and also adds bare names
        assert "dbo.usp_getuser" in names
        assert "usp_getuser" in names
        assert "dbo.usp_createorder" in names
        assert "usp_createorder" in names

    def test_sybase_prefix_handled_by_get_impact(
        self,
        sybase_repo: Path,
        consumer_repo: Path,
        registry_path: Path,
        links_db_path: Path,
    ) -> None:
        """get_impact with sybase:: prefix returns same results as bare/schema-qualified lookup."""
        reg = Registry(path=registry_path)
        reg.register(str(sybase_repo), role="sybase")
        reg.register(str(consumer_repo), role="consumer")

        linker = _PatchedLinker(registry_path, links_db_path)
        linker.run()

        # B2 fix: sybase:: prefix should be stripped before querying
        hits_prefixed = get_impact("sybase::dbo.usp_getuser", links_db=links_db_path)
        hits_bare = get_impact("usp_getuser", links_db=links_db_path)
        hits_qualified = get_impact("dbo.usp_getuser", links_db=links_db_path)

        assert len(hits_prefixed) >= 1, "sybase:: prefix lookup must return results"
        assert hits_prefixed == hits_bare, "sybase:: prefix result must equal bare name result"
        assert hits_prefixed == hits_qualified, "sybase:: prefix result must equal schema-qualified result"
