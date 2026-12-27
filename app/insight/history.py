"""How a project got here: its commits, how many name an AI assistant, and the code as it was before those were common."""

import asyncio
import re
import tarfile
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

from app.coding.workspace import Workspace, WorkspaceError, parse_repo
from app.utils.logger import logger

BEFORE = "2022-12-01"  # ChatGPT became public on 30 November 2022
_ASSISTANT = re.compile(r"\b(claude|copilot|cursor(?:agent)?|codex|devin|aider|gemini|windsurf|chatgpt|openhands|amp|jules)\b", re.I)
_FORMAT = "%H%x1f%aI%x1f%s%x1f%(trailers:key=Co-authored-by,valueonly,separator=%x2C)%x1f%an%x1e"


async def collect(folder: Path, source: dict, token: str = "") -> Optional[dict]:
    """Reads the history next to the workspace. Gives None when there is none, and never stops the analysis."""
    log = Workspace(folder / "log")
    log.dir.mkdir(parents=True, exist_ok=True)
    try:
        if source["type"] == "git":
            repo = parse_repo(source["url"])
            branch = ["--branch", source["ref"]] if source.get("ref") else []
            # Commits only. Their files stay on the server until one version is asked for.
            await log._within_size(log.git("clone", "--quiet", "--bare", "--filter=tree:0", "--single-branch", *branch, "--", repo["url"], str(log.git_dir), token=token, host=repo["host"], timeout=90))
        elif source["type"] == "local" and (Path(source["path"]) / ".git").is_dir():
            log.git_dir = Path(source["path"]) / ".git"
        else:
            return None
        commits = _read(await log.git("log", "-n", "50000", f"--format={_FORMAT}", timeout=60))
        if not commits:
            return None
        result = summary(commits)
        old = next((c for c in commits if c["date"] < BEFORE), None)  # newest first
        if old and result["after"]:
            past = Workspace(folder / "past")
            past.repo.mkdir(parents=True, exist_ok=True)
            if source["type"] == "git":
                await past.git("init", "--quiet", "--bare", str(past.git_dir))
                await past._within_size(past.git("fetch", "--quiet", "--depth", "1", "--no-tags", repo["url"], old["id"], token=token, host=repo["host"], timeout=120))
                await past.git("checkout", "--quiet", "-f", old["id"], "--", ".", timeout=120)
            else:
                archive = folder / "past.tar"
                await log.git("archive", "--format=tar", "-o", str(archive), old["id"])
                await asyncio.to_thread(_unpack, archive, past.repo)
            result["past"] = {"date": old["date"][:10], "commit": old["id"][:10]}
        return result
    except (WorkspaceError, OSError, tarfile.TarError) as e:
        logger.info(f"No history for this analysis: {e}")
        return None


def _unpack(archive: Path, target: Path) -> None:
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    archive.unlink()


def _read(text: str) -> List[dict]:
    found = []
    for row in text.split("\x1e"):
        parts = row.strip("\n").split("\x1f")
        if len(parts) == 5:
            found.append({"id": parts[0], "date": parts[1], "subject": parts[2], "with": parts[3], "by": parts[4]})
    return found


def summary(commits: List[dict]) -> dict:
    years: Dict[str, List[int]] = {}
    helped, tools = 0, Counter()
    for commit in commits:
        year = years.setdefault(commit["date"][:4], [0, 0])
        year[0] += 1
        named = _ASSISTANT.search(commit["with"]) or _ASSISTANT.search(commit["by"]) or re.search(r"generated with \[?(claude)", commit["subject"], re.I)
        if named:
            helped += 1
            year[1] += 1
            tools[named[1].capitalize()] += 1
    subjects = [c["subject"] for c in commits[:500]]
    conventional = sum(bool(re.match(r"(feat|fix|docs|chore|refactor|test|style|perf|build|ci|revert)(\([^)]*\))?!?:", s)) for s in subjects)
    imperative = sum(bool(re.match(r"(Add|Fix|Remove|Update|Use|Make|Move|Change|Improve|Support|Allow|Merge|Bump|Refactor|Rename|Drop|Handle|Create|Set|Document|Show|Run|Replace|Keep|Open|Push|Build|Take)\b", s)) for s in subjects)
    style = "conventional" if conventional * 2 > len(subjects) else "imperative" if imperative * 2 > len(subjects) else "free"
    return {
        "commits": len(commits), "first": commits[-1]["date"][:10], "last": commits[0]["date"][:10], "people": len({c["by"] for c in commits if not c["by"].endswith("[bot]")}),
        "years": [{"year": y, "commits": n, "assisted": a} for y, (n, a) in sorted(years.items())], "assisted": helped, "tools": dict(tools.most_common(5)),
        "before": sum(c["date"] < BEFORE for c in commits), "after": sum(c["date"] >= BEFORE for c in commits), "messages": style, "sample": subjects[:3],
    }  # fmt: skip
