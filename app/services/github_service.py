"""GitHub REST client. Public repositories can be read without a token."""

import base64
import io
import re
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from app.config import Settings
from app.errors import ConflictError, NotFoundError, SDLCError, UpstreamError
from app.schemas.pipeline import ResolvedFile

MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_EXTRACTED_BYTES = 500 * 1024 * 1024
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
MAX_FEEDBACK_CHARS = 6_000
NAME = r"[A-Za-z0-9_.-]+"


def parse_repo(value: str) -> str:
    """`owner/repo` from a URL, an SSH address or the short form."""
    text = re.sub(r"^(https?://[^/]+/|git@[^:]+:)", "", value.strip())
    match = re.match(rf"^({NAME})/({NAME}?)(?:\.git)?(?:/.*)?$", text)
    if not match or {match[1], match[2]} & {".", "..", ""}:
        raise SDLCError(f"Not a GitHub repository: {value!r}. Use owner/repo or its URL.")
    return f"{match[1]}/{match[2]}"


def parse_reference(value: str) -> Optional[Tuple[str, int]]:
    """(`owner/repo`, number) from an issue or pull request URL, or `owner/repo#12`."""
    text = value.strip()
    match = re.search(rf"/({NAME}/{NAME})/(?:pull|issues)/(\d+)", text) or re.match(rf"^({NAME}/{NAME})#(\d+)$", text)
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
        return (await self.identity())["login"]

    async def identity(self) -> Dict[str, Any]:
        """Whose token this is, and whether it can open private repositories. None: GitHub does not say."""
        response = await self._request("GET", "/user", "Your account")
        scopes = response.headers.get("x-oauth-scopes")  # only classic tokens list what they may do
        private = "repo" in [s.strip() for s in scopes.split(",")] if scopes is not None else None
        return {"login": response.json()["login"], "private": private}

    async def check_access(self, repo: str) -> None:
        """Say what is wrong before a session starts. Trouble that is not about access is left for the clone to find."""
        try:
            response = await self._client.get(f"/repos/{repo}")
        except httpx.HTTPError:
            return
        signed_in = "Authorization" in self._client.headers
        if response.status_code == 401 and signed_in:
            raise UpstreamError("GitHub no longer accepts your token. It may have expired. Connect GitHub again in Settings.")
        if response.status_code == 403 and "SAML" in response.text:
            owner = repo.split("/")[0]
            raise SDLCError(f"{owner} uses single sign-on. On GitHub, open your token and authorize it for {owner}, then try again.")
        if response.status_code == 404:
            raise NotFoundError(
                f"Your GitHub token cannot see {repo}. Check the name, add the repository to the token, or connect another token."
                if signed_in
                else f"{repo} was not found. If it is private, connect GitHub so that the agent can open it."
            )

    async def default_branch(self, repo: str) -> str:
        return (await self._request("GET", f"/repos/{repo}", repo)).json()["default_branch"]

    async def get_ticket(self, repo: str, number: int) -> Dict[str, Any]:
        what, url = f"{repo}#{number}", f"/repos/{repo}/issues/{number}"
        issue = (await self._request("GET", url, what)).json()
        comments = []
        if issue.get("comments"):
            comments = (await self._request("GET", f"{url}/comments", what, params={"per_page": 100})).json()
        author = (issue.get("user") or {}).get("login")
        return {
            "ticket_id": what,
            "title": issue["title"],
            "description": issue.get("body") or "",
            "acceptance_criteria": None,
            "comments": [
                {"author": c["user"]["login"], "text": c.get("body") or ""}
                for c in comments
                if c.get("author_association") in TRUSTED or c["user"]["login"] == author
            ],
            "status": issue["state"],
            "url": issue.get("html_url"),
            "source": "github",
        }

    async def find_pull(self, repo: str, number: int) -> Optional[Dict[str, Any]]:
        """The pull request, or None if the number belongs to an issue."""
        what, url = f"{repo}#{number}", f"/repos/{repo}/pulls/{number}"
        try:
            data = (await self._request("GET", url, what)).json()
        except NotFoundError:
            return None
        head = data["head"]
        return {
            "repo": repo,
            "number": number,
            "title": data["title"],
            "description": data.get("body") or "",
            "state": "merged" if data.get("merged") else data["state"],
            "url": data["html_url"],
            "author": (data.get("user") or {}).get("login", ""),
            "base_sha": data["base"]["sha"],
            "base_branch": data["base"]["ref"],
            "head_sha": head["sha"],
            "head_branch": head["ref"],
            "fork": (head.get("repo") or {}).get("full_name") != repo,
        }

    async def pull_diff(self, repo: str, number: int) -> str:
        """The diff, or nothing when GitHub finds it too large to show."""
        headers = {"Accept": "application/vnd.github.diff"}
        try:
            return (await self._request("GET", f"/repos/{repo}/pulls/{number}", "the diff", headers=headers)).text
        except UpstreamError:
            return ""

    async def merge_base(self, repo: str, base: str, head: str) -> str:
        """The commit a pull request started from."""
        data = await self._request("GET", f"/repos/{repo}/compare/{base}...{head}", repo, params={"per_page": 1})
        return data.json()["merge_base_commit"]["sha"]

    async def repositories(self) -> List[dict]:
        """The user's repositories, most recently pushed first. The newest 500."""
        found: List[dict] = []
        for page in range(1, 6):
            params = {"sort": "pushed", "per_page": 100, "page": page}
            batch = (await self._request("GET", "/user/repos", "Your repositories", params=params)).json()
            found += [
                {"name": r["full_name"], "private": bool(r.get("private")), "branch": r.get("default_branch") or ""}
                for r in batch
            ]
            if len(batch) < 100:
                break
        return found

    async def branches(self, repo: str) -> List[str]:
        response = await self._request("GET", f"/repos/{repo}/branches", repo, params={"per_page": 100})
        return [branch["name"] for branch in response.json()]

    async def my_tickets(self) -> List[dict]:
        """Issues assigned to the user, and pull requests that want their review or are their own."""
        found: Dict[str, dict] = {}
        searches = {
            "Review requested": "is:open is:pr review-requested:@me archived:false",
            "Issue": "is:open is:issue assignee:@me archived:false",
            "Your pull request": "is:open is:pr author:@me archived:false",
        }
        for label, query in searches.items():
            params = {"q": query, "sort": "updated", "per_page": 10}
            data = (await self._request("GET", "/search/issues", "Your issues", params=params)).json()
            for item in data["items"]:
                repo = item["repository_url"].split("/repos/", 1)[1]
                entry = {"id": f"{repo}#{item['number']}", "title": item["title"], "status": label}
                found.setdefault(item["html_url"], {**entry, "input": item["html_url"], "source": "github"})
        return list(found.values())

    async def post_review(self, repo: str, number: int, commit: str, body: str, comments: List[dict]) -> str:
        """Post a review that neither approves nor blocks. Returns its URL."""
        payload = {"commit_id": commit, "event": "COMMENT", "body": body, "comments": comments}
        return (await self._write("POST", repo, f"/pulls/{number}/reviews", payload))["html_url"]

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

    async def _write(self, method: str, repo: str, path: str, payload: dict) -> dict:
        return (await self._request(method, f"/repos/{repo}{path}", f"{repo}{path}", json=payload)).json()

    async def _commit(self, repo: str, base_sha: str, parent: str, message: str, files: List[ResolvedFile]) -> str:
        """A commit with `files` applied to `base_sha`, whatever the parent contains."""
        commit = (await self._request("GET", f"/repos/{repo}/git/commits/{base_sha}", base_sha)).json()
        entries = []
        for file in files:
            entry: Dict[str, Any] = {"path": file.filepath, "mode": file.mode, "type": "blob"}
            entry.update({"sha": None} if file.action == "delete" else {"content": file.content})
            entries.append(entry)
        tree = await self._write("POST", repo, "/git/trees", {"base_tree": commit["tree"]["sha"], "tree": entries})
        payload = {"message": message, "tree": tree["sha"], "parents": [parent]}
        return (await self._write("POST", repo, "/git/commits", payload))["sha"]

    async def create_pull_request(
        self, repo: str, base_sha: str, branch: str, base: str, title: str, body: str, files: List[ResolvedFile]
    ) -> Tuple[str, str]:
        """Commit `files` on a new branch and open a draft pull request. Returns (its URL, the commit)."""
        commit = await self._commit(repo, base_sha, base_sha, title, files)
        await self._write("POST", repo, "/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit})
        payload = {"title": title, "body": body, "head": branch, "base": base, "draft": True}
        return (await self._write("POST", repo, "/pulls", payload))["html_url"], commit

    async def open_pull(self, repo: str, base: str, branch: str, title: str, body: str) -> str:
        """A draft pull request for a branch that was pushed already. Returns its URL."""
        payload = {"title": title, "body": body, "head": branch, "base": base, "draft": True}
        return (await self._write("POST", repo, "/pulls", payload))["html_url"]

    async def update_branch(
        self, repo: str, base_sha: str, branch: str, head: str, message: str, files: List[ResolvedFile]
    ) -> str:
        """Add a commit to `branch`, which must still be at `head`. Returns the commit."""
        moved = (
            f"Someone else changed the branch {branch}, so nothing was pushed. Download the patch and apply it there."
        )
        current = (await self._request("GET", f"/repos/{repo}/git/ref/heads/{branch}", branch)).json()["object"]["sha"]
        if current != head:
            raise ConflictError(moved)
        commit = await self._commit(repo, base_sha, head, message, files)
        await self._write("PATCH", repo, f"/git/refs/heads/{branch}", {"sha": commit, "force": False})
        return commit

    async def get_feedback(self, repo: str, number: int, since: str) -> Dict[str, Any]:
        """What reviewers with write access wrote after `since`, and the failed checks of the latest commit."""

        async def fetch(path: str) -> Any:
            return (
                await self._request("GET", f"/repos/{repo}{path}", f"{repo}{path}", params={"per_page": 100})
            ).json()

        pull = await fetch(f"/pulls/{number}")
        items, ignored = [], 0
        after = datetime.fromisoformat(since) if since else None
        for path in (f"/pulls/{number}/reviews", f"/pulls/{number}/comments", f"/issues/{number}/comments"):
            for entry in await fetch(path):
                written = entry.get("submitted_at") or entry.get("created_at")
                if not (entry.get("body") or "").strip() or not written:
                    continue
                if after and datetime.fromisoformat(written.replace("Z", "+00:00")) < after:
                    continue
                if entry.get("author_association") not in TRUSTED:
                    ignored += 1  # on a public repository anyone can write instructions here
                    continue
                item = {"id": f"{path.rsplit('/', 1)[-1]}-{path.split('/')[1]}-{entry['id']}", "kind": "comment"}
                item.update(author=entry["user"]["login"], text=entry["body"][:MAX_FEEDBACK_CHARS])
                line = entry.get("line") or entry.get("original_line")
                items.append({**item, "path": entry.get("path"), "line": line, "url": entry.get("html_url")})
        pending, checks_read = 0, True
        try:
            checks = (await fetch(f"/commits/{pull['head']['sha']}/check-runs"))["check_runs"]
        except SDLCError:  # a token without access to checks
            checks, checks_read = [], False
        for check in checks:
            pending += check["status"] != "completed"
            if check.get("conclusion") in ("failure", "timed_out"):
                output = check.get("output") or {}
                text = "\n".join(part for part in (output.get("title"), output.get("summary")) if part)
                log = await self._job_log(repo, check)
                item = {"id": f"check-{check['id']}", "kind": "check", "author": f"Failed check {check['name']}"}
                item["text"] = f"{text}\n{log}".strip()[-MAX_FEEDBACK_CHARS:] or "No details"
                items.append({**item, "path": None, "line": None, "url": check.get("html_url")})
        state = "merged" if pull.get("merged") else pull["state"]
        return {
            "state": state,
            "items": items,
            "ignored": ignored,
            "checks": len(checks),
            "pending_checks": pending,
            "checks_read": checks_read,
        }

    async def _job_log(self, repo: str, check: dict) -> str:
        """The end of a GitHub Actions log. For Actions, a check has the id of its job."""
        if (check.get("app") or {}).get("slug") != "github-actions":
            return ""
        try:
            response = await self._request("GET", f"/repos/{repo}/actions/jobs/{check['id']}/logs", "the log")
        except SDLCError:
            return ""
        lines = [re.sub(r"^\S+Z |\x1b\[[0-9;]*m", "", line) for line in response.text.splitlines()]
        errors = [i for i, line in enumerate(lines) if "##[error]" in line]
        end = errors[0] + 1 if errors else len(lines)  # cleanup steps follow the error
        return "\n".join(lines[max(0, end - 80) : end])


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
