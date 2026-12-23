"""GitHub REST client. Public repositories can be read without a token."""

import base64
import io
import re
import tarfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from app.config import Settings
from app.errors import NotFoundError, SDLCError, UpstreamError
from app.schemas.pipeline import ResolvedFile

MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_EXTRACTED_BYTES = 500 * 1024 * 1024
_NAME = r"[A-Za-z0-9_.-]+"


def parse_repo(value: str) -> str:
    """`owner/repo` from a URL, an SSH address or the short form."""
    text = re.sub(r"^(https?://[^/]+/|git@[^:]+:)", "", value.strip())
    match = re.match(rf"^({_NAME})/({_NAME}?)(?:\.git)?(?:/.*)?$", text)
    if not match or {match[1], match[2]} & {".", "..", ""}:
        raise SDLCError(f"Not a GitHub repository: {value!r}. Use owner/repo or its URL.")
    return f"{match[1]}/{match[2]}"


def parse_reference(value: str) -> Optional[Tuple[str, int]]:
    """(`owner/repo`, number) from an issue or pull request URL, or `owner/repo#12`."""
    text = value.strip()
    match = re.search(rf"/({_NAME}/{_NAME})/(?:pull|issues)/(\d+)", text) or re.match(
        rf"^({_NAME}/{_NAME})#(\d+)$", text
    )
    return (match[1], int(match[2])) if match else None


class GitHubService:
    def __init__(self, settings: Settings, transport: Optional[httpx.AsyncBaseTransport] = None):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "ai-sdlc-agent"}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        self._client = httpx.AsyncClient(
            base_url=settings.github_api_url,
            headers=headers,
            timeout=60,
            follow_redirects=True,
            transport=transport,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    @staticmethod
    def _check(response: httpx.Response, what: str) -> None:
        if response.is_success:
            return
        if response.status_code == 404:
            raise NotFoundError(f"{what} not found on GitHub (private repositories need a GitHub token with access).")
        if response.status_code == 401:
            raise UpstreamError("GitHub rejected the token. Check it in Settings.")
        if response.headers.get("x-ratelimit-remaining") == "0":
            raise UpstreamError("GitHub rate limit reached. Connect GitHub in Settings for a higher limit.")
        try:
            detail = response.json().get("message", "")
        except ValueError:
            detail = ""
        raise UpstreamError(f"GitHub returned {response.status_code} for {what}. {detail}".strip())

    async def _request(self, method: str, url: str, what: str, **kwargs) -> httpx.Response:
        try:
            response = await self._client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Could not reach GitHub for {what}: {exc}") from exc
        self._check(response, what)
        return response

    async def whoami(self) -> str:
        return (await self._request("GET", "/user", "Your account")).json()["login"]

    async def default_branch(self, repo: str) -> str:
        return (await self._request("GET", f"/repos/{repo}", repo)).json()["default_branch"]

    async def get_issue(self, repo: str, number: int) -> Dict[str, Any]:
        return (await self._request("GET", f"/repos/{repo}/issues/{number}", f"{repo}#{number}")).json()

    async def get_pr(self, repo: str, number: int) -> Dict[str, Any]:
        what = f"{repo}#{number}"
        url = f"/repos/{repo}/pulls/{number}"
        data = (await self._request("GET", url, what)).json()
        diff = await self._request("GET", url, what, headers={"Accept": "application/vnd.github.diff"})
        return {
            "repo": repo,
            "number": number,
            "title": data["title"],
            "description": data.get("body") or "",
            "state": data["state"],
            "url": data["html_url"],
            "diff": diff.text,
        }

    async def get_file(self, repo: str, path: str) -> Dict[str, Any]:
        what = f"{repo}/{path}"
        data = (await self._request("GET", f"/repos/{repo}/contents/{quote(path)}", what)).json()
        if not isinstance(data, dict) or data.get("type") != "file":
            raise SDLCError(f"{what} is not a file")
        content = base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")
        return {"path": data["path"], "content": content, "sha": data["sha"], "size": data["size"]}

    async def resolve_commit(self, repo: str, ref: str) -> str:
        url = f"/repos/{repo}/commits/{quote(ref, safe='')}"
        return (await self._request("GET", url, f"{repo}@{ref}")).json()["sha"]

    async def download(self, repo: str, sha: str, destination: Path) -> None:
        """Extract the repository at `sha` into `destination`, within size limits."""
        buffer = io.BytesIO()
        try:
            async with self._client.stream("GET", f"/repos/{repo}/tarball/{sha}") as response:
                if not response.is_success:
                    await response.aread()
                self._check(response, repo)
                async for chunk in response.aiter_bytes():
                    buffer.write(chunk)
                    if buffer.tell() > MAX_ARCHIVE_BYTES:
                        raise SDLCError(f"{repo} is too large (over {MAX_ARCHIVE_BYTES >> 20} MB compressed).")
        except httpx.HTTPError as exc:
            raise UpstreamError(f"Could not download {repo}: {exc}") from exc
        buffer.seek(0)
        extract_archive(buffer, destination)

    async def create_pull_request(
        self, repo: str, base: str, base_sha: str, branch: str, title: str, body: str, files: List[ResolvedFile]
    ) -> str:
        """Commit `files` on a new branch and open a draft pull request. Returns its URL."""

        async def post(path: str, payload: dict) -> dict:
            return (await self._request("POST", f"/repos/{repo}{path}", f"{repo}{path}", json=payload)).json()

        commit = (await self._request("GET", f"/repos/{repo}/git/commits/{base_sha}", base_sha)).json()
        entries = []
        for file in files:
            entry: Dict[str, Any] = {"path": file.filepath, "mode": file.mode, "type": "blob"}
            entry.update({"sha": None} if file.action == "delete" else {"content": file.content})
            entries.append(entry)
        tree = await post("/git/trees", {"base_tree": commit["tree"]["sha"], "tree": entries})
        new_commit = await post("/git/commits", {"message": title, "tree": tree["sha"], "parents": [base_sha]})
        await post("/git/refs", {"ref": f"refs/heads/{branch}", "sha": new_commit["sha"]})
        pull = await post("/pulls", {"title": title, "body": body, "head": branch, "base": base, "draft": True})
        return pull["html_url"]


def extract_archive(buffer: io.BytesIO, destination: Path) -> None:
    """Extract a GitHub tarball without its top-level folder. Links are skipped."""
    total = 0
    with tarfile.open(fileobj=buffer, mode="r:gz") as archive:
        for member in archive:
            _, _, relative = member.name.partition("/")
            if not relative or not member.isfile():
                continue
            total += member.size
            if total > MAX_EXTRACTED_BYTES:
                raise SDLCError("Repository is too large to extract.")
            member.name = relative
            archive.extract(member, destination, filter="data")
