"""The coding agent in a terminal, working directly in the current folder.

It is the same engine the browser's coding sessions use, run inside this process: same keys, tools, sandbox, checks, traces
and history.
"""

import argparse
import asyncio
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

os.environ.setdefault("LOG_LEVEL", "ERROR")

AGENTS = ("claude", "codex", "antigravity", "grok", "cursor", "kiro", "vscode")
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
                                epilog="Other commands: sdlc explain [commit], sdlc check [commit], sdlc connect [claude|codex|cursor|antigravity|kiro|grok|vscode|other], sdlc disconnect, sdlc notes, sdlc mcp, sdlc login, sdlc web, sdlc undo, sdlc demo")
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
    p.add_argument("--base", default="", metavar="BRANCH", help="for sdlc check: compare with where this branch left BRANCH")
    p.add_argument("--github", action="store_true", help="for sdlc check: also mark the lines in a GitHub Actions run")
    p.add_argument("--tests", default="", metavar="COMMAND", help="for sdlc check: break the changed lines on purpose and see whether this command notices")
    a = p.parse_args(argv)
    if a.task and a.task[0] == "check" and len(a.task) <= 2 and (len(a.task) == 1 or re.fullmatch(r"HEAD[~^\d]*|[0-9a-f]{7,40}", a.task[1])):
        a.command, a.commit, a.task = "check", (a.task[1:] or [""])[0], []
        return a
    if a.task and (a.task in (["mcp"], ["notes"], ["notes", "clear"]) or a.task[0] in ("hook", "connect", "disconnect") and (len(a.task) == 1 or len(a.task) == 2 and a.task[1] in (*AGENTS, "other"))):
        a.command, a.agent, a.task = a.task[0], (a.task[1:] or [""])[0], []
        return a
    if a.task and a.task[0] == "explain" and len(a.task) <= 2 and (len(a.task) == 1 or re.fullmatch(r"HEAD[~^\d]*|[0-9a-f]{7,40}", a.task[1])):
        a.command, a.commit, a.task = "explain", (a.task[1:] or [""])[0], []
        return a
    a.command = a.task.pop(0) if a.task and a.task[0] in ("login", "web", "undo", "demo") and (len(a.task) == 1) else ""
    if a.headless and not a.task and not a.command and not sys.stdin.isatty():
        a.task = [sys.stdin.read()]
    if a.headless and not (a.task or a.command):
        p.error("-p needs a task")
    return a


class Stop(Exception):
    """Ends the program with a message."""


# ---- who is asking and with which model ------------------------------------

# How a pasted key is recognised, and models that need no key.
KEYS = {"anthropic": ("sk-ant-",), "openai": ("sk-proj-", "sk-svcacct-"), "gemini": ("AIza",), "openrouter": ("sk-or-",), "groq": ("gsk_",),
        "xai": ("xai-",)}
OLLAMA = "http://localhost:11434/v1"


class App:
    """The accounts, sessions and settings of this machine, shared with the web app."""

    def __init__(self):
        from app.accounts import Accounts
        from app.coding.manager import SessionManager
        from app.config import get_settings
        self.settings = get_settings()
        self.accounts = Accounts(self.settings)
        self.user = self.accounts.local_user()
        self.manager = SessionManager(self.settings, self.accounts)
        self.folder = Path(self.settings.data_dir)

    async def close(self) -> None:
        await self.manager.shutdown()
        self.accounts.close()

    def preferences(self, **change: Any) -> Dict[str, Any]:
        path = self.folder / "terminal.json"
        saved = json.loads(path.read_text("utf-8")) if path.exists() else {}
        if change:
            saved.update(change)
            path.write_text(json.dumps(saved, indent=1), "utf-8")
        return saved

    async def models(self, provider: str, key: str = "", url: str = "") -> List[str]:
        """Models a key can use, straight from the provider. Also how a key is checked."""
        from app.errors import SDLCError
        from app.llm.backends import make_backend
        from app.llm.providers import PROVIDERS, Connection
        spec = PROVIDERS[provider]
        if not key.isascii() or any(c.isspace() for c in key):
            raise Stop("That is not a valid key: it contains spaces or unusual characters")
        backend = make_backend(Connection(provider, spec.kind, key, url or spec.base_url, "", True), 30, 1000)
        try:
            return await backend.models()
        except SDLCError as e:
            raise Stop(str(e))
        finally:
            await backend.close()

    def save(self, provider: str, key: str, model: str, url: str = "") -> None:
        """Encrypted, in the same place the web app keeps it."""
        hint = f"…{key[-4:]}" if len(key) >= 12 else "no key"
        self.accounts.save_credential(self.user["id"], provider, key, {"model": model, "hint": hint, **({"base_url": url} if url else {})})
        self.accounts.set_default_provider(self.user, provider)

    async def models_of(self, provider: str) -> List[str]:
        connection = self.accounts.connection(self.user, provider)
        if provider != "server":
            return await self.models(provider, connection.api_key, connection.base_url)
        return []


def key_from_environment(wanted: Optional[str]) -> Optional[tuple]:
    """(provider id, variable name, key) from variables such as ANTHROPIC_API_KEY."""
    from app.llm.providers import PROVIDERS
    for provider, spec in PROVIDERS.items():
        name = f"{provider.upper()}_API_KEY"
        if (not wanted or provider == wanted) and spec.needs_key and os.environ.get(name):
            return provider, name, os.environ[name]
    return None


async def connect(app: App, args: argparse.Namespace, ask) -> tuple:
    """(provider, model). `ask` is None when nobody is there to answer."""
    from app.llm.providers import PROVIDERS
    if args.provider and args.provider not in PROVIDERS:
        raise Stop(f"Unknown provider. Choose one of: {', '.join(PROVIDERS)}")
    connected = app.accounts.connections(app.user)
    if not connected or (args.provider and args.provider not in connected):
        found = key_from_environment(args.provider)
        if found and (args.provider or (ask and (await ask(f"Use the key in {found[1]}? [Y/n] ")).strip().lower() in ("", "y", "yes"))):
            names = await app.models(found[0], found[2])
            suggested = next((m for m in PROVIDERS[found[0]].preferred if m in names), "")
            model = args.model or (await choose_model(names, ask) if ask else suggested)
            if not model:
                raise Stop("Pass --model to choose a model")
            app.save(found[0], found[2], model)
            return found[0], model
        if not ask or args.provider:
            raise Stop("No model is connected. Run `sdlc login`, or set a key such as ANTHROPIC_API_KEY and pass --provider anthropic.")
        return await login(app, ask)
    provider = args.provider or app.accounts.default_provider(app.user)
    return provider, args.model or connected[provider]["model"]


async def login(app: App, ask) -> tuple:
    from app.llm.providers import PROVIDERS
    say = console().print
    choices = [*((p, s.name, s.key_url) for p, s in PROVIDERS.items() if p != "custom"), ("ollama", "Ollama, on this machine", ""),
               ("custom", "Any other OpenAI-compatible address", "")]
    say("\n[b]Connect a model[/b]\nPaste a key from any provider, or choose a number.\n")
    for i, (_, name, where) in enumerate(choices, 1):
        say(f"  {i:2}  {name}" + (f"  [dim]{where}[/dim]" if where else ""))

    def chosen(text: str) -> Optional[str]:
        return choices[int(text) - 1][0] if text.isdigit() and 0 < int(text) <= len(choices) else None
    while True:
        text = (await ask("\nKey or number: ", secret=True)).strip()
        if not text:
            raise Stop("Nothing was connected")
        provider, key, url = chosen(text), "", ""
        if not provider:
            key = text
            provider = next((p for p, starts in KEYS.items() if key.startswith(starts)), None) or chosen((await ask("Which provider is this key from? Number: ")).strip())
            if not provider:
                continue
        if provider in ("ollama", "custom"):
            url = (await ask("Address: ", default=OLLAMA if provider == "ollama" else "https://")).strip().rstrip("/")
        if not key and provider != "ollama":
            key = (await ask(f"Key{' (empty if it needs none)' if provider == 'custom' else ''}: ", secret=True)).strip()
        provider = "custom" if provider == "ollama" else provider
        try:
            names = await app.models(provider, key, url)
        except Stop as e:
            say(f"[red]{e}[/red]")
            continue
        model = await choose_model(names, ask)
        app.save(provider, key, model, url)
        say("[green]Connected.[/green] The key is stored encrypted on this machine and also works in `sdlc web`.")
        return provider, model


async def choose_model(names: List[str], ask) -> str:
    if names:
        console().print(f"\n{len(names)} models. Start typing or press Tab to see them.")
    while True:
        model = (await ask("Model: ", words=names)).strip()
        if model and (not names or model in names):
            return model
        near = [m for m in names if model and model.lower() in m.lower()]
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

class Session:
    def __init__(self, app: App, args: argparse.Namespace, folder: Path):
        self.app, self.args, self.folder, self.manager = app, args, folder, app.manager
        self.mode = "plan" if args.plan else "build"
        self.permission = args.permission or ("auto" if args.headless or args.command == "demo" else app.preferences().get("permission", "ask"))
        self.id: Optional[str] = None
        self.seen = 0
        self.provider, self.model = "", ""

    @property
    def busy(self) -> bool:
        return bool(self.id) and self.manager.busy(self.id)

    @property
    def row(self) -> dict:
        return self.manager.get(self.id)

    def earlier(self) -> List[dict]:
        return [s for s in self.manager.store.recent(self.app.user["id"], 200) if s["source"].get("path") == str(self.folder) and s["source"].get("in_place")]

    async def send(self, text: str) -> None:
        if self.id:
            if not self.busy:
                self.manager.configure(self.row, permission=self.permission, unattended=self.args.headless)
            await self.manager.message(self.row, text, None if self.busy else self.mode)
            return
        options = {"mode": self.mode, "permission": self.permission, "unattended": self.args.headless}
        source = {"type": "demo"} if self.args.command == "demo" else {"type": "local", "path": str(self.folder), "in_place": True}
        self.id = await self.manager.start(self.app.user, text, source, options, self.provider, self.model)
        self.seen = 0

    async def follow(self, show) -> None:
        async for event in self.manager.subscribe(self.row, self.seen):
            if event:
                self.seen = event.get("seq", self.seen)
                if event["type"] != "user":
                    show(event)

    def resume(self, session: dict) -> None:
        from app.coding.manager import alive_elsewhere
        if alive_elsewhere(session):
            raise Stop("Another terminal is working on that session")
        self.id, self.mode = session["id"], session["options"].get("mode", "build")
        self.seen = self.manager.store.last_event(self.id)


class Interactive:
    def __init__(self, session: Session):
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.history import FileHistory
        from prompt_toolkit.key_binding import KeyBindings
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

        history = session.app.folder / "history"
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
        s.provider, s.model = ("demo", "scripted demo") if s.args.command == "demo" else await connect(s.app, s.args, self.ask)
        say(f"\n[b]AI SDLC Agent[/b]  {s.model} in {s.folder}\n[dim]It {LEVELS[s.permission]}. Your git history is never touched. /help lists commands.[/dim]")
        self.files = await asyncio.to_thread(project_files, s.folder)
        if s.args.resume:
            earlier = s.earlier()
            if not earlier:
                raise Stop("There is no earlier session in this folder")
            s.resume(earlier[0])
            say(f"[dim]Carrying on with: {earlier[0]['title']}[/dim]")
        from app.coding.demo import TASK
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
                        await s.manager.cancel(s.id)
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
        if s.id and s.args.command != "demo":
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
            self.s.manager.approve(self.s.id, ask["id"], yes, word in ("a", "always"))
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
        planned = self.s.mode == "plan" and self.s.id
        self.s.mode = "build"
        if text or planned:
            await self.deliver(text or "Carry out the plan.")
        else:
            console().print("[dim]Edits are on[/dim]")

    async def do_diff(self, _) -> None:
        from rich.syntax import Syntax
        if not self.s.id:
            raise Stop("Nothing has changed yet")
        ws = self.s.manager.workspace(self.s.id)
        diff = await ws.diff() if ws.exists else ""
        console().print(Syntax(diff, "diff", background_color="default") if diff else "[dim]No changes this session[/dim]")

    async def do_undo(self, _) -> None:
        self._idle()
        if not self.s.id:
            raise Stop("There is nothing to undo")
        report_undo(await self.s.manager.undo(self.s.row))

    async def do_permission(self, level) -> None:
        if level not in LEVELS:
            for k, v in LEVELS.items():
                console().print(f"  {'[b]' if k == self.s.permission else ''}{k:6}{'[/b]' if k == self.s.permission else ''} {v}")
            return
        self.s.permission = level
        self.s.app.preferences(permission=level)
        if self.s.id:
            self.s.manager.configure(self.s.row, permission=level)
        console().print(f"[dim]It now {LEVELS[level]}. Network access is always asked for.[/dim]")

    do_permissions = do_permission

    async def do_model(self, name) -> None:
        self._idle()
        name = name or await choose_model(await self.s.app.models_of(self.s.provider), self.ask)
        await self._use(self.s.provider, name)

    async def _use(self, provider: str, model: str) -> None:
        if self.s.id:
            await self.s.manager.use_model(self.s.row, provider, model)
        self.s.provider, self.s.model = provider, model
        if provider != "server":
            self.s.app.accounts.update_public(self.s.app.user["id"], provider, model=model)

    async def do_login(self, _) -> None:
        self._idle()
        await self._use(*await login(self.s.app, self.ask))

    async def do_sessions(self, _) -> None:
        from app.coding.manager import alive_elsewhere
        rows = self.s.earlier()[:15]
        for i, r in enumerate(rows, 1):
            when = time.strftime("%d %b %H:%M", time.localtime(r["created_at"] / 1000))
            state = "busy in another terminal" if alive_elsewhere(r) else (r["result"] or {}).get("outcome") or r["status"]
            console().print(f"  {i:2}  [dim]{when}[/dim]  {r['title']}  [dim]{state}[/dim]", markup=True)
        console().print("[dim]/resume and a number carries on[/dim]" if rows else "[dim]No earlier sessions in this folder[/dim]")

    async def do_resume(self, number) -> None:
        self._idle()
        rows = self.s.earlier()
        if not rows or (number and not (number.isdigit() and 0 < int(number) <= len(rows))):
            raise Stop("Give a number from /sessions")
        run = rows[int(number or 1) - 1]
        self.s.resume(run)
        console().print(f"[dim]Carrying on with: {run['title']}[/dim]")

    async def do_new(self, _) -> None:
        self._idle()
        self.s.id, self.s.mode, self.screen.usage = None, "build", {}
        self.files = await asyncio.to_thread(project_files, self.s.folder)
        console().print("[dim]New session[/dim]")

    async def do_trace(self, _) -> None:
        from rich.table import Table
        if not self.s.id:
            raise Stop("Nothing has run yet")
        rows = self.s.manager.store.spans(self.s.id)
        table = Table(box=None, header_style="dim")
        for name in ("", "step", "seconds", "tokens in", "cached", "out"):
            table.add_column(name, justify="left" if name in ("", "step") else "right")
        parents = {r["id"]: r["parent_id"] for r in rows}
        for r in rows[-60:]:
            depth, p = 0, r["parent_id"]
            while p:
                depth, p = depth + 1, parents.get(p)
            a = r["attrs"]
            table.add_row(r["kind"], "  " * depth + r["name"][:60], f"{((r['end_ms'] or r['start_ms']) - r['start_ms']) / 1000:.1f}",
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
    from app.coding.demo import TASK
    global _console
    s, args = session, session.args
    if args.command == "demo":
        s.provider, s.model, args.task = "demo", "scripted demo", [TASK]
    else:
        s.provider, s.model = await connect(s.app, args, None)
    if args.resume and (earlier := s.earlier()):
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
    run = s.row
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


# ---- explain ------------------------------------------------------------------

async def explain(folder: Path, commit: str) -> int:
    """What a commit does, or what is not committed yet, told from the code alone. Nothing leaves this machine."""
    import tempfile
    os.environ["WORKSPACE_ALLOWED_ROOTS"] = str(folder)
    from app.config import get_settings
    get_settings.cache_clear()
    from app.insight import versions, worker
    from app.insight.manager import _walk
    with tempfile.TemporaryDirectory(prefix="sdlc-") as scratch:
        place = Path(scratch)
        told = await versions.prepare({"type": "edits", "path": str(folder), "ref": commit}, place, get_settings())
        result, _ = worker.analyse(place / "repo", _walk(place / "repo"), before=(place / "before", _walk(place / "before")))
    change, out = result["change"], console()
    code = lambda text: re.sub(r"`([^`]+)`", lambda m: f"[cyan]{_plain(m[1])}[/cyan]", _plain(text))  # noqa: E731
    if not change["steps"]:
        out.print("Nothing is different from the last commit. For an earlier one: [b]sdlc explain HEAD[/b]" if not commit else change["summary"])
        return 0
    out.print(f"\n[b]{_plain(told['title'])}[/b]\n{code(change['summary'])}")
    for news in change["news"]:
        out.print(f"  [green]new[/green] {_plain(news['name'])}  [dim]{_plain(news['what'])}[/dim]")
    found = {f["id"]: f for f in result["findings"]}
    for number, step in enumerate(change["steps"], 1):
        out.print(f"\n[b]{number}. {_plain(step['file'])}[/b]  [green]+{step['added']}[/green] [red]-{step['removed']}[/red]\n   [dim]{_plain(step['purpose'])}[/dim]")
        for note in step["notes"]:
            out.print(f"   {code(note)}")
        for part in step["parts"]:
            mark = {"added": "[green]new[/green]    ", "changed": "[yellow]changed[/yellow]", "removed": "[red]removed[/red]"}[part["status"]]
            out.print(f"   {mark} [b]{_plain(part['name'])}[/b]  {code(' '.join(x for x in (part['about'], *part['said']) if x))}")
        for left in step["left_behind"]:
            out.print(f"   [red]still used[/red] {_plain(left['name'])} in {left['file']}:{left['line']}, although it is gone")
        outside = [r["file"] for r in step["reaches"] if not r["changed"]]
        if outside:
            out.print(f"   [dim]not changed, but uses this:[/dim] {_plain(', '.join(outside[:4]))}")
    marks = [found[i] for s in change["steps"] for i in s["findings"]]
    if marks or change["untested"]:
        out.print("\n[b]Before you accept it[/b]")
    for f in marks:
        out.print(f"  {f['file']}:{f['line']}  [b]{_plain(f['title'])}[/b]. {code(f['why'])}")
    if change["untested"]:
        out.print("  No test covers this change.")
    out.print("\n[dim]Walk through it in the browser: sdlc web[/dim]")
    return 0


def _plain(text: str) -> str:
    """Square brackets in code are not markup."""
    return text.replace("[", "\\[")


# ---- check --------------------------------------------------------------------

def program() -> str:
    return shutil.which("sdlc") or str(Path(__file__).resolve().parent.parent / "sdlc")


def gate(args: argparse.Namespace, folder: Path) -> int:
    """The computed checks and the connection to other agents. None of it needs a model, an account or the network."""
    if args.command == "hook":  # first, and with few imports: it runs on every request of the user
        from app.bridge import hooks
        print(hooks.run(sys.stdin.read(), args.agent or "claude"), end="")
        return 0
    from app.bridge.repo import NotHere
    try:
        if args.command == "check":
            from app.proof import gate as checks
            return checks.command(folder, args.commit, args.base, "json" if args.json else "github" if args.github else "text", args.tests)
        if args.command == "mcp":
            from app.bridge import server
            return server.serve(folder)
        from app.bridge import clients, memory
        if args.command == "notes":
            if args.agent == "clear":
                memory.clear(folder)
                print("The notes of this project are gone.")
            else:
                print(memory.handover(folder) or "No agent has left notes here yet. Connect one with: sdlc connect")
            return 0
        if args.command == "disconnect":
            for agent in [args.agent] if args.agent else [a for a in AGENTS if clients.state(clients.root_of(folder), a) != "no"]:
                print(f"{clients.disconnect(folder, agent)['name']} is as it was before.")
            return 0
        if args.agent == "other":
            print(f"Paste this into the MCP settings of the app:\n\n{clients.by_hand(program(), clients.root_of(folder))}")
            return 0
        wanted = [args.agent] if args.agent else clients.installed()
        if not wanted:
            raise Stop(f"None of these is installed: {', '.join(c.program for c in clients.CLIENTS.values())}. Name one to connect it anyway, such as: sdlc connect claude")
        for agent in wanted:
            done = clients.connect(folder, agent, program())
            print(f"{done['name']}: {', '.join(done['files'])}\n  Next: {done['after']}")
            if done["shared"]:
                print(f"  Also in your team's repository, and now changed: {', '.join(done['shared'])}")
        print("\nThe checks now run by themselves, and each agent sees what the others did. Requests and last answers are kept in\n.git/sdlc on this computer. Only the agents you connect get to read them. See them with `sdlc notes`; undo everything with `sdlc disconnect`.")
        return 0
    except NotHere as e:
        raise Stop(str(e)) from None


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
    os.environ["LOCAL_AGENTS"] = "true"
    os.environ["LOCAL_TOKEN"] = token = secrets.token_urlsafe(24)
    import uvicorn
    url = f"http://localhost:{args.port}/"
    console().print(f"\n[b]{url}[/b]\n[dim]Projects inside {folder} can be opened. Ctrl-C stops the server.[/dim]\n")
    threading.Timer(1.5, webbrowser.open, [f"{url}api/v1/auth/open?token={token}"]).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, log_level="warning")
    return 0


async def run(args: argparse.Namespace, folder: Path) -> int:
    from app.coding.manager import alive_elsewhere
    app = App()
    session = Session(app, args, folder)
    try:
        if args.command == "undo":
            earlier = [s for s in session.earlier() if not alive_elsewhere(s)]
            if not earlier:
                raise Stop("There is no earlier session in this folder")
            report_undo(await app.manager.undo(app.manager.get(earlier[0]["id"])))
            return 0
        if args.headless:
            return await headless(session)
        if not sys.stdin.isatty():
            raise Stop("This is not an interactive terminal. Use -p with a task.")
        chat = Interactive(session)
        if args.command == "login":
            await login(app, chat.ask)
            console().print("Ready. Run [b]sdlc[/b] in a project folder.")
            return 0
        return await chat.start()
    finally:
        await app.close()


def main(argv: Optional[List[str]] = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    from app.errors import SDLCError
    try:
        from app.coding.workspace import check_in_place
        folder = Path(args.folder).expanduser().resolve()
        if args.command in ("check", "hook", "mcp", "connect", "disconnect", "notes"):
            return gate(args, folder)
        if args.command == "web":
            return web(args, folder)
        if args.command == "explain":
            return asyncio.run(explain(folder, args.commit))
        if args.command not in ("login", "demo"):
            check_in_place(folder)
        return asyncio.run(run(args, folder))
    except SDLCError as e:
        print(e, file=sys.stderr)
        return 1
    except Stop as e:
        if str(e):
            print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
