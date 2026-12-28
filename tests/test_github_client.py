"""These tests use made-up GitHub responses and never touch the network."""

import httpx
import pytest

import github_client
import settings
from github_client import (
    GitHubError,
    RateLimitError,
    RepoNotFoundError,
    fetch_open_issues,
    is_beginner_label,
    make_client,
)


def fake_client(handler):
    return make_client(httpx.MockTransport(handler))


def fake_issue(number, labels=(), pull_request=False):
    item = {
        "number": number,
        "title": f"Issue {number}",
        "html_url": f"https://github.com/o/r/issues/{number}",
        "labels": [{"name": name} for name in labels],
        "assignees": [],
        "comments": 0,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
    }
    if pull_request:
        item["pull_request"] = {"url": "https://api.github.com/repos/o/r/pulls/1"}
    return item


def numbers(result):
    return [issue["number"] for issue in result["issues"]]


def test_pull_requests_are_left_out():
    items = [fake_issue(1), fake_issue(2, pull_request=True)]
    client = fake_client(lambda request: httpx.Response(200, json=items))
    result = fetch_open_issues(client, "o/r")
    assert numbers(result) == [1]
    assert result["complete"] is True


def test_beginner_filter():
    items = [fake_issue(1, ["bug"]), fake_issue(2, ["bug", "Good First Issue"]), fake_issue(3)]
    client = fake_client(lambda request: httpx.Response(200, json=items))
    assert numbers(fetch_open_issues(client, "o/r", beginner_only=True)) == [2]


@pytest.mark.parametrize(
    "label", ["good first issue", "good-first-issue", "difficulty: easy", "Beginner Friendly 👋"]
)
def test_beginner_labels(label):
    assert is_beginner_label(label)


@pytest.mark.parametrize("label", ["bug", "help wanted", "easyconfig", "good first PR to review", ""])
def test_other_labels(label):
    assert not is_beginner_label(label)


def test_follows_next_page():
    def handler(request):
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json=[fake_issue(2)])
        assert request.url.params["state"] == "open"
        link = '<https://api.github.com/repos/o/r/issues?state=open&page=2>; rel="next"'
        return httpx.Response(200, json=[fake_issue(1)], headers={"Link": link})

    result = fetch_open_issues(fake_client(handler), "o/r")
    assert numbers(result) == [1, 2]
    assert result["complete"] is True


def test_says_when_the_page_limit_cut_the_list_short(monkeypatch):
    monkeypatch.setattr(github_client, "MAX_PAGES", 2)
    link = '<https://api.github.com/repos/o/r/issues?page=9>; rel="next"'
    client = fake_client(
        lambda request: httpx.Response(200, json=[fake_issue(1)], headers={"Link": link})
    )
    result = fetch_open_issues(client, "o/r")
    assert len(result["issues"]) == 2
    assert result["complete"] is False


def test_rate_limit_gives_the_reset_time():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1767225600"}
    client = fake_client(lambda request: httpx.Response(403, headers=headers))
    with pytest.raises(RateLimitError, match="2026-01-01 00:00 UTC"):
        fetch_open_issues(client, "o/r")


def test_secondary_rate_limit_gives_the_wait():
    client = fake_client(lambda request: httpx.Response(429, headers={"retry-after": "60"}))
    with pytest.raises(RateLimitError, match="60 seconds"):
        fetch_open_issues(client, "o/r")


def test_ordinary_403_is_not_called_a_rate_limit():
    client = fake_client(lambda request: httpx.Response(403, json={"message": "Forbidden"}))
    with pytest.raises(GitHubError) as caught:
        fetch_open_issues(client, "o/r")
    assert not isinstance(caught.value, RateLimitError)


def test_missing_repo():
    client = fake_client(lambda request: httpx.Response(404))
    with pytest.raises(RepoNotFoundError):
        fetch_open_issues(client, "o/r")


def test_network_failure():
    def handler(request):
        raise httpx.ConnectError("offline")

    with pytest.raises(GitHubError, match="Could not reach GitHub"):
        fetch_open_issues(fake_client(handler), "o/r")


@pytest.mark.parametrize("repo", ["flask", "a/b/c", "a/..", "../user", "a/b?x=1", ""])
def test_bad_repo_names_are_refused_without_a_request(repo):
    def handler(request):
        pytest.fail("no request should be sent")

    with pytest.raises(ValueError):
        fetch_open_issues(fake_client(handler), repo)


def test_token_is_sent_but_never_shown_in_errors(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")

    def handler(request):
        assert request.headers["authorization"] == "Bearer fake-token"
        return httpx.Response(401)

    with pytest.raises(GitHubError) as caught:
        fetch_open_issues(fake_client(handler), "o/r")
    assert "fake-token" not in str(caught.value)


def test_token_is_read_from_the_env_file(monkeypatch, tmp_path):
    from dotenv import load_dotenv

    (tmp_path / ".env").write_text("GITHUB_TOKEN=fake-token\n")
    monkeypatch.setenv("GITHUB_TOKEN", "placeholder")  # makes pytest restore it afterwards
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setattr(settings, "load_dotenv", load_dotenv)
    monkeypatch.setattr(settings, "__file__", str(tmp_path / "settings.py"))
    with make_client() as client:
        assert client.headers["authorization"] == "Bearer fake-token"


def test_rate_limit_without_a_time_still_gives_advice():
    answer = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"})
    with pytest.raises(RateLimitError, match="at least a minute"):
        fetch_open_issues(fake_client(lambda request: answer), "o/r")
