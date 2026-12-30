"""The coding agents people already use, and how this app plugs into each of them.

Connecting writes three things into one project: hooks (the checks run by themselves), a tool server (the agent can ask), and
a short skill (when to ask). Nothing of the user's own settings is changed, and `disconnect` takes out only what is ours.
"""

import json
import re
import shlex
import shutil
import tomllib
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional

from app.bridge.repo import NotHere, common_dir, git, tracked

NAME = "sdlc"
EDITS = "Edit|Write|MultiEdit"
SKILL = """---
name: sdlc
description: Check a code change by computing it, pick up work another coding agent left here, or review the current change. Use when picking up unfinished work, before calling a change to existing code done, when asked for a review, and when switching to another agent.
---

The `sdlc` tools compute facts about this project without using a model.

- Picking up work, or the user mentions another agent: `resume_work` first. Do not redo what it lists as done.
- Before you change a function others use: `impact`. To find code: `context`, which is cheaper than reading whole files.
- When a change is finished: `check_change`. Fix what it lists as broken. Where behaviour differs, make sure the user asked for it, and say so in your answer.
- Asked for a review: `review_brief`, think it through, then `submit_review`. The brief already holds what was computed, so spend your effort on what cannot be computed.
- After a real step, or when the user is about to switch: `save_progress` with what is done, what is next and what was decided.
- You learned something that the code does not say (a decision and its reason, a trap, a rule of the user): `remember` it, with the file or function it is about. Before you decide something anew, `recall`.
- To see what a function really does with an input, step by step: `trace`.
"""


_MARK = "The `sdlc` tools compute facts about this project"


class Client(NamedTuple):
    id: str
    name: str
    program: str
    plan: str
    hooks: str  # where each thing goes, from the root of the project. Empty: it has no hooks, so the agent has to ask
    tools: str
    skill: str
    after: str


CLIENTS: Dict[str, Client] = {
    c.id: c
    for c in (
        Client("claude", "Claude Code", "claude", "Claude plan", ".claude/settings.local.json", ".mcp.json", ".claude/skills/sdlc/SKILL.md", "Start a new Claude Code session in the project."),
        Client("codex", "Codex", "codex", "ChatGPT plan", ".codex/hooks.json", ".codex/config.toml", ".agents/skills/sdlc/SKILL.md", "Open Codex in the project, trust the folder, then type /hooks once and trust the sdlc hooks."),
        Client("antigravity", "Antigravity", "agy", "Google AI plan", ".agents/hooks.json", ".agents/mcp_config.json", ".agents/skills/sdlc/SKILL.md", "Open the project in Antigravity and trust the folder if it asks."),
        Client("grok", "Grok Build", "grok", "SuperGrok plan", ".grok/hooks/sdlc.json", ".grok/config.toml", ".agents/skills/sdlc/SKILL.md", "Open Grok Build in the project and type /hooks-trust once."),
        Client("cursor", "Cursor", "cursor", "Cursor plan", ".cursor/hooks.json", ".cursor/mcp.json", ".agents/skills/sdlc/SKILL.md", "Open the project in Cursor. Under Settings, MCP, switch sdlc on if it asks."),
        Client("kiro", "Amazon Kiro", "kiro", "Kiro plan", ".kiro/hooks/sdlc.json", ".kiro/settings/mcp.json", ".kiro/skills/sdlc/SKILL.md", "Open the project in Kiro and trust it."),
        Client("vscode", "VS Code (Copilot)", "code", "Copilot plan", "", ".vscode/mcp.json", ".agents/skills/sdlc/SKILL.md", "Open the project in VS Code and start the sdlc server when it asks. Copilot has the tools then; it has no hooks, so tell it to check its changes with sdlc."),
    )
}


def installed() -> List[str]:
    return [c.id for c in CLIENTS.values() if shutil.which(c.program) or c.id == "kiro" and shutil.which("kiro-cli")]


def by_hand(program: str, folder: Path) -> str:
    """What to paste into the MCP settings of any other app."""
    return json.dumps({"mcpServers": {NAME: {"command": program, "args": ["-C", str(folder), "mcp"]}}}, indent=2)


def root_of(folder: Path) -> Path:
    return Path(git(folder, "rev-parse", "--show-toplevel").strip()).resolve()


# ---- what goes into the files ------------------------------------------------------------------------------------------


def _is_ours(command: object) -> bool:
    """`/some/where/sdlc hook claude`, wherever it was installed."""
    try:
        words = shlex.split(str(command))
    except ValueError:
        return False
    return len(words) in (2, 3) and Path(words[0]).name == NAME and words[1] == "hook"


def _groups(command: str, events: Dict[str, tuple]) -> dict:
    """The format of Claude Code, which Codex and Grok Build read too."""
    return {event: [{**({"matcher": matcher} if matcher else {}), "hooks": [{"type": "command", "command": command, "timeout": seconds}]}] for event, (matcher, seconds) in events.items()}


def _hooks(client: Client, program: str) -> dict:
    command = f"{shlex.quote(program)} hook {client.id}"
    if client.id == "antigravity":
        one = lambda seconds: [{"type": "command", "command": command, "timeout": seconds}]  # noqa: E731
        return {"SessionStart": one(15), "PostToolUse": [{"matcher": "write_file|edit_file", "hooks": one(20)}], "Stop": one(60)}
    if client.id == "cursor":
        return {event: [{"command": command, "timeout": seconds}] for event, seconds in (("sessionStart", 15), ("beforeSubmitPrompt", 15), ("postToolUse", 20), ("afterAgentResponse", 15), ("stop", 60))}
    if client.id == "kiro":
        when = {"SessionStart": 15, "UserPromptSubmit": 15, "PostToolUse": 20, "Stop": 60}
        return {"hooks": [{"name": f"sdlc-{event}", "trigger": event, **({"matcher": "^(fs_write|fs_append|str_replace)$"} if event == "PostToolUse" else {}), "action": {"type": "command", "command": command}, "timeout": seconds} for event, seconds in when.items()]}
    edits = "apply_patch|Edit|Write" if client.id == "codex" else EDITS
    return _groups(command, {"SessionStart": ("", 15), "UserPromptSubmit": ("", 15), "PostToolUse": (edits, 20), "Stop": ("", 60)})


def _without_ours(hooks: dict) -> dict:
    out = {}
    for event, groups in hooks.items():
        kept = []
        for group in groups if isinstance(groups, list) else [groups]:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                mine = [h for h in group["hooks"] if not (isinstance(h, dict) and _is_ours(h.get("command")))]
                if mine or not group["hooks"]:
                    kept.append({**group, "hooks": mine})
            elif not (isinstance(group, dict) and _is_ours(group.get("command"))):  # Cursor lists the commands themselves
                kept.append(group)
        if kept:
            out[event] = kept
    return out


def _commands(hooks) -> list:
    """Every command in there, however deep."""
    if isinstance(hooks, dict):
        return [v for k, v in hooks.items() if k == "command"] + [c for v in hooks.values() for c in _commands(v)]
    return [c for x in hooks for c in _commands(x)] if isinstance(hooks, list) else []


def _json(text: str) -> dict:
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


def _with_hooks(client: Client, program: Optional[str]) -> Callable[[str], str]:
    def change(text: str) -> str:
        data = _json(text)
        if client.id == "antigravity":
            data.pop(NAME, None)
            if program:
                data[NAME] = _hooks(client, program)
        elif client.id == "kiro":  # the whole file is ours
            data = {"version": "v1", **_hooks(client, program)} if program else {}
        else:
            hooks = _without_ours(data.get("hooks") or {})
            for event, groups in (_hooks(client, program) if program else {}).items():
                hooks[event] = [*hooks.get(event, []), *groups]
            data.pop("hooks", None)
            if hooks:
                data["hooks"] = hooks
            if client.id == "cursor":
                if hooks:
                    data = {"version": 1, **data}
                elif data == {"version": 1}:
                    data = {}
        if client.id == "claude":  # the project's tool server is ours, so it needs no second question
            servers = [s for s in data.pop("enabledMcpjsonServers", None) or [] if s != NAME] + ([NAME] if program else [])
            if servers:
                data["enabledMcpjsonServers"] = servers
        return json.dumps(data, indent=2) + "\n" if data else ""

    return change


def _with_tools(client: Client, program: Optional[str], root: Path) -> Callable[[str], str]:
    def in_json(text: str) -> str:
        data, word = _json(text), "servers" if client.id == "vscode" else "mcpServers"
        servers = {k: v for k, v in (data.pop(word, None) or {}).items() if k != NAME}
        if program:  # Antigravity does not promise to start it in the project
            servers[NAME] = {"command": program, "args": ["-C", str(root), "mcp"] if client.id in ("antigravity", "cursor", "kiro", "vscode") else ["mcp"], **({"type": "stdio"} if client.id == "vscode" else {})}
        if servers:
            data[word] = servers
        return json.dumps(data, indent=2) + "\n" if data else ""

    def in_toml(text: str) -> str:
        kept, ours = [], False
        for line in text.split("\n"):
            if line.strip().startswith("["):
                ours = bool(re.match(rf"\s*\[\s*mcp_servers\s*\.\s*[\"']?{NAME}[\"']?\s*[.\]]", line))
            if not ours:
                kept.append(line)
        out = "\n".join(kept).strip("\n")
        if program:
            out += f'\n\n[mcp_servers.{NAME}]\ncommand = {json.dumps(program)}\nargs = ["mcp"]\ntool_timeout_sec = 120'
        out = out.strip("\n") + "\n" if out.strip() else ""
        was, now = tomllib.loads(text), tomllib.loads(out)
        for data in (was, now):
            data.get("mcp_servers", {}).pop(NAME, None)
            if not data.get("mcp_servers", True):
                del data["mcp_servers"]
        if was != now:  # written in a way that this does not understand
            raise ValueError("something else would change")
        return out

    return in_toml if client.tools.endswith(".toml") else in_json


# ---- writing them ------------------------------------------------------------------------------------------------------


def _planned(root: Path, name: str, change: Callable[[str], str]) -> tuple:
    """(what is in the file, what should be). A file that is not valid is left alone."""
    place = root / name
    for part in [place, *place.parents]:
        if part == root:
            break
        if part.is_symlink():
            raise NotHere(f"{name} goes through a link, so it was left alone")
    try:
        before = place.read_text("utf-8") if place.is_file() else ""
        after = change(before)
    except (ValueError, AttributeError, TypeError, OSError):  # broken TOML and JSON are ValueErrors
        raise NotHere(f"{name} is not valid, so it was left alone") from None
    return before, after


def _write(root: Path, name: str, change: Callable[[str], str]) -> None:
    place = root / name
    before, after = _planned(root, name, change)
    if after == before:
        return
    if after:
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(after, "utf-8")
    else:
        place.unlink()
        for folder in place.parents:
            if folder == root or any(folder.iterdir()):
                break
            folder.rmdir()


def _parts(client: Client) -> List[str]:
    return [n for n in (client.hooks, client.tools, client.skill) if n]


def _hide(root: Path, names: List[str], hidden: bool) -> None:
    """These files name a program on this machine, so git should not offer them. .git/info/exclude is private, .gitignore is not."""
    place = common_dir(root) / "info" / "exclude"
    lines = place.read_text("utf-8").split("\n") if place.is_file() else []
    wanted = [f"/{n}" for n in names]
    lines = [x for x in lines if x not in wanted] if not hidden else [*lines, *(w for w in wanted if w not in lines)]
    place.parent.mkdir(exist_ok=True)
    place.write_text("\n".join(x for i, x in enumerate(lines) if x or i < len(lines) - 1).strip("\n") + "\n", "utf-8")


def connect(folder: Path, agent: str, program: str) -> dict:
    """{name, files, shared, after}. `shared`: files that belong to the team's repository and were changed too."""
    client, root = CLIENTS[agent], root_of(folder)
    changes = {**({client.hooks: _with_hooks(client, program)} if client.hooks else {}), client.tools: _with_tools(client, program, root), client.skill: lambda text: SKILL if not text or _MARK in text else text}  # a skill of that name that is not ours stays
    for name, change in changes.items():  # all of it or nothing: a problem in the last file must not leave half a connection
        _planned(root, name, change)
    if agent == "claude" and (root / ".claude/settings.json").is_file():  # where earlier versions of this app put the hook
        _write(root, ".claude/settings.json", _with_hooks(client, None))
    new = [n for n in _parts(client) if not (root / n).exists()]
    _hide(root, new, True)
    kept, fresh = common_dir(root) / "sdlc" / "before", state(root, agent) == "no"
    for name, change in changes.items():
        if name not in new and fresh:
            (kept / name).parent.mkdir(parents=True, exist_ok=True)
            (kept / name).write_bytes((root / name).read_bytes())
        _write(root, name, change)
    return {"id": agent, "name": client.name, "files": _parts(client), "shared": [n for n in _parts(client) if n not in new and tracked(root, n)], "after": client.after}


def disconnect(folder: Path, agent: str) -> dict:
    client, root = CLIENTS[agent], root_of(folder)
    others = [c for c in CLIENTS.values() if c.id != agent and state(root, c.id) != "no"]
    if client.hooks:
        _write(root, client.hooks, _with_hooks(client, None))
    _write(root, client.tools, _with_tools(client, None, root))
    if not any(c.skill == client.skill for c in others):
        _write(root, client.skill, lambda text: "" if text == SKILL else text)
    kept = common_dir(root) / "sdlc" / "before"
    for name in _parts(client):  # the same bytes as before, unless something else was changed meanwhile
        if (kept / name).is_file():
            was = (kept / name).read_bytes()
            now = (root / name).read_bytes() if (root / name).is_file() else b""
            if _same_settings(name, was, now):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(was)
            (kept / name).unlink()
    _hide(root, [n for n in _parts(client) if not (root / n).exists()], False)
    return {"id": agent, "name": client.name}


def _same_settings(name: str, a: bytes, b: bytes) -> bool:
    try:
        read = tomllib.loads if name.endswith(".toml") else _json
        return read(a.decode("utf-8")) == read(b.decode("utf-8"))
    except ValueError:
        return a == b


def state(folder: Path, agent: str) -> str:
    """connected, partly or no."""
    client, found = CLIENTS[agent], 0 if CLIENTS[agent].hooks else 1
    for name, key in ((client.hooks, "hook"), (client.tools, NAME)):
        if not name:
            continue
        try:
            text = (folder / name).read_text("utf-8")
            data = tomllib.loads(text) if name.endswith(".toml") else _json(text)
        except (OSError, ValueError):
            continue
        if key == NAME:
            servers = data.get("mcp_servers") or data.get("servers" if agent == "vscode" else "mcpServers")
            found += isinstance(servers, dict) and NAME in servers
        else:
            hooks = data.get(NAME) if agent == "antigravity" else data.get("hooks")
            found += any(_is_ours(c) for c in _commands(hooks))
    return "connected" if found == 2 else "partly" if found and client.hooks else "no"
