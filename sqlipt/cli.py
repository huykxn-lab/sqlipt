# cli.py
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from .codegen import CodeGen
from .errors import SqliptError
from .lexer import tokenize
from .parser import Parser
from .preprocessor import preprocess

CONFIG_PATH = Path.home() / ".sqlipt_config.json"
USAGE = "usage: sqlipt [--run] <file.sqlipt> | sqlipt --setsqlpath \"<command>\""


def load_sql_cmd() -> str:
    if not CONFIG_PATH.exists():
        raise RuntimeError("missing sql command; run --setsqlpath first")
    try:
        cmd = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["sql_cmd"]
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("invalid config; run --setsqlpath again")
    return cmd


def _quote(value: str) -> str:
    if os.name == "nt":
        return f'"{value}"'  # tên file Windows không thể chứa dấu "
    return shlex.quote(value)


def build_command(template: str, db_name: str, sql_path: str) -> str:
    # <<database>> có thể được ghép đuôi (.db) nên đặt nháy quanh cả cụm
    import re
    def repl(match):
        value = match.group(2).replace("<<database>>", db_name).replace("<<file>>", sql_path)
        return _quote(value)
    pattern = r"""(["']?)([^\s"'<>]*<<(?:database|file)>>[^\s"'<>]*)\1"""
    return re.sub(pattern, repl, template)


def compile_source(src: str) -> str:
    expanded = preprocess(src)
    tokens = tokenize(expanded)
    stmts = Parser(tokens).parse()
    return CodeGen().generate(stmts)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv

    if len(args) == 2 and args[0] == "--setsqlpath":
        CONFIG_PATH.write_text(json.dumps({"sql_cmd": args[1]}), encoding="utf-8")
        return 0

    run_mode = bool(args) and args[0] == "--run"
    if run_mode:
        args = args[1:]

    if len(args) != 1:
        print(USAGE, file=sys.stderr)
        return 1

    src_path = Path(args[0])
    sql_path = src_path.with_suffix(".sql")
    if src_path.suffix.lower() == ".sql":
        print("error: input must not be a .sql file (it would be overwritten)", file=sys.stderr)
        return 1

    try:
        # utf-8-sig: bỏ BOM do một số editor trên Windows thêm vào
        sql = compile_source(src_path.read_text(encoding="utf-8-sig"))
        sql_path.write_text(sql, encoding="utf-8")
        if run_mode:
            cmd = build_command(load_sql_cmd(), src_path.stem, str(sql_path))
            return subprocess.run(cmd, shell=True).returncode
    except (SqliptError, OSError, UnicodeError, RuntimeError) as e:
        print(e, file=sys.stderr)
        return 1

    return 0
