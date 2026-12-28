"""Issue status tests. All GitHub responses here are made up."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

import app as app_module
from github_client import GitHubError, RateLimitError, make_client
from issue_status import fetch_issue_status

HERE, FORK = {"id": "here"}, {"id": "fork"}


@pytest.fixture(autouse=True)
def fake_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")


def answer(state="OPEN", assigned=0, pulls=()):
    return {"issue": {
        "title": "Fix docs",
        "state": state,
        "repository": HERE,
        "assignees": {"totalCount": assigned},
        "closedByPullRequestsReferences": {"nodes": list(pulls)},
    }}


def pull(number, state="OPEN", repository=HERE):
    return {"url": f"https://github.com/o/r/pull/{number}", "state": state,
            "repository": repository}


def check(body, issues=(("o/r", 1),), headers=None):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body, headers=headers))
    with make_client(transport) as client:
        return fetch_issue_status(client, list(issues))


def test_free_issue():
    assert check({"data": {"i0": answer()}}) == {
        ("o/r", 1): {"title": "Fix docs", "open": True, "assigned": False, "fix_url": None}
    }


def test_assigned_and_closed():
    status = check({"data": {"i0": answer(state="CLOSED", assigned=1)}})[("o/r", 1)]
    assert (status["open"], status["assigned"]) == (False, True)


def test_only_open_pull_requests_in_the_same_project_count_as_a_fix():
    ignored = [None, pull(1, "CLOSED"), pull(2, "MERGED"), pull(3, repository=FORK)]
    assert check({"data": {"i0": answer(pulls=ignored)}})[("o/r", 1)]["fix_url"] is None
    status = check({"data": {"i0": answer(pulls=[*ignored, pull(4)])}})[("o/r", 1)]
    assert status["fix_url"].endswith("/pull/4")


def test_missing_issues_are_left_out():
    body = {"data": {"i0": None, "i1": {"issue": None}, "i2": answer()},
            "errors": [{"type": "NOT_FOUND"}]}
    issues = [("gone/repo", 1), ("o/r", 2), ("o/r", 3)]
    assert list(check(body, issues)) == [("o/r", 3)]


def test_problems_inside_a_normal_answer():
    with pytest.raises(RateLimitError, match="2026-01-01"):
        check({"errors": [{"type": "RATE_LIMITED"}]},
              headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1767225600"})
    with pytest.raises(GitHubError):
        check({"errors": [{"message": "Something broke"}], "data": None})


def test_many_issues_are_checked_in_batches():
    sizes = []

    def handler(request):
        size = json.loads(request.content)["query"].count("issue(number:")
        sizes.append(size)
        return httpx.Response(200, json={"data": {f"i{n}": answer() for n in range(size)}})

    with make_client(httpx.MockTransport(handler)) as client:
        status = fetch_issue_status(client, [("o/r", n) for n in range(1, 121)])
    assert (sizes, len(status)) == ([50, 50, 20], 120)


def test_without_a_token_nothing_is_claimed(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    assert check({}) == {}


def test_issue_list_marks_taken_issues(monkeypatch):
    def handler(request):
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": {"i0": answer(pulls=[pull(9)]), "i1": None},
                                             "errors": [{"type": "NOT_FOUND"}]})
        return httpx.Response(200, json=[{
            "number": number, "title": "Fix docs", "html_url": "https://github.com/o/r/issues/1",
            "labels": [{"name": "easy"}], "assignees": assignees, "comments": 0,
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
        } for number, assignees in [(1, []), (2, [{"login": "sam"}])]])

    monkeypatch.setattr(app_module, "make_client",
                        lambda: make_client(httpx.MockTransport(handler)))
    issues = TestClient(app_module.app).get("/api/repos/o/r/issues").json()["issues"]
    marks = [(i["assigned"], i["fix_checked"], i["fix_url"]) for i in issues]
    assert marks == [(False, True, "https://github.com/o/r/pull/9"), (True, False, None)]
