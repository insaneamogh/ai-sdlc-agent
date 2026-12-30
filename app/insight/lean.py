"""A model's review of a change that reads as little as possible, and can ask for more when that is not enough.

lean      only the changed functions with their surroundings
balanced  the same, and the model may look up other functions, a few at a time (the default)
full      every changed file and every file connected to one
"""

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from app.insight import ask
from app.insight.index import Index
from app.insight.project import in_tests
from app.llm.client import LLMClient

Depth = Literal["lean", "balanced", "full"]
LOOKS = 5

CHANGE = f"""You review a code change that you did not write. Much code today is written with AI assistants. {ask.RULES}

A program has already computed what it could: both versions of each function were run on the same inputs. You get those results as facts. Do not repeat them and do not check them again. Your part is what cannot be computed:
- does the change do what its title promises, completely?
- logic that is wrong for the purpose, unhandled cases, races, leaks, calls to things that do not exist in that library
- risks: security, lost data, missing limits
- a difference in behaviour in the facts that does not fit the purpose of the change

Each function comes with its code before and after, where it is called, and the first lines of what it calls.%s
Report at most 12 findings, the most important first. Each needs the exact file, the first and last line, and `quote`: the first of those lines of the new code, copied exactly. An empty list is a good answer when the change is sound: never fill it up. Leave out anything you cannot support with a line you have seen."""
MORE = " When a judgement depends on code you do not have, call `look` with the names. It is cheaper to look than to guess, and cheaper to answer than to look at everything."


class _Look(BaseModel):
    names: List[str] = Field(description="functions, classes, `Class.method` or file paths", min_length=1, max_length=6)


class Lookup:
    """The one tool of the reviewer."""

    def __init__(self, index: Index):
        self.index, self.left, self.asked = index, LOOKS, []

    def definitions(self) -> List[dict]:
        return [{"name": "look", "description": "Show the code of other functions, classes or files of this project", "parameters": _Look.model_json_schema()}]

    def run(self, name: str, arguments: dict) -> str:
        if name != "look":
            raise ValueError("the only tool here is `look`")
        wanted = _Look.model_validate(arguments).names
        if not self.left:
            return "No looks are left. Send the final JSON object with what you know."
        self.left -= 1
        self.asked += wanted
        parts, room = [], 14_000
        for target in wanted:
            about = self.index.around(target)
            if about is None or about["symbol"]["kind"] == "file":
                text = self.index.files.read(target)
                parts.append(f"=== {target} ===\n" + (ask._with_numbers(text, 6_000) if text else "There is nothing of that name."))
            else:
                symbol = about["symbol"]
                parts.append(f"=== {symbol['file']}:{symbol['line']} {symbol['name']} ===\n" + ask._with_numbers(about["code"], 5_000, symbol["line"]))
            room -= len(parts[-1])
            if room < 0:
                break
        return "\n\n".join(parts)


def _facts(checks: Optional[dict]) -> Dict[tuple, str]:
    from app.proof.check import sentence

    said = {}
    for row in (checks or {}).get("functions", ()):
        if row["kind"] in ("crash", "endless", "answer", "effect", "asks"):
            said[row["file"], row["name"]] = f"{sentence(row)} ({row['level']})"
        elif row["kind"] == "same":
            said[row["file"], row["name"]] = "Proven to do the same as before for every input." if row["level"] == "proven" else f"Did the same as before on {row['tried']} inputs."
        elif row["kind"] == "unclear" and row["status"] == "changed":
            said[row["file"], row["name"]] = f"Not computed: {row['why'] or 'it could not be followed'}. Judge this yourself."
    return said


def _changed(before: str, after: str, line: int) -> str:
    """The new code with numbers, and the lines that went away in their place."""
    import difflib

    out, number = [], line
    for row in difflib.ndiff(before.split("\n") if before else [], after.split("\n")):
        if row[:2] == "? ":
            continue
        if row[:2] == "- ":
            out.append(f"      - {row[2:]}")
        else:
            out.append(f"{number:>5} {'+' if row[:2] == '+ ' else ' '} {row[2:]}")
            number += 1
    return "\n".join(out)


def pieces(index: Index, result: dict, budget: int) -> tuple:
    """(the text for the model, functions in it, functions left out because they were proven to be unchanged in effect)."""
    checks = result["change"].get("checks")
    said, parts, shown, left_out, no_room = _facts(checks), [], [], [], []
    order = {(r["file"], r["name"]): i for i, r in enumerate((checks or {}).get("functions", ()))}  # what broke comes first there
    for s in sorted(index.slices, key=lambda s: (in_tests(s["file"]), order.get((s["file"], s["name"]), 10**6))):
        fact = said.get((s["file"], s["name"]), "")
        if fact.startswith("Proven to do the same"):
            left_out.append(s["name"])
            continue
        text = f"=== {s['file']}:{s['line']} {s['name']} ===\n" + (f"Fact: {fact}\n" if fact else "") + _changed(s["before"], s["after"], s["line"])
        if s["callers"]:
            text += "\nCalled here:\n" + "\n".join(s["callers"][:4])
        if s["calls"]:
            text += "\nCalls:\n" + "\n".join(s["calls"][:10])
        if len(text) > budget:
            no_room.append(f"{s['name']} ({s['file']}:{s['line']})")
            continue
        budget -= len(text)
        parts.append(text)
        shown.append(s["name"])
    if no_room:
        parts.append(f"{len(no_room)} more functions are new or changed, but did not fit here. Look at those that matter for your judgement, and say in the summary that you have not seen them all: " + ", ".join(no_room[:150]))
    return "\n\n".join(parts), shown, left_out


def brief(index: Index, result: dict, title: str, budget: int, depth: Depth = "balanced") -> tuple:
    """(what a reviewer gets to read, functions or files in it, functions left out)."""
    files = sorted({s["file"] for s in index.slices})
    if depth == "full":
        near = [p for p in dict.fromkeys([*files, *(r["file"] for s in result["change"]["steps"] for r in s["reaches"])])]
        body, room, shown, left_out = [], budget, [], []
        for path in near:
            text = ask._with_numbers(index.files.read(path) or "", 10**9)
            if len(text) < room:
                room -= len(text)
                body.append(f"=== {path} ===\n{text}")
                shown.append(path)
        text = "\n\n".join(body) + "\n\nThe changed functions:\n" + pieces(index, result, budget)[0]
    else:
        text, shown, left_out = pieces(index, result, budget)
    known = "\n".join(f"{f['file']}:{f['line']} {f['title']}" for f in result["findings"] if f.get("new") and f["by"] == "rules")
    parts = [ask._block("title", title), ask._block("project", f"This project is {result['kind']}. {result['about'][:400]}"), ask._block("summary", result["change"]["summary"]), ask._block("known_findings", known or "none"), ask._block("functions", text)]
    return "\n\n".join(parts), shown, left_out


async def review(llm: LLMClient, index: Index, result: dict, title: str, depth: Depth, budget: int) -> dict:
    """{summary, findings, files, reading}: like `ask.review`, for a change."""
    look = Lookup(index) if depth == "balanced" and getattr(llm.connection, "kind", "") != "agent" else None  # an agent opens files by itself
    files = sorted({s["file"] for s in index.slices})
    prompt, shown, left_out = brief(index, result, title, budget, depth)
    if not shown:
        return {"summary": "There is no changed function left for a model to look at. Everything was settled by computing.", "findings": [], "files": [], "reading": _reading(index, 0, 0, left_out, look)}
    texts = {p: index.files.read(p) or "" for p in {*files, *(f["path"] for f in result["map"]["files"])}}
    output = await llm.ask("Reviewer", CHANGE % (MORE if look else ""), prompt, ask.Review, lambda o: ask.settle_lines(o, texts), look)
    return {"summary": output.summary, "findings": ask.as_findings(output, texts, llm.connection.model), "files": files, "reading": _reading(index, len(prompt), llm.tokens, left_out, look)}


def _reading(index: Index, sent: int, used: int, left_out: List[str], look: Optional[Lookup]) -> dict:
    return {"sent": sent // 4, "used": used, "whole": index.whole // 4, "settled": left_out[:40], "looked": look.asked if look else []}


def estimate(index: Index, result: dict, budget: int) -> dict:
    """What a review would read, before anything is spent."""
    text, shown, left_out = pieces(index, result, budget)
    return {"lean": len(text) // 4, "whole": index.whole // 4, "functions": len(shown), "settled": len(left_out), "more": max(0, len(index.slices) - len(shown) - len(left_out))}
