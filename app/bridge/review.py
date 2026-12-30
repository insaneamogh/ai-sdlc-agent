"""A review of the current change by the agent the user is already talking to: we compute and prepare, their model thinks."""

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import List, Tuple

from pydantic import ValidationError

from app.bridge import memory
from app.bridge.repo import NotHere

ROOM = 60_000


def brief(folder: Path) -> str:
    """Everything a reviewer needs about what is not committed yet: usually a tenth of the files it is in."""
    os.environ["WORKSPACE_ALLOWED_ROOTS"] = str(folder)
    from app.config import get_settings

    get_settings.cache_clear()
    from app.insight import lean, versions, worker
    from app.insight.index import Index
    from app.insight.manager import _walk

    with tempfile.TemporaryDirectory(prefix="sdlc-") as scratch:
        place = Path(scratch)
        told = asyncio.run(versions.prepare({"type": "edits", "path": str(folder), "ref": ""}, place, get_settings()))
        result, data = worker.analyse(place / "repo", _walk(place / "repo"), before=(place / "before", _walk(place / "before")))
        (place / "index.json").write_text(json.dumps(data), "utf-8")
        index = Index(place, place / "repo")
        if not index.slices:
            return "Nothing is different from the last commit, or no function changed."
        text, shown, _ = lean.brief(index, result, told["title"], ROOM)
        if not shown:
            return "Every changed function was proven to do the same as before, for every input. There is nothing left to review."
    how = lean.CHANGE % " When a judgement depends on code you do not have, use `context` or read that function."
    return f"{how}\n\nWhen you are done, call `submit_review` once with the summary and the findings.\n\n{text}"


def submit(folder: Path, agent: str, given: dict) -> str:
    """Keeps the findings that point at a real line, and says which ones do not."""
    from app.insight import ask
    from app.proof.gate import _read

    kept, refused = settle(given, lambda path: _read(folder, path))
    summary = str(given.get("summary") or "")[:900]
    found = ask.as_findings(ask.Review(summary=summary, findings=kept), {f.file: _read(folder, f.file) or "" for f in kept}, memory.name_of(agent))
    memory.add(folder, "review", agent, summary or f"{len(kept)} findings", findings=found)
    text = f"Kept {len(kept)} finding{'s' * (len(kept) != 1)}. The user sees them under \"My agents\" in `sdlc web`, and the next agent in this project can fix them."
    if refused:
        text += "\nNot kept:\n" + "\n".join(f"- {r}" for r in refused) + "\nCorrect these and submit the whole review again, or leave them out."
    return text


def settle(given: dict, read) -> Tuple[List, List[str]]:
    """(findings with a line that exists, why the others were refused)."""
    from app.insight import ask

    kept, refused = [], []
    for item in (given.get("findings") or [])[:15]:
        title = str(item.get("title", ""))[:80] if isinstance(item, dict) else "?"
        try:
            finding = ask.Found.model_validate(item)
            text = read(finding.file)
            if text is None:
                raise ValueError(f"there is no file {finding.file}")
            ask.settle_lines(ask.Review(summary="", findings=[finding]), {finding.file: text})
            kept.append(finding)
        except ValidationError as e:
            refused.append(f"{title}: {'; '.join('.'.join(map(str, x['loc'])) + ' ' + x['msg'] for x in e.errors()[:3])}")
        except ValueError as e:
            refused.append(f"{title}: {e}")
    return kept, refused


def latest(folder: Path) -> dict:
    return next((r for r in reversed(memory.read(folder)) if r["kind"] == "review"), {})


__all__ = ["NotHere", "brief", "latest", "settle", "submit"]
