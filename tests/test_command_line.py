"""Tests for running github_client.py and health.py directly, with fake answers."""

import httpx
import pytest

import github_client
import health
from test_health import FakeGitHub, comment, pull


@pytest.fixture
def run(monkeypatch, capsys):
    """Returns a function that runs a program and gives back what it printed."""

    def run_program(module, handler, *arguments):
        real_make_client = github_client.make_client
        monkeypatch.setattr(
            module, "make_client", lambda: real_make_client(httpx.MockTransport(handler))
        )
        monkeypatch.setattr("sys.argv", ["program", *arguments])
        module.main()
        return capsys.readouterr().out

    return run_program


def issue_list(request):
    item = {
        "number": 7, "title": "Fix docs 👋", "html_url": "https://github.com/o/r/issues/7",
        "labels": [{"name": "easy"}], "assignees": [], "comments": 0,
        "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
    }
    link = '<https://api.github.com/repos/o/r/issues?page=2>; rel="next"'
    return httpx.Response(200, json=[item, {**item, "number": 8, "labels": []}],
                          headers={"Link": link})


def test_issue_list(run, monkeypatch):
    monkeypatch.setattr(github_client, "MAX_PAGES", 1)
    output = run(github_client, issue_list, "o/r")
    assert "#7 Fix docs" in output and "[easy]" in output
    assert "[no labels]" in output
    assert "2 matching open issues" in output
    assert "Only the newest 100" in output


def test_issue_list_beginner_option(run, monkeypatch):
    monkeypatch.setattr(github_client, "MAX_PAGES", 1)
    output = run(github_client, issue_list, "o/r", "--beginner")
    assert "#7" in output and "#8" not in output


def test_health_report(run, monkeypatch):
    github = FakeGitHub()
    for number in github.comments:
        github.comments[number] = [comment(days=1)]
    # The command uses today's date, but the fake dates suit NOW in test_health.
    monkeypatch.setattr(
        health, "get_health", lambda client, repo, real=health.get_health: real(
            client, repo, now=health.parse_time("2026-06-01T00:00:00Z"))
    )
    output = run(health, github, "o/r")
    assert "o/r: 100/100" in output
    assert "5 of 5 sampled issues got a maintainer reply" in output
    assert "median wait: 1.0 days" in output
    assert "5 of 5 sampled closed pull requests were merged" in output
    assert "30 commits in the last 90 days" in output


def test_report_when_most_issues_are_ignored(run):
    github = FakeGitHub()
    github.comments = {number: [] for number in github.comments}
    assert "at least half got no reply" in run(health, github, "o/r")


@pytest.mark.parametrize("module", [github_client, health])
def test_errors_are_one_clear_line(run, module):
    with pytest.raises(SystemExit) as stopped:
        run(module, lambda request: httpx.Response(404), "o/r")
    assert str(stopped.value) == "Error: Repository not found, or it is private."


def test_deleted_accounts_are_handled(run):
    github = FakeGitHub()
    ghost = pull("ghost", True)
    ghost["user"] = None  # its history can't be looked up, so it is left out
    github.pulls.append(ghost)
    github.issues[0]["user"] = None  # still a real issue that deserved a reply
    output = run(health, github, "o/r")
    assert "5 of 5 sampled issues" in output
    assert "5 of 5 sampled closed pull requests" in output
