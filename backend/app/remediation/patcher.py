"""Proposes a patch for a failing module and applies static guard rails before it may be executed.

A deterministic rule catalogue runs first. A language model is consulted only if no rule applies and a model
provider is configured. Either way the sandbox tests, not the proposer, decide whether the patch works.
"""

import ast

from pydantic import BaseModel

from app.agents.providers import get_provider

MAX_SOURCE = 20_000
FORBIDDEN_NAMES = {"eval", "exec", "compile", "__import__", "open", "getattr", "setattr", "delattr", "globals",
                   "locals", "vars", "input", "breakpoint", "__builtins__"}


class PatchProposal(BaseModel):
    patched_source: str
    explanation: str
    generator: str = ""


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def missing_quantity(source: str) -> PatchProposal | None:
    """In a `for price, qty in items` loop that totals `price * qty`, a second money total computed from
    `price` without `qty` applies to one unit instead of every unit."""
    for loop in ast.walk(ast.parse(source)):
        if not (isinstance(loop, ast.For) and isinstance(loop.target, ast.Tuple) and len(loop.target.elts) == 2
                and all(isinstance(e, ast.Name) for e in loop.target.elts)):
            continue
        price, qty = (e.id for e in loop.target.elts)
        totals = [n for n in loop.body if isinstance(n, ast.AugAssign)]
        if not any({price, qty} <= _names(n.value) for n in totals):
            continue
        for statement in totals:
            names = _names(statement.value)
            if price not in names or qty in names:
                continue
            node = next(n for n in ast.walk(statement.value) if isinstance(n, ast.Name) and n.id == price)
            lines = source.splitlines(keepends=True)
            line = lines[node.lineno - 1].encode()
            lines[node.lineno - 1] = (line[:node.col_offset] + f"{price} * {qty}".encode()
                                      + line[node.end_col_offset:]).decode()
            return PatchProposal(
                patched_source="".join(lines), generator="rule:missing-quantity",
                explanation=f"Line {statement.lineno} computes a per-line amount from '{price}' without '{qty}', so "
                            f"it applies to one unit only. Multiply by '{qty}' as the other total in the loop does.")
    return None


async def propose(source: str, failing: list[dict]) -> PatchProposal | None:
    if found := missing_quantity(source):
        return found
    provider = get_provider()
    if provider.name != "anthropic":
        return None
    evidence = (f"[SRC] pricing.py\n{source}\n[TESTS] failing cases\n"
                + "\n".join(f"{c['name']}: {c['message']}" for c in failing))
    proposal, usage = await provider.generate(
        "remediation", "Return the complete corrected source of pricing.py and a short explanation. Change as "
                       "little as possible and add no imports.", evidence,
        PatchProposal(patched_source="", explanation=""))
    if usage.fallback_reason or not proposal.patched_source.strip():
        return None
    proposal.generator = f"llm:{provider.model}"
    return proposal


def _imports(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out.add(f"{node.module}")
    return out


def guard(original: str, patched: str) -> list[str]:
    """Reasons a patch may not be run at all; empty means it may proceed to the sandbox."""
    if len(patched) > MAX_SOURCE:
        return ["The patch is too large"]
    try:
        before, after = ast.parse(original), ast.parse(patched)
    except SyntaxError as exc:
        return [f"The patch does not parse: line {exc.lineno}"]
    problems = []
    if added := _imports(after) - _imports(before):
        problems.append(f"Adds imports: {', '.join(sorted(added))}")
    if used := (_names(after) & FORBIDDEN_NAMES) - _names(before):
        problems.append(f"Uses forbidden names: {', '.join(sorted(used))}")
    if any(isinstance(n, ast.Attribute) and n.attr.startswith("__") for n in ast.walk(after)):
        problems.append("Accesses dunder attributes")
    defined = {n.name for n in before.body if isinstance(n, ast.FunctionDef)}
    if lost := defined - {n.name for n in after.body if isinstance(n, ast.FunctionDef)}:
        problems.append(f"Removes functions: {', '.join(sorted(lost))}")
    return problems
