"""Follows one function of an analysed project, and says where it stands: what brings its imports in, who calls it, and what runs
before it on the way from a request."""

import re
from pathlib import Path

from app.insight.index import Index, _Files
from app.proof import trace


def follow(index: Index, result: dict, before: Path, target: str, typed: str, case: int) -> dict:
    path, _, name = target.partition("::")
    if not name:
        raise trace.NoTrace("Choose a function")
    bring = lambda p: [trace.Import(module, line, names, files) for module, line, _, _, files, names in index.imports.get(p, ())]  # noqa: E731

    def leads(path: str, name: str):
        """Where `x.name()` in this file goes, when the code graph found one method for it."""
        ends = {b for n in index.of_file.get(path, ()) for b, kind, _, _ in index.out.get(n, ()) if not kind and index.symbols[b][1] == name and index.symbols[b][2] == "method"}
        return (index.symbols[min(ends)][0], index.name(min(ends))) if len(ends) == 1 else None

    old = trace.Code(lambda p: _Files(before).read(p) or index.files.read(p), bring, leads) if before.is_dir() else None  # only what is different was kept
    found = trace.trace(trace.Code(index.files.read, bring, leads), path, name, typed, case, old)
    text = "\n".join((index.files.read(path) or "").split("\n")[found["line"] - 1 : found["end"]])
    words = set(re.findall(r"\w+", text))
    found["imports"] = [
        {"module": module, "line": line, "from": origin, "what": what, "files": files, "names": [n for n in names if n in words] or [module]}
        for module, line, origin, what, files, names in index.imports.get(path, ())
        if words & set(names) or not names and module.split(".")[-1].split("/")[-1] in words or not names and module.split(".")[0] in words
    ]  # fmt: skip
    around = index.around(target) or {}
    found["callers"] = around.get("users", [])[:12]
    # The ways from a click, a request or the start of the program that lead through this function.
    inside = lambda s: s["file"] == path and (found["line"] <= s["line"] <= found["end"] or s["name"].split(".")[-1] == name.split(".")[-1])  # noqa: E731
    found["ways"] = [
        {"title": f["title"], "start": f["start"], "at": at, "steps": [{k: s[k] for k in ("kind", "name", "file", "line", "detail") if k in s} for s in f["steps"]]}
        for f in result["flows"] for at in [next((i for i, s in enumerate(f["steps"]) if inside(s)), None)] if at is not None
    ][:8]  # fmt: skip
    layers = {f["path"]: f["layer"] for f in result["map"]["files"]}
    found["layers"] = {p: layers.get(p, "") for p in found["files"]}
    code = {}
    for p in found["files"]:
        lines = (index.files.read(p) or "").split("\n")
        used = [s["line"] for s in found["steps"] if s["file"] == p]
        first, last = max(1, min(used) - 2), min(len(lines), max(used) + 2)
        code[p] = {"start": first, "text": "\n".join(lines[first - 1 : last][:1500])}
    found["code"] = code
    return found
