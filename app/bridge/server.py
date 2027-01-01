"""The tools an agent gets, over MCP on standard input and output. Short descriptions: the agent pays for them in every session."""

import json
import sys
from pathlib import Path

from app.bridge import memory
from app.bridge.clients import CLIENTS
from app.bridge.repo import git
from app.llm.redact import redact

_text = lambda about: {"type": "string", "description": about}  # noqa: E731
_FINDING = {
    "type": "object", "required": ["file", "line", "end", "quote", "title", "kind", "severity", "why", "instead"],
    "properties": {
        "file": _text("path from the root of the project"), "line": {"type": "integer"}, "end": {"type": "integer"}, "quote": _text("the first of those lines, copied exactly"), "title": _text("under 140 characters"),
        "kind": {"type": "string", "enum": ["bug", "risk", "slop"]}, "severity": {"type": "string", "enum": ["high", "medium", "low"]}, "why": _text("what goes wrong, and when"), "instead": _text("what to do"),
    },
}  # fmt: skip


def _tool(name: str, what: str, required: tuple = (), **given) -> dict:
    notes = name in ("save_progress", "submit_review", "remember")  # these write into .git/sdlc, nothing else writes anything
    about_it = {"readOnlyHint": not notes, "destructiveHint": False, "idempotentHint": not notes, "openWorldHint": False}
    return {"name": name, "description": what, "inputSchema": {"type": "object", "properties": given, "required": list(required)}, "annotations": about_it}


TOOLS = [
    _tool("check_change", "Run the old and the new version of every changed function side by side on the same inputs, without executing the project. Says what is broken, what behaves differently and which callers no longer fit. Call it before you say that a change is done.", base=_text("a branch to compare with; leave out for what is not committed yet")),
    _tool("context", "The code that matters for a question, in one answer: matching functions with their callers and what they call. Use it instead of reading whole files.", ("question",), question=_text("names of functions or classes, or a question")),
    _tool("impact", "What may break when a function, class or file changes, and which tests reach it.", ("symbol",), symbol=_text("a function, class or file")),
    _tool("resume_work", "What other coding agents (Claude Code, Codex, Cursor, Antigravity, ...) did in this project: what they were asked, what is done, what is next. Call it when the user wants to continue earlier work."),
    _tool("save_progress", "Leave notes for the next agent or session in this project. Call it after a real step and before the user switches agents.", ("done", "next"), goal=_text("what the user wants in the end"), done=_text("what is finished and checked"), next=_text("what is left, in order"), decisions=_text("choices that were made and why, so that nobody makes them again")),
    _tool("remember", "Keep something that the code does not say: a decision and its reason, a trap, a rule of the user. It comes back to every agent when it matters, and is marked when the code it is about changes.", ("text",), text=_text("one fact, in full sentences"), about=_text("path, or path::function, that it is about"), kind={"type": "string", "enum": ["decision", "trap", "rule", "fact"]}, replaces=_text("id of the fact that this one corrects")),
    _tool("recall", "What earlier agents learned about something here.", ("question",), question=_text("names or a question; empty for the newest")),
    _tool("trace", "Follow one function step by step on real inputs, without running the project: each line, the values, calls into other files, what is returned or raised.", ("function",), function=_text("path::function"), arguments=_text("a JSON list of arguments; leave out to have fitting ones chosen")),
    _tool("review_brief", "Everything needed to review what is not committed yet: the changed functions, their callers, and what was already computed about them. Then think, and call submit_review."),
    _tool("submit_review", "Hand in the review that review_brief asked for. Findings that do not point at a real line come back.", ("summary", "findings"), summary=_text("what the change does well and what it needs most"), findings={"type": "array", "items": _FINDING, "maxItems": 15}),
]  # fmt: skip


def call(folder: Path, name: str, given: dict, agent: str = "") -> str:
    return redact(_call(folder, name, given, agent))


def _call(folder: Path, name: str, given: dict, agent: str) -> str:
    from app.bridge import review
    from app.proof import check, gate

    if name == "check_change":
        change = gate.compare(folder, base=str(given.get("base") or ""))
        return check.report(gate.look(change, 40)) if change.paths else "No code is different."
    root = Path(git(folder, "rev-parse", "--show-toplevel").strip()).resolve()
    if name == "resume_work":
        found, text = review.latest(root), memory.handover(root, memory.current(root, agent)) or "No other agent has worked here yet."
        if found.get("findings"):
            text += f"\n\nLatest review, by {memory.name_of(found['agent'])}, {memory.ago(found['at'])} (check that each one still applies):\n" + "\n".join(f"- {f['file']}:{f['line']} [{f['severity']}] {f['title']}. {f['why']}" for f in found["findings"])
        return text
    if name == "save_progress":
        parts = [f"{word}: {str(given[key]).strip()}" for key, word in (("goal", "Goal"), ("done", "Done"), ("next", "Next"), ("decisions", "Decided")) if str(given.get(key) or "").strip()]
        if not parts:
            raise ValueError("say at least what is done or what is next")
        memory.add(root, "progress", agent, "\n".join(parts), memory.current(root, agent))
        return "Saved. The next agent in this project gets it, whichever it is."
    if name == "remember":
        made = memory.remember(root, agent, str(given["text"]), str(given.get("about") or ""), str(given.get("kind") or "fact"), str(given.get("replaces") or ""))
        return f"Kept as {made}."
    if name == "recall":
        found = memory.recall(root, str(given.get("question") or ""))
        return "\n".join(f"- {memory.line(f)}" for f in found) or "Nothing is known about that here. Do not guess: look at the code or ask."
    if name == "trace":
        from app.proof import trace

        path, _, function = str(given["function"]).partition("::")
        return trace.told(trace.of_folder(root, path, function, str(given.get("arguments") or "")))
    if name == "review_brief":
        return review.brief(root)
    if name == "submit_review":
        return review.submit(root, agent, given)
    from app.codegraph.graph import CodeGraph
    from app.coding.graph import _Snapshot

    change = gate.Change(root)
    graph = CodeGraph(_Snapshot(change.root, [p for p, _ in change.everything()]))
    if name == "context":
        return graph.explore(str(given["question"])[:1000], 20_000)
    if name == "impact":
        nodes = graph.find(str(given["symbol"]))
        return graph.impact_text(str(given["symbol"]), nodes) if nodes else f"Nothing here is called {given['symbol']}"
    raise KeyError(name)


def _who(client: dict) -> str:
    """Our name for the agent on the other side, from what it calls itself."""
    said = f"{client.get('name', '')} {client.get('title', '')}".lower()
    return next((c for c in CLIENTS if c in said), "antigravity" if "agy" in said else "vscode" if "visual studio" in said or "copilot" in said else str(client.get("name", ""))[:40])


def serve(folder: Path) -> int:
    out, agent = sys.stdout, ""
    sys.stdout = sys.stderr  # nothing else may write between the messages
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue
        method, params, answer = message.get("method"), message.get("params"), None
        params = params if isinstance(params, dict) else {}
        if method == "initialize":
            agent = _who(params.get("clientInfo") or {})
            answer = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "sdlc", "version": "1.1.0"}}
        elif method == "tools/list":
            answer = {"tools": TOOLS}
        elif method == "ping":
            answer = {}
        elif method == "tools/call":
            try:
                text, failed = call(folder, params.get("name", ""), params.get("arguments") if isinstance(params.get("arguments"), dict) else {}, agent), False
            except Exception as e:  # noqa: BLE001 - one strange call must not take the tools away from the agent
                text, failed = redact(f"{type(e).__name__}: {e}"), True
            answer = {"content": [{"type": "text", "text": text}], "isError": failed}
        reply = {"jsonrpc": "2.0", "id": message["id"], **({"result": answer} if answer is not None else {"error": {"code": -32601, "message": "Unknown method"}})}
        out.write(json.dumps(reply) + "\n")
        out.flush()
    return 0
