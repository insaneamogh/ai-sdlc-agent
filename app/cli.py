"""The coding agent in a terminal, working directly in the current folder.

It is the same engine the web app uses, run inside this process: same tools, sandbox, checks, traces and history.
"""

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

os.environ.setdefault("LOG_LEVEL", "ERROR")

USER = "local"  # sessions and keys of the terminal belong to this account, which nobody can sign in to
EXITS = {"verified": 0, "answered": 0, "planned": 0, "unverified": 2, "stopped": 2}
LEVELS = {"ask": "asks before every edit and command", "edits": "edits freely, asks before commands", "auto": "edits and runs commands freely"}
HELP = """\
[b]Just type[/b] what you want changed, or ask about the code. While it works, type to add a detail or change direction.
[b]@[/b] completes file names. [b]Ctrl-C[/b] stops the current task. [b]Esc Enter[/b] starts a new line.

[b]/plan[/b] [dim]text[/dim]        plan without changing anything      [b]/build[/b]          carry out the plan
[b]/diff[/b]             show what changed                  [b]/undo[/b]           take back the last edits
[b]/permission[/b] [dim]level[/dim] ask, edits or auto                 [b]/model[/b] [dim]name[/dim]     use another model
[b]/sessions[/b]         earlier work in this folder        [b]/resume[/b] [dim]number[/dim]  carry on with one
[b]/new[/b]              start over                         [b]/login[/b]          add a model key
[b]/trace[/b]            where the time and tokens went     [b]/exit[/b]           leave"""


def parse(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="sdlc", description="A coding agent that works in the current folder, on your own model key.",
                                epilog="Other commands: sdlc login, sdlc web, sdlc undo, sdlc demo")
    p.add_argument("task", nargs="*", help="what to do; leave out to start a conversation")
    p.add_argument("-C", dest="folder", default=".", metavar="DIR", help="work in this folder")
    p.add_argument("-p", "--print", dest="headless", action="store_true", help="do the task without asking anything, print the result and exit")
    p.add_argument("--json", action="store_true", help="with -p, print the result as JSON")
    p.add_argument("--events", action="store_true", help="with -p, print every event as a line of JSON")
    p.add_argument("--plan", action="store_true", help="plan only, change nothing")
    p.add_argument("--permission", choices=list(LEVELS), help="how much it may do alone (default: ask, or auto with -p)")
    p.add_argument("--provider", help="with an API key in the environment, such as anthropic or openai")
    p.add_argument("--model", help="model to use")
    p.add_argument("-c", "--continue", dest="resume", action="store_true", help="carry on with the last session in this folder")
    p.add_argument("--port", type=int, default=8001, help="for sdlc web")
    a = p.parse_args(argv)
    a.command = a.task.pop(0) if a.task and a.task[0] in ("login", "web", "undo", "demo") and (len(a.task) == 1) else ""
    if a.headless and not a.task and not a.command and not sys.stdin.isatty():
        a.task = [sys.stdin.read()]
    if a.headless and not (a.task or a.command):
        p.error("-p needs a task")
    return a


class Stop(Exception):
    """Ends the program with a message."""


# ---- who is asking and with which model ------------------------------------

def ensure_user() -> None:
    from sqlalchemy import insert, select
    from app.db import engine, now_ms, users
    with engine().begin() as c:
        if not c.execute(select(users.c.id).where(users.c.id == USER)).first():
            c.execute(insert(users).values(id=USER, email="local@terminal", password_hash="00$00", created_at=now_ms()))


def preferences(**change: Any) -> Dict[str, Any]:
    from app.db import data_dir
    path = data_dir() / "terminal.json"
    saved = json.loads(path.read_text("utf-8")) if path.exists() else {}
    if change:
        saved.update(change)
        path.write_text(json.dumps(saved, indent=1), "utf-8")
    return saved


async def add_key(provider: str, secret: str, base_url: str = "", label: str = "") -> dict:
    from fastapi import HTTPException
    from app.api.accounts import NewKey, add_key as save
    try:
        return await save(NewKey(provider=provider, secret=secret, base_url=base_url, label=label), {"id": USER})
    except HTTPException as e:
        raise Stop(str(e.detail))


def key_from_environment(wanted: Optional[str]) -> Optional[tuple]:
    """(provider id, variable name, key) from variables such as ANTHROPIC_API_KEY."""
    from app.llm.catalog import PROVIDERS
    for p in PROVIDERS.values():
        name = f"{p.id.upper()}_API_KEY"
        if (not wanted or p.id == wanted) and p.key_required and os.environ.get(name):
            return p.id, name, os.environ[name]
    return None


async def connect(args: argparse.Namespace, ask) -> tuple:
    """(credential row, model). `ask` is None when nobody is there to answer."""
    from app import credentials as creds
    from app.llm.catalog import PROVIDERS
    if args.provider and args.provider not in PROVIDERS:
        raise Stop(f"Unknown provider. Choose one of: {', '.join(PROVIDERS)}")
    rows, last = creds.llm_credentials(USER), preferences()
    rows = [r for r in rows if not args.provider or r["provider"] == args.provider]
    row = next((r for r in rows if r["id"] == last.get("credential")), rows[0] if rows else None)
    if not row:
        found = key_from_environment(args.provider)
        if found and (args.provider or (ask and (await ask(f"Use the key in {found[1]}? [Y/n] ")).strip().lower() in ("", "y", "yes"))):
            row = await add_key(found[0], found[2], label=f"{PROVIDERS[found[0]].name} (from {found[1]})")
        elif args.provider and not PROVIDERS[args.provider].key_required and args.provider != "custom":
            row = await add_key(args.provider, "")
        elif ask:
            row = await login(ask)
        else:
            raise Stop("No model is connected. Run `sdlc login`, or set a key such as ANTHROPIC_API_KEY and pass --provider anthropic.")
    model = args.model or (last.get("model") if last.get("credential") == row["id"] else "") or row["meta"].get("model")
    if not model:
        if not ask:
            raise Stop("Pass --model to choose a model")
        model = await choose_model(row, ask)
    preferences(credential=row["id"], model=model)
    return creds.find_llm(USER, row["id"]), model


async def login(ask) -> dict:
    from app.llm.catalog import PROVIDERS
    say = console().print
    names = list(PROVIDERS.values())
    say("\n[b]Connect a model[/b]\nPaste a key from any provider, or choose a number to type its address or use a local model.\n")
    for i, p in enumerate(names, 1):
        say(f"  {i:2}  {p.name}" + (f"  [dim]{p.key_url}[/dim]" if p.key_url else ""))
    while True:
        text = (await ask("\nKey or number: ", secret=True)).strip()
        if not text:
            raise Stop("Nothing was connected")
        provider = names[int(text) - 1] if text.isdigit() and 0 < int(text) <= len(names) else None
        secret, url = "", ""
        if not provider:
            match = [p for p in names if any(text.startswith(x) for x in p.key_prefixes)]
            secret = text
            provider = max(match, key=lambda p: max(len(x) for x in p.key_prefixes)) if match else None
            if not provider:
                pick = (await ask("Which provider is this key from? Number: ")).strip()
                if not (pick.isdigit() and 0 < int(pick) <= len(names)):
                    continue
                provider = names[int(pick) - 1]
        if provider.custom_url:
            url = (await ask("Address: ", default=provider.base_url)).strip()
        if not secret and provider.id != "ollama":
            secret = (await ask(f"{provider.name} key{'' if provider.key_required else ' (empty if it needs none)'}: ", secret=True)).strip()
        try:
            row = await add_key(provider.id, secret, url)
        except Stop as e:
            say(f"[red]{e}[/red]")
            continue
        say(f"[green]Connected to {provider.name}.[/green] The key is stored encrypted on this machine.")
        return row


async def choose_model(row: dict, ask) -> str:
    from fastapi import HTTPException
    from app.api.accounts import key_models
    try:
        ids = [m["id"] for m in (await key_models(row["id"], {"id": USER}))["models"]]
    except HTTPException as e:
        raise Stop(str(e.detail))
    if ids:
        console().print(f"\n{len(ids)} models. Start typing or press Tab to see them.")
    while True:
        model = (await ask("Model: ", words=ids)).strip()
        if model and (not ids or model in ids):
            return model
        near = [m for m in ids if model and model.lower() in m.lower()]
        if len(near) == 1:
            return near[0]
        console().print("[yellow]Choose one from the list" + (f": {', '.join(near[:8])}" if near else "") + "[/yellow]")


# ---- showing what happens ---------------------------------------------------

_console = None


def console():
    global _console
    if _console is None:
        from rich.console import Console
        _console = Console(highlight=False)
    return _console


def tokens(n: int) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def print_diff(text: str, limit: int = 40) -> None:
    from rich.text import Text
    lines = [ln for ln in text.split("\n") if ln]
    for ln in lines[:limit]:
        style = "green" if ln[0] == "+" else "red" if ln[0] == "-" else "cyan" if ln[0] == "@" else "dim"
        console().print(Text("    " + ln, style=style), soft_wrap=True)
    if len(lines) > limit:
        console().print(f"    [dim]{len(lines) - limit} more lines, see /diff[/dim]")


VERBS = {"explore_code": ("Explored", "query"), "read_file": ("Read", "path"), "list_files": ("Listed", "pattern"), "search_text": ("Searched", "pattern"),
         "code_intel": ("Looked up", "symbol"), "edit_file": ("Edited", "path"), "write_file": ("Wrote", "path"), "delete_file": ("Deleted", "path"),
         "run_command": ("Ran", "command"), "delegate": ("Asked a helper", "question")}


class Screen:
    """Turns events into lines. Everything it is given has already had secrets removed."""

    def __init__(self):
        self.calls: Dict[str, tuple] = {}
        self.usage: Dict[str, Any] = {}
        self.doing = ""
        self.approval: Optional[dict] = None

    def show(self, event: dict) -> None:
        from rich.markdown import Markdown
        from rich.markup import escape
        from rich.padding import Padding
        say, kind, d = console().print, event["type"], event["data"]
        if kind == "delta":
            self.doing = "Writing" if d["channel"] == "text" else "Thinking"
        elif kind == "usage":
            self.usage = d
        elif kind == "setup":
            say(f"  [dim]{escape(d['text'])}[/dim]")
        elif kind == "assistant" and d["text"]:
            say(Padding(Markdown(d["text"]), (1, 0, 0, 0)))
        elif kind == "tool_start":
            self.calls[d["id"]] = (d["args"], time.monotonic())
            verb, arg = VERBS.get(d["name"], (d["name"], ""))
            self.doing = f"{verb}: {str(d['args'].get(arg, ''))[:60]}"
        elif kind == "tool_end":
            self._tool(d)
            self.doing = "Thinking"
        elif kind == "plan":
            say()
            for s in d["steps"]:
                mark, style = {"done": ("✓", "dim"), "in_progress": ("▸", "bold")}.get(s["status"], ("·", "default"))
                say(f"  [{style}]{mark} {escape(s['step'])}[/{style}]")
        elif kind == "requirements":
            for r in d["items"]:
                say(f"  [dim]{escape(r['id'])}[/dim] {escape(r['description'])}")
        elif kind == "approval":
            self.approval = d
            title = {"edit": d["text"], "command": "Run this command?", "network": "Run this command with network access?"}[d["kind"]]
            say(f"\n[yellow]●[/yellow] [b]{escape(title)}[/b]")
            print_diff(d["diff"], 80) if d.get("diff") else say(f"    {escape(d['text'])}") if d["kind"] != "edit" else None
        elif kind == "approval_done":
            self.approval = None
        elif kind == "notice":
            say(f"  [{'dim' if d['level'] == 'info' else 'yellow'}]{escape(d['text'])}[/]")
        elif kind == "status" and d.get("error"):
            say(f"\n[red]●[/red] {escape(d['error'])}")
        elif kind == "status" and d["status"] == "cancelled":
            say("\n[yellow]●[/yellow] Stopped")
        elif kind == "result":
            self._result(d)

    def _tool(self, d: dict) -> None:
        from rich.markup import escape
        args, began = self.calls.pop(d["id"], ({}, time.monotonic()))
        if d["name"] == "update_plan":
            return
        verb, arg = VERBS.get(d["name"], (d["name"], ""))
        meta, took = d["meta"], time.monotonic() - began - (d["meta"].get("waited_ms") or 0) / 1000
        what = " ".join(str(args.get(arg, "")).split())
        note = f" [green]+{meta['added']}[/green] [red]-{meta['removed']}[/red]" if "added" in meta else ""
        if "exit" in meta:
            note = " [green]passed[/green]" if d["ok"] and meta["check"] else "" if d["ok"] else f" [red]exit {meta['exit']}[/red]"
        elif not d["ok"]:
            note = " [yellow]did not work[/yellow]"
        console().print(f"  [dim]{verb}[/dim] {escape(what[:110])}{note}" + (f" [dim]{took:.0f}s[/dim]" if took >= 2 else ""), soft_wrap=False)
        if meta.get("diff"):
            print_diff(meta["diff"], 14)
        if meta.get("errors") or ("exit" in meta and not d["ok"]):
            for ln in [x for x in d["output"].strip().split("\n") if x.strip()][-6:]:
                console().print(f"    [dim]{escape(ln[:200])}[/dim]")

    def _result(self, d: dict) -> None:
        from rich.markdown import Markdown
        from rich.markup import escape
        from rich.padding import Padding
        say = console().print
        head = {"verified": f"[green]●[/green] [b]Done and checked[/b] [dim]{escape(d.get('evidence') or '')} passed on the final code[/dim]",
                "unverified": f"[yellow]●[/yellow] [b]Done, but not verified:[/b] {escape(d.get('reason') or '')}",
                "stopped": f"[yellow]●[/yellow] [b]Stopped early:[/b] {escape(d.get('reason') or '')}",
                "planned": "[green]●[/green] [b]Plan ready[/b]"}.get(d["outcome"], "")
        if d.get("reason") == "Stopped":
            return
        say()
        if head:
            say(head)
        if d.get("summary"):
            say(Padding(Markdown(d["summary"]), (0, 0, 0, 2 if head else 0)))
        if d.get("caution"):
            say(f"  [yellow]{escape(d['caution'])}[/yellow]")
        if d["outcome"] == "planned":
            say("  [dim]/build carries it out. Or say what to change.[/dim]")
        elif d["files"] and d["outcome"] != "answered":
            say(f"  [dim]{len(d['files'])} file{'s' * (len(d['files']) != 1)} changed this session. /diff shows them, /undo takes back this request.[/dim]")


# ---- sessions ----------------------------------------------------------------

def sessions_here(folder: Path) -> List[dict]:
    from app.harness.runner import list_runs
    return [r for r in list_runs(USER, 200) if r["source"].get("path") == str(folder)]


def alive(run: dict) -> bool:
    """Is another terminal working on this right now?"""
    pid = run["options"].get("pid")
    if run["status"] not in ("queued", "running", "waiting") or not pid or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class Session:
    def __init__(self, args: argparse.Namespace, folder: Path):
        from app.harness.runner import manager
        self.args, self.folder, self.manager = args, folder, manager
        self.mode = "plan" if args.plan else "build"
        self.permission = args.permission or ("auto" if args.headless or args.command == "demo" else preferences().get("permission", "ask"))
        self.run_id: Optional[str] = None
        self.seen = 0
        self.credential: dict = {}
        self.model = ""

    @property
    def busy(self) -> bool:
        live = self.manager._live.get(self.run_id or "")
        return bool(live and live.busy)

    @property
    def run(self) -> Optional[dict]:
        from app.harness.runner import get_run
        return get_run(self.run_id) if self.run_id else None

    async def send(self, text: str) -> None:
        if self.run_id:
            if not self.busy:
                self.manager.configure(self.run, permission=self.permission, pid=os.getpid())
            await self.manager.message(self.run, text, None if self.busy else self.mode)
            return
        options = {"client": "terminal", "pid": os.getpid(), "mode": self.mode, "permission": self.permission, "unattended": self.args.headless}
        source = {"type": "demo"} if self.args.command == "demo" else {"type": "local", "path": str(self.folder), "in_place": True}
        self.run_id = await self.manager.start(USER, text, source, options, self.credential, self.model)
        self.seen = 0

    async def follow(self, show) -> None:
        async for event in self.manager.subscribe(self.run, self.seen):
            if event:
                self.seen = event.get("seq", self.seen)
                if event["type"] != "user":
                    show(event)

    def resume(self, run: dict) -> None:
        from sqlalchemy import func, select
        from app.db import engine, run_events
        if alive(run):
            raise Stop("Another terminal is working on that session")
        self.run_id, self.mode = run["id"], run["options"].get("mode", "build")
        with engine().connect() as c:
            self.seen = c.execute(select(func.max(run_events.c.seq)).where(run_events.c.run_id == run["id"])).scalar() or 0


class Interactive:
    def __init__(self, session: Session):
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings
        from app.db import data_dir
        self.s, self.screen, self.watch, self.began = session, Screen(), None, 0.0
        self.files: List[str] = []
        outer = self
        commands = [m for m in re.findall(r"\[b\](/\w+)\[/b\]", HELP)]

        class Complete(Completer):
            def get_completions(self, document, _):
                before = document.text_before_cursor
                if re.fullmatch(r"/\w*", before):
                    yield from (Completion(c + " ", -len(before)) for c in commands if c.startswith(before))
                elif m := re.search(r"(?:^|\s)@(\S*)$", before):
                    part = m.group(1).lower()
                    hits = sorted((f for f in outer.files if part in f.lower()), key=lambda f: (part not in f.rsplit("/", 1)[-1].lower(), len(f)))
                    yield from (Completion(f, -len(part)) for f in hits[:30])

        keys = KeyBindings()

        @keys.add("escape", "enter")
        def _(event):
            event.current_buffer.insert_text("\n")

        history = data_dir() / "history"
        history.touch(mode=0o600)
        self.prompt = PromptSession(history=FileHistory(str(history)), completer=Complete(), complete_while_typing=True,
                                    key_bindings=keys, bottom_toolbar=self.toolbar, refresh_interval=0.5)

    def toolbar(self) -> str:
        s, u = self.s, self.screen.usage
        left = f" {s.model}  {s.permission}{'  planning' if s.mode == 'plan' else ''}"
        if not s.busy:
            return left + "  /help"
        if self.screen.approval:
            return f"{left}  Waiting for you  Ctrl-C stops the task"
        spin = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"[int(time.monotonic() * 2) % 10]
        use = f"  step {u['steps']}  {tokens(u['input_tokens'] + u['output_tokens'])} tokens  context {u['context']:.0%}" if u else ""
        return f"{left}  {spin} {self.screen.doing or 'Starting'}  {time.monotonic() - self.began:.0f}s{use}  Ctrl-C stops"

    def label(self) -> str:
        if self.screen.approval:
            return "Allow? [y]es, [a]lways, [n]o, or say what to do instead: "
        return "\n› "

    async def ask(self, text: str, secret: bool = False, words: Optional[List[str]] = None, default: str = "") -> str:
        """One question outside the conversation, so that keys never land in the history file."""
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import FuzzyWordCompleter
        try:
            return await PromptSession(completer=FuzzyWordCompleter(words) if words else None).prompt_async(text, is_password=secret, default=default)
        except (EOFError, KeyboardInterrupt):
            raise Stop("")

    async def start(self) -> int:
        from prompt_toolkit.patch_stdout import patch_stdout
        s, say = self.s, console().print
        if s.args.command != "demo":
            s.credential, s.model = await connect(s.args, self.ask)
        else:
            s.credential, s.model = {"id": None, "provider": "demo"}, "scripted demo"
        say(f"\n[b]AI SDLC Agent[/b]  {s.model} in {s.folder}\n[dim]It {LEVELS[s.permission]}. Your git history is never touched. /help lists commands.[/dim]")
        self.files = await asyncio.to_thread(project_files, s.folder)
        if s.args.resume:
            earlier = sessions_here(s.folder)
            if not earlier:
                raise Stop("There is no earlier session in this folder")
            s.resume(earlier[0])
            say(f"[dim]Carrying on with: {earlier[0]['title']}[/dim]")
        from app.llm.demo import TASK
        first = TASK if s.args.command == "demo" else " ".join(s.args.task)
        warned = False
        with patch_stdout(raw=True):
            if first:
                say(f"\n› {first}", markup=False)
                await self.deliver(first)
            while True:
                try:
                    text = (await self.prompt.prompt_async(self.label)).strip()
                    warned = False
                except KeyboardInterrupt:
                    if s.busy:
                        await s.manager.cancel(s.run_id)
                    elif warned:
                        break
                    else:
                        warned = True
                        say("[dim]Press Ctrl-C again to leave[/dim]")
                    continue
                except EOFError:
                    break
                if text in ("/exit", "/quit", "exit", "quit"):
                    break
                try:
                    await self.handle(text)
                except Stop as e:
                    say(f"[yellow]{e}[/yellow]") if str(e) else None
                except Exception as e:  # noqa: BLE001 - a failed command must not end the conversation
                    say(f"[red]{getattr(e, 'detail', None) or e}[/red]")
        if s.run_id and s.args.command != "demo":
            say("[dim]Carry on later with: sdlc -c[/dim]")
        return 0

    async def deliver(self, text: str) -> None:
        idle = not self.s.busy
        if idle:
            self.began, self.screen.usage, self.screen.doing = time.monotonic(), {}, ""
        await self.s.send(text)
        if idle:
            if self.watch:
                await self.watch
            self.watch = asyncio.create_task(self.s.follow(self.screen.show))

    async def handle(self, text: str) -> None:
        ask = self.screen.approval
        if ask:
            word = text.lower()
            if not text:
                return
            yes = word in ("y", "yes", "a", "always")
            self.s.manager.approve(self.s.run_id, ask["id"], yes, word in ("a", "always"))
            if not yes and word not in ("n", "no"):
                await self.s.send(text)
        elif text.startswith("/") and (m := re.fullmatch(r"/(\w+)\s*(.*)", text, re.S)):
            action = getattr(self, f"do_{m[1]}", None)
            if not action:
                raise Stop(f"There is no /{m[1]}. /help lists the commands.")
            await action(m[2].strip())
        elif text:
            await self.deliver(text)

    # ---- commands ----

    def _idle(self) -> None:
        if self.s.busy:
            raise Stop("Press Ctrl-C to stop the task first")

    async def do_help(self, _) -> None:
        console().print(HELP)

    async def do_plan(self, text) -> None:
        self._idle()
        self.s.mode = "plan"
        await self.deliver(text) if text else console().print("[dim]Planning. Nothing will be changed until /build.[/dim]")

    async def do_build(self, text) -> None:
        self._idle()
        planned = self.s.mode == "plan" and self.s.run_id
        self.s.mode = "build"
        if text or planned:
            await self.deliver(text or "Carry out the plan.")
        else:
            console().print("[dim]Edits are on[/dim]")

    async def do_diff(self, _) -> None:
        from rich.syntax import Syntax
        from app.harness.runner import workspace_for
        if not self.s.run_id:
            raise Stop("Nothing has changed yet")
        ws = workspace_for(self.s.run_id)
        diff = await ws.diff() if ws.exists else ""
        console().print(Syntax(diff, "diff", background_color="default") if diff else "[dim]No changes this session[/dim]")

    async def do_undo(self, _) -> None:
        self._idle()
        if not self.s.run_id:
            raise Stop("There is nothing to undo")
        report_undo(await self.s.manager.undo(self.s.run))

    async def do_permission(self, level) -> None:
        if level not in LEVELS:
            for k, v in LEVELS.items():
                console().print(f"  {'[b]' if k == self.s.permission else ''}{k:6}{'[/b]' if k == self.s.permission else ''} {v}")
            return
        self.s.permission = level
        preferences(permission=level)
        if self.s.run_id:
            self.s.manager.configure(self.s.run, permission=level)
        console().print(f"[dim]It now {LEVELS[level]}. Network access is always asked for.[/dim]")

    do_permissions = do_permission

    async def do_model(self, name) -> None:
        self._idle()
        name = name or await choose_model(self.s.credential, self.ask)
        if self.s.run_id:
            await self.s.manager.use_model(self.s.run, self.s.credential, name)
        self.s.model = name
        preferences(credential=self.s.credential["id"], model=name)

    async def do_login(self, _) -> None:
        from app import credentials as creds
        self._idle()
        row = await login(self.ask)
        model = await choose_model(row, self.ask)
        self.s.credential = creds.find_llm(USER, row["id"])
        await self.do_model(model)

    async def do_sessions(self, _) -> None:
        rows = sessions_here(self.s.folder)[:15]
        for i, r in enumerate(rows, 1):
            when = time.strftime("%d %b %H:%M", time.localtime(r["created_at"] / 1000))
            state = "open in another terminal" if alive(r) else (r["result"] or {}).get("outcome") or r["status"]
            console().print(f"  {i:2}  [dim]{when}[/dim]  {r['title']}  [dim]{state}[/dim]", markup=True)
        console().print("[dim]/resume and a number carries on[/dim]" if rows else "[dim]No earlier sessions in this folder[/dim]")

    async def do_resume(self, number) -> None:
        self._idle()
        rows = sessions_here(self.s.folder)
        if not rows or (number and not (number.isdigit() and 0 < int(number) <= len(rows))):
            raise Stop("Give a number from /sessions")
        run = rows[int(number or 1) - 1]
        self.s.resume(run)
        console().print(f"[dim]Carrying on with: {run['title']}[/dim]")

    async def do_new(self, _) -> None:
        self._idle()
        self.s.run_id, self.s.mode, self.screen.usage = None, "build", {}
        self.files = await asyncio.to_thread(project_files, self.s.folder)
        console().print("[dim]New session[/dim]")

    async def do_trace(self, _) -> None:
        from rich.table import Table
        from sqlalchemy import select
        from app.db import engine, spans
        if not self.s.run_id:
            raise Stop("Nothing has run yet")
        with engine().connect() as c:
            rows = c.execute(select(spans).where(spans.c.run_id == self.s.run_id).order_by(spans.c.start_ms)).all()
        table = Table(box=None, header_style="dim")
        for name in ("", "step", "seconds", "tokens in", "cached", "out"):
            table.add_column(name, justify="left" if name in ("", "step") else "right")
        parents = {r.id: r.parent_id for r in rows}
        for r in rows[-60:]:
            depth, p = 0, r.parent_id
            while p:
                depth, p = depth + 1, parents.get(p)
            a = r.attrs
            table.add_row(r.kind, "  " * depth + r.name[:60], f"{((r.end_ms or r.start_ms) - r.start_ms) / 1000:.1f}",
                          *(tokens(a[k]) if a.get(k) else "" for k in ("gen_ai.usage.input_tokens", "cached_tokens", "gen_ai.usage.output_tokens")))
        console().print(table)


def report_undo(done: dict) -> None:
    from rich.markup import escape
    say = console().print
    say(f"Took back the changes of: {escape(done['request'][:90])}")
    for name in done["restored"]:
        say(f"  [dim]restored[/dim] {escape(name)}")
    for name in done["kept"]:
        say(f"  [yellow]left alone, it was changed since[/yellow] {escape(name)}")


def project_files(folder: Path) -> List[str]:
    """Names for completion. Uses the project's own git when there is one."""
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=folder, capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            return out.stdout.splitlines()[:20_000]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return []


async def headless(session: Session) -> int:
    """One task, nobody watching. The result goes to stdout and progress to stderr."""
    from rich.console import Console
    from app.llm.demo import TASK
    global _console
    s, args = session, session.args
    if args.command == "demo":
        s.credential, s.model, args.task = {"id": None, "provider": "demo"}, "scripted demo", [TASK]
    else:
        s.credential, s.model = await connect(args, None)
    if args.resume and (earlier := sessions_here(s.folder)):
        s.resume(earlier[0])
    _console = Console(file=sys.stderr, highlight=False)
    screen, result = Screen(), {}

    def show(event):
        if event["type"] == "result":
            result.update(event["data"])
        if args.events:
            print(json.dumps(event, default=str), flush=True) if "seq" in event else None
        elif not args.json and event["type"] != "result":
            screen.show(event)
    await s.send(" ".join(args.task))
    await s.follow(show)
    run = s.run
    done = result if run["status"] == "completed" else {**result, "outcome": run["status"], "reason": run["error"] or result.get("reason")}
    if args.json:
        print(json.dumps({"session": run["id"], "model": run["model"], **done, "steps": run["steps"], "input_tokens": run["input_tokens"],
                          "cached_tokens": run["cached_tokens"], "output_tokens": run["output_tokens"]}, indent=1))
    elif not args.events:
        why = "".join(f"\n{x}" for x in (done.get("reason") and f"Not verified: {done['reason']}", done.get("caution")) if x)
        if done.get("evidence"):
            print(f"Checked: {done['evidence']} passed on the final code", file=sys.stderr)
        print(f"{done.get('summary') or ''}{why}".strip() or done["outcome"])
    return EXITS.get(done["outcome"], 1)


# ---- web ----------------------------------------------------------------------

def web(args: argparse.Namespace, folder: Path) -> int:
    """The web app for this machine only, allowed to open projects inside `folder`."""
    import threading
    import webbrowser
    from app.config import PROJECT_ROOT
    ui = PROJECT_ROOT / "ui"
    built, sources = ui / "dist" / "index.html", [ui / "package.json", ui / "index.html", *(ui / "src").rglob("*.*")]
    if not built.exists() or max(p.stat().st_mtime for p in sources) > built.stat().st_mtime:
        npm = shutil.which("npm")
        if not npm:
            raise Stop("The interface has not been built yet, and that needs Node.js. Install it from https://nodejs.org")
        console().print("Building the interface. This takes up to a minute.")
        for step in ([] if (ui / "node_modules").is_dir() else [["ci", "--silent"]]) + [["run", "build", "--silent"]]:
            if subprocess.run([npm, *step], cwd=ui).returncode:
                raise Stop("The interface could not be built")
    os.environ.setdefault("WORKSPACE_ALLOWED_ROOTS", str(folder))
    import uvicorn
    url = f"http://localhost:{args.port}/app/"
    console().print(f"\n[b]{url}[/b]\n[dim]Projects inside {folder} can be opened. Ctrl-C stops the server.[/dim]\n")
    threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, log_level="warning")
    return 0


async def run(args: argparse.Namespace, folder: Path) -> int:
    from app.harness.runner import manager
    ensure_user()
    session = Session(args, folder)
    try:
        if args.command == "undo":
            earlier = [r for r in sessions_here(folder) if not alive(r)]
            if not earlier:
                raise Stop("There is no earlier session in this folder")
            report_undo(await manager.undo(earlier[0]))
            return 0
        if args.headless:
            return await headless(session)
        if not sys.stdin.isatty():
            raise Stop("This is not an interactive terminal. Use -p with a task.")
        chat = Interactive(session)
        if args.command == "login":
            row = await login(chat.ask)
            preferences(credential=row["id"], model=await choose_model(row, chat.ask))
            console().print("Ready. Run [b]sdlc[/b] in a project folder.")
            return 0
        return await chat.start()
    finally:
        await manager.shutdown()


def main(argv: Optional[List[str]] = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    try:
        from app.harness.workspace import WorkspaceError, check_in_place
        folder = Path(args.folder).expanduser().resolve()
        if args.command == "web":
            return web(args, folder)
        if args.command not in ("login", "demo"):
            try:
                check_in_place(folder)
            except WorkspaceError as e:
                raise Stop(str(e))
        from app.harness.runner import RunBusy
        try:
            return asyncio.run(run(args, folder))
        except (RunBusy, WorkspaceError) as e:
            raise Stop(str(e))
    except Stop as e:
        if str(e):
            print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
