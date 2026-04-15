"""Sybase T-SQL parser for code-review-graph.

Uses regex boundary detection (for GO-batch splitting and CREATE anchors) plus
sqlglot (dialect="tsql") for body-level AST traversal and column-level lineage.

Emits NodeInfo/EdgeInfo objects compatible with the existing graph pipeline.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional  # noqa: F401

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.lineage import lineage as sqlglot_lineage

from .parser import EdgeInfo, NodeInfo

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Regexes for boundary detection
# ---------------------------------------------------------------------------

# GO batch separator: must appear on its own line (optional trailing comment)
_GO_RE = re.compile(r"^\s*GO\s*(?:--.*)?$", re.IGNORECASE | re.MULTILINE)

# Strip line comments
_LINE_COMMENT_RE = re.compile(r"--[^\n]*")

# Strip block comments (non-greedy)
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)

# Bracket identifiers like [dbo].[usp_Foo] → dbo.usp_Foo
_BRACKET_RE = re.compile(r"\[([^\]]+)\]")

# Identifier (possibly schema-qualified, possibly bracket-quoted)
_IDENT = r"(?:\[[\w\s]+\]|\w+)"
_SCHEMA_IDENT = rf"(?:{_IDENT}\.)?{_IDENT}"

# CREATE PROC(EDURE)
_PROC_RE = re.compile(
    rf"CREATE\s+(?:OR\s+(?:ALTER|REPLACE)\s+)?PROC(?:EDURE)?\s+({_SCHEMA_IDENT})"
    r".*?\bAS\b(.*)",
    re.IGNORECASE | re.DOTALL,
)

# CREATE FUNCTION
_FUNC_RE = re.compile(
    rf"CREATE\s+FUNCTION\s+({_SCHEMA_IDENT})"
    r".*?\b(?:AS|RETURN)\b(.*)",
    re.IGNORECASE | re.DOTALL,
)

# CREATE TRIGGER … ON …
_TRIG_RE = re.compile(
    rf"CREATE\s+TRIGGER\s+({_SCHEMA_IDENT})\s+ON\s+({_SCHEMA_IDENT})"
    r".*?\bAS\b(.*)",
    re.IGNORECASE | re.DOTALL,
)

# CREATE TABLE
_TABLE_RE = re.compile(
    rf"CREATE\s+TABLE\s+({_SCHEMA_IDENT})\s*\((.*)\)",
    re.IGNORECASE | re.DOTALL,
)

# CREATE VIEW
_VIEW_RE = re.compile(
    rf"CREATE\s+VIEW\s+({_SCHEMA_IDENT})\s+AS\s+(.*)",
    re.IGNORECASE | re.DOTALL,
)

# Column definition (simplified): name type [optional modifiers]
_COLUMN_DEF_RE = re.compile(
    r"^\s*(\[?\w+\]?)\s+(\w+(?:\s*\([^)]*\))?)\s*(?:NOT\s+NULL|NULL|IDENTITY[^,]*|DEFAULT[^,]*|CONSTRAINT[^,]*)?",
    re.IGNORECASE,
)

# Temp table names
_TEMP_TABLE_RE = re.compile(r"^#")

# System procs we skip by default
_SYSTEM_PROC_RE = re.compile(r"^(?:sp_|xp_)", re.IGNORECASE)

# Dynamic SQL detection
_DYNAMIC_SQL_RE = re.compile(r"EXEC\s*\(|sp_executesql", re.IGNORECASE)

# Strip outer BEGIN ... END wrapper that sqlglot cannot parse as a block
_BEGIN_END_RE = re.compile(
    r"^\s*BEGIN\b(.*?)\bEND\s*$",
    re.IGNORECASE | re.DOTALL,
)

# Statement-start keywords we use to split multi-statement bodies at depth=0.
# WITH is included because it starts a CTE (depth-0 statement).
# IF/WHILE/BEGIN/DECLARE/SET are excluded to preserve control-flow blocks.
_STMT_START_RE = re.compile(
    r"(?:^|\n)\s*(?="
    r"SELECT\b|INSERT\b|UPDATE\b|DELETE\b|MERGE\b|EXEC(?:UTE)?\b"
    r"|WITH\b|CREATE\b|DROP\b|RETURN\b"
    r")",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Name normalization
# ---------------------------------------------------------------------------

def _unwrap_begin_end(body: str) -> str:
    """Strip a single outer BEGIN...END wrapper so sqlglot can parse the contents.

    Sybase proc/function bodies are wrapped in BEGIN...END but sqlglot's tsql
    dialect cannot parse BEGIN as a statement block. We strip the outermost
    wrapper only; nested BEGIN...END (inside loops/IFs) remain intact so
    control-flow structure is preserved.
    """
    m = _BEGIN_END_RE.match(body.strip())
    if m:
        return m.group(1).strip()
    return body


def _strip_brackets(name: str) -> str:
    """Remove [] bracket quoting from an identifier."""
    return _BRACKET_RE.sub(r"\1", name).strip()


def _normalize_sybase_name(raw: str, default_schema: str = "dbo") -> tuple[str, str]:
    """Normalize a Sybase identifier to (schema, name) both lower-case.

    Returns:
        (schema, object_name) — schema defaults to ``default_schema`` if absent.
    """
    cleaned = _strip_brackets(raw).strip()
    parts = cleaned.split(".", 1)
    if len(parts) == 2:
        schema = parts[0].lower().strip()
        name = parts[1].lower().strip()
    else:
        schema = default_schema.lower()
        name = parts[0].lower().strip()
    return schema, name


def _qualified_name(file_path: str, schema: str, name: str, parent: str = "") -> str:
    """Build a file-based qualified name following the convention `file::schema.name`.

    For column nodes, ``parent`` is ``schema.table`` and the result is
    ``file::schema.table.colname``.
    """
    if parent:
        return f"{file_path}::{parent}.{name}"
    return f"{file_path}::{schema}.{name}"


def _canonical_name(schema: str, name: str, parent: str = "") -> str:
    """Build a repo-independent canonical name ``sybase::schema.name``."""
    if parent:
        return f"sybase::{parent}.{name}"
    return f"sybase::{schema}.{name}"


# ---------------------------------------------------------------------------
# Regex-based fallback for proc bodies sqlglot cannot parse
# ---------------------------------------------------------------------------

_READS_RE = re.compile(
    r"(?:FROM|JOIN)\s+([a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)?)",
    re.IGNORECASE,
)
_WRITES_RE = re.compile(
    r"(?:INSERT\s+(?:INTO\s+)?|UPDATE\s+|DELETE\s+(?:FROM\s+)?|MERGE\s+)"
    r"([a-zA-Z_][\w]*(?:\.[a-zA-Z_][\w]*)?)",
    re.IGNORECASE,
)
_EXEC_RE = re.compile(
    r"\bEXEC(?:UTE)?\s+((?:[a-zA-Z_][\w]*\.)?[a-zA-Z_][\w]*)",
    re.IGNORECASE,
)


def _regex_fallback(
    body: str,
    source_qname: str,
    file_path: str,
    error: str,
) -> list[EdgeInfo]:
    """Extract table-level READS/WRITES/EXECUTES edges using plain regex.

    Called when sqlglot fails to parse a proc body. Marks the source node
    with ``extra={"lineage": "partial", ...}`` — the *node* update is done
    by the caller.
    """
    edges: list[EdgeInfo] = []

    for m in _READS_RE.finditer(body):
        tbl = m.group(1).lower().strip()
        if not _TEMP_TABLE_RE.match(tbl):
            edges.append(EdgeInfo(
                kind="READS",
                source=source_qname,
                target=tbl,
                file_path=file_path,
                line=0,
                extra={"via": "regex_fallback"},
            ))

    for m in _WRITES_RE.finditer(body):
        tbl = m.group(1).lower().strip()
        if not _TEMP_TABLE_RE.match(tbl):
            edges.append(EdgeInfo(
                kind="WRITES",
                source=source_qname,
                target=tbl,
                file_path=file_path,
                line=0,
                extra={"via": "regex_fallback"},
            ))

    for m in _EXEC_RE.finditer(body):
        proc = m.group(1).lower().strip()
        if not _SYSTEM_PROC_RE.match(proc):
            edges.append(EdgeInfo(
                kind="EXECUTES",
                source=source_qname,
                target=proc,
                file_path=file_path,
                line=0,
                extra={"via": "regex_fallback"},
            ))

    logger.debug(
        "sqlglot fallback for %s (%s edges). Error: %s",
        source_qname, len(edges), error[:200],
    )
    return edges


# ---------------------------------------------------------------------------
# sqlglot body parser
# ---------------------------------------------------------------------------

def _split_statements(body: str) -> list[str]:
    """Split a proc body into individual SQL statements.

    Sybase T-SQL bodies don't require semicolons between statements, so we use
    a regex to find statement-start keywords at parenthesis depth=0. This
    preserves CTEs and subqueries as part of their enclosing SELECT.

    Returns a list of non-empty statement strings.
    """
    # First, find candidate split positions via regex (fast)
    candidates = [m.start() for m in _STMT_START_RE.finditer(body)]
    if not candidates:
        return [body.strip()] if body.strip() else []

    # Filter candidates: only keep those at paren depth 0
    # Scan the body once, tracking paren depth
    depth = 0
    valid_positions: list[int] = []
    cand_set = set(candidates)
    i = 0
    n = len(body)
    in_str = False
    str_char = ""

    while i < n:
        ch = body[i]
        if in_str:
            if ch == str_char:
                in_str = False
            elif ch == "\\" and i + 1 < n:
                i += 1  # skip escaped char
        elif ch in ("'", '"'):
            in_str = True
            str_char = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and i in cand_set:
            valid_positions.append(i)
        i += 1

    if not valid_positions:
        return [body.strip()] if body.strip() else []

    segments: list[str] = []
    for idx, start in enumerate(valid_positions):
        end = valid_positions[idx + 1] if idx + 1 < len(valid_positions) else len(body)
        seg = body[start:end].strip()
        if seg:
            segments.append(seg)
    return segments


_WITH_ONLY_RE = re.compile(r"^\s*WITH\b.*\)\s*$", re.IGNORECASE | re.DOTALL)


def _merge_cte_segments(segments: list[str]) -> list[str]:
    """Merge standalone WITH...( ) segments with the following SELECT segment.

    When the splitter puts the CTE definition in one segment and the body SELECT
    in the next, we need to re-join them so sqlglot can resolve CTE aliases.
    """
    merged: list[str] = []
    i = 0
    while i < len(segments):
        seg = segments[i]
        # A WITH segment that ends at the closing paren of the last CTE needs
        # to be merged with the next SELECT segment.
        if _WITH_ONLY_RE.match(seg) and i + 1 < len(segments):
            merged.append(seg + "\n" + segments[i + 1])
            i += 2
        else:
            merged.append(seg)
            i += 1
    return merged


def _parse_stmts_from_body(body: str) -> tuple[list, bool, str]:
    """Parse a body by splitting into individual statements.

    Always splits on statement-start boundaries and parses each segment
    individually. This is more robust for multi-statement proc bodies
    where sqlglot may fail on one statement but succeed on others.

    Returns (stmts, is_partial, error_msg).
    """
    segments = _merge_cte_segments(_split_statements(body))
    if not segments:
        # Try full-body parse as a last resort
        try:
            stmts = sqlglot.parse(body, dialect="tsql", error_level=sqlglot.ErrorLevel.WARN)
            return [s for s in stmts if s is not None], False, ""
        except ParseError as exc:
            return [], True, str(exc)

    all_stmts: list = []
    errors: list[str] = []
    for seg in segments:
        try:
            seg_stmts = sqlglot.parse(
                seg, dialect="tsql", error_level=sqlglot.ErrorLevel.WARN
            )
            all_stmts.extend(s for s in seg_stmts if s is not None)
        except ParseError as exc:
            errors.append(str(exc)[:200])

    if errors:
        return all_stmts, True, "; ".join(errors[:3])
    return all_stmts, False, ""


def _parse_body(
    body: str,
    source_qname: str,
    file_path: str,
) -> tuple[list[EdgeInfo], bool, str]:
    """Parse a proc/function/trigger body with sqlglot.

    Returns:
        (edges, is_partial, error_msg)
        is_partial=True means sqlglot failed and we fell back to regex.
    """
    edges: list[EdgeInfo] = []

    # Strip outer BEGIN...END wrapper so sqlglot can parse the individual statements
    body = _unwrap_begin_end(body)

    stmts, is_partial, err_msg = _parse_stmts_from_body(body)

    if not stmts:
        # Complete fallback - nothing sqlglot could parse at all
        fallback_edges = _regex_fallback(body, source_qname, file_path, err_msg or "no stmts")
        return fallback_edges, True, err_msg or "no parseable statements"

    # Collect all SELECT SQL for lineage analysis (full body, not per-stmt)
    # We pass the whole body so CTEs span the context.
    select_sqls: list[str] = []

    # Pre-pass: collect all SELECT INTO targets (temp table names, '#' stripped)
    # so we can filter them from READS across all statements in the body.
    all_into_names: set[str] = set()
    for stmt in stmts:
        if stmt is None:
            continue
        if isinstance(stmt, exp.Select):
            into_node = stmt.args.get("into")
            if into_node:
                into_tbl = into_node.this
                if into_tbl and hasattr(into_tbl, "name") and into_tbl.name:
                    all_into_names.add(into_tbl.name.lower())

    for stmt in stmts:
        if stmt is None:
            continue

        try:
            stmt_str = stmt.sql(dialect="tsql")
        except Exception:  # noqa: BLE001
            stmt_str = ""

        # ------------------------------------------------------------------
        # EXECUTES (EXEC / EXECUTE)
        # ------------------------------------------------------------------
        if isinstance(stmt, exp.Execute):
            # The called object is usually a Table node inside the Execute
            for node in stmt.walk():
                if isinstance(node, exp.Table):
                    tbl_name = node.name
                    # Filter out dynamic SQL fragments (name contains spaces or quotes)
                    if not tbl_name or " " in tbl_name or "'" in tbl_name:
                        break
                    tbl_schema = ""
                    db_node = node.args.get("db")
                    if db_node:
                        tbl_schema = db_node.name.lower()
                    if not _TEMP_TABLE_RE.match(tbl_name):
                        if not _SYSTEM_PROC_RE.match(tbl_name):
                            schema_part = tbl_schema or "dbo"
                            target = f"sybase::{schema_part}.{tbl_name.lower()}"
                            edges.append(EdgeInfo(
                                kind="EXECUTES",
                                source=source_qname,
                                target=target,
                                file_path=file_path,
                                line=0,
                            ))
                    break  # first Table node in Execute is the proc name

        # ------------------------------------------------------------------
        # READS (SELECT / FROM / JOIN)
        # ------------------------------------------------------------------
        if isinstance(stmt, exp.Select):
            select_sqls.append(stmt_str)
            # Collect CTE aliases — they are not real tables.
            # sqlglot uses 'with_' key (not 'with') for the WITH clause.
            cte_names: set[str] = set()
            with_node = stmt.args.get("with_") or stmt.args.get("with")
            if with_node:
                for cte in with_node.expressions:
                    if cte.alias:
                        cte_names.add(cte.alias.lower())
            # Collect SELECT INTO target (temp table, not a READS source)
            into_names: set[str] = set()
            into_node = stmt.args.get("into")
            if into_node:
                # into_node is an Into expression whose .this is the Table
                into_tbl = into_node.this
                if into_tbl and hasattr(into_tbl, "name") and into_tbl.name:
                    into_names.add(into_tbl.name.lower())
            for node in stmt.walk():
                if isinstance(node, exp.Table):
                    tbl_name = node.name
                    if not tbl_name or _TEMP_TABLE_RE.match(tbl_name):
                        continue
                    # sqlglot marks Sybase #temp tables via Identifier(temporary=True)
                    ident_node = node.this
                    if ident_node and ident_node.args.get("temporary"):
                        continue
                    tbl_name_lc = tbl_name.lower()
                    # Skip CTE aliases, SELECT INTO targets, and virtual trigger tables
                    if tbl_name_lc in cte_names:
                        continue
                    if tbl_name_lc in into_names:
                        continue
                    if tbl_name_lc in all_into_names:
                        continue
                    if tbl_name_lc in ("inserted", "deleted"):
                        continue
                    tbl_schema = ""
                    db_node = node.args.get("db")
                    if db_node:
                        tbl_schema = db_node.name.lower()
                    schema_part = tbl_schema or "dbo"
                    target = f"sybase::{schema_part}.{tbl_name_lc}"
                    edges.append(EdgeInfo(
                        kind="READS",
                        source=source_qname,
                        target=target,
                        file_path=file_path,
                        line=0,
                    ))

        # ------------------------------------------------------------------
        # WRITES (INSERT / UPDATE / DELETE / MERGE)
        # ------------------------------------------------------------------
        if isinstance(stmt, exp.Insert):
            # Target is Schema(this=Table(...)) or Table(...)
            schema_node = stmt.this
            if isinstance(schema_node, exp.Schema):
                tbl = schema_node.this
            else:
                tbl = schema_node
            tbl_name = tbl.name if isinstance(tbl, exp.Table) else None
            if tbl_name and not _TEMP_TABLE_RE.match(tbl_name):
                db_node = tbl.args.get("db") if isinstance(tbl, exp.Table) else None
                tbl_schema = db_node.name.lower() if db_node else "dbo"
                target = f"sybase::{tbl_schema}.{tbl_name.lower()}"
                edges.append(EdgeInfo(
                    kind="WRITES",
                    source=source_qname,
                    target=target,
                    file_path=file_path,
                    line=0,
                ))
                # WRITES_COL edges from INSERT (col_list)
                if isinstance(schema_node, exp.Schema):
                    for col_expr in schema_node.expressions:
                        col_name = col_expr.name if hasattr(col_expr, "name") else str(col_expr)
                        if col_name:
                            col_target = (
                                f"sybase::{tbl_schema}.{tbl_name.lower()}.{col_name.lower()}"
                            )
                            edges.append(EdgeInfo(
                                kind="WRITES_COL",
                                source=source_qname,
                                target=col_target,
                                file_path=file_path,
                                line=0,
                            ))

        elif isinstance(stmt, exp.Update):
            tbl_node = stmt.this
            tbl_name = tbl_node.name if isinstance(tbl_node, exp.Table) else None
            if tbl_name and not _TEMP_TABLE_RE.match(tbl_name):
                db_node = tbl_node.args.get("db") if isinstance(tbl_node, exp.Table) else None
                tbl_schema = db_node.name.lower() if db_node else "dbo"
                target = f"sybase::{tbl_schema}.{tbl_name.lower()}"
                edges.append(EdgeInfo(
                    kind="WRITES",
                    source=source_qname,
                    target=target,
                    file_path=file_path,
                    line=0,
                ))
                # WRITES_COL edges from SET col = ...
                for eq_expr in stmt.expressions:
                    if isinstance(eq_expr, exp.EQ):
                        col_expr = eq_expr.left
                        if isinstance(col_expr, exp.Column):
                            col_name = col_expr.name
                            if col_name:
                                col_target = (
                                    f"sybase::{tbl_schema}.{tbl_name.lower()}.{col_name.lower()}"
                                )
                                edges.append(EdgeInfo(
                                    kind="WRITES_COL",
                                    source=source_qname,
                                    target=col_target,
                                    file_path=file_path,
                                    line=0,
                                ))

        elif isinstance(stmt, exp.Delete):
            tbl_node = stmt.this
            tbl_name = tbl_node.name if isinstance(tbl_node, exp.Table) else None
            if tbl_name and not _TEMP_TABLE_RE.match(tbl_name):
                db_node = tbl_node.args.get("db") if isinstance(tbl_node, exp.Table) else None
                tbl_schema = db_node.name.lower() if db_node else "dbo"
                target = f"sybase::{tbl_schema}.{tbl_name.lower()}"
                edges.append(EdgeInfo(
                    kind="WRITES",
                    source=source_qname,
                    target=target,
                    file_path=file_path,
                    line=0,
                ))

        elif isinstance(stmt, exp.Merge):
            tbl_node = stmt.this
            tbl_name = tbl_node.name if isinstance(tbl_node, exp.Table) else None
            if tbl_name and not _TEMP_TABLE_RE.match(tbl_name):
                db_node = tbl_node.args.get("db") if isinstance(tbl_node, exp.Table) else None
                tbl_schema = db_node.name.lower() if db_node else "dbo"
                target = f"sybase::{tbl_schema}.{tbl_name.lower()}"
                edges.append(EdgeInfo(
                    kind="WRITES",
                    source=source_qname,
                    target=target,
                    file_path=file_path,
                    line=0,
                ))

    # ------------------------------------------------------------------
    # READS_COL: column-level lineage for SELECT statements
    # We run lineage on the whole body so CTEs span across statements.
    # ------------------------------------------------------------------
    if select_sqls:
        full_select = " ".join(select_sqls)
        edges.extend(_extract_reads_col(full_select, source_qname, file_path))

    return edges, is_partial, err_msg


def _extract_reads_col(
    sql: str,
    source_qname: str,
    file_path: str,
) -> list[EdgeInfo]:
    """Run sqlglot column-level lineage and emit READS_COL edges."""
    edges: list[EdgeInfo] = []
    try:
        stmts = sqlglot.parse(sql, dialect="tsql", error_level=sqlglot.ErrorLevel.WARN)
    except ParseError:
        return edges

    for stmt in stmts:
        if not isinstance(stmt, exp.Select):
            continue
        # Collect projected column names
        projected: list[str] = []
        for sel in stmt.selects:
            if isinstance(sel, exp.Alias):
                projected.append(sel.alias or sel.this.name)
            elif isinstance(sel, exp.Column):
                projected.append(sel.name)
            elif isinstance(sel, exp.Star):
                pass  # skip *
            else:
                name = getattr(sel, "name", None)
                if name:
                    projected.append(name)

        stmt_sql = stmt.sql(dialect="tsql")
        for col_name in projected:
            try:
                result = sqlglot_lineage(col_name, stmt_sql, dialect="tsql")
                _collect_source_cols(result, source_qname, file_path, edges)
            except Exception as exc:  # noqa: BLE001
                logger.debug(
                    "lineage failed for col=%s in %s: %s", col_name, source_qname, exc
                )

    return edges


def _collect_source_cols(
    node,
    source_qname: str,
    file_path: str,
    edges: list[EdgeInfo],
) -> None:
    """Recursively walk a lineage node tree, emitting READS_COL for Table sources."""
    if isinstance(node.source, exp.Table):
        tbl_name = node.source.name
        if tbl_name and not _TEMP_TABLE_RE.match(tbl_name):
            db_node = node.source.args.get("db")
            tbl_schema = db_node.name.lower() if db_node else "dbo"
            # node.name is "table.column" or "column"
            col_part = node.name.split(".")[-1]
            if col_part:
                col_target = f"sybase::{tbl_schema}.{tbl_name.lower()}.{col_part.lower()}"
                edges.append(EdgeInfo(
                    kind="READS_COL",
                    source=source_qname,
                    target=col_target,
                    file_path=file_path,
                    line=0,
                ))
    for downstream in node.downstream:
        _collect_source_cols(downstream, source_qname, file_path, edges)


# ---------------------------------------------------------------------------
# Column definition parser for CREATE TABLE
# ---------------------------------------------------------------------------

def _parse_columns(col_block: str) -> list[str]:
    """Extract column names from a CREATE TABLE column-definition block.

    Uses sqlglot first (preferred), falls back to regex line-by-line.
    Returns a list of lower-case column names.
    """
    # Try sqlglot first — wrap in a minimal CREATE TABLE statement
    try:
        dummy_sql = f"CREATE TABLE _t ({col_block})"
        stmts = sqlglot.parse(dummy_sql, dialect="tsql")
        for stmt in stmts:
            if isinstance(stmt, exp.Create):
                schema_node = stmt.this
                if isinstance(schema_node, exp.Schema):
                    cols: list[str] = []
                    for expr in schema_node.expressions:
                        if isinstance(expr, exp.ColumnDef):
                            col_name = expr.name
                            if col_name:
                                cols.append(col_name.lower())
                    if cols:
                        return cols
    except (ParseError, Exception):  # noqa: BLE001
        pass

    # Regex fallback: one column def per line (tolerates nested parens)
    cols = []
    depth = 0
    for line in col_block.split("\n"):
        stripped = line.strip().rstrip(",")
        if not stripped:
            continue
        # Track paren depth to skip CONSTRAINT bodies
        depth += stripped.count("(") - stripped.count(")")
        if depth > 0:
            continue
        # Skip CONSTRAINT and INDEX lines
        if re.match(r"(?:CONSTRAINT|INDEX|UNIQUE|PRIMARY|CHECK|FOREIGN)\b", stripped, re.I):
            continue
        m = _COLUMN_DEF_RE.match(stripped)
        if m:
            col_name = _strip_brackets(m.group(1)).lower()
            if col_name:
                cols.append(col_name)
    return cols


# ---------------------------------------------------------------------------
# Main parse_file entry point
# ---------------------------------------------------------------------------

def parse_file(
    path: Path,
    source: bytes,
    default_schema: str = "dbo",
) -> tuple[list[NodeInfo], list[EdgeInfo]]:
    """Parse a Sybase T-SQL file and return nodes and edges.

    Args:
        path: Absolute path to the .sql file.
        source: Raw file bytes.
        default_schema: Schema prefix when the SQL omits one (default: "dbo").

    Returns:
        (nodes, edges)
    """
    file_path = str(path)
    text = source.decode("utf-8", errors="replace")

    # Strip comments
    text = _BLOCK_COMMENT_RE.sub(" ", text)
    text = _LINE_COMMENT_RE.sub("", text)

    # Split on GO batches
    batches = _GO_RE.split(text)

    total_lines = source.count(b"\n") + 1
    all_nodes: list[NodeInfo] = []
    all_edges: list[EdgeInfo] = []

    # File node
    all_nodes.append(NodeInfo(
        kind="File",
        name=file_path,
        file_path=file_path,
        line_start=1,
        line_end=total_lines,
        language="sybase",
    ))

    for batch in batches:
        batch = batch.strip()
        if not batch:
            continue
        _parse_batch(batch, file_path, default_schema, all_nodes, all_edges)

    # De-duplicate edges (same kind+source+target)
    seen_edges: set[tuple[str, str, str]] = set()
    unique_edges: list[EdgeInfo] = []
    for e in all_edges:
        key = (e.kind, e.source, e.target)
        if key not in seen_edges:
            seen_edges.add(key)
            unique_edges.append(e)

    return all_nodes, unique_edges


def _parse_batch(
    batch: str,
    file_path: str,
    default_schema: str,
    nodes: list[NodeInfo],
    edges: list[EdgeInfo],
) -> None:
    """Parse a single GO-delimited batch and populate nodes/edges."""

    # Estimate line offset (not exact after stripping comments, but good enough)
    line_start = 1

    # -----------------------------------------------------------------------
    # CREATE PROCEDURE
    # -----------------------------------------------------------------------
    m = _PROC_RE.match(batch)
    if m:
        raw_name, body = m.group(1), m.group(2)
        schema, name = _normalize_sybase_name(raw_name, default_schema)
        qname = _qualified_name(file_path, schema, name)
        canon = _canonical_name(schema, name)
        line_end = line_start + batch.count("\n")

        has_dynamic = bool(_DYNAMIC_SQL_RE.search(body))
        extra: dict = {
            "canonical_name": canon,
            "original_name": raw_name,
        }
        if has_dynamic:
            extra["dynamic_sql"] = True

        proc_node = NodeInfo(
            kind="StoredProc",
            name=f"{schema}.{name}",
            file_path=file_path,
            line_start=line_start,
            line_end=line_end,
            language="sybase",
            parent_name=schema,
            extra=extra,
        )
        nodes.append(proc_node)
        edges.append(EdgeInfo(
            kind="CONTAINS",
            source=file_path,
            target=qname,
            file_path=file_path,
            line=line_start,
        ))

        body_edges, is_partial, err = _parse_body(body, qname, file_path)
        if is_partial:
            proc_node.extra["lineage"] = "partial"
            proc_node.extra["sqlglot_error"] = err[:500]
        edges.extend(body_edges)
        return

    # -----------------------------------------------------------------------
    # CREATE FUNCTION
    # -----------------------------------------------------------------------
    m = _FUNC_RE.match(batch)
    if m:
        raw_name, body = m.group(1), m.group(2)
        schema, name = _normalize_sybase_name(raw_name, default_schema)
        qname = _qualified_name(file_path, schema, name)
        canon = _canonical_name(schema, name)
        line_end = line_start + batch.count("\n")

        has_dynamic = bool(_DYNAMIC_SQL_RE.search(body))
        extra = {
            "canonical_name": canon,
            "original_name": raw_name,
        }
        if has_dynamic:
            extra["dynamic_sql"] = True

        func_node = NodeInfo(
            kind="SqlFunction",
            name=f"{schema}.{name}",
            file_path=file_path,
            line_start=line_start,
            line_end=line_end,
            language="sybase",
            parent_name=schema,
            extra=extra,
        )
        nodes.append(func_node)
        edges.append(EdgeInfo(
            kind="CONTAINS",
            source=file_path,
            target=qname,
            file_path=file_path,
            line=line_start,
        ))

        body_edges, is_partial, err = _parse_body(body, qname, file_path)
        if is_partial:
            func_node.extra["lineage"] = "partial"
            func_node.extra["sqlglot_error"] = err[:500]
        edges.extend(body_edges)
        return

    # -----------------------------------------------------------------------
    # CREATE TRIGGER
    # -----------------------------------------------------------------------
    m = _TRIG_RE.match(batch)
    if m:
        raw_name, raw_table, body = m.group(1), m.group(2), m.group(3)
        schema, name = _normalize_sybase_name(raw_name, default_schema)
        tbl_schema, tbl_name = _normalize_sybase_name(raw_table, default_schema)
        qname = _qualified_name(file_path, schema, name)
        tbl_qname = _canonical_name(tbl_schema, tbl_name)
        canon = _canonical_name(schema, name)
        line_end = line_start + batch.count("\n")

        extra = {
            "canonical_name": canon,
            "original_name": raw_name,
        }

        trig_node = NodeInfo(
            kind="Trigger",
            name=f"{schema}.{name}",
            file_path=file_path,
            line_start=line_start,
            line_end=line_end,
            language="sybase",
            parent_name=schema,
            extra=extra,
        )
        nodes.append(trig_node)
        edges.append(EdgeInfo(
            kind="CONTAINS",
            source=file_path,
            target=qname,
            file_path=file_path,
            line=line_start,
        ))
        edges.append(EdgeInfo(
            kind="TRIGGERS_ON",
            source=qname,
            target=tbl_qname,
            file_path=file_path,
            line=line_start,
        ))

        body_edges, is_partial, err = _parse_body(body, qname, file_path)
        if is_partial:
            trig_node.extra["lineage"] = "partial"
            trig_node.extra["sqlglot_error"] = err[:500]
        edges.extend(body_edges)
        return

    # -----------------------------------------------------------------------
    # CREATE TABLE
    # -----------------------------------------------------------------------
    m = _TABLE_RE.match(batch)
    if m:
        raw_name, col_block = m.group(1), m.group(2)
        schema, name = _normalize_sybase_name(raw_name, default_schema)
        qname = _qualified_name(file_path, schema, name)
        canon = _canonical_name(schema, name)
        line_end = line_start + batch.count("\n")

        tbl_node = NodeInfo(
            kind="Table",
            name=f"{schema}.{name}",
            file_path=file_path,
            line_start=line_start,
            line_end=line_end,
            language="sybase",
            parent_name=schema,
            extra={
                "canonical_name": canon,
                "original_name": raw_name,
            },
        )
        nodes.append(tbl_node)
        edges.append(EdgeInfo(
            kind="CONTAINS",
            source=file_path,
            target=qname,
            file_path=file_path,
            line=line_start,
        ))

        # Column nodes
        col_names = _parse_columns(col_block)
        for col_name in col_names:
            parent_ref = f"{schema}.{name}"
            col_qname = _qualified_name(file_path, schema, col_name, parent=parent_ref)
            col_canon = _canonical_name(schema, col_name, parent=parent_ref)
            col_node = NodeInfo(
                kind="Column",
                name=col_name,
                file_path=file_path,
                line_start=line_start,
                line_end=line_start,
                language="sybase",
                parent_name=parent_ref,
                extra={"canonical_name": col_canon},
            )
            nodes.append(col_node)
            edges.append(EdgeInfo(
                kind="CONTAINS",
                source=qname,
                target=col_qname,
                file_path=file_path,
                line=line_start,
            ))
        return

    # -----------------------------------------------------------------------
    # CREATE VIEW
    # -----------------------------------------------------------------------
    m = _VIEW_RE.match(batch)
    if m:
        raw_name, body = m.group(1), m.group(2)
        schema, name = _normalize_sybase_name(raw_name, default_schema)
        qname = _qualified_name(file_path, schema, name)
        canon = _canonical_name(schema, name)
        line_end = line_start + batch.count("\n")

        view_node = NodeInfo(
            kind="View",
            name=f"{schema}.{name}",
            file_path=file_path,
            line_start=line_start,
            line_end=line_end,
            language="sybase",
            parent_name=schema,
            extra={
                "canonical_name": canon,
                "original_name": raw_name,
            },
        )
        nodes.append(view_node)
        edges.append(EdgeInfo(
            kind="CONTAINS",
            source=file_path,
            target=qname,
            file_path=file_path,
            line=line_start,
        ))

        body_edges, is_partial, err = _parse_body(body, qname, file_path)
        if is_partial:
            view_node.extra["lineage"] = "partial"
            view_node.extra["sqlglot_error"] = err[:500]
        edges.extend(body_edges)
        return


# ---------------------------------------------------------------------------
# Proc-name set extraction (for consumer scanner)
# ---------------------------------------------------------------------------

def extract_proc_names(nodes: list[NodeInfo]) -> set[str]:
    """Build the set of known proc/function names from a parsed Sybase graph.

    Returns both schema-qualified forms (``dbo.usp_Foo``) and bare names
    (``usp_Foo``) so the consumer scanner can match either form.
    """
    names: set[str] = set()
    for node in nodes:
        if node.kind in ("StoredProc", "SqlFunction"):
            # node.name is already "schema.name" (lower-case)
            names.add(node.name)
            # Also add bare name (after the dot)
            parts = node.name.split(".", 1)
            if len(parts) == 2:
                names.add(parts[1])
    return names
