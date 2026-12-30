"""What happens when Claude Code, Codex, Antigravity or Grok Build calls `sdlc hook <agent>`.

session start   the agent learns what other agents left here
request         the request is written down for the next agent
after an edit   it hears at once when the function it just edited now fails on an input that worked before
stop            the last word: all changed functions are computed, and what is broken goes back to the agent

Nothing here may ever break the agent, so every problem of ours ends in silence.
"""

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import List

from app.bridge import memory
from app.bridge.clients import root_of
from app.bridge.repo import NotHere, alone, common_dir, git

EVENTS = {"sessionstart": "start", "agentspawn": "start", "userpromptsubmit": "request", "beforesubmitprompt": "request", "posttooluse": "edit", "stop": "stop", "afteragentresponse": "said"}
QUIET = {"ERROR", "USER_CANCELED", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED"}  # Antigravity: sending it back would not help


def run(raw: str, agent: str = "claude") -> str:
    try:
        given = json.loads(raw or "{}")
        if not isinstance(given, dict) or (agent != "grok" and os.environ.get("GROK_HOOK_EVENT")):
            return ""  # Grok Build also reads the hooks of other agents
        if agent == "claude" and given.get("cursor_version"):
            return ""  # so does Cursor
        event = EVENTS.get(re.sub(r"[_\W]", "", str(_first(given, "hook_event_name", "hookEventName") or "stop")).lower(), "")
        folder = Path(_first(given, "cwd", "workspaceRoot") or (_first(given, "workspacePaths", "workspace_roots") or ["."])[0]).resolve()
        session = str(_first(given, "session_id", "sessionId", "conversationId", "conversation_id") or "")
        answer = {"start": _start, "request": _request, "edit": _edit, "stop": _stop, "said": _said}[event](given, folder, agent, session) if event else {}
    except (NotHere, ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError, RecursionError):
        answer = {}
    if agent == "kiro":  # what a hook prints there is read as it is
        return str((answer.get("hookSpecificOutput") or {}).get("additionalContext") or answer.get("reason") or "")
    if agent == "cursor":
        answer = {k: v for k, v in (("additional_context", (answer.get("hookSpecificOutput") or {}).get("additionalContext") or answer.get("note")), ("followup_message", answer.get("reason"))) if v}
    return json.dumps(answer) if answer or agent == "antigravity" else ""


def _first(given: dict, *names: str):
    return next((given[n] for n in names if given.get(n)), None)


def _start(given: dict, folder: Path, agent: str, session: str) -> dict:
    _begins(folder, session)
    if given.get("source") in ("resume", "compact"):
        return {}
    if agent == "antigravity":  # its tool server is started without a word about the session
        memory.add(folder, "start", agent, "started", session)
    text = memory.greeting(folder, agent, session)
    if not text:
        return {}
    if agent == "antigravity":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def _request(given: dict, folder: Path, agent: str, session: str) -> dict:
    _begins(folder, session)
    asked = str(_first(given, "prompt", "userPrompt") or "")
    memory.add(folder, "request", agent, asked, session)
    # What somebody learned here comes back when it is about the same thing, once per session.
    known = [f for f in memory.recall(folder, asked, 3, sure=True) if agent != "cursor" and _news(root_of(folder), session, "fact", [f["id"]])]
    if not known:
        return {}
    text = "Known in this project, from earlier work (check it against the code when it matters):\n" + "\n".join(f"- {memory.line(f)}" for f in known)
    return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}


# ---- after an edit -----------------------------------------------------------------------------------------------------


def _edited(given: dict, root: Path) -> List[str]:
    """Paths from the root, from the arguments of any agent's edit tool."""
    call = given.get("toolCall") or {}
    asked = _first(given, "tool_input", "toolInput") or call.get("args") or {}
    asked = asked if isinstance(asked, dict) else {"command": str(asked)}
    names = [asked[k] for k in ("file_path", "path", "Path", "filePath") if isinstance(asked.get(k), str)]
    names += re.findall(r"(?m)^\*\*\* (?:Update|Add) File: (.+)$", str(asked.get("command") or asked.get("input") or asked.get("patch") or ""))
    out = []
    for name in names:
        try:
            out.append((root / name.strip()).resolve().relative_to(root).as_posix())
        except ValueError:
            continue
    return out


def _edit(given: dict, folder: Path, agent: str, session: str) -> dict:
    from app.proof import check, gate

    if given.get("error"):
        return {}
    change = gate.Change(folder)
    change.paths = [p for p in change.paths if p in _edited(given, change.root)]
    if not change.paths:
        return {}
    old, new = change.texts()
    broken = [r for r in check.check(old, new, None, 6, skip=gate.is_test)["functions"] if r["blocks"]]
    if not broken or not _news(change.root, session, "broken", _marks(broken, [])):
        return {}
    text = "Computed on both versions of what you just edited, not guessed:\n" + "\n".join(f"- {r['file']}:{r['at']} {check.sentence(r)}" for r in broken[:4]) + "\nIf a later step of your plan takes care of this, carry on. Otherwise fix it now."
    if agent == "cursor":
        return {"note": text}
    if agent == "antigravity":  # it can only replace the result of the tool, so the result stays in front
        return {"overwriteResult": f"{given.get('result') or 'Done.'}\n\n{text}"}
    return {"decision": "block", "reason": text}


def _said(given: dict, folder: Path, agent: str, session: str) -> dict:
    """Cursor tells the answer by itself, before the stop."""
    memory.add(folder, "answer", agent, str(given.get("text") or ""), session, again=bool(given.get("loop_count")))
    return {}


# ---- the last word -----------------------------------------------------------------------------------------------------


def _stop(given: dict, folder: Path, agent: str, session: str) -> dict:
    from app.proof import check, gate

    if agent == "antigravity":  # it has no event for a request
        asked = str(given.get("lastUserInput") or "")
        if asked and not any(asked[:500] in s["requests"][-1:][0] for s in memory.sessions(folder) if s["session"] == session and s["requests"]):
            memory.add(folder, "request", agent, asked, session)
    memory.add(folder, "answer", agent, str(_first(given, "last_assistant_message", "lastAssistantMessage", "assistant_response") or _last_words(given)), session, again=bool(_first(given, "stop_hook_active", "stopHookActive", "continuationActive", "executionNum", "loop_count")))
    if given.get("terminationReason") in QUIET or given.get("status") in ("aborted", "error"):
        return {}
    change = gate.Change(folder)
    if not change.paths or _table(common_dir(change.root) / "sdlc", "turns").get(session) == _print(change.root):
        return {}  # this turn changed nothing: what is there was made, and told about, before
    result = gate.look(change, 40)
    must = [r for r in result["functions"] if r["blocks"]]
    clear = [r for r in result["functions"] if r["status"] == "changed" and r["kind"] in ("crash", "endless", "answer", "effect") and len(r["assumed"]) <= 2]
    if must or result["callers"]:
        if not _news(change.root, session, "last", _marks(must, result["callers"])):
            return {}  # it knows, and decided to stay with it
    elif not clear or not _news(change.root, session, "different", _marks(clear, [])):
        return {}
    # An agent pays for every line, so it gets what is certain and what rests on at most two assumptions.
    result = {**result, "functions": [r for r in result["functions"] if r in must or r in clear or r["kind"] not in check.DIFFERENT]}
    head = "Both versions of the changed functions were computed on the same inputs." if must or result["callers"] else "Nothing is certainly broken. Before you finish, one look: both versions of the changed functions were computed on the same inputs, and some behave differently."
    text = head + "\n\n" + check.report(result, 8) + "\n\nFix what is broken. Where the user asked for exactly this, leave it and only add one sentence about it: your answer so far stays."
    return {"decision": "continue" if agent == "antigravity" else "block", "reason": text}


def _last_words(given: dict) -> str:
    """Antigravity gives a file with the conversation in place of its answer."""
    place = Path(str(given.get("transcriptPath") or "")).expanduser()
    if place.name != "transcript.jsonl" or not place.is_file():
        return ""
    with open(place, "rb") as f:
        f.seek(max(0, place.stat().st_size - 200_000))
        lines = f.read().decode("utf-8", "replace").split("\n")
    for line in reversed(lines):
        try:
            step = json.loads(line)
        except ValueError:
            continue
        if step.get("type") == "PLANNER_RESPONSE" and step.get("content"):
            return str(step["content"])
        if step.get("type") == "USER_INPUT":
            break
    return ""


def _marks(rows: list, callers: list) -> list:
    return [[r["file"], r["name"], r["given"], r["after"]] for r in rows] + [[c["file"], c["name"], c["given"], c["takes"]] for c in callers]


def _news(root: Path, session: str, kind: str, what: list) -> bool:
    """Whether this session still has to hear this. Everything is said once."""
    mark = hashlib.sha256(json.dumps([session, kind, what]).encode()).hexdigest()[:20]
    with alone(root) as home:
        told = _table(home, "told")
        if mark in told:
            return False
        _keep(home, "told", {**told, mark: 1})
    return True


def _begins(folder: Path, session: str) -> None:
    """Remembers how the project looked when the user asked, to tell this agent's work from what was there."""
    root = root_of(folder)
    now = _print(root)
    with alone(root) as home:
        turns = _table(home, "turns")
        turns.pop(session, None)
        _keep(home, "turns", {**turns, session: now})


def _print(root: Path) -> str:
    out = hashlib.sha256()
    try:
        out.update(git(root, "diff", "HEAD", "--no-ext-diff", "--no-textconv").encode())
    except NotHere:  # nothing was committed yet
        pass
    for name in git(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0")[:5000]:
        place = root / name
        if name and place.is_file():
            out.update(f"{name} {place.stat().st_mtime_ns} {place.stat().st_size}".encode())
    return out.hexdigest()[:20]


def _table(home: Path, name: str) -> dict:
    file = home / f"{name}.json"
    try:
        found = json.loads(file.read_text("utf-8")) if file.is_file() else {}
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def _keep(home: Path, name: str, table: dict) -> None:
    (home / f"{name}.json").write_text(json.dumps(dict(list(table.items())[-200:])), "utf-8")
