from __future__ import annotations

import json

import pytest
import respx
from convox_sandbox import AsyncConvox, Convox, ConvoxValidationError

from .conftest import API, SB, SID, conform, error_json, sandbox_json

GIT = f"{SB}/toolbox/git"


@pytest.fixture
def cx() -> Convox:
    return Convox(deploy_key="secret-key", api_url=API)


def body(route: respx.Route) -> dict[str, object]:
    return json.loads(route.calls.last.request.content)


def test_clone_commit_push_pull(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    clone = api.post(f"{GIT}/clone").respond(200, json={"path": "/home/convox/repo"})
    add = api.post(f"{GIT}/add").respond(200, json={"files": ["a.py"]})
    commit = api.post(f"{GIT}/commit").respond(200, json={"sha": "a" * 40})
    push = api.post(f"{GIT}/push").respond(200, json={"path": "/home/convox/repo"})
    pull = api.post(f"{GIT}/pull").respond(200, json={"path": "/home/convox/repo"})
    git = cx.get(SID).git

    git.clone("https://github.com/o/r.git", "repo", "main", None, "u", "tok")
    assert body(clone) == {
        "url": "https://github.com/o/r.git",
        "path": "repo",
        "branch": "main",
        "username": "u",
        "password": "tok",
    }
    git.add("repo", ["a.py"])
    assert body(add) == {"path": "repo", "files": ["a.py"]}
    assert git.commit("repo", "msg", "Agent", "a@x").sha == "a" * 40
    assert body(commit) == {
        "path": "repo",
        "message": "msg",
        "author": "Agent",
        "email": "a@x",
        "allow_empty": False,
    }
    git.push("repo")
    assert body(push) == {"path": "repo"}, "no credentials means none are sent"
    git.pull("repo", username="u", password="tok")  # noqa: S106 - a fake token
    assert body(pull) == {"path": "repo", "username": "u", "password": "tok"}


def test_status_and_branches(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    status = conform(
        "GitStatus",
        {
            "current_branch": "main",
            "ahead": 1,
            "behind": 0,
            "branch_published": True,
            "file_status": [{"name": "a.py", "staging": "Added", "worktree": "Unmodified", "extra": ""}],
        },
    )
    route = api.get(f"{GIT}/status").respond(200, json=status)
    api.get(f"{GIT}/branches").respond(200, json={"branches": ["main", "dev"]})
    created = api.post(f"{GIT}/branches").respond(200, json={"name": "dev"})
    deleted = api.delete(f"{GIT}/branches").respond(200, json={"name": "dev"})
    checkout = api.post(f"{GIT}/checkout").respond(200, json={"branch": "dev"})
    git = cx.get(SID).git

    st = git.status("repo")
    assert route.calls.last.request.url.params["path"] == "repo"
    assert (st.current_branch, st.ahead, st.branch_published) == ("main", 1, True)
    assert st.file_status[0].staging == "Added"
    assert git.branches("repo").branches == ["main", "dev"]
    git.create_branch("repo", "dev")
    assert body(created) == {"path": "repo", "name": "dev"}
    git.checkout_branch("repo", "dev")
    assert body(checkout) == {"path": "repo", "branch": "dev"}
    git.delete_branch("repo", "dev")
    assert body(deleted) == {"path": "repo", "name": "dev"}


def test_git_errors(api: respx.MockRouter, cx: Convox) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.post(f"{GIT}/push").respond(400, json=error_json("git_failed", "rejected"))
    with pytest.raises(ConvoxValidationError) as exc:
        cx.get(SID).git.push("repo")
    assert exc.value.code == "git_failed"


async def test_async_git(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    api.get(f"{GIT}/branches").respond(200, json={"branches": ["main"]})
    async with AsyncConvox(deploy_key="secret-key", api_url=API) as cx:
        sandbox = await cx.get(SID)
        assert (await sandbox.git.branches("repo")).branches == ["main"]


async def test_async_git_round_trip(api: respx.MockRouter) -> None:
    api.get(SB).respond(200, json=sandbox_json())
    clone = api.post(f"{GIT}/clone").respond(200, json={"path": "repo"})
    api.post(f"{GIT}/add").respond(200, json={"files": ["a.py"]})
    api.post(f"{GIT}/commit").respond(200, json={"sha": "b" * 40})
    push = api.post(f"{GIT}/push").respond(200, json={"path": "repo"})
    api.post(f"{GIT}/pull").respond(200, json={"path": "repo"})
    status = conform(
        "GitStatus",
        {"current_branch": "main", "ahead": 0, "behind": 2, "branch_published": True, "file_status": []},
    )
    api.get(f"{GIT}/status").respond(200, json=status)
    created = api.post(f"{GIT}/branches").respond(200, json={"name": "dev"})
    deleted = api.delete(f"{GIT}/branches").respond(200, json={"name": "dev"})
    checkout = api.post(f"{GIT}/checkout").respond(200, json={"branch": "dev"})

    async with AsyncConvox(deploy_key="k", api_url=API) as acx:
        git = (await acx.get(SID)).git
        await git.clone("https://github.com/o/r.git", "repo", commit_id="abc", username="u", password="t")  # noqa: S106
        assert body(clone) == {
            "url": "https://github.com/o/r.git",
            "path": "repo",
            "commit_id": "abc",
            "username": "u",
            "password": "t",
        }
        await git.add("repo", ["a.py"])
        assert (await git.commit("repo", "m", "A", "a@x", allow_empty=True)).sha == "b" * 40
        await git.push("repo", username="u", password="t")  # noqa: S106
        assert body(push) == {"path": "repo", "username": "u", "password": "t"}
        await git.pull("repo")
        assert (await git.status("repo")).behind == 2
        await git.create_branch("repo", "dev")
        await git.checkout_branch("repo", "dev")
        await git.delete_branch("repo", "dev")
    assert body(created) == body(deleted) == {"path": "repo", "name": "dev"}
    assert body(checkout) == {"path": "repo", "branch": "dev"}
