import os
import uuid
from typing import Dict, List, Optional, Set
from .ast_nodes import (
    AggCall, BetweenExpr, CellRef, ColumnDef, ColumnRef, CompareExpr,
    DotCmdStmt, DropTableStmt, Expr, ForeignKeySpec, GroupExpr, InExpr,
    IndexStmt, InsertStmt, LikeExpr, Literal, NotExpr, NullCheckExpr,
    RemoveStmt, SelectStmt, TableStmt, TxnStmt, UpdateStmt, VarAssignStmt,
    VarRef,
)
from .errors import SqliptError

AGG_FUNCS = {"COUNT", "SUM", "AVG", "MIN", "MAX"}
FK_ACTIONS = {"CASCADE", "SET NULL", "RESTRICT", "NO ACTION"}


def safe_sql_string(val: str) -> str:
    # Loại bỏ null byte để tránh cắt chuỗi ở C/SQLite driver, escape nháy đơn
    cleaned = val.replace("\x00", "")
    return "'" + cleaned.replace("'", "''") + "'"


def fmt_lit(val: Literal, line: int = 1, col: int = 1) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, bool):
        raise SqliptError(line, col, "invalid literal type")
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val != val or val in (float("inf"), float("-inf")):
            raise SqliptError(line, col, "invalid float literal")
        return repr(val)
    if isinstance(val, str):
        return safe_sql_string(val)
    raise SqliptError(line, col, "unsupported literal")


def _base_type(sql_type: str) -> str:
    t = sql_type.upper().split("(", 1)[0].strip()
    if t in ("INT", "INTEGER", "BIGINT", "SMALLINT", "TINYINT"):
        return "INT"
    if t in ("REAL", "FLOAT", "DOUBLE"):
        return "REAL"
    return "TEXT"


class CodeGen:
    def __init__(self, sqlite_opt: bool = True, session_id: Optional[str] = None):
        self.sqlite_opt = sqlite_opt
        self.session_id = session_id or f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
        self.schemas: Dict[str, List[ColumnDef]] = {}
        self.const_vars: Dict[str, Literal] = {}
        self.db_vars: Set[str] = set()
        self.var_table_used = False

    def _var_table_name(self) -> str:
        return f"__VAR_{self.session_id}__"

    def _require_table(self, name: str, line: int, col: int) -> List[ColumnDef]:
        if name not in self.schemas:
            raise SqliptError(line, col, f"unknown table {name}")
        return self.schemas[name]

    def _require_column(self, table: str, name: str, line: int, col: int) -> None:
        names = {c.name.lower() for c in self._require_table(table, line, col)}
        if name.lower() not in names and name.lower() != "rowid":
            raise SqliptError(line, col, f"unknown column {name} in {table}")

    def _pk_name(self, table: str, line: int, col: int) -> str:
        pk = next((c.name for c in self._require_table(table, line, col) if c.is_pk), None)
        if pk is None:
            raise SqliptError(line, col, f"table {table} has no primary key")
        return pk

    def _check_names(self, expr, table: str, aliases: Set[str], line: int, col: int) -> None:
        """Kiểm tra tên cột/biến trong một điều kiện."""
        if isinstance(expr, str):
            return
        if isinstance(expr, ColumnRef):
            if expr.name not in aliases:
                self._require_column(table, expr.name, line, col)
        elif isinstance(expr, VarRef):
            if expr.name not in self.const_vars and expr.name not in self.db_vars:
                # Không phải biến: cho phép so sánh cột với cột
                self._require_column(table, expr.name, line, col)
        elif isinstance(expr, AggCall):
            if expr.arg != "*":
                self._require_column(table, expr.arg, line, col)
        elif isinstance(expr, GroupExpr):
            for p in expr.parts:
                self._check_names(p, table, aliases, line, col)
        elif isinstance(expr, NotExpr):
            self._check_names(expr.expr, table, aliases, line, col)
        elif isinstance(expr, CompareExpr):
            for e in (expr.left, expr.right):
                self._check_names(e, table, aliases, line, col)
        elif isinstance(expr, BetweenExpr):
            for e in (expr.left, expr.low, expr.high):
                self._check_names(e, table, aliases, line, col)
        elif isinstance(expr, InExpr):
            for e in [expr.left, *expr.items]:
                self._check_names(e, table, aliases, line, col)
        elif isinstance(expr, (LikeExpr, NullCheckExpr)):
            self._check_names(expr.left, table, aliases, line, col)

    def _check_values(self, values: List, line: int, col: int) -> None:
        for v in values:
            if isinstance(v, VarRef) and v.name not in self.const_vars and v.name not in self.db_vars:
                raise SqliptError(line, col, f"undefined variable {v.name}")

    def _check_value_type(self, col_def: ColumnDef, val: Expr, line: int, col: int) -> None:
        if isinstance(
            val,
            (VarRef, CellRef),
        ):
            return
        if val is None:
            if col_def.not_null or (col_def.is_pk and col_def.data_type != "INT"):
                raise SqliptError(line, col, f"NULL violates NOT NULL on {col_def.name}")
            return
        expected = _base_type(col_def.data_type)
        if expected == "INT" and not isinstance(val, int):
            raise SqliptError(line, col, f"type mismatch for {col_def.name}: expected INT")
        if expected == "REAL" and not isinstance(val, (int, float)):
            raise SqliptError(line, col, f"type mismatch for {col_def.name}: expected REAL")
        if expected == "TEXT" and not isinstance(val, str):
            raise SqliptError(line, col, f"type mismatch for {col_def.name}: expected TEXT")

    def generate(self, stmts: List, optimize_write_tx: bool = True) -> str:
        out: List[str] = []

        if self.sqlite_opt:
            out.extend([
                "PRAGMA journal_mode = WAL;",
                "PRAGMA synchronous = NORMAL;",
                "PRAGMA foreign_keys = ON;",
                "PRAGMA temp_store = MEMORY;",
                "PRAGMA cache_size = -65536;",
            ])

        # Người dùng tự quản lý transaction thì không bọc thêm (SQLite không cho lồng)
        has_user_tx = any(isinstance(s, TxnStmt) for s in stmts)
        write_count = sum(1 for s in stmts if isinstance(s, (InsertStmt, UpdateStmt, RemoveStmt)))
        in_tx = False
        if self.sqlite_opt and optimize_write_tx and write_count >= 2 and not has_user_tx:
            out.append("BEGIN IMMEDIATE;")
            in_tx = True

        for stmt in stmts:
            if isinstance(stmt, DotCmdStmt):
                out.append(stmt.raw)
            elif isinstance(stmt, TxnStmt):
                out.append(f"{stmt.kind};")
            elif isinstance(stmt, TableStmt):
                out.append(self.gen_table(stmt))
            elif isinstance(stmt, DropTableStmt):
                self.schemas.pop(stmt.table, None)
                out.append(f"DROP TABLE IF EXISTS {stmt.table};")
            elif isinstance(stmt, IndexStmt):
                out.append(self.gen_index(stmt))
            elif isinstance(stmt, VarAssignStmt):
                out.extend(self.gen_var_assign(stmt))
            elif isinstance(stmt, InsertStmt):
                out.append(self.gen_insert(stmt))
            elif isinstance(stmt, SelectStmt):
                out.append(self.gen_select(stmt))
            elif isinstance(stmt, UpdateStmt):
                out.append(self.gen_update(stmt))
            elif isinstance(stmt, RemoveStmt):
                out.append(self.gen_remove(stmt))

        if in_tx:
            out.append("COMMIT;")

        if self.var_table_used:
            out.append(f"DROP TABLE IF EXISTS {self._var_table_name()};")

        return "\n".join(out) + ("\n" if out else "")

    def fmt_expr(self, expr: Expr, line: int = 1, col: int = 1) -> str:
        if isinstance(expr, ColumnRef):
            return expr.name
        if isinstance(expr, GroupExpr):
            chunks = [p if isinstance(p, str) else self.fmt_expr(p, line, col) for p in expr.parts]
            return "(" + " ".join(chunks) + ")"
        if isinstance(expr, NotExpr):
            return f"(NOT {self.fmt_expr(expr.expr, line, col)})"
        if isinstance(expr, VarRef):
            if expr.name in self.const_vars:
                return fmt_lit(self.const_vars[expr.name], line, col)
            if expr.name not in self.db_vars:
                return expr.name  # tên cột (đã kiểm tra trước đó)
            vt = self._var_table_name()
            key = safe_sql_string(f"{self.session_id}:{expr.name}")
            return (
                f"(SELECT CASE kind "
                f"WHEN 'INT' THEN CAST(num_val AS INTEGER) "
                f"WHEN 'REAL' THEN num_val "
                f"WHEN 'NULL' THEN NULL "
                f"ELSE text_val END FROM {vt} WHERE var_key = {key})"
            )
        if isinstance(expr, CellRef):
            pk = self._pk_name(expr.table, expr.line, expr.col_pos)
            self._require_column(expr.table, expr.col, expr.line, expr.col_pos)
            return f"(SELECT {expr.col} FROM {expr.table} WHERE {pk} = {fmt_lit(expr.pk_val, line, col)})"
        if isinstance(expr, CompareExpr):
            return f"({self.fmt_expr(expr.left, line, col)} {expr.op} {self.fmt_expr(expr.right, line, col)})"
        if isinstance(expr, LikeExpr):
            kw = "NOT LIKE" if expr.negated else "LIKE"
            return f"({self.fmt_expr(expr.left, line, col)} {kw} {safe_sql_string(expr.pattern)} ESCAPE '\\')"
        if isinstance(expr, InExpr):
            kw = "NOT IN" if expr.negated else "IN"
            items_sql = ", ".join(self.fmt_expr(it, line, col) for it in expr.items)
            return f"({self.fmt_expr(expr.left, line, col)} {kw} ({items_sql}))"
        if isinstance(expr, BetweenExpr):
            kw = "NOT BETWEEN" if expr.negated else "BETWEEN"
            return (
                f"({self.fmt_expr(expr.left, line, col)} {kw} "
                f"{self.fmt_expr(expr.low, line, col)} AND {self.fmt_expr(expr.high, line, col)})"
            )
        if isinstance(expr, NullCheckExpr):
            kw = "IS NOT NULL" if expr.is_not else "IS NULL"
            return f"({self.fmt_expr(expr.left, line, col)} {kw})"
        if isinstance(expr, AggCall):
            fn = expr.func.upper()
            if fn not in AGG_FUNCS:
                raise SqliptError(line, col, f"unknown aggregate {expr.func}")
            return f"{fn}({expr.arg})"
        return fmt_lit(expr, line, col)

    def gen_table(self, stmt: TableStmt) -> str:
        if stmt.name in self.schemas:
            raise SqliptError(stmt.line, stmt.col, f"table {stmt.name} already declared")
        seen: Set[str] = set()
        for c in stmt.columns:
            if c.name.lower() in seen:
                raise SqliptError(c.line, c.col, f"duplicate column {c.name}")
            seen.add(c.name.lower())
        if sum(c.is_pk for c in stmt.columns) > 1:
            raise SqliptError(stmt.line, stmt.col, "only one primary key is supported")
        self.schemas[stmt.name] = stmt.columns
        lines: List[str] = []
        fk_clauses: List[str] = []

        for c in stmt.columns:
            # Chỉ 'INTEGER PRIMARY KEY' mới tự tăng id trong SQLite
            sql_type = "INTEGER" if c.is_pk and c.data_type == "INT" else c.data_type
            parts = [c.name, sql_type]
            if c.is_pk:
                parts.append("PRIMARY KEY")
            if c.not_null:
                parts.append("NOT NULL")
            if c.unique:
                parts.append("UNIQUE")
            if c.default is not None:
                parts.append(f"DEFAULT {fmt_lit(c.default, c.line, c.col)}")
            if c.check_expr:
                parts.append(f"CHECK ({c.check_expr})")
            lines.append("    " + " ".join(parts))

            if c.fk:
                fk: ForeignKeySpec = c.fk
                clause = f"FOREIGN KEY ({c.name}) REFERENCES {fk.ref_table}({fk.ref_col})"
                if fk.on_delete:
                    act = fk.on_delete.upper()
                    if act not in FK_ACTIONS:
                        raise SqliptError(c.line, c.col, f"invalid ON DELETE {fk.on_delete}")
                    clause += f" ON DELETE {act}"
                if fk.on_update:
                    act = fk.on_update.upper()
                    if act not in FK_ACTIONS:
                        raise SqliptError(c.line, c.col, f"invalid ON UPDATE {fk.on_update}")
                    clause += f" ON UPDATE {act}"
                fk_clauses.append("    " + clause)

        for chk in stmt.table_checks:
            lines.append(f"    CHECK ({chk})")
        lines.extend(fk_clauses)
        return f"CREATE TABLE {stmt.name} (\n" + ",\n".join(lines) + "\n);"

    def gen_index(self, stmt: IndexStmt) -> str:
        if stmt.action == "DROP":
            return f"DROP INDEX IF EXISTS {stmt.name};"
        assert stmt.table is not None
        self._require_table(stmt.table, stmt.line, stmt.col)
        for c in stmt.columns:
            self._require_column(stmt.table, c, stmt.line, stmt.col)
        uniq = "UNIQUE " if stmt.unique else ""
        cols_sql = ", ".join(stmt.columns)
        return f"CREATE {uniq}INDEX IF NOT EXISTS {stmt.name} ON {stmt.table} ({cols_sql});"

    def gen_var_assign(self, stmt: VarAssignStmt) -> List[str]:
        if isinstance(stmt.value, (int, float, str)) or stmt.value is None:
            self.const_vars[stmt.name] = stmt.value
            self.db_vars.discard(stmt.name)
            return []

        self._check_values([stmt.value], stmt.line, stmt.col)
        # Sinh biểu thức TRƯỚC khi đổi trạng thái biến (hỗ trợ x = x)
        expr_sql = self.fmt_expr(stmt.value, stmt.line, stmt.col)

        vt = self._var_table_name()
        lines: List[str] = []
        if not self.var_table_used:
            # num_val không khai báo kiểu để số nguyên lớn không bị ép sang REAL
            lines.append(
                f"CREATE TEMP TABLE {vt} ("
                f"var_key TEXT PRIMARY KEY, kind TEXT NOT NULL, num_val, text_val TEXT);"
            )
            self.var_table_used = True

        self.const_vars.pop(stmt.name, None)
        self.db_vars.add(stmt.name)
        key = safe_sql_string(f"{self.session_id}:{stmt.name}")

        lines.append(
            f"INSERT OR REPLACE INTO {vt} (var_key, kind, num_val, text_val) "
            f"SELECT {key}, "
            f"CASE typeof(v) WHEN 'integer' THEN 'INT' WHEN 'real' THEN 'REAL' "
            f"WHEN 'null' THEN 'NULL' ELSE 'TEXT' END, "
            f"CASE typeof(v) WHEN 'integer' THEN v WHEN 'real' THEN v ELSE NULL END, "
            f"CASE typeof(v) WHEN 'null' THEN NULL ELSE CAST(v AS TEXT) END "
            f"FROM (SELECT {expr_sql} AS v);"
        )
        return lines

    def gen_insert(self, stmt: InsertStmt) -> str:
        cols = self._require_table(stmt.table, stmt.line, stmt.col)
        self._check_values(stmt.values, stmt.line, stmt.col)
        if stmt.replace:
            if len(stmt.values) != len(cols):
                raise SqliptError(stmt.line, stmt.col, "column count mismatch in replace")
            for c_def, val in zip(cols, stmt.values):
                self._check_value_type(c_def, val, stmt.line, stmt.col)
            vals_sql = ", ".join(self.fmt_expr(v, stmt.line, stmt.col) for v in stmt.values)
            return f"INSERT OR REPLACE INTO {stmt.table} VALUES ({vals_sql});"

        # Chỉ khóa chính INT được tự sinh; khóa kiểu khác phải truyền vào
        target_cols = [c for c in cols if not (c.is_pk and c.data_type == "INT")]
        if len(stmt.values) != len(target_cols):
            raise SqliptError(stmt.line, stmt.col, "column count mismatch in append")
        for c_def, val in zip(target_cols, stmt.values):
            self._check_value_type(c_def, val, stmt.line, stmt.col)

        col_names = ", ".join(c.name for c in target_cols)
        vals_sql = ", ".join(self.fmt_expr(v, stmt.line, stmt.col) for v in stmt.values)
        return f"INSERT INTO {stmt.table} ({col_names}) VALUES ({vals_sql});"

    def _fmt_clause(self, prefix: str, parts: List, line: int, col: int) -> str:
        if not parts:
            return ""
        chunks: List[str] = []
        for p in parts:
            if isinstance(p, str):
                chunks.append(p.upper())
            else:
                chunks.append(self.fmt_expr(p, line, col))
        return f" {prefix} " + " ".join(chunks)

    def gen_select(self, stmt: SelectStmt) -> str:
        cols = self._require_table(stmt.table, stmt.line, stmt.col)
        valid_cols = {c.name.lower() for c in cols}
        aliases: Set[str] = set()

        dist = "DISTINCT " if stmt.distinct else ""
        proj: List[str] = []
        for item in stmt.select_items:
            if isinstance(item, AggCall):
                fn = item.func.upper()
                if fn not in AGG_FUNCS:
                    raise SqliptError(stmt.line, stmt.col, f"unknown aggregate {item.func}")
                if item.arg != "*":
                    self._require_column(stmt.table, item.arg, stmt.line, stmt.col)
                expr = f"{fn}({item.arg})"
                if item.alias:
                    aliases.add(item.alias)
                    proj.append(f"{expr} AS {item.alias}")
                else:
                    proj.append(expr)
            elif item.lower() in valid_cols or item.lower() in ("*", "rowid"):
                proj.append(item)
            else:
                raise SqliptError(stmt.line, stmt.col, f"unknown column {item} in {stmt.table}")

        sql = f"SELECT {dist}{', '.join(proj)} FROM {stmt.table}"
        for p in stmt.where_parts:
            self._check_names(p, stmt.table, set(), stmt.line, stmt.col)
        for p in stmt.having_parts:
            self._check_names(p, stmt.table, aliases, stmt.line, stmt.col)
        sql += self._fmt_clause("WHERE", stmt.where_parts, stmt.line, stmt.col)
        if stmt.group_by:
            for g in stmt.group_by:
                if g.lower() not in valid_cols and g not in aliases:
                    raise SqliptError(stmt.line, stmt.col, f"unknown column {g} in GROUP BY")
            sql += " GROUP BY " + ", ".join(stmt.group_by)
        sql += self._fmt_clause("HAVING", stmt.having_parts, stmt.line, stmt.col)
        if stmt.order_by:
            col_name, direction = stmt.order_by
            if col_name not in aliases:
                self._require_column(stmt.table, col_name, stmt.line, stmt.col)
            sql += f" ORDER BY {col_name} {direction.upper()}"
        if stmt.limit is not None:
            sql += f" LIMIT {stmt.limit}"
        if stmt.offset is not None:
            if stmt.limit is None:
                sql += " LIMIT -1"  # SQLite bắt buộc có LIMIT trước OFFSET
            sql += f" OFFSET {stmt.offset}"
        return sql + ";"

    def gen_update(self, stmt: UpdateStmt) -> str:
        cols = self._require_table(stmt.table, stmt.line, stmt.col)
        self._check_values(stmt.values, stmt.line, stmt.col)
        for p in stmt.where_parts:
            self._check_names(p, stmt.table, set(), stmt.line, stmt.col)
        target_cols = [c for c in cols if not c.is_pk]
        if len(stmt.values) != len(target_cols):
            raise SqliptError(stmt.line, stmt.col, "column count mismatch in update")
        for c_def, val in zip(target_cols, stmt.values):
            self._check_value_type(c_def, val, stmt.line, stmt.col)

        set_sql = ", ".join(
            f"{c.name} = {self.fmt_expr(v, stmt.line, stmt.col)}"
            for c, v in zip(target_cols, stmt.values)
        )
        if stmt.pk_val is not None:
            pk = self._pk_name(stmt.table, stmt.line, stmt.col)
            return f"UPDATE {stmt.table} SET {set_sql} WHERE {pk} = {fmt_lit(stmt.pk_val, stmt.line, stmt.col)};"
        if not stmt.where_parts:  # ví dụ hs[null].#update(...)
            raise SqliptError(stmt.line, stmt.col, "missing key or condition")
        return f"UPDATE {stmt.table} SET {set_sql}{self._fmt_clause('WHERE', stmt.where_parts, stmt.line, stmt.col)};"

    def gen_remove(self, stmt: RemoveStmt) -> str:
        self._require_table(stmt.table, stmt.line, stmt.col)
        if stmt.pk_val is not None:
            pk = self._pk_name(stmt.table, stmt.line, stmt.col)
            return f"DELETE FROM {stmt.table} WHERE {pk} = {fmt_lit(stmt.pk_val, stmt.line, stmt.col)};"
        if not stmt.where_parts:  # không bao giờ sinh DELETE cả bảng ngoài ý muốn
            raise SqliptError(stmt.line, stmt.col, "missing key or condition")
        for p in stmt.where_parts:
            self._check_names(p, stmt.table, set(), stmt.line, stmt.col)
        return f"DELETE FROM {stmt.table}{self._fmt_clause('WHERE', stmt.where_parts, stmt.line, stmt.col)};"
