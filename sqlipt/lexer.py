from dataclasses import dataclass
from typing import List
from .errors import SqliptError


@dataclass
class Token:
    kind: str
    value: str
    line: int
    col: int


SINGLE_CHARS = {
    ",": "COMMA",
    ".": "DOT",
    "(": "LPAREN",
    ")": "RPAREN",
    "[": "LBRACKET",
    "]": "RBRACKET",
    "#": "HASH",
    ";": "SEMI",
    "*": "STAR",
}

KEYWORDS = {
    "table": "KW_TABLE",
    "drop": "KW_DROP",
    "alter": "KW_ALTER",
    "begin": "KW_BEGIN",
    "commit": "KW_COMMIT",
    "rollback": "KW_ROLLBACK",
    "and": "KW_AND",
    "or": "KW_OR",
    "not": "KW_NOT",
}

SQLITE_DOT_CMDS = {
    "headers",
    "mode",
    "output",
    "once",
    "timer",
    "nullvalue",
    "separator",
    "echo",
    "bail",
    "schema",
    "tables",
    "indexes",
    "dump",
    "import",
    "read",
    "quit",
    "exit",
    "width",
    "stats",
    "dbinfo",
    "databases",
    "open",
    "save",
    "backup",
    "restore",
}


def tokenize(source: str) -> List[Token]:
    tokens: List[Token] = []
    line = 1
    col = 1
    i = 0
    n = len(source)
    depth = 0  # độ sâu ngoặc () []

    while i < n:
        ch = source[i]

        if ch in " \t\r":
            i += 1
            col += 1
            continue

        if ch == "\n":
            # Xuống dòng trong ngoặc, sau ',' hoặc '=' nghĩa là câu lệnh còn tiếp
            prev = tokens[-1] if tokens else None
            continued = depth > 0 or (
                prev is not None and (prev.kind == "COMMA" or prev.value == "=")
                and prev.kind in ("COMMA", "CMP")
            )
            if not continued:
                tokens.append(Token("NEWLINE", "\\n", line, col))
            line += 1
            col = 1
            i += 1
            continue

        # Comment -- hoặc //
        if (ch == "-" and i + 1 < n and source[i + 1] == "-") or (
            ch == "/" and i + 1 < n and source[i + 1] == "/"
        ):
            while i < n and source[i] != "\n":
                i += 1
            continue

        # SQLite dot-command ở đầu dòng (tránh nuốt modifier .distinct, .where(...), ...)
        if ch == "." and col == 1 and i + 1 < n and source[i + 1].isalpha():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] == "_"):
                j += 1
            cmd_name = source[i + 1 : j].lower()
            is_call_like = j < n and source[j] == "("
            if not is_call_like and cmd_name in SQLITE_DOT_CMDS:
                start_i = i
                while i < n and source[i] != "\n":
                    i += 1
                cmd = source[start_i:i].strip()
                tokens.append(Token("DOT_CMD", cmd, line, col))
                col += (i - start_i)
                continue

        # Toán tử so sánh
        two = source[i : i + 2]
        if two in ("!=", "<>", "<=", ">="):
            tokens.append(Token("CMP", two, line, col))
            i += 2
            col += 2
            continue
        if ch in ("=", "<", ">"):
            tokens.append(Token("CMP", ch, line, col))
            i += 1
            col += 1
            continue

        if ch in SINGLE_CHARS:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth = max(0, depth - 1)
            tokens.append(Token(SINGLE_CHARS[ch], ch, line, col))
            i += 1
            col += 1
            continue

        if ch == "'":
            start_col = col
            start_line = line
            i += 1
            col += 1
            buf = []
            closed = False
            while i < n:
                c = source[i]
                if c == "'" and i + 1 < n and source[i + 1] == "'":
                    buf.append("'")  # giữ giá trị thật, codegen sẽ escape
                    i += 2
                    col += 2
                    continue
                if c == "'":
                    closed = True
                    i += 1
                    col += 1
                    break
                if c == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                buf.append(c)
                i += 1
            if not closed:
                raise SqliptError(start_line, start_col, "unterminated string")
            tokens.append(Token("STRING", "".join(buf), start_line, start_col))
            continue

        # Số nguyên / số thực (số âm khi không đứng sau một giá trị)
        digits = "0123456789"
        if ch in digits or (
            ch == "-"
            and i + 1 < n
            and source[i + 1] in digits
            and (not tokens or tokens[-1].kind in (
                "NEWLINE", "LPAREN", "LBRACKET", "COMMA", "CMP", "KW_AND", "SEMI")
                 or tokens[-1].value.lower() == "between")
        ):
            start_col = col
            start_i = i
            i += 1
            col += 1
            while i < n and source[i] in digits:
                i += 1
                col += 1
            if i + 1 < n and source[i] == "." and source[i + 1] in digits:
                i += 1
                col += 1
                while i < n and source[i] in digits:
                    i += 1
                    col += 1
            tokens.append(Token("NUMBER", source[start_i:i], line, start_col))
            continue

        if ch.isalpha() or ch == "_":
            start_col = col
            start_i = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
                col += 1
            word = source[start_i:i]
            kind = KEYWORDS.get(word.lower(), "IDENT")
            tokens.append(Token(kind, word, line, start_col))
            continue

        raise SqliptError(line, col, f"unexpected char {ch!r}")

    tokens.append(Token("EOF", "", line, col))
    return tokens

