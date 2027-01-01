"""The code one run works on: an isolated copy of a repository, or the user's own folder.

The git metadata sits outside the folder the model can write to. Otherwise a sandboxed command could plant a hook or
a config entry that this server's own `git diff` would then execute.
"""

import asyncio
import base64
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

from app.config import PROJECT_ROOT, get_settings
from app.errors import SDLCError
from app.services.repo_context import Inside

_EXCLUDES = "\n".join(["__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", "node_modules/", ".venv/", "venv/",
                       "target/", ".DS_Store", ".coverage", "*.egg-info/", ".env", ".env.*", "!.env.example", "*.pem", "*.key"]) + "\n"
# Line endings and filters must round-trip exactly, or undoing a change would not give the same file back.
_ATTRIBUTES = "* -text !eol !ident !filter !working-tree-encoding !diff !merge\n"
_SECRET_FILE = re.compile(r"^(\.env(\..+)?|.+\.(pem|key|p12|pfx)|id_(rsa|dsa|ecdsa|ed25519)|\.netrc|\.pypirc|\.npmrc|credentials\.json)$")
MAX_FILE, MAX_FILES, MAX_TOTAL = 5_000_000, 50_000, 500_000_000  # limits for working in the user's own folder
MAX_CLONE = 2_000_000_000
_COPY_SKIP = shutil.ignore_patterns(".git", "node_modules", ".venv", "venv", "__pycache__", "target", ".env", ".env.*", "*.pem", "*.key")


class WorkspaceError(SDLCError):
    pass


def is_secret(name: str) -> bool:
    """Files that hold keys are never shown to a model."""
    return bool(_SECRET_FILE.match(name)) and name not in (".env.example", ".env.sample", ".env.template")


def token_for(settings, host: str) -> str:
    """The person's own access to this host, if they connected it."""
    return settings.github_token if host == "github.com" else settings.git_tokens.get(host, "")


_AZURE = re.compile(r"^/(?P<org>[^/]+)/(?P<project>[^/]+)/_git/(?P<repo>[^/]+)")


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
        azure = _AZURE.match(unquote(parts.path)) if host == "dev.azure.com" else None
        if azure:
            slug = f"{azure['org']}/{azure['project']}/{azure['repo']}"
            if not all(re.fullmatch(r"[\w. -]+", p) and p.strip(".") for p in slug.split("/")) or "dev.azure.com" not in get_settings().git_allowed_hosts:
                raise WorkspaceError("That does not look like a repository address")
            return {"host": host, "slug": slug, "url": f"https://{host}/{quote(azure['org'])}/{quote(azure['project'])}/_git/{quote(azure['repo'])}"}
        slug = re.split(r"/(?:-/)?(?:tree|blob|pull|issues|merge_requests)/", parts.path)[0].strip("/")
    slug = slug.removesuffix(".git")
    allowed = {h.strip().lower() for h in get_settings().git_allowed_hosts.split(",") if h.strip()}
    if host.lower() not in allowed:
        raise WorkspaceError(f"Repositories can be cloned from {', '.join(sorted(allowed))}")
    if not re.fullmatch(r"[\w.-]+(/[\w.-]+)+", slug) or ".." in slug:
        raise WorkspaceError("That does not look like a repository address")
    return {"host": host, "slug": slug, "url": f"https://{host}/{slug}.git"}


def check_in_place(path: Path) -> Path:
    """Refuse folders that are clearly not a project, since the agent would be changing the real files."""
    p, home = path.expanduser().resolve(), Path.home().resolve()
    data = Path(get_settings().data_dir).expanduser().resolve()
    if not p.is_dir():
        raise WorkspaceError("That folder does not exist")
    if p == home or p in home.parents or p == data or data in p.parents:
        raise WorkspaceError(f"{p} is not a project folder. Open the folder of one project.")
    return p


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
        self.git_dir = run_dir / "git"  # always ours, also for the user's folder, whose own .git is never touched
        self._marker = run_dir / "in_place"
        self.in_place = self._marker.is_file()
        self.repo = Path(self._marker.read_text("utf-8")) if self.in_place else run_dir / "repo"

    @property
    def exists(self) -> bool:
        return self.repo.is_dir() and self.git_dir.is_dir()

    def _command(self, args: Tuple[str, ...], token: str = "", host: str = "") -> Tuple[List[str], dict]:
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(self.dir), "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "https:file", "LC_ALL": "C",
               "GIT_AUTHOR_NAME": "SDLC Agent", "GIT_AUTHOR_EMAIL": "agent@localhost",
               "GIT_COMMITTER_NAME": "SDLC Agent", "GIT_COMMITTER_EMAIL": "agent@localhost"}
        if token:  # through the environment, so it never shows in a process list or in .git/config
            user = {"gitlab.com": "oauth2", "dev.azure.com": "", "bitbucket.org": "x-token-auth"}.get(host, "x-access-token")
            basic = base64.b64encode(f"{user}:{token}".encode()).decode()
            env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.https://{host}/.extraheader",
                    "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}
        base = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false", "-c", "core.fsmonitor=false"]
        if self.git_dir.is_dir():
            base += [f"--git-dir={self.git_dir}", f"--work-tree={self.repo}"]
        return [*base, *args], {"cwd": self.repo if self.repo.is_dir() else self.dir, "env": env}

    def files_now(self) -> List[str]:
        """The project's files, for callers on a worker thread. Links that lead out of it are not among them."""
        argv, options = self._command(("ls-files", "-z", "--cached", "--others", "--exclude-standard"))
        out = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=120, **options).stdout.decode("utf-8", "replace")
        inside = Inside(self.repo)
        return sorted(f for f in set(out.split("\0")) if f and inside(f) and (self.repo / f).is_file())

    async def git(self, *args: str, token: str = "", host: str = "", check: bool = True, timeout: float = 120) -> str:
        argv, options = self._command(args, token, host)
        proc = await asyncio.create_subprocess_exec(
            *argv, **options, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as e:
            proc.kill()
            await proc.wait()
            if isinstance(e, asyncio.CancelledError):
                raise
            raise WorkspaceError(f"git {args[0]} took longer than {timeout:.0f}s")
        if check and proc.returncode != 0:
            raise WorkspaceError(_explain(err.decode("utf-8", "replace"), host, bool(token)))
        return out.decode("utf-8", "replace")

    async def create(self, source: dict, token: str = "", upload: Optional[Path] = None, copy: Optional[Path] = None) -> None:
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        kind = source.get("type")
        if kind == "local" and source.get("in_place"):
            self.repo = check_in_place(Path(source["path"]))
            self._marker.write_text(str(self.repo), "utf-8")
            self.in_place = True
        elif kind == "git":
            repo = parse_repo(source["url"])
            ref = source.get("ref") or ""
            if ref and not re.fullmatch(r"[\w][\w./-]*", ref):
                raise WorkspaceError("That branch name is not valid")
            await self._within_size(self.git("clone", "--quiet", "--depth", "1", *(["--branch", ref] if ref else []),
                                             "--separate-git-dir", str(self.git_dir), "--", repo["url"], str(self.repo),
                                             token=token, host=repo["host"], timeout=300))
            (self.repo / ".git").unlink()
        elif kind == "local":
            await asyncio.to_thread(shutil.copytree, check_local(source["path"]), self.repo, symlinks=True, ignore=_COPY_SKIP)
        elif kind == "upload":
            from app.coding.uploads import unpack  # it needs this module

            if not upload:
                raise WorkspaceError("The uploaded code is no longer on this server. Start a new session and upload it again.")
            await asyncio.to_thread(unpack, upload, self.repo)
        elif kind == "copy":  # the code of an analysis
            if not copy or not copy.is_dir():
                raise WorkspaceError("The analysed code is no longer on this server. Analyse it again.")
            await asyncio.to_thread(shutil.copytree, copy, self.repo, symlinks=True, ignore=_COPY_SKIP)
        elif kind == "demo":
            shutil.copytree(PROJECT_ROOT / "data" / "demo_project", self.repo, ignore=_COPY_SKIP)
        else:
            self.repo.mkdir()
        await self.create_around(kind != "git")

    async def create_around(self, commit: bool = True) -> None:
        """Start tracking a folder whose files are in place."""
        if not self.git_dir.is_dir():
            await self.git("init", "--quiet", "--bare", str(self.git_dir))
            await self.git("config", "core.bare", "false")
        await self.git("config", "gc.auto", "0")  # undo needs trees that nothing refers to
        info = self.git_dir / "info"
        info.mkdir(exist_ok=True)
        (info / "exclude").write_text(_EXCLUDES, "utf-8")
        (info / "attributes").write_text(_ATTRIBUTES, "utf-8")
        if self.in_place:
            await self._leave_out_big_files(info / "exclude")
        if commit:
            await self.git("add", "-A")
            await self.git("commit", "--quiet", "--allow-empty", "-m", "Starting point")
        await self.git("tag", "-f", "sdlc-base")

    async def _within_size(self, clone) -> None:
        """Stop a clone that would fill the disk."""
        task = asyncio.ensure_future(clone)
        while not (await asyncio.wait({task}, timeout=2))[0]:
            if await asyncio.to_thread(_size, self.dir) > MAX_CLONE:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise WorkspaceError(f"That repository is over {MAX_CLONE // 1_000_000_000} GB, which is too big to work on here.")
        await task

    async def _leave_out_big_files(self, exclude: Path) -> None:
        """Keep datasets and binaries out of our snapshots, and refuse folders that are too big to track at all."""
        names = [n for n in (await self.git("ls-files", "-z", "--others", "--exclude-standard")).split("\0") if n]
        sizes = {n: p.lstat().st_size for n in names if (p := self.repo / n).is_file()}
        big = [n for n, size in sizes.items() if size > MAX_FILE]
        if len(names) > MAX_FILES or sum(s for s in sizes.values() if s <= MAX_FILE) > MAX_TOTAL:
            raise WorkspaceError(f"{self.repo} has too many files to track ({len(names):,}). Open a smaller folder, or add a .gitignore.")
        with exclude.open("a", encoding="utf-8") as f:
            f.writelines("/" + re.sub(r"([\\*?\[\]!# ])", r"\\\1", n) + "\n" for n in big)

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
        if is_secret(p.name):
            raise WorkspaceError(f"{rel} may hold keys, so it is off limits. Ask the user to change it if needed.")
        data = Path(get_settings().data_dir).expanduser().resolve()
        if self.in_place and (p == data or data in p.parents):
            raise WorkspaceError(f"{rel} is the agent's own data")
        return p

    def rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.repo.resolve()).as_posix()

    async def files(self) -> List[str]:
        return await asyncio.to_thread(self.files_now)

    # ---- changes -------------------------------------------------------------

    async def _stage(self) -> None:
        if not self.in_place:  # never in the user's own folder, where those repositories are theirs
            await asyncio.to_thread(self._drop_nested_git)
        await self.git("add", "-A", "--ignore-errors", check=not self.in_place)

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
        return await self.git("diff", "--cached", "--no-ext-diff", "--no-textconv", "--ignore-submodules", "sdlc-base", *(["--", path] if path else []))

    async def changes(self) -> List[dict]:
        await self._stage()
        stat = await self.git("diff", "--cached", "--no-ext-diff", "--no-renames", "--ignore-submodules", "--numstat", "-z", "sdlc-base")
        kinds = await self.git("diff", "--cached", "--no-ext-diff", "--no-renames", "--ignore-submodules", "--name-status", "-z", "sdlc-base")
        fields = kinds.split("\0")
        status = dict(zip(fields[1::2], fields[0::2]))
        out = []
        for row in stat.split("\0"):
            if row:
                add, rem, name = row.split("\t", 2)
                out.append({"path": name, "added": int(add) if add.isdigit() else 0, "removed": int(rem) if rem.isdigit() else 0,
                            "status": {"A": "added", "D": "deleted"}.get(status.get(name, "M"), "modified")})
        return out

    async def undo(self, before: str, after: str) -> Tuple[List[str], List[str]]:
        """Put back what changed between two trees. Files edited since then are left alone.
        Returns (restored, left alone)."""
        async def between(a: str, *other: str) -> List[str]:
            out = await self.git("diff", "--no-ext-diff", "--no-renames", "--ignore-submodules", "--name-only", "-z", a, *other)
            return [n for n in out.split("\0") if n]

        # Compare tracked paths without staging or cleaning up anything the user added.
        await self.git("read-tree", after)
        since = set(await between(after))
        changed = await between(before, after)
        had = set((await self.git("ls-tree", "-r", "-z", "--name-only", before)).split("\0"))
        written = set((await self.git("ls-tree", "-r", "-z", "--name-only", after)).split("\0"))
        root = self.repo.resolve()
        groups = {}
        names = set(changed)
        for name in changed:
            parent = next((str(p) for p in Path(name).parents if str(p) in names), name)
            groups.setdefault(parent, []).append(name)

        def safe(folder: Path, added: set) -> bool:
            # Git misses ignored files and empty directories. Neither belongs to us.
            entries = list(folder.iterdir())
            return bool(entries) and all(
                safe(p, added) if not p.is_symlink() and p.is_dir() else p in added for p in entries
            )

        kept, todo = [], []
        for name, group in groups.items():
            path = root / name
            conflict = any(n in since for n in group)
            for parent in path.parents:
                if parent == root:
                    break
                if parent.is_symlink() or parent.exists() and not parent.is_dir():
                    conflict = True
                    break
            if not conflict and name in had and os.path.lexists(path):
                if not path.is_symlink() and path.is_dir():
                    conflict = not safe(path, {root / n for n in group if n not in had})
                elif name not in written:
                    conflict = True
            (kept if conflict else todo).extend(group)

        for name in todo:
            if name not in had:
                p = root / name
                p.unlink(missing_ok=True)
                while (p := p.parent) != root and not any(p.iterdir()):
                    p.rmdir()
        for i in range(0, len(back := [n for n in todo if n in had]), 200):
            await self.git("--literal-pathspecs", "checkout", "--quiet", before, "--", *back[i:i + 200])
        return todo, kept

    async def push_branch(self, branch: str, title: str, repo: Dict[str, str], token: str) -> None:
        """Commit what changed and push it. A later push adds a commit to the same branch."""
        await self._stage()
        # A shallow clone can still push: the server already has the base commit.
        if await self.git("diff", "--cached", "--no-ext-diff", "--ignore-submodules", "--name-only", "HEAD"):
            await self.git("commit", "--quiet", "-m", title)
        await self.git("push", "--quiet", repo["url"], f"HEAD:refs/heads/{branch}", token=token, host=repo["host"], timeout=300)

    async def archive(self, to: Path) -> None:
        """The project as it is now, as a ZIP. Files that hold keys are not tracked, so they are not in it."""
        await self.git("archive", "--format=zip", "-o", str(to), await self.tree())

    def remove(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


def _size(folder: Path) -> int:
    total = 0
    for top, _, names in os.walk(folder):
        for name in names:
            try:
                total += os.lstat(os.path.join(top, name)).st_size
            except OSError:
                pass  # git renames its temporary files while this counts
    return total


def _explain(err: str, host: str = "", signed_in: bool = False) -> str:
    if "Remote branch" in err:
        return "That branch does not exist"
    if re.search(r"\[rejected\]|fetch first|non-fast-forward", err):
        return "Someone else pushed to that branch, so nothing was sent. Download the patch and apply it there."
    if re.search(r"could not read Username|Authentication failed|Repository not found|not found|403", err):
        if host and host != "github.com":
            return f"The repository was not found on {host}, or it is private. For private code, connect {host} in Settings, or upload the folder."
        return ("Your GitHub token has no access to this repository. Add the repository to the token, or connect another one."
                if signed_in else "The repository was not found or is private. Check the address, or connect GitHub.")
    return "git: " + (err.strip().splitlines() or ["failed"])[-1][:300]
