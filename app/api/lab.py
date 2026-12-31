"""The robotics lab: a hand-picked catalogue of hardware repositories, and a wider look on GitHub."""

import asyncio
import json
import re
import time
from collections import OrderedDict
from functools import lru_cache
from typing import Dict, List, Tuple

import httpx
from fastapi import APIRouter, Depends, Query

from app.api.auth import current_user, user_settings
from app.config import PROJECT_ROOT, Settings

router = APIRouter(prefix="/lab")

KEEP_SECONDS, TIMEOUT = 600, 6
_found: "OrderedDict[str, Tuple[float, List[dict]]]" = OrderedDict()  # only public repositories, so everyone may share them


@lru_cache
def catalogue() -> dict:
    data = json.loads((PROJECT_ROOT / "data" / "hardware_repos.json").read_text("utf-8"))
    for repo in data["repos"]:
        fields = [(4, repo["name"]), (3, " ".join(repo["tags"])), (2, data["groups"][repo["group"]]), (1, f"{repo['new']} {repo['experienced']}")]
        repo["_words"] = [(weight, _words(text)) for weight, text in fields]
    return data


def _words(text: str) -> List[str]:
    split = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return list(dict.fromkeys(re.findall(r"[^\W_]+", f"{text} {split}".lower())))


def _slips(a: str, b: str, most: int) -> bool:
    """Can `a` be typed as `b` with at most this many wrong, missing or swapped letters?"""
    if abs(len(a) - len(b)) > most:
        return False
    before, last = [], list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        row = [i]
        for j, y in enumerate(b, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            row.append(cost)
        before, last = last, row
    return last[-1] <= most


def _fits(word: str, words: List[str], slips: bool) -> float:
    if word in words:
        return 1
    if any(w.startswith(word) or len(word) > 3 and word in w for w in words):
        return 0.7
    if not slips:
        return 0
    most = 2 if len(word) > 7 else 1 if len(word) > 3 else 0
    return 0.4 if most and any(_slips(word, w, most) or len(w) > len(word) and _slips(word, w[: len(word)], most) for w in words) else 0


def search(q: str, group: str = "", level: str = "") -> List[dict]:
    """Every word has to fit somewhere, best first. Only when nothing fits as it is written, slips of the finger are allowed."""
    data, wanted = catalogue(), _words(q)
    inside = [r for r in data["repos"] if (group not in data["groups"] or r["group"] == group) and (level not in ("new", "experienced") or r["level"] == level)]
    for slips in (False, True):
        scored = []
        for place, repo in enumerate(inside):
            scores = [max(weight * _fits(word, words, slips) for weight, words in repo["_words"]) for word in wanted]
            if all(scores):
                scored.append((-sum(scores), place, repo))
        if scored:
            break
    return [{k: v for k, v in repo.items() if k != "_words"} for _, _, repo in sorted(scored, key=lambda s: s[:2])]


async def look_further(q: str, settings: Settings) -> dict:
    """What GitHub itself finds among public robotics and hardware projects. Only the words of the search are sent."""
    words = " ".join(re.findall(r"[\w.+-]+", q))[:80].strip(" .+-")
    if not words:
        return {"repos": [], "note": "Type a word to search GitHub as well."}
    kept = _found.get(words.lower())
    if kept and time.monotonic() - kept[0] < KEEP_SECONDS:
        return {"repos": kept[1], "note": ""}
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ai-sdlc-agent"}
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"
    # One question per topic, since GitHub has no "or" here. Without a sign-in it allows ten a minute.
    topics = ("robotics", "arduino", "esp32", "ros2") if settings.github_token else ("robotics", "arduino")
    try:
        async with httpx.AsyncClient(base_url=settings.github_api_url, headers=headers, timeout=TIMEOUT) as client:
            answers = await asyncio.wait_for(asyncio.gather(*(client.get("/search/repositories", params={"q": f"{words} topic:{t} is:public", "sort": "stars", "per_page": 12}) for t in topics)), TIMEOUT)
    except (httpx.HTTPError, asyncio.TimeoutError):
        return {"repos": [], "note": "GitHub did not answer in time. The list above still works."}
    good = [a for a in answers if a.is_success]
    if not good:
        limited = any(a.status_code in (403, 429) for a in answers)
        more = "" if settings.github_token else " With GitHub connected in Settings you may search more often."
        return {"repos": [], "note": f"GitHub allows only a few searches a minute, and they are used up. Try again in a minute.{more}" if limited else "GitHub could not search for that. The list above still works."}
    repos: Dict[str, dict] = {}
    for answer in good:
        for item in answer.json().get("items", ()):
            if not item.get("private"):
                licence = (item.get("license") or {}).get("spdx_id")
                repos[item["full_name"]] = {"name": item["full_name"], "description": (item.get("description") or "")[:300], "licence": None if licence == "NOASSERTION" else licence, "stars": item.get("stargazers_count", 0), "pushed": (item.get("pushed_at") or "")[:10]}
    best = sorted(repos.values(), key=lambda r: -r["stars"])[:24]
    if len(good) == len(answers):
        _found[words.lower()] = (time.monotonic(), best)
        while len(_found) > 200:
            _found.popitem(last=False)
    return {"repos": best, "note": ""}


@router.get("/repos")
async def repos(q: str = Query("", max_length=200), group: str = Query("", max_length=40), level: str = Query("", max_length=20), live: bool = False, user: dict = Depends(current_user), settings: Settings = Depends(user_settings)):
    """The catalogue, searched here. With `live`, GitHub is asked as well."""
    data = catalogue()
    return {"checked": data["checked"], "groups": data["groups"], "repos": search(q, group, level), "live": await look_further(q, settings) if live else None}
