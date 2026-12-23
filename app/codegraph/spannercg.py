"""Optional: answer explore queries from a SpannerCG shared graph.

SpannerCG (https://github.com/cloudspannerecosystem/spannercg) serves a graph of a repository's last indexed commit
from Cloud Spanner or Spanner Omni. It is queried through its own CLI. The local graph stays the source of truth for
files edited during a run, which SpannerCG cannot know about.
"""

import asyncio
import os
import shutil
from typing import Optional

from app.config import get_settings


def available_for(repo_slug: Optional[str]) -> bool:
    """Only repositories listed by the operator, and only for a run that cloned that same repository.

    The clone is what proves the user may read it: a shared instance holds graphs of many private repositories, so
    the repository name is never taken from files inside the workspace.
    """
    s = get_settings()
    if not (s.spannercg_enabled and repo_slug and shutil.which(s.spannercg_bin)):
        return False
    return repo_slug.lower() in {r.strip().lower() for r in s.spannercg_repos.split(",") if r.strip()}


async def explore(repo_slug: str, query: str, max_files: int = 8, timeout: float = 45) -> str:
    """Raises RuntimeError with the CLI's own message when the graph cannot be reached."""
    s = get_settings()
    # Only what the CLI needs: its connection settings and Google credentials.
    env = {k: v for k, v in os.environ.items()
           if k in ("PATH", "HOME", "TMPDIR", "LANG", "GOOGLE_APPLICATION_CREDENTIALS", "CLOUDSDK_CONFIG")
           or k.startswith("SPANNERCG_")}
    proc = await asyncio.create_subprocess_exec(
        s.spannercg_bin, "explore", "--no-daemon", "--repo", repo_slug, "--max-files", str(max_files), "--", query,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**env, "NO_COLOR": "1"})
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"SpannerCG did not answer within {timeout:.0f}s")
    except asyncio.CancelledError:
        proc.kill()
        raise
    if proc.returncode != 0:
        raise RuntimeError((err or out).decode("utf-8", "replace").strip()[:300] or f"exit {proc.returncode}")
    return out.decode("utf-8", "replace").strip()
