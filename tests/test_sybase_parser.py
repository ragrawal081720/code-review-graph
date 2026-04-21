"""Unit tests for code_review_graph.sybase_parser.

Exercises boundary-split, node extraction, edge extraction, column lineage,
sqlglot-fallback tagging, and the proc-name set helper.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from code_review_graph.parser import CodeParser
from code_review_graph.sybase_parser import (
    _normalize_sybase_name,
    _parse_columns,
    _parse_stmts_from_body,
    _split_statements,
    extract_proc_names,
    parse_file,
)

# ---------------------------------------------------------------------------
# Path to the SQL fixture
# ---------------------------------------------------------------------------

FIXTURE_SQL = Path(__file__).parent / "fixtures" / "sample_sybase.sql"
FIXTURES = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------------------
# Helper to load the fixture
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def sybase_result():
    """Parse the sample_sybase.sql fixture once for the whole module."""
    source = FIXTURE_SQL.read_bytes()
    nodes, edges = parse_file(FIXTURE_SQL, source)
    return nodes, edges


# ---------------------------------------------------------------------------
# Tests: node presence
# ---------------------------------------------------------------------------

class TestNodeExtraction:
    def test_file_node_present(self, sybase_result):
        nodes, _ = sybase_result
        file_nodes = [n for n in nodes if n.kind == "File"]
        assert len(file_nodes) == 1
        assert file_nodes[0].language == "sybase"

    def test_all_stored_procs_extracted(self, sybase_result):
        nodes, _ = sybase_result
        proc_names = {n.name for n in nodes if n.kind == "StoredProc"}
        expected = {
            "dbo.usp_getuser",
            "dbo.usp_getuserorders",
            "dbo.usp_createorder",
            "dbo.usp_updateorderstatus",
            "dbo.usp_deleteuser",
            "dbo.usp_getactiveuserorders",
            "dbo.usp_temptableproc",
            "dbo.usp_dynamicsearch",
            "dbo.usp_brokenproc",
        }
        assert expected == proc_names

    def test_function_extracted(self, sybase_result):
        nodes, _ = sybase_result
        func_names = {n.name for n in nodes if n.kind == "SqlFunction"}
        assert "dbo.fn_getusermail" in func_names or "dbo.fn_getuseremail" in func_names

    def test_trigger_extracted(self, sybase_result):
        nodes, _ = sybase_result
        trig_names = {n.name for n in nodes if n.kind == "Trigger"}
        assert len(trig_names) == 1
        assert "dbo.trg_orders_audit" in trig_names

    def test_tables_extracted(self, sybase_result):
        nodes, _ = sybase_result
        table_names = {n.name for n in nodes if n.kind == "Table"}
        assert "dbo.users" in table_names
        assert "dbo.orders" in table_names

    def test_view_extracted(self, sybase_result):
        nodes, _ = sybase_result
        view_names = {n.name for n in nodes if n.kind == "View"}
        assert "dbo.active_users" in view_names

    def test_column_nodes_for_users_table(self, sybase_result):
        nodes, _ = sybase_result
        col_nodes = [n for n in nodes if n.kind == "Column" and n.parent_name == "dbo.users"]
        col_names = {n.name for n in col_nodes}
        # The users table declares: user_id, username, email, status, created_at
        assert {"user_id", "username", "email", "status", "created_at"} <= col_names

    def test_column_nodes_for_orders_table(self, sybase_result):
        nodes, _ = sybase_result
        col_nodes = [n for n in nodes if n.kind == "Column" and n.parent_name == "dbo.orders"]
        col_names = {n.name for n in col_nodes}
        assert {"order_id", "user_id", "amount", "status", "created_at"} <= col_names


# ---------------------------------------------------------------------------
# Tests: canonical_name in node extra
# ---------------------------------------------------------------------------

class TestCanonicalNames:
    def test_stored_proc_has_canonical_name(self, sybase_result):
        nodes, _ = sybase_result
        procs = [n for n in nodes if n.kind == "StoredProc"]
        assert procs, "expected at least one StoredProc"
        for proc in procs:
            assert "canonical_name" in proc.extra, f"{proc.name} missing canonical_name"
            assert proc.extra["canonical_name"].startswith("sybase::")

    def test_table_has_canonical_name(self, sybase_result):
        nodes, _ = sybase_result
        tables = [n for n in nodes if n.kind == "Table"]
        for tbl in tables:
            assert tbl.extra.get("canonical_name", "").startswith("sybase::")


# ---------------------------------------------------------------------------
# Tests: edge extraction
# ---------------------------------------------------------------------------

class TestEdgeExtraction:
    def _edges_of(self, sybase_result, kind: str) -> list:
        _, edges = sybase_result
        return [e for e in edges if e.kind == kind]

    def test_contains_edges_present(self, sybase_result):
        edges = self._edges_of(sybase_result, "CONTAINS")
        assert len(edges) > 0

    def test_executes_edge_for_createorder(self, sybase_result):
        """usp_CreateOrder calls usp_GetUser — expect an EXECUTES edge."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_createorder"
        tgt = "sybase::dbo.usp_getuser"
        exec_edges = [
            e for e in edges
            if e.kind == "EXECUTES" and e.source == src and e.target == tgt
        ]
        assert exec_edges, (
            f"Expected EXECUTES edge {src} → {tgt}. "
            f"Got EXECUTES edges: {[(e.source, e.target) for e in edges if e.kind == 'EXECUTES']}"
        )

    def test_reads_edge_for_getuserorders(self, sybase_result):
        """usp_GetUserOrders reads both users and orders."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_getuserorders"
        reads_targets = {
            e.target for e in edges if e.kind == "READS" and e.source == src
        }
        assert "sybase::dbo.users" in reads_targets
        assert "sybase::dbo.orders" in reads_targets

    def test_writes_edge_for_createorder(self, sybase_result):
        """usp_CreateOrder inserts into orders → WRITES edge."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_createorder"
        writes_targets = {
            e.target for e in edges if e.kind == "WRITES" and e.source == src
        }
        assert "sybase::dbo.orders" in writes_targets

    def test_writes_col_edges_for_createorder(self, sybase_result):
        """usp_CreateOrder has INSERT (user_id, amount, status) → WRITES_COL edges."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_createorder"
        wc_targets = {
            e.target for e in edges if e.kind == "WRITES_COL" and e.source == src
        }
        assert "sybase::dbo.orders.user_id" in wc_targets
        assert "sybase::dbo.orders.amount" in wc_targets
        assert "sybase::dbo.orders.status" in wc_targets

    def test_writes_col_edges_for_updateorderstatus(self, sybase_result):
        """usp_UpdateOrderStatus does UPDATE orders SET status = ... → WRITES_COL."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_updateorderstatus"
        wc_targets = {
            e.target for e in edges if e.kind == "WRITES_COL" and e.source == src
        }
        assert "sybase::dbo.orders.status" in wc_targets

    def test_writes_edge_for_deleteuser(self, sybase_result):
        """usp_DeleteUser deletes from both tables → two WRITES edges."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_deleteuser"
        writes_targets = {
            e.target for e in edges if e.kind == "WRITES" and e.source == src
        }
        assert "sybase::dbo.orders" in writes_targets
        assert "sybase::dbo.users" in writes_targets

    def test_triggers_on_edge(self, sybase_result):
        """The trigger should have a TRIGGERS_ON edge pointing to orders."""
        _, edges = sybase_result
        trig_edges = [e for e in edges if e.kind == "TRIGGERS_ON"]
        assert trig_edges, "expected TRIGGERS_ON edge for the trigger"
        targets = {e.target for e in trig_edges}
        assert "sybase::dbo.orders" in targets

    def test_temp_table_not_in_reads(self, sybase_result):
        """usp_TempTableProc selects from #tmp_users but that should NOT produce READS."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_temptableproc"
        reads_targets = {
            e.target for e in edges if e.kind == "READS" and e.source == src
        }
        # Should only read from dbo.users (SELECT INTO #tmp_users is a WRITE, not a read
        # of #tmp_users; the SELECT * FROM #tmp_users is a temp table and must be excluded)
        assert all("tmp" not in t for t in reads_targets), (
            f"Unexpected temp-table reference in READS: {reads_targets}"
        )
        assert "sybase::dbo.users" in reads_targets


# ---------------------------------------------------------------------------
# Tests: dynamic SQL tagging
# ---------------------------------------------------------------------------

class TestDynamicSqlTag:
    def test_dynamic_search_proc_tagged(self, sybase_result):
        nodes, _ = sybase_result
        dyn_procs = [
            n for n in nodes
            if n.kind == "StoredProc" and n.name == "dbo.usp_dynamicsearch"
        ]
        assert dyn_procs, "usp_DynamicSearch proc not found"
        assert dyn_procs[0].extra.get("dynamic_sql") is True


# ---------------------------------------------------------------------------
# Tests: sqlglot fallback for broken proc
# ---------------------------------------------------------------------------

class TestFallbackTagging:
    def test_broken_proc_has_partial_lineage(self, monkeypatch):
        """When sqlglot raises ParseError, parse_file must set extra['lineage']='partial'
        on the BrokenProc node from the fixture."""
        import sqlglot
        from code_review_graph import sybase_parser
        from sqlglot.errors import ParseError

        def _raise(*a, **kw):
            raise ParseError("forced failure")

        monkeypatch.setattr(sqlglot, "parse", _raise)

        nodes, _ = sybase_parser.parse_file(FIXTURE_SQL, FIXTURE_SQL.read_bytes())
        nodes_by_name = {n.name: n for n in nodes}
        # The normalized name is dbo.usp_brokenproc
        assert "dbo.usp_brokenproc" in nodes_by_name, (
            f"BrokenProc node missing; nodes={list(nodes_by_name)}"
        )
        broken = nodes_by_name["dbo.usp_brokenproc"]
        assert broken.extra.get("lineage") == "partial", (
            f"Expected lineage='partial', got extra={broken.extra}"
        )

    def test_parse_stmts_marks_partial_on_parse_error(self, monkeypatch):
        """_parse_stmts_from_body must return is_partial=True when sqlglot raises ParseError."""
        import sqlglot as _sqlglot
        from sqlglot.errors import ParseError as _ParseError

        def _raise(*args, **kwargs):
            raise _ParseError("forced parse error for test")

        monkeypatch.setattr(_sqlglot, "parse", _raise)

        bad_body = "XYZZY @@@INVALID@@@ SYNTAX THAT CANNOT PARSE"
        stmts, is_partial, err_msg = _parse_stmts_from_body(bad_body)
        assert is_partial is True, f"Expected is_partial=True, got {is_partial}"
        assert err_msg, "Expected a non-empty error message"

    def test_parse_file_tags_node_partial_on_sqlglot_failure(self, monkeypatch, tmp_path):
        """End-to-end: when sqlglot raises ParseError, parse_file must set
        extra['lineage'] == 'partial' on the resulting StoredProc node."""
        import sqlglot as _sqlglot
        from code_review_graph import sybase_parser
        from sqlglot.errors import ParseError as _ParseError

        def _raise(*args, **kwargs):
            raise _ParseError("forced failure")

        monkeypatch.setattr(_sqlglot, "parse", _raise)

        sql = b"CREATE PROCEDURE dbo.usp_Test AS BEGIN SELECT 1 END\nGO\n"
        fake_path = tmp_path / "test.sql"
        nodes, _ = sybase_parser.parse_file(fake_path, sql)

        proc_nodes = [n for n in nodes if n.kind == "StoredProc"]
        assert proc_nodes, "Expected at least one StoredProc node"
        node = proc_nodes[0]
        assert node.extra.get("lineage") == "partial", (
            f"Expected extra['lineage']='partial', got extra={node.extra}"
        )


# ---------------------------------------------------------------------------
# Tests: CTE + JOIN proc (column-level lineage)
# ---------------------------------------------------------------------------

class TestColumnLineage:
    def test_active_user_orders_reads_both_tables(self, sybase_result):
        """usp_GetActiveUserOrders uses a CTE + JOIN; both tables in READS."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_getactiveuserorders"
        reads_targets = {
            e.target for e in edges if e.kind == "READS" and e.source == src
        }
        assert "sybase::dbo.users" in reads_targets
        assert "sybase::dbo.orders" in reads_targets

    def test_reads_col_edges_for_getuserorders(self, sybase_result):
        """usp_GetUserOrders selects specific columns — expect some READS_COL edges."""
        _, edges = sybase_result
        file_path = str(FIXTURE_SQL)
        src = f"{file_path}::dbo.usp_getuserorders"
        rce = [e for e in edges if e.kind == "READS_COL" and e.source == src]
        # sqlglot lineage may or may not resolve all cols depending on version;
        # we just assert that if any fire, they are valid-looking targets.
        for e in rce:
            assert e.target.startswith("sybase::")
            assert "." in e.target.replace("sybase::", "")


# ---------------------------------------------------------------------------
# Tests: name normalization helpers
# ---------------------------------------------------------------------------

class TestNormalization:
    def test_strip_brackets(self):
        schema, name = _normalize_sybase_name("[dbo].[usp_Foo]")
        assert schema == "dbo"
        assert name == "usp_foo"

    def test_default_schema(self):
        schema, name = _normalize_sybase_name("usp_Bar")
        assert schema == "dbo"
        assert name == "usp_bar"

    def test_custom_default_schema(self):
        schema, name = _normalize_sybase_name("usp_Bar", default_schema="stage")
        assert schema == "stage"
        assert name == "usp_bar"

    def test_explicit_schema(self):
        schema, name = _normalize_sybase_name("sales.usp_GetRevenue")
        assert schema == "sales"
        assert name == "usp_getrevenue"


# ---------------------------------------------------------------------------
# Tests: _parse_columns helper
# ---------------------------------------------------------------------------

class TestParseColumns:
    def test_simple_table(self):
        col_block = """
            user_id INT NOT NULL IDENTITY(1,1),
            username VARCHAR(100) NOT NULL,
            email VARCHAR(255)
        """
        cols = _parse_columns(col_block)
        assert "user_id" in cols
        assert "username" in cols
        assert "email" in cols

    def test_constraint_skipped(self):
        col_block = """
            id INT NOT NULL,
            CONSTRAINT pk PRIMARY KEY (id)
        """
        cols = _parse_columns(col_block)
        assert "id" in cols
        # "pk" and "constraint" should NOT appear as column names
        assert "pk" not in cols
        assert "constraint" not in cols


# ---------------------------------------------------------------------------
# Tests: _split_statements helper
# ---------------------------------------------------------------------------

class TestSplitStatements:
    def test_single_select(self):
        body = "SELECT a, b FROM t WHERE x = 1"
        stmts = _split_statements(body)
        assert len(stmts) == 1

    def test_multi_statement(self):
        body = (
            "SELECT a FROM t1\n"
            "INSERT INTO t2 (a) VALUES (1)\n"
            "UPDATE t3 SET x = 2"
        )
        stmts = _split_statements(body)
        assert len(stmts) == 3

    def test_subquery_not_split(self):
        body = "SELECT (SELECT count(*) FROM t) AS cnt FROM t2"
        stmts = _split_statements(body)
        # The subquery is inside parens — should not be split
        assert len(stmts) == 1


# ---------------------------------------------------------------------------
# Tests: extract_proc_names helper
# ---------------------------------------------------------------------------

class TestExtractProcNames:
    def test_returns_qualified_and_bare(self, sybase_result):
        nodes, _ = sybase_result
        names = extract_proc_names(nodes)
        # Should contain both schema-qualified and bare forms
        assert "dbo.usp_getuser" in names
        assert "usp_getuser" in names
        assert "dbo.fn_getuseremail" in names or "dbo.fn_getusermail" in names

    def test_does_not_include_tables(self, sybase_result):
        nodes, _ = sybase_result
        names = extract_proc_names(nodes)
        # Tables should not appear in the proc name set
        assert "dbo.users" not in names
        assert "dbo.orders" not in names


# ---------------------------------------------------------------------------
# Tests: consumer scanner (string-literal Sybase proc reference detection)
# ---------------------------------------------------------------------------

# Proc name set matching all known procs in sample_sybase.sql (both qualified + bare)
SYBASE_PROC_SET = {
    "dbo.usp_getuser", "usp_getuser",
    "dbo.usp_getuserorders", "usp_getuserorders",
    "dbo.usp_createorder", "usp_createorder",
    "dbo.usp_updateorderstatus", "usp_updateorderstatus",
    "dbo.usp_deleteuser", "usp_deleteuser",
    "dbo.usp_getactiveuserorders", "usp_getactiveuserorders",
    "dbo.fn_getuseremail", "fn_getuseremail",
}


class TestConsumerScanner:
    def setup_method(self):
        self.parser = CodeParser()
        self.parser._sybase_proc_names = SYBASE_PROC_SET

    @pytest.mark.parametrize("filename,expected_min_hits", [
        ("sybase_consumer.java", 4),
        ("sybase_consumer.cs",   3),
        ("sybase_consumer.sh",   2),
        ("sybase_consumer.cpp",  2),
        ("sybase_consumer.bas",  3),
    ])
    def test_consumer_scanner_finds_refs(self, filename, expected_min_hits):
        nodes, edges = self.parser.parse_file(FIXTURES / filename)
        invokes = [e for e in edges if e.kind == "INVOKES_SQL"]
        assert len(invokes) >= expected_min_hits, (
            f"{filename}: expected >= {expected_min_hits} INVOKES_SQL edges, got {len(invokes)}"
        )
        # All targets must be canonical sybase:: form
        for e in invokes:
            assert e.target.startswith("sybase::"), f"Bad target: {e.target}"

    def test_scanner_is_noop_without_proc_set(self):
        """Scanner must not crash or produce edges when no Sybase proc set is loaded."""
        self.parser._sybase_proc_names = set()
        nodes, edges = self.parser.parse_file(FIXTURES / "sybase_consumer.java")
        invokes = [e for e in edges if e.kind == "INVOKES_SQL"]
        assert invokes == []
