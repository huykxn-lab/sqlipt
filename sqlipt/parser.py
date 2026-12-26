from typing import List, Optional, Union
from .ast_nodes import (
    AggCall, BetweenExpr, CellRef, ColumnDef, ColumnRef, CompareExpr,
    DotCmdStmt, DropTableStmt, Expr, GroupExpr, NotExpr, TxnStmt, ForeignKeySpec, InExpr, IndexStmt, InsertStmt, LikeExpr,
    Literal, NullCheckExpr, RemoveStmt, SelectStmt, TableStmt,
    UpdateStmt, VarAssignStmt, VarRef,
)
from .errors import SqliptError
from .lexer import Token

AGG_FUNCS = {"COUNT", "SUM", "AVG", "MIN", "MAX"}


class Parser:
    def __init__(self, tokens: List[Token]):
        self.tokens = tokens
        self.pos = 0

    @property
    def cur(self) -> Token:
        return self.tokens[self.pos]

    def peek(self, offset: int = 1) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def eat(self, kind: str) -> Token:
        tok = self.cur
        if tok.kind != kind:
            raise SqliptError(tok.line, tok.col, f"expected {kind}, got {tok.kind}")
        self.pos += 1
        return tok

    def _is_eq(self, tok: Token) -> bool:
        return (tok.kind == "CMP" and tok.value == "=") or tok.kind == "EQ"

    def _is_star(self, tok: Token) -> bool:
        return tok.kind == "STAR" or (tok.kind == "CMP" and tok.value == "*")

    def eat_eq(self) -> Token:
        tok = self.cur
        if not self._is_eq(tok):
            raise SqliptError(tok.line, tok.col, f"expected '=', got {tok.kind}")
        self.pos += 1
        return tok

    def match_ident(self, *names: str) -> Optional[Token]:
        if self.cur.kind == "IDENT" and self.cur.value.lower() in {n.lower() for n in names}:
            tok = self.cur
            self.pos += 1
            return tok
        return None

    def skip_newlines(self) -> None:
        while self.cur.kind == "NEWLINE":
            self.pos += 1

    def parse(self) -> List:
        stmts = []
        self._skip_separators()
        while self.cur.kind != "EOF":
            stmts.append(self.parse_stmt())
            if self.cur.kind not in ("NEWLINE", "SEMI", "EOF"):
                raise SqliptError(self.cur.line, self.cur.col, "expected newline or ';'")
            self._skip_separators()
        return stmts

    def _skip_separators(self) -> None:
        while self.cur.kind in ("NEWLINE", "SEMI"):
            self.pos += 1

    def parse_stmt(self):
        tok = self.cur
        if tok.kind == "DOT_CMD":
            self.pos += 1
            return DotCmdStmt(raw=tok.value)
        if tok.kind in ("KW_BEGIN", "KW_COMMIT", "KW_ROLLBACK"):
            self.pos += 1
            return TxnStmt(kind=tok.value.upper(), line=tok.line, col=tok.col)
        if tok.kind == "KW_TABLE":
            return self.parse_table()
        if tok.kind == "KW_DROP":
            return self.parse_drop()
        if tok.kind == "IDENT" and tok.value.lower() == "index":
            return self.parse_create_index(unique=False)
        if tok.kind == "IDENT" and tok.value.lower() == "uindex":
            return self.parse_create_index(unique=True)
        if tok.kind == "IDENT" and self._is_eq(self.peek()):
            return self.parse_var_assign()
        return self.parse_table_op()

    def parse_literal(self) -> Literal:
        tok = self.cur
        if tok.kind == "IDENT" and tok.value.lower() == "null":
            self.pos += 1
            return None
        if tok.kind == "NUMBER":
            self.pos += 1
            return float(tok.value) if "." in tok.value else int(tok.value)
        if tok.kind == "STRING":
            self.pos += 1
            return tok.value
        raise SqliptError(tok.line, tok.col, "expected literal")

    def parse_table(self) -> TableStmt:
        start = self.eat("KW_TABLE")
        name = self.eat("IDENT").value
        self.eat_eq()
        cols = [self.parse_col_def()]
        checks: List[str] = []
        while self.cur.kind == "COMMA":
            self.eat("COMMA")
            if self.match_ident("check"):
                self.eat("LPAREN")
                checks.append(self._read_balanced_text())
                self.eat("RPAREN")
                return self._finish_table_checks(start, name, cols, checks)
            cols.append(self.parse_col_def())
        return TableStmt(name=name, columns=cols, table_checks=checks, line=start.line, col=start.col)

    def _finish_table_checks(
        self, start: Token, name: str, cols: List[ColumnDef], checks: List[str]
    ) -> TableStmt:
        while self.cur.kind == "COMMA":
            self.eat("COMMA")
            if self.match_ident("check"):
                self.eat("LPAREN")
                checks.append(self._read_balanced_text())
                self.eat("RPAREN")
            else:
                raise SqliptError(self.cur.line, self.cur.col, "expected check clause")
        return TableStmt(name=name, columns=cols, table_checks=checks, line=start.line, col=start.col)

    def _read_balanced_text(self) -> str:
        depth = 1
        parts: List[str] = []
        while self.cur.kind != "EOF" and depth > 0:
            if self.cur.kind == "LPAREN":
                depth += 1
                parts.append("(")
                self.pos += 1
            elif self.cur.kind == "RPAREN":
                depth -= 1
                if depth == 0:
                    break
                parts.append(")")
                self.pos += 1
            elif self.cur.kind == "STRING":
                parts.append("'" + self.cur.value.replace("'", "''") + "'")
                self.pos += 1
            else:
                parts.append(self.cur.value)
                self.pos += 1
        return " ".join(parts)

    def parse_col_def(self) -> ColumnDef:
        dtype_tok = self.eat("IDENT")
        dtype = dtype_tok.value.lower()
        if dtype == "char":
            self.eat("LBRACKET")
            size = self.eat("NUMBER").value
            self.eat("RBRACKET")
            sql_type = f"CHAR({size})"
        elif dtype in ("int", "integer"):
            sql_type = "INT"
        elif dtype in ("real", "float"):
            sql_type = "REAL"
        elif dtype == "text":
            sql_type = "TEXT"
        else:
            raise SqliptError(dtype_tok.line, dtype_tok.col, "unknown type")

        self.eat("DOT")
        col_name = self.eat("IDENT").value

        is_pk = False
        not_null = False
        unique = False
        default: Optional[Literal] = None
        check_expr: Optional[str] = None
        fk: Optional[ForeignKeySpec] = None

        while self.cur.kind == "DOT":
            self.eat("DOT")
            attr_tok = self.eat("IDENT")
            attr = attr_tok.value.lower()
            if attr == "prikey":
                is_pk = True
            elif attr == "notnull":
                not_null = True
            elif attr == "unique":
                unique = True
            elif attr == "default":
                self.eat("LPAREN")
                default = self.parse_literal()
                self.eat("RPAREN")
            elif attr == "check":
                self.eat("LPAREN")
                check_expr = self._read_balanced_text()
                self.eat("RPAREN")
            elif attr == "fk":
                fk = self._parse_fk_spec(attr_tok)
            else:
                raise SqliptError(attr_tok.line, attr_tok.col, "unknown attr")

        return ColumnDef(
            data_type=sql_type, name=col_name, is_pk=is_pk, not_null=not_null,
            unique=unique, default=default, check_expr=check_expr, fk=fk,
            line=dtype_tok.line, col=dtype_tok.col,
        )

    def _parse_fk_spec(self, tok: Token) -> ForeignKeySpec:
        self.eat("LPAREN")
        ref_table = self.eat("IDENT").value
        self.eat("DOT")
        ref_col = self.eat("IDENT").value
        on_delete: Optional[str] = None
        on_update: Optional[str] = None
        while self.cur.kind == "COMMA":
            self.eat("COMMA")
            key = self.eat("IDENT").value.lower()
            self.eat_eq()
            val = self._parse_fk_action()
            if key == "on_delete":
                on_delete = val
            elif key == "on_update":
                on_update = val
            else:
                raise SqliptError(tok.line, tok.col, "unknown fk option")
        self.eat("RPAREN")
        return ForeignKeySpec(
            ref_table=ref_table, ref_col=ref_col, on_delete=on_delete, on_update=on_update
        )

    def _parse_fk_action(self) -> str:
        parts = [self.eat("IDENT").value.upper()]
        if self.cur.kind == "IDENT" and self.cur.value.lower() in ("null", "action"):
            parts.append(self.eat("IDENT").value.upper())
        return " ".join(parts)

    def parse_drop(self):
        start = self.eat("KW_DROP")
        if self.cur.kind == "KW_TABLE":
            self.pos += 1
            name = self.eat("IDENT").value
            return DropTableStmt(table=name, line=start.line, col=start.col)
        if self.match_ident("index"):
            name = self.eat("IDENT").value
            return IndexStmt(action="DROP", name=name, line=start.line, col=start.col)
        raise SqliptError(start.line, start.col, "unsupported drop target")

    def parse_create_index(self, unique: bool) -> IndexStmt:
        start = self.eat("IDENT")
        idx_name = self.eat("IDENT").value
        self.eat_eq()
        table = self.eat("IDENT").value
        self.eat("LPAREN")
        cols = [self.eat("IDENT").value]
        while self.cur.kind == "COMMA":
            self.eat("COMMA")
            cols.append(self.eat("IDENT").value)
        self.eat("RPAREN")
        return IndexStmt(
            action="CREATE", name=idx_name, table=table, columns=cols,
            unique=unique, line=start.line, col=start.col,
        )

    def parse_var_assign(self) -> VarAssignStmt:
        name_tok = self.eat("IDENT")
        self.eat_eq()
        val = self.parse_rhs_expr()
        return VarAssignStmt(name=name_tok.value, value=val, line=name_tok.line, col=name_tok.col)

    def parse_rhs_expr(self) -> Expr:
        tok = self.cur
        if tok.kind == "IDENT" and tok.value.lower() != "null" and self.peek().kind == "LBRACKET":
            table = self.eat("IDENT").value
            self.eat("LBRACKET")
            pk_val = self.parse_literal()
            self.eat("RBRACKET")
            self.eat("DOT")
            col_name = self.eat("IDENT").value
            return CellRef(table=table, pk_val=pk_val, col=col_name, line=tok.line, col_pos=tok.col)
        if tok.kind == "IDENT" and tok.value.lower() != "null":
            self.pos += 1
            return VarRef(name=tok.value, line=tok.line, col=tok.col)
        return self.parse_literal()

    def parse_expr_list(self) -> List[Expr]:
        self.eat("LPAREN")
        items: List[Expr] = []
        if self.cur.kind != "RPAREN":
            items.append(self.parse_rhs_expr())
            while self.cur.kind == "COMMA":
                self.eat("COMMA")
                items.append(self.parse_rhs_expr())
        self.eat("RPAREN")
        return items

    def _parse_cond_chain(self) -> List[Union[Expr, str]]:
        parts: List[Union[Expr, str]] = [self._parse_single_cond()]
        while self.cur.kind in ("KW_AND", "KW_OR"):
            conj = "AND" if self.cur.kind == "KW_AND" else "OR"
            self.pos += 1
            parts.append(conj)
            parts.append(self._parse_single_cond())
        return parts

    def parse_where_parts(self) -> List[Union[Expr, str]]:
        self.eat("LPAREN")
        if self.cur.kind == "RPAREN":
            tok = self.cur
            # Điều kiện rỗng sẽ biến remove_where() thành xóa cả bảng
            raise SqliptError(tok.line, tok.col, "empty condition")
        parts = self._parse_cond_chain()
        self.eat("RPAREN")
        return parts

    def _parse_single_cond(self) -> Expr:
        if self.cur.kind == "KW_NOT":
            self.pos += 1
            return NotExpr(self._parse_single_cond())

        if self.cur.kind == "LPAREN":
            self.eat("LPAREN")
            parts = self._parse_cond_chain()
            self.eat("RPAREN")
            return GroupExpr(parts)

        left_tok = self.cur
        left: Expr
        if (left_tok.kind == "IDENT" and left_tok.value.upper() in AGG_FUNCS
                and self.peek().kind == "LPAREN"):
            left = self._parse_select_item()  # dùng trong having
        else:
            left = ColumnRef(name=self.eat("IDENT").value, line=left_tok.line, col=left_tok.col)

        negated = False
        if self.cur.kind == "KW_NOT":
            negated = True
            self.pos += 1

        if self.match_ident("like"):
            pat = self.eat("STRING").value
            return LikeExpr(left=left, pattern=pat, negated=negated)

        if self.match_ident("in"):
            items = self.parse_expr_list()
            return InExpr(left=left, items=items, negated=negated)

        if self.match_ident("between"):
            low = self.parse_rhs_expr()
            self.eat("KW_AND")
            high = self.parse_rhs_expr()
            return BetweenExpr(left=left, low=low, high=high, negated=negated)

        if negated:
            raise SqliptError(self.cur.line, self.cur.col, "expected like, in or between after not")

        if self.match_ident("is"):
            is_not = False
            if self.cur.kind == "KW_NOT":
                is_not = True
                self.pos += 1
            null_tok = self.eat("IDENT")
            if null_tok.value.lower() != "null":
                raise SqliptError(null_tok.line, null_tok.col, "expected null")
            return NullCheckExpr(left=left, is_not=is_not)

        op_tok = self.cur
        op = self.eat("CMP").value
        right = self.parse_rhs_expr()
        if right is None:  # '= NULL' trong SQL luôn không khớp dòng nào
            if op == "=":
                return NullCheckExpr(left=left, is_not=False)
            if op in ("!=", "<>"):
                return NullCheckExpr(left=left, is_not=True)
            raise SqliptError(op_tok.line, op_tok.col, f"cannot use {op} with null")
        return CompareExpr(left=left, op=op, right=right)

    def _parse_select_item(self) -> Union[str, AggCall]:
        if self.cur.kind == "STRING":
            return self.eat("STRING").value

        name = self.eat("IDENT").value
        upper = name.upper()
        if self.cur.kind == "LPAREN" and upper in AGG_FUNCS:
            self.eat("LPAREN")
            if self._is_star(self.cur):
                arg = "*"
                self.pos += 1
            else:
                arg = self.eat("IDENT").value
            self.eat("RPAREN")

            alias: Optional[str] = None
            if self.cur.kind == "DOT":
                self.eat("DOT")
                as_tok = self.eat("IDENT")
                if as_tok.value.lower() != "as":
                    raise SqliptError(as_tok.line, as_tok.col, "expected as")
                self.eat("LPAREN")
                alias = self.eat("IDENT").value
                self.eat("RPAREN")
            elif self.match_ident("as"):
                alias = self.eat("IDENT").value
            return AggCall(func=upper, arg=arg, alias=alias)
        return name

    def parse_table_op(self):
        table_tok = self.eat("IDENT")
        table = table_tok.value

        if self.cur.kind == "LBRACKET":
            self.eat("LBRACKET")
            pk_val = self.parse_literal()
            self.eat("RBRACKET")
            self.eat("DOT")
            self.eat("HASH")
            op = self.eat("IDENT").value
            if op == "update":
                vals = self.parse_expr_list()
                return UpdateStmt(table=table, pk_val=pk_val, values=vals, line=table_tok.line, col=table_tok.col)
            if op == "remove":
                return RemoveStmt(table=table, pk_val=pk_val, line=table_tok.line, col=table_tok.col)
            raise SqliptError(self.cur.line, self.cur.col, "unknown row op")

        self.eat("DOT")
        method = self.eat("IDENT").value

        if method == "append":
            return InsertStmt(table=table, values=self.parse_expr_list(), replace=False, line=table_tok.line, col=table_tok.col)
        if method in ("addorrep", "replace"):
            return InsertStmt(table=table, values=self.parse_expr_list(), replace=True, line=table_tok.line, col=table_tok.col)
        if method == "remove_where":
            return RemoveStmt(table=table, pk_val=None, where_parts=self.parse_where_parts(), line=table_tok.line, col=table_tok.col)
        if method == "update_where":
            self.eat("LPAREN")
            vals: List[Expr] = [self.parse_rhs_expr()]
            while self.cur.kind == "COMMA" and self.peek().kind != "LBRACKET":
                self.eat("COMMA")
                vals.append(self.parse_rhs_expr())
            self.eat("COMMA")
            where_parts = self._parse_bracket_where()
            self.eat("RPAREN")
            return UpdateStmt(table=table, pk_val=None, values=vals, where_parts=where_parts, line=table_tok.line, col=table_tok.col)

        if method in ("getall", "select"):
            stmt = SelectStmt(table=table, line=table_tok.line, col=table_tok.col)
            self.eat("LPAREN")
            if self.cur.kind != "RPAREN":
                if self.cur.kind == "LBRACKET":
                    self.eat("LBRACKET")
                    stmt.select_items = [self._parse_select_item()]
                    while self.cur.kind == "COMMA":
                        self.eat("COMMA")
                        stmt.select_items.append(self._parse_select_item())
                    self.eat("RBRACKET")
                    if self.cur.kind == "COMMA":
                        self.eat("COMMA")
                elif self.cur.kind == "IDENT" and self.peek().kind == "COMMA":
                    col = self.eat("IDENT").value
                    self.eat("COMMA")
                    val = self.parse_rhs_expr()
                    left = ColumnRef(col, line=table_tok.line, col=table_tok.col)
                    stmt.where_parts = [
                        NullCheckExpr(left=left) if val is None
                        else CompareExpr(left=left, op="=", right=val)
                    ]
                if self.cur.kind != "RPAREN" and not stmt.where_parts and self.cur.kind == "LBRACKET":
                    stmt.where_parts = self._parse_bracket_where()
            self.eat("RPAREN")

            while True:
                saved = self.pos
                self.skip_newlines()
                if self.cur.kind != "DOT":
                    self.pos = saved
                    break
                self.eat("DOT")
                mod = self.eat("IDENT").value.lower()
                if mod == "distinct":
                    stmt.distinct = True
                elif mod == "where":
                    new_parts = self.parse_where_parts()
                    # Nhiều điều kiện lọc được nối bằng AND
                    stmt.where_parts = (
                        [GroupExpr(stmt.where_parts), "AND", GroupExpr(new_parts)]
                        if stmt.where_parts else new_parts
                    )
                elif mod == "groupby":
                    self.eat("LPAREN")
                    stmt.group_by = [self.eat("IDENT").value]
                    while self.cur.kind == "COMMA":
                        self.eat("COMMA")
                        stmt.group_by.append(self.eat("IDENT").value)
                    self.eat("RPAREN")
                elif mod == "having":
                    stmt.having_parts = self.parse_where_parts()
                elif mod == "orderby":
                    self.eat("LPAREN")
                    col = self.eat("IDENT").value
                    direction = "ASC"
                    if self.cur.kind == "COMMA":
                        self.eat("COMMA")
                        dir_tok = self.eat("IDENT")
                        direction = dir_tok.value.upper()
                        if direction not in ("ASC", "DESC"):
                            raise SqliptError(dir_tok.line, dir_tok.col, "expected asc or desc")
                    self.eat("RPAREN")
                    stmt.order_by = (col, direction)
                elif mod == "limit":
                    self.eat("LPAREN")
                    stmt.limit = self._parse_count()
                    self.eat("RPAREN")
                elif mod == "offset":
                    self.eat("LPAREN")
                    stmt.offset = self._parse_count()
                    self.eat("RPAREN")
                else:
                    raise SqliptError(self.cur.line, self.cur.col, "unknown query modifier")
            return stmt

        raise SqliptError(table_tok.line, table_tok.col, "unknown method")

    def _parse_count(self) -> int:
        tok = self.eat("NUMBER")
        if not tok.value.isdigit():
            raise SqliptError(tok.line, tok.col, "expected non-negative integer")
        return int(tok.value)

    def _parse_bracket_where(self) -> List[Union[Expr, str]]:
        self.eat("LBRACKET")
        parts = self._parse_cond_chain()
        self.eat("RBRACKET")
        return parts
