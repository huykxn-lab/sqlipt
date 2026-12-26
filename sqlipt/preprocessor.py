# preprocessor.py
import re
from dataclasses import dataclass
from typing import Dict, List
from .errors import SqliptError
from .lexer import SQLITE_DOT_CMDS


@dataclass
class Macro:
    params: List[str]
    body: str


MAX_DEPTH = 16

# Những vùng KHÔNG được thay macro: chuỗi, comment, dot-command
PROTECTED = re.compile(
    r"(?P<str>'(?:[^']|'')*')"
    r"|(?P<comment>(?:--|//)[^\n]*)"
    r"|(?P<dot>^\.(?:" + "|".join(SQLITE_DOT_CMDS) + r")(?![A-Za-z0-9_(])[^\n]*)",
    re.MULTILINE | re.IGNORECASE,
)
PLACEHOLDER = re.compile("\x00(\\d+)\x00")


def preprocess(source: str) -> str:
    macros: Dict[str, Macro] = {}
    saved: List[str] = []

    def protect(match) -> str:
        if match.group("comment") is not None:
            return ""
        saved.append(match.group(0))
        return f"\x00{len(saved) - 1}\x00"

    def restore(text: str) -> str:
        return PLACEHOLDER.sub(lambda m: saved[int(m.group(1))], text)

    masked = PROTECTED.sub(protect, source.replace("\x00", ""))
    out_lines: List[str] = []
    line_no = 1

    for line in masked.split("\n"):
        line = line.rstrip("\r")
        stripped = line.lstrip()
        # Chuỗi nhiều dòng đã được che, cần cộng lại số dòng của nó
        extra = restore(line).count("\n")

        if re.match(r"#define(?![A-Za-z0-9_])", stripped):
            _add_macro(macros, stripped[len("#define"):].strip(), line_no,
                       len(line) - len(stripped) + 1)
            out_lines.append("\n" * extra)
        else:
            out_lines.append(_expand(line, macros, line_no))
        line_no += 1 + extra

    return restore("\n".join(out_lines))


def _add_macro(macros: Dict[str, Macro], rest: str, line_no: int, col: int) -> None:
    m = re.match(r"^([A-Za-z_]\w*)\(([^)]*)\)\s+(.+)$", rest)
    if m:
        name, params_raw, body = m.groups()
        params = [p.strip() for p in params_raw.split(",") if p.strip()]
        macros[name] = Macro(params, body.strip())
        return
    m = re.match(r"^([A-Za-z_]\w*)\s+(.+)$", rest)
    if m:
        name, body = m.groups()
        macros[name] = Macro([], body.strip())
        return
    raise SqliptError(line_no, col, "invalid #define")


def _expand(line: str, macros: Dict[str, Macro], line_no: int) -> str:
    for _ in range(MAX_DEPTH):
        before = line

        # Macro có tham số trước
        for name, macro in macros.items():
            if not macro.params:
                continue

            def repl_func(match, macro=macro, name=name):
                args_str = match.group(1).strip()
                args = [a.strip() for a in args_str.split(",")] if args_str else []
                if len(args) != len(macro.params):
                    raise SqliptError(line_no, match.start() + 1, f"macro {name} arity")
                mapping = dict(zip(macro.params, args))
                # Thay tất cả tham số trong MỘT lượt, giữ nguyên dấu '\'
                pattern = r"\b(?:" + "|".join(map(re.escape, mapping)) + r")\b"
                return re.sub(pattern, lambda m: mapping[m.group(0)], macro.body)

            line = re.sub(rf"\b{re.escape(name)}\(([^()]*)\)", repl_func, line)

        # Hằng / lệnh #define
        for name, macro in macros.items():
            if not macro.params:
                line = re.sub(rf"\b{re.escape(name)}\b", lambda _: macro.body, line)

        if line == before:
            return line

    raise SqliptError(line_no, 1, "recursive or too deeply nested macro")
