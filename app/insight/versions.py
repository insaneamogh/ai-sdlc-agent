"""Finds the two versions of the code that a change lies between, and puts them side by side on disk."""

import asyncio
import re
import shutil
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlsplit

from app.coding.workspace import _COPY_SKIP, Workspace, WorkspaceError, check_local, parse_repo, token_for
from app.config import PROJECT_ROOT, Settings
from app.errors import NotFoundError, SDLCError
from app.insight import change, history
from app.services import git_hosts
from app.services.github_service import GitHubService

_PLACE = re.compile(r"^/(?P<slug>[\w.-]+(?:/[\w.-]+)+?)/(?:-/)?(?:pull/(?P<pull>\d+)|commits?/(?P<commit>[0-9a-fA-F]{7,40})|compare/(?P<base>[\w./-]+?)\.{2,3}(?P<head>[\w./:-]+))(?:[/?#].*)?$")


def parse_change(url: str) -> Optional[Dict[str, str]]:
    """What a link to a pull request, a commit or a comparison points at, or None for any other link."""
    url = url.strip()
    short = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", url)
    if short:
        return {"slug": short[1], "pull": short[2], "url": f"https://github.com/{short[1]}"}
    if git_hosts.parse(url):
        return {"elsewhere": url}
    parts = urlsplit(url)
    found = _PLACE.match(parts.path) if parts.scheme == "https" else None
    if not found:
        return None
    return {k: v for k, v in found.groupdict().items() if v} | {"url": f"https://{parts.netloc}/{found['slug']}"}


async def describe(source: dict, settings: Settings) -> dict:
    """Check that a change can be opened, and give it a name: {name, before, after, ...}."""
    place = parse_change(source["url"])
    if not place:
        raise SDLCError("That is not a link to a pull request or a commit")
    if "elsewhere" in place:
        found = await git_hosts.describe(git_hosts.parse(place["elsewhere"]), settings)
        parse_repo(found["url"])
        return {"type": "change", "link": place["elsewhere"], **{k: found[k] for k in ("url", "name", "before", "after")}}
    repo = parse_repo(place["url"])
    if repo["host"] != "github.com":
        if not place.get("commit") or len(place["commit"]) != 40:
            raise SDLCError(f"From {repo['host']}, use the link of a commit with its full id, or paste the diff.")
        return {"type": "change", "url": place["url"], "name": f"{repo['slug']} {place['commit'][:7]}", "after": place["commit"], "before": ""}
    async with GitHubService(settings) as github:
        await github.check_access(repo["slug"])
        if place.get("pull"):
            pull = await github.find_pull(repo["slug"], int(place["pull"]))
            if not pull:
                raise NotFoundError(f"There is no pull request {place['pull']} in {repo['slug']}")
            before = await github.merge_base(repo["slug"], pull["base_sha"], pull["head_sha"])
            return {"type": "change", "url": place["url"], "name": f"{pull['title']} · {repo['slug']}#{place['pull']}", "before": before, "after": pull["head_sha"], "link": pull["url"]}
        if place.get("commit"):
            after = await github.resolve_commit(repo["slug"], place["commit"])
            return {"type": "change", "url": place["url"], "name": source.get("name") or f"{repo['slug']} {after[:7]}", "before": "", "after": after, "link": source["url"]}
        base, head = await github.resolve_commit(repo["slug"], place["base"]), await github.resolve_commit(repo["slug"], place["head"])
        before = await github.merge_base(repo["slug"], base, head)
        return {"type": "change", "url": place["url"], "name": f"{repo['slug']} {place['base']}...{place['head']}", "before": before, "after": head, "link": source["url"]}


async def prepare(source: dict, folder: Path, settings: Settings, session: Optional[Workspace] = None) -> dict:
    """Fill `folder/repo` with the code after the change and `folder/before` with the code before it. Gives {title, with}."""
    after, before = folder / "repo", folder / "before"
    kind = source["type"]
    if kind == "change":
        repo = parse_repo(source["url"])
        token = token_for(settings, repo["host"])
        store = Workspace(folder / "store")
        await history.fetch(store, repo, source["after"], token, depth=1 if source["before"] else 2)
        old = source["before"] or (await store.git("rev-parse", "--verify", "--quiet", f"{source['after']}^", check=False)).strip()
        if source["before"]:
            await history.fetch(store, repo, old, token)
        await history.export(store, source["after"], after)
        told = history._read(await store.git("log", "-1", f"--format={history._FORMAT}", source["after"]))
        await _old_side(store, old, before)
        await asyncio.to_thread(shutil.rmtree, store.dir, True)
        return {"title": told[0]["subject"] if told else "", "with": history.assistant(told[0]) if told else ""}
    if kind == "diff":
        one, two = await asyncio.to_thread(change.from_diff, source["code"])
        if not one and not two:
            raise SDLCError("No changed lines were found in there. Paste the output of `git diff`.")
        for root, files in ((before, one), (after, two)):
            root.mkdir(parents=True)
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text, "utf-8")
        return {"title": "", "with": ""}
    if kind == "snippet":
        before.mkdir(parents=True)
        after.mkdir()
        (after / source["file"]).write_text(source["code"], "utf-8")
        return {"title": "", "with": ""}
    if kind == "session":
        if not session or not session.exists:
            raise SDLCError("The code of that session has expired")
        await history.export(session, "sdlc-base", before)
        await history.export(session, await session.tree(), after)
        return {"title": source.get("name", ""), "with": "this app's agent"}
    if kind == "example":
        sample = PROJECT_ROOT / "data" / "tour_project"
        await asyncio.to_thread(shutil.copytree, sample, before)
        await asyncio.to_thread(shutil.copytree, sample, after)
        mover = Workspace(folder / "store")
        mover.dir.mkdir()
        mover.repo = after
        await mover.git("apply", "--whitespace=nowarn", str(PROJECT_ROOT / "data" / "tour_change.diff"))
        shutil.rmtree(mover.dir, ignore_errors=True)
        return {"title": "Let people pin important notes", "with": "Claude"}
    if kind == "edits":  # what is not committed yet, or one commit, of a folder on this machine
        path = check_local(source["path"])
        theirs = Workspace(folder / "store")
        theirs.dir.mkdir()
        theirs.git_dir = history.git_dir_of(path)
        commit = source.get("ref") or ""
        if commit and not re.fullmatch(r"[\w][\w./~^-]*", commit):
            raise SDLCError("That is not a commit")
        if commit:
            await history.export(theirs, commit, after)
            await _old_side(theirs, (await theirs.git("rev-parse", "--verify", "--quiet", f"{commit}^", check=False)).strip(), before)
        else:
            await asyncio.to_thread(shutil.copytree, path, after, symlinks=True, ignore=_COPY_SKIP)
            await _old_side(theirs, "HEAD", before)
        told = history._read(await theirs.git("log", "-1", f"--format={history._FORMAT}", commit)) if commit else []
        shutil.rmtree(theirs.dir, ignore_errors=True)
        return {"title": told[0]["subject"] if told else "Changes not committed yet", "with": history.assistant(told[0]) if told else ""}
    raise WorkspaceError("Nothing to compare")


async def prepare_system(source: dict, folder: Path, settings: Settings, say=lambda text: None) -> dict:
    """Several repositories next to each other, each in a folder of its own. One or more may be there in two versions."""
    after, before, title = folder / "repo", folder / "before", ""
    after.mkdir(parents=True, exist_ok=True)
    changes = source["type"] == "system_change"
    for number, part in enumerate(source["parts"]):
        say(f"Fetching {part['folder']}, {number + 1} of {len(source['parts'])}")
        place = folder / "parts" / str(number)
        if part["type"] == "change":
            found = await prepare(part, place, settings)
            title = title or found["title"]
            await asyncio.to_thread(shutil.move, place / "before", before / part["folder"])
        else:
            await Workspace(place).create(part, token_for(settings, parse_repo(part["url"])["host"]))
            if changes:
                await asyncio.to_thread(shutil.copytree, place / "repo", before / part["folder"], symlinks=True)
        await asyncio.to_thread(shutil.move, place / "repo", after / part["folder"])
    await asyncio.to_thread(shutil.rmtree, folder / "parts", True)
    return {"title": title, "with": ""}


async def _old_side(ws: Workspace, commit: str, target: Path) -> None:
    if commit:
        await history.export(ws, commit, target)
    else:
        target.mkdir(parents=True)  # the first commit: there was nothing before
