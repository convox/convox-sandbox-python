"""Git in a sandbox."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from convox_sandbox._models import GitCommitResponse, GitStatus, ListBranchResponse

if TYPE_CHECKING:
    from convox_sandbox._async._http import AsyncHttp


def _creds(body: dict[str, Any], username: str | None, password: str | None) -> dict[str, Any]:
    if username:
        body["username"] = username
    if password:
        body["password"] = password
    return body


class AsyncGit:
    """Git operations on repositories inside one sandbox.

    Credentials are used for the one call they are passed to; they are never stored in the repository or
    logged. Git needs the sandbox agent, which runs in Convox built-in sandbox images.
    """

    def __init__(self, http: AsyncHttp, sandbox_id: str) -> None:
        """Bind to a sandbox."""
        self._http = http
        self._path = f"/apis/v1/sandboxes/{quote(sandbox_id, safe='')}/toolbox/git"

    async def clone(  # noqa: PLR0917
        self,
        url: str,
        path: str,
        branch: str | None = None,
        commit_id: str | None = None,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """Clone ``url`` into ``path``, optionally at a branch or a detached commit.

        ``username`` and ``password`` are used for this call and not stored in the repository. Code running in
        the sandbox can read them while the call runs, so pass a token scoped to this repository.
        """
        body: dict[str, Any] = {"url": url, "path": path}
        if branch:
            body["branch"] = branch
        if commit_id:
            body["commit_id"] = commit_id
        await self._http.request("POST", f"{self._path}/clone", json=_creds(body, username, password))

    async def status(self, path: str) -> GitStatus:
        """Return the current branch, how far it is ahead of or behind its upstream, and the changed files."""
        response = await self._http.request("GET", f"{self._path}/status", params={"path": path}, retry=True)
        return GitStatus.model_validate(response.json())

    async def add(self, path: str, files: list[str]) -> None:
        """Stage ``files`` (paths relative to the repository)."""
        await self._http.request("POST", f"{self._path}/add", json={"path": path, "files": files})

    async def commit(
        self, path: str, message: str, author: str, email: str, allow_empty: bool = False
    ) -> GitCommitResponse:
        """Commit the staged changes and return the new commit's sha."""
        body = {
            "path": path,
            "message": message,
            "author": author,
            "email": email,
            "allow_empty": allow_empty,
        }
        response = await self._http.request("POST", f"{self._path}/commit", json=body)
        return GitCommitResponse.model_validate(response.json())

    async def push(self, path: str, username: str | None = None, password: str | None = None) -> None:
        """Push the current branch, setting its upstream on ``origin`` when it has none.

        ``username`` and ``password`` are used for this call and not stored in the repository. Code running in
        the sandbox can read them while the call runs, so pass a token scoped to this repository.
        """
        await self._http.request(
            "POST", f"{self._path}/push", json=_creds({"path": path}, username, password)
        )

    async def pull(self, path: str, username: str | None = None, password: str | None = None) -> None:
        """Pull the current branch's upstream (merge, never rebase).

        ``username`` and ``password`` are used for this call and not stored in the repository. Code running in
        the sandbox can read them while the call runs, so pass a token scoped to this repository.
        """
        await self._http.request(
            "POST", f"{self._path}/pull", json=_creds({"path": path}, username, password)
        )

    async def branches(self, path: str) -> ListBranchResponse:
        """List local branches."""
        response = await self._http.request(
            "GET", f"{self._path}/branches", params={"path": path}, retry=True
        )
        return ListBranchResponse.model_validate(response.json())

    async def create_branch(self, path: str, name: str) -> None:
        """Create a branch at the current commit, without switching to it."""
        await self._http.request("POST", f"{self._path}/branches", json={"path": path, "name": name})

    async def delete_branch(self, path: str, name: str) -> None:
        """Delete a fully merged local branch."""
        await self._http.request("DELETE", f"{self._path}/branches", json={"path": path, "name": name})

    async def checkout_branch(self, path: str, branch: str) -> None:
        """Switch to ``branch``."""
        await self._http.request("POST", f"{self._path}/checkout", json={"path": path, "branch": branch})
