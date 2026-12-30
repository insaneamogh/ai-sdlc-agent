"""Plants mistakes in this project's own code, one at a time, and sees whether the checks say anything.

This is harder and more honest than bench/run.py: real functions of a real project, full of objects the checks cannot see
into. The checks were not improved with these answers in view, apart from the wrong proofs it once found, which were fixed.
"""

import ast
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from typing import Dict, List, Optional

from app.config import PROJECT_ROOT
from app.proof import check

_OTHER = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}


def _wrong(node: ast.AST) -> Optional[str]:
    """The same piece of code with a mistake people make, or None."""
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _OTHER:
        return ast.unparse(ast.Compare(node.left, [_OTHER[type(node.ops[0])]()], node.comparators))
    if isinstance(node, ast.BoolOp):
        return "(" + ast.unparse(ast.BoolOp(ast.Or() if isinstance(node.op, ast.And) else ast.And(), node.values)) + ")"
    if isinstance(node, ast.Constant) and type(node.value) is int and node.value < 1000:
        return str(node.value + 1)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return ast.unparse(node.operand)
    if isinstance(node, ast.Return) and node.value and not (isinstance(node.value, ast.Constant) and node.value.value is None):
        return "return None"
    return None


def mistakes() -> List[tuple]:
    out = []
    for place in sorted((PROJECT_ROOT / "app").rglob("*.py")):
        text = place.read_text("utf-8")
        lines = text.split("\n")
        for function in ast.walk(ast.parse(text)):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                wrong = _wrong(node)
                if wrong is None or node.lineno != node.end_lineno:
                    continue
                line, changed = lines[node.lineno - 1].encode(), lines[:]
                changed[node.lineno - 1] = (line[: node.col_offset] + wrong.encode() + line[node.end_col_offset :]).decode()
                out.append((place.relative_to(PROJECT_ROOT).as_posix(), text, "\n".join(changed)))
    return out


def one(job: tuple) -> str:
    path, before, after = job
    try:
        ast.parse(after)
    except SyntaxError:
        return "skipped"
    rows = [r for r in check.check({path: before}, {path: after}, None, 6)["functions"] if r["status"] == "changed"]
    if any(r["kind"] in check.DIFFERENT for r in rows):
        return "caught"
    if any(r["kind"] == "unclear" for r in rows):
        return "unclear"
    return "wrong_proofs" if any(r["level"] == "proven" for r in rows) else "missed"


def measure(pool: ProcessPoolExecutor, count: int, seed: int = 7) -> Dict[str, int]:
    chosen = random.Random(seed).sample(mistakes(), count)
    found = Counter(pool.map(one, chosen, chunksize=4))
    return {"planted": count - found["skipped"], **{k: found[k] for k in ("caught", "unclear", "missed", "wrong_proofs")}}
