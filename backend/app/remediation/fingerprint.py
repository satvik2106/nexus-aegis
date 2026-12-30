"""Code fingerprint shared with the simulator's artifact registry (simulator/sim/app.py: code_fingerprint)."""

import ast
import hashlib


def code_fingerprint(source: str) -> str:
    """SHA-256 of a module without its docstring, so a tested patch matches the build made from it."""
    body = ast.parse(source).body
    lines = source.splitlines(keepends=True)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
            and isinstance(body[0].value.value, str):
        lines = lines[body[0].end_lineno:]
    return hashlib.sha256(("".join(lines).strip() + "\n").encode()).hexdigest()
