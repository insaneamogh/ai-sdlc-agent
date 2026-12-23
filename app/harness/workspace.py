"""An isolated copy of a repository for one run.

The git metadata sits outside the folder the model can write to. Otherwise a sandboxed command could plant a hook or
a config entry that this server's own `git diff` would then execute.
"""

import asyncio
import base64
import os
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from app.config import get_settings

_EXCLUDES = "\n".join(["__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", "node_modules/", ".venv/", "venv/",
                       "target/", ".DS_Store", ".coverage", "*.egg-info/", ".env", ".env.*", "!.env.example"]) + "\n"
_COPY_SKIP = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "__pycache__", "target", ".env", ".env.*", "*.pem", "*.key")


class WorkspaceError(Exception):
    pass


def parse_repo(url: str) -> Dict[str, str]:
    """Accept https://host/owner/name, git@host:owner/name and owner/name. Returns host, slug and clone URL."""
    url = url.strip().rstrip("/")
    m = re.fullmatch(r"git@([\w.-]+):([\w.-]+/[\w./-]+)", url)
    if m:
        host, slug = m.groups()
    elif re.fullmatch(r"[\w.-]+/[\w.-]+", url):
        host, slug = "github.com", url
    else:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            raise WorkspaceError("Enter a repository as https://github.com/owner/name or owner/name")
        host = parts.hostname
        slug = re.split(r"/(?:-/)?(?:tree|blob|pull|issues|merge_requests)/", parts.path)[0].strip("/")
    slug = slug.removesuffix(".git")
    allowed = {h.strip().lower() for h in get_settings().git_allowed_hosts.split(",") if h.strip()}
    if host.lower() not in allowed:
        raise WorkspaceError(f"Repositories can be cloned from {', '.join(sorted(allowed))}")
    if not re.fullmatch(r"[\w.-]+(/[\w.-]+)+", slug) or ".." in slug:
        raise WorkspaceError("That does not look like a repository address")
    return {"host": host, "slug": slug, "url": f"https://{host}/{slug}.git"}


def check_local(path: str) -> Path:
    roots = [Path(r.strip()).expanduser().resolve() for r in get_settings().workspace_allowed_roots.split(",") if r.strip()]
    if not roots:
        raise WorkspaceError("Local folders are turned off. Set WORKSPACE_ALLOWED_ROOTS on the server to allow some.")
    p = Path(path).expanduser().resolve()
    if not any(p == r or r in p.parents for r in roots):
        raise WorkspaceError("That folder is outside the folders this server allows")
    if not p.is_dir():
        raise WorkspaceError("That folder does not exist")
    return p


class Workspace:
    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.repo = run_dir / "repo"
        self.git_dir = run_dir / "git"

    @property
    def exists(self) -> bool:
        return self.repo.is_dir() and self.git_dir.is_dir()

    async def git(self, *args: str, token: str = "", host: str = "", check: bool = True, timeout: float = 120) -> str:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.dir), "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "https:file", "LC_ALL": "C",
               "GIT_AUTHOR_NAME": "SDLC Agent", "GIT_AUTHOR_EMAIL": "agent@localhost",
               "GIT_COMMITTER_NAME": "SDLC Agent", "GIT_COMMITTER_EMAIL": "agent@localhost"}
        if token:  # through the environment, so it never shows in a process list or in .git/config
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.https://{host}/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}
        base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false"]
        if self.git_dir.is_dir():
            base += [f"--git-dir={self.git_dir}", f"--work-tree={self.repo}"]
        proc = await asyncio.create_subprocess_exec(
            *base, *args, cwd=self.repo if self.repo.is_dir() else self.dir, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            proc.kill()
            await proc.wait()
            if isinstance(e, asyncio.CancelledError):
                raise
            raise WorkspaceError(f"git {args[0]} took longer than {timeout:.0f}s")
        if check and proc.returncode != 0:
            raise WorkspaceError(_explain(err.decode("utf-8", "replace")))
        return out.decode("utf-8", "replace")

    async def create(self, source: dict, token: str = "") -> None:
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        kind = source.get("type")
        if kind == "git":
            repo = parse_repo(source["url"])
            ref = source.get("ref") or ""
            if ref and not re.fullmatch(r"[\w][\w./-]*", ref):
                raise WorkspaceError("That branch name is not valid")
            await self.git("clone", "--quiet", "--depth", "1", *(["--branch", ref] if ref else []),
                           "--separate-git-dir", str(self.git_dir), "--", repo["url"], str(self.repo),
                           token=token, host=repo["host"], timeout=300)
            (self.repo / ".git").unlink()
        elif kind == "local":
            await asyncio.to_thread(shutil.copytree, check_local(source["path"]), self.repo, symlinks=True, ignore=_COPY_SKIP)
        else:
            self.repo.mkdir()
        if not self.git_dir.is_dir():
            await self.git("init", "--quiet", "--separate-git-dir", str(self.git_dir), str(self.repo))
            (self.repo / ".git").unlink()
        info = self.git_dir / "info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_text(_EXCLUDES)
        if kind != "git":
            await self.git("add", "-A")
            await self.git("commit", "--quiet", "--allow-empty", "-m", "Starting point")
        await self.git("tag", "-f", "sdlc-base")

    # ---- paths ---------------------------------------------------------------

    def path(self, rel: str, write: bool = False) -> Path:
        """Resolve a path from the model. Refuses anything outside the repository, including through a symlink."""
        rel = (rel or "").strip()
        root = self.repo.resolve()
        p = (root / rel.removeprefix("./")).resolve() if not rel.startswith("/") else Path(rel).resolve()
        if p != root and root not in p.parents:
            raise WorkspaceError(f"{rel} is outside the repository. Use paths relative to its root.")
        if write and ".git" in p.relative_to(root).parts:
            raise WorkspaceError("Git metadata cannot be changed")
        return p

    def rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.repo.resolve()).as_posix()

    async def files(self) -> List[str]:
        out = await self.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        return sorted(f for f in set(out.split("\0")) if f and (self.repo / f).is_file())

    # ---- changes -------------------------------------------------------------

    async def _stage(self) -> None:
        await asyncio.to_thread(self._drop_nested_git)
        await self.git("add", "-A")

    def _drop_nested_git(self) -> None:
        """A repository created inside the workspace would have its own config, which git obeys when it looks inside."""
        for top, dirs, names in os.walk(self.repo):
            if ".git" in dirs:
                dirs.remove(".git")
                shutil.rmtree(Path(top) / ".git", ignore_errors=True)
            elif ".git" in names or os.path.lexists(Path(top) / ".git"):
                (Path(top) / ".git").unlink(missing_ok=True)
            dirs[:] = [d for d in dirs if d != "node_modules"]

    async def tree(self) -> str:
        """A fingerprint of every tracked file, used to tell whether a check still applies to the current code."""
        await self._stage()
        return (await self.git("write-tree")).strip()

    async def diff(self, path: Optional[str] = None) -> str:
        await self._stage()
        return await self.git("diff", "--cached", "--no-ext-diff", "--no-textconv", "sdlc-base", *(["--", path] if path else []))

    async def changes(self) -> List[dict]:
        await self._stage()
        stat = await self.git("diff", "--cached", "--no-ext-diff", "--no-renames", "--numstat", "-z", "sdlc-base")
        kinds = await self.git("diff", "--cached", "--no-ext-diff", "--no-renames", "--name-status", "-z", "sdlc-base")
        fields = kinds.split("\0")
        status = dict(zip(fields[1::2], fields[0::2]))
        out = []
        for row in stat.split("\0"):
            if row:
                add, rem, name = row.split("\t", 2)
                out.append({"path": name, "added": int(add) if add.isdigit() else 0, "removed": int(rem) if rem.isdigit() else 0,
                            "status": {"A": "added", "D": "deleted"}.get(status.get(name, "M"), "modified")})
        return out

    async def push_branch(self, branch: str, title: str, repo: Dict[str, str], token: str) -> None:
        await self._stage()
        # A shallow clone can still push: the server already has the base commit.
        await self.git("commit", "--quiet", "-m", title)
        await self.git("push", "--quiet", repo["url"], f"HEAD:refs/heads/{branch}", token=token, host=repo["host"], timeout=300)

    def remove(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def _explain(err: str) -> str:
    if "Remote branch" in err:
        return "That branch does not exist"
    if re.search(r"could not read Username|Authentication failed|Repository not found|not found|403", err):
        return "The repository was not found or is private. Check the address, or add a GitHub token in Settings."
    return "git: " + (err.strip().splitlines() or ["failed"])[-1][:300]
