# errors.py
class SqliptError(Exception):
    def __init__(self, line: int, col: int, message: str = "syntax error"):
        self.line = line
        self.col = col
        super().__init__(f"line {line}, col {col}: {message}")
