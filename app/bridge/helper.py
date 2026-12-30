"""One question to a coding agent that is installed and signed in on this machine, answered on the user's own plan.

The agent is started as its maker ships it, with its own sign-in, in an empty folder with plain-text copies of the code. It may
read there: it gets no tool that writes or runs anything. We never see a password or a token. Only the app on the user's own computer does this
(`sdlc web`), never a server on the internet.
"""

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Type

from pydantic import BaseModel, ValidationError

from app.bridge.clients import CLIENTS
from app.errors import SDLCError, UpstreamError
from app.llm.client import extract_json
from app.llm.providers import Connection
from app.llm.redact import redact

THINKERS = ("claude", "codex", "antigravity")  # the ones that can be started so that they only read
LONGEST = 600
MOST_CODE = 20_000_000
# With one of these set, the agent would bill an API account instead of using the plan.
# Nothing of our own settings either: they hold tokens. So only what a program needs to find itself and its sign-in.
PASSED_ON = re.compile(r"^(PATH|HOME|USER|LOGNAME|SHELL|LANG|LC_\w+|TERM|TMPDIR|TMP|TEMP|TZ|XDG_\w+|SSL_CERT_\w+|NODE_EXTRA_CA_CERTS|(HTTPS?|ALL|NO)_PROXY|(https?|all|no)_proxy|CLAUDE_CONFIG_DIR|CODEX_HOME|SYSTEMROOT|APPDATA|LOCALAPPDATA|USERPROFILE|PATHEXT|COMSPEC)$")


class Said(NamedTuple):
    text: str
    tokens: int  # new ones; what an agent reads again from its cache in every turn is left out
    model: str


def _command(agent: str, program: str, folder: Path) -> List[str]:
    if agent == "claude":
        return [program, "-p", "--output-format", "json", "--tools", "Read,Grep,Glob", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"]
    if agent == "codex":
        return [program, "exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--color", "never", "-"]
    if agent == "antigravity":
        return [program, "--output-format", "json", "--mode", "plan", "--sandbox", "-p"]
    raise SDLCError(f"{CLIENTS[agent].name} cannot answer for this app yet: there is no tested way to let it read and nothing else.")


def _said(agent: str, out: str) -> Said:
    """The answer out of what each program prints."""
    if agent == "codex":
        text, used, problem = "", {}, ""
        for line in out.split("\n"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = item.get("text", "")
            elif event.get("type") == "turn.completed":
                used = event.get("usage") or {}
            elif event.get("type") in ("error", "turn.failed"):
                problem = str(event.get("message") or (event.get("error") or {}).get("message") or event)
        if not text:
            raise UpstreamError(f"Codex did not answer: {problem[:400] or 'no reason given'}")
        return Said(text, used.get("input_tokens", 0) - used.get("cached_input_tokens", 0) + used.get("output_tokens", 0), "Codex")
    name = CLIENTS[agent].name
    try:
        data = json.loads(out[out.index("{") :])
    except ValueError:
        raise UpstreamError(f"{name} did not answer: {redact(out.strip()[-400:]) or 'no reason given'}") from None
    text = next((data[k] for k in ("result", "response", "text", "output", "message") if isinstance(data.get(k), str)), "")
    if data.get("is_error") or not text:
        raise UpstreamError(f"{name} did not answer: {(text or str(data.get('error') or 'no reason given'))[:400]}")
    used = data.get("usage") or data.get("stats") or {}
    models = data.get("modelUsage") or {}
    return Said(text, sum(v for k, v in used.items() if isinstance(v, int) and k.endswith("_tokens") and k != "total_tokens" and "cache_read" not in k and k != "thinking_tokens") or used.get("total_tokens", 0), f"{name} ({', '.join(models)})" if models else name)


async def run(agent: str, prompt: str, folder: Path) -> Said:
    client = CLIENTS[agent]
    program = shutil.which(client.program)
    if not program:
        raise SDLCError(f"{client.name} is not installed on this computer, or `{client.program}` is not in the PATH")
    command, env = _command(agent, program, folder), {k: v for k, v in os.environ.items() if PASSED_ON.match(k)}
    typed = agent in ("claude", "codex")
    if not typed:
        (folder / "task.md").write_text(prompt, "utf-8")  # not on the command line, which is short and which others on this machine can see
        command.append(f"Read all of {folder / 'task.md'} and do what it says. Reply only with what it asks for.")
    process = await asyncio.create_subprocess_exec(*command, cwd=folder, env=env, stdin=asyncio.subprocess.PIPE if typed else asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        out, errors = await asyncio.wait_for(process.communicate(prompt.encode() if typed else None), LONGEST)
    except asyncio.TimeoutError:
        raise UpstreamError(f"{client.name} did not answer within {LONGEST // 60} minutes") from None
    finally:
        if process.returncode is None:
            _end(process.pid)
            await process.wait()
    text = out.decode("utf-8", "replace")
    if process.returncode and not text.strip():
        raise UpstreamError(f"{client.name} stopped with an error: {redact(errors.decode('utf-8', 'replace').strip()[-400:]) or process.returncode}. Is it signed in? Start `{client.program}` once in a terminal to see.")
    return _said(agent, text)


def _end(group: int) -> None:
    import signal

    try:
        os.killpg(group, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _copies(files: dict, folder: Path) -> None:
    """The code as text with another ending, so that no setting or instruction file of a strange project is taken for the user's."""
    room, root = MOST_CODE, (folder / "code").resolve()
    for name, text in files.items():
        room -= len(text)
        if room < 0:
            break
        place = root / f"{name}.txt"
        if root not in place.resolve().parents:
            continue
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(redact(text), "utf-8")


class AgentClient:
    """Stands where an `LLMClient` does, for the questions of the explain and review pages."""

    def __init__(self, agent: str, files: Optional[Callable[[], dict]] = None, on_span: Optional[Callable[[dict], None]] = None):
        self.agent, self.files, self.tokens = agent, files, 0
        self.on_span = on_span or (lambda span: None)
        self.connection = Connection(f"agent:{agent}", "agent", model=CLIENTS[agent].name)

    async def close(self) -> None:
        pass

    async def ask(self, agent: str, system: str, user: str, schema: Type[BaseModel], check=None, tools=None):
        task = f"{system}\n\nDo not change anything and do not run commands."
        files = self.files
        work = getattr(tools, "workspace", None)
        if work is not None:  # a step of a ticket run: the code as it is by now
            files = lambda: {p: work.read(p) or "" for p in work.paths}  # noqa: E731
            task += " You have no editing or testing tools here: put every change into the final JSON, never with the action \"edited\". The tests will run in a sandbox without a network: no test may open a port, start a server or reach another machine."
        if files:
            task += " The code of the project is in the folder `code`, each file with `.txt` added to its name. What is below was chosen for this question and is usually enough. Open a file only when your answer depends on something that is not there, and at most six in all: every file you open costs the user part of their plan. Name files without the `.txt` and without `code/`."
        task += f"\n\nYour final reply is one JSON object and nothing else, matching this JSON Schema:\n{json.dumps(schema.model_json_schema())}\n\n{redact(user)}"
        problem = ""
        with tempfile.TemporaryDirectory(prefix="sdlc-") as scratch:
            folder = Path(scratch).resolve()
            if files:
                await asyncio.to_thread(lambda: _copies(files(), folder))
            for attempt in (1, 2, 3):
                began = time.monotonic()
                prompt = task + (f"\n\nAn earlier reply was rejected: {problem[:1500]}\nSend the corrected JSON object." if problem else "")
                span = {"kind": "model", "name": agent, "attempt": attempt, "model": CLIENTS[self.agent].name, "input": prompt}
                try:
                    said = await run(self.agent, prompt, folder)
                except SDLCError as e:
                    self.on_span({**span, "latency_ms": round((time.monotonic() - began) * 1000), "failed": True, "output": str(e)})
                    raise
                self.tokens += said.tokens
                self.on_span({**span, "model": said.model, "input_tokens": said.tokens, "cached_tokens": 0, "output_tokens": 0, "latency_ms": round((time.monotonic() - began) * 1000), "failed": False, "output": said.text})
                self.connection = Connection(self.connection.provider, "agent", model=said.model)
                try:
                    result = schema.model_validate(extract_json(said.text))
                    if check:
                        check(result)
                    return result
                except (ValidationError, ValueError) as e:
                    problem = str(e)
        raise SDLCError(f"{CLIENTS[self.agent].name} answered, but not in a form that can be used: {problem[:400]}")
