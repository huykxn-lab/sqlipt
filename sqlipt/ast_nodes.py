from dataclasses import dataclass, field
from typing import List, Optional, Union

Literal = Union[int, float, str, None]  # None đại diện cho NULL


@dataclass
class ColumnRef:
    name: str
    line: int = 1
    col: int = 1


@dataclass
class VarRef:
    name: str
    line: int = 1
    col: int = 1


@dataclass
class CellRef:
    table: str
    pk_val: Literal
    col: str
    line: int = 1
    col_pos: int = 1


@dataclass
class AggCall:
    func: str          # COUNT, SUM, AVG, MIN, MAX
    arg: str           # tên cột hoặc '*'
    alias: Optional[str] = None


@dataclass
class LikeExpr:
    left: "Expr"
    pattern: str
    negated: bool = False


@dataclass
class InExpr:
    left: "Expr"
    items: List["Expr"]
    negated: bool = False


@dataclass
class BetweenExpr:
    left: "Expr"
    low: "Expr"
    high: "Expr"
    negated: bool = False


@dataclass
class NullCheckExpr:
    left: "Expr"
    is_not: bool = False


@dataclass
class CompareExpr:
    left: "Expr"
    op: str            # =, !=, <, <=, >, >=
    right: "Expr"


@dataclass
class GroupExpr:
    """Nhóm điều kiện trong ngoặc: [expr, 'AND'/'OR', expr, ...]"""
    parts: List


@dataclass
class NotExpr:
    expr: "Expr"


Expr = Union[
    GroupExpr, NotExpr,
    Literal, ColumnRef, VarRef, CellRef,
    AggCall, LikeExpr, InExpr, BetweenExpr, NullCheckExpr, CompareExpr,
]


@dataclass
class ForeignKeySpec:
    ref_table: str
    ref_col: str
    on_delete: Optional[str] = None   # CASCADE, SET NULL, RESTRICT, NO ACTION
    on_update: Optional[str] = None


@dataclass
class ColumnDef:
    data_type: str                    # INT, REAL, TEXT, CHAR(128)
    name: str
    is_pk: bool = False
    not_null: bool = False
    unique: bool = False
    default: Optional[Literal] = None
    check_expr: Optional[str] = None
    fk: Optional[ForeignKeySpec] = None
    line: int = 1
    col: int = 1


@dataclass
class TableStmt:
    name: str
    columns: List[ColumnDef]
    table_checks: List[str] = field(default_factory=list)
    line: int = 1
    col: int = 1


@dataclass
class IndexStmt:
    action: str                       # CREATE, DROP
    name: str
    table: Optional[str] = None
    columns: List[str] = field(default_factory=list)
    unique: bool = False
    line: int = 1
    col: int = 1


@dataclass
class VarAssignStmt:
    name: str
    value: Expr
    line: int = 1
    col: int = 1


@dataclass
class InsertStmt:
    table: str
    values: List[Expr]
    replace: bool = False
    columns: Optional[List[str]] = None
    line: int = 1
    col: int = 1


@dataclass
class SelectStmt:
    table: str
    select_items: List[Union[str, AggCall]] = field(default_factory=lambda: ["*"])
    distinct: bool = False
    where_parts: List[Union[Expr, str]] = field(default_factory=list)
    group_by: List[str] = field(default_factory=list)
    having_parts: List[Union[Expr, str]] = field(default_factory=list)
    order_by: Optional[tuple] = None
    limit: Optional[int] = None
    offset: Optional[int] = None
    line: int = 1
    col: int = 1


@dataclass
class UpdateStmt:
    table: str
    pk_val: Optional[Literal]
    values: List[Expr]
    where_parts: List[Union[Expr, str]] = field(default_factory=list)
    line: int = 1
    col: int = 1


@dataclass
class RemoveStmt:
    table: str
    pk_val: Optional[Literal]
    where_parts: List[Union[Expr, str]] = field(default_factory=list)
    line: int = 1
    col: int = 1
@dataclass
class DotCmdStmt:
    raw: str


@dataclass
class DropTableStmt:
    table: str
    line: int = 1
    col: int = 1


@dataclass
class TxnStmt:
    kind: str                         # BEGIN, COMMIT, ROLLBACK
    line: int = 1
    col: int = 1
