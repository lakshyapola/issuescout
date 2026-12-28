"""Health score tests. All GitHub responses here are made up."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from github_client import GitHubError, make_client
from health import describe, get_health

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)
OPENED = NOW - timedelta(days=60)


def stamp(time):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ")


def user(login="sam", kind="User"):
    return {"login": login, "type": kind}


def issue(number, comments=1, role="NONE", author=None):
    return {
        "number": number,
        "comments": comments,
        "author_association": role,
        "user": author or user(),
        "created_at": stamp(OPENED),
    }


def comment(days, role="MEMBER", author=None):
    return {
        "author_association": role,
        "user": author or user("maintainer"),
        "created_at": stamp(OPENED + timedelta(days=days)),
    }


def pull(login, merged, role="CONTRIBUTOR"):
    merged_at = stamp(OPENED + timedelta(days=1)) if merged else None
    return {
        **issue(1, role=role, author=user(login)),
        "pull_request": {"merged_at": merged_at},
    }


class FakeGitHub:
    """Answers each address the health score uses."""

    def __init__(self):
        self.issues = [issue(n) for n in range(1, 6)]
        self.comments = {n: [comment(days=1)] for n in range(1, 6)}
        self.pulls = [pull(f"new{n}", merged=True) for n in range(5)]
        self.history = {}  # login -> that author's pull requests
        self.commit_count = 30
        self.archived = False
        self.empty = False
        self.incomplete = False
        self.more_pages = False

    def __call__(self, request):
        path, params = request.url.path, request.url.params
        more = {"Link": '<https://api.github.com/x?page=2>; rel="next"'} if self.more_pages else {}
        if path == "/repos/o/r":
            return httpx.Response(200, json={"full_name": "o/r", "archived": self.archived})
        if path == "/search/issues":
            items = self.pulls if "is:pr" in params["q"] else self.issues
            return httpx.Response(
                200, json={"incomplete_results": self.incomplete, "items": items}
            )
        if path.endswith("/comments"):
            return httpx.Response(200, json=self.comments[int(path.split("/")[5])], headers=more)
        if path == "/repos/o/r/issues":
            login = params["creator"]
            default = [p for p in self.pulls if p["user"] and p["user"]["login"] == login]
            return httpx.Response(200, json=self.history.get(login, default), headers=more)
        if path == "/repos/o/r/commits":
            return self.commits(params)
        raise AssertionError(f"unexpected request: {path}")

    def commits(self, params):
        if self.empty:
            return httpx.Response(409)
        commit = {"commit": {"committer": {"date": "2026-05-30T00:00:00Z"}}}
        if "since" in params and self.commit_count == 0:
            return httpx.Response(200, json=[])
        headers = {}
        if self.commit_count > 1:
            base = "https://api.github.com/repositories/1/commits?per_page=1"
            headers["Link"] = f'<{base}&page={self.commit_count}>; rel="last"'
        return httpx.Response(200, json=[commit], headers=headers)

    def health(self):
        with make_client(httpx.MockTransport(self)) as client:
            return get_health(client, "o/r", now=NOW)


@pytest.fixture
def github():
    return FakeGitHub()


def test_a_welcoming_repo_scores_100_and_shows_raw_numbers(github):
    health = github.health()
    assert health["score"] == 100
    assert health["replies"] == {
        "score": 100, "issues_checked": 5, "issues_replied": 5, "median_reply_days": 1.0,
    }
    assert health["newcomers"] == {"score": 100, "pulls_checked": 5, "pulls_merged": 5}
    assert health["activity"]["commits_last_90_days"] == 30


def test_score_is_the_average_of_the_parts(github):
    for n in github.comments:
        github.comments[n] = [comment(days=7.5)]  # halfway between 1 and 14 days: 50
    github.commit_count = 0  # activity: 0
    assert github.health()["score"] == 50  # (50 + 100 + 0) / 3


@pytest.mark.parametrize("part, field", [("replies", "issues"), ("newcomers", "pulls")])
def test_too_little_data_gives_no_score_but_keeps_the_numbers(github, part, field):
    setattr(github, field, getattr(github, field)[:4])
    health = github.health()
    assert health["score"] is None
    assert health[part]["score"] is None
    assert health[part][f"{field}_checked"] == 4
    assert "too little data" in describe(health)[0]


def test_unanswered_issues_count_against_the_repo(github):
    for n in (1, 2, 3):
        github.comments[n] = [comment(1, role="NONE")]  # only another outsider replied
    replies = github.health()["replies"]
    assert (replies["score"], replies["issues_replied"]) == (0, 2)
    assert replies["median_reply_days"] is None


def test_bots_and_maintainers_are_not_counted(github):
    bot = user("helper[bot]", "Bot")
    github.issues += [issue(6, role="OWNER"), issue(7, author=bot)]
    github.comments[1] = [comment(0, author=bot), comment(3)]
    github.pulls += [pull("boss", True, role="MEMBER"), pull("update-bot", True)]
    health = github.health()
    assert health["replies"]["issues_checked"] == 5
    assert health["replies"]["issues_replied"] == 5
    assert health["newcomers"]["pulls_checked"] == 5


def test_instant_replies_are_treated_as_automatic(github):
    one_minute = 1 / 1440
    for n in github.comments:
        github.comments[n] = [comment(one_minute, author=user("helper-machine"))]
    github.comments[1].append(comment(2))  # a person replied later
    assert github.health()["replies"]["issues_replied"] == 1


@pytest.mark.parametrize("role", ["CONTRIBUTOR", "NONE"])
def test_people_with_earlier_merges_are_not_newcomers(github, role):
    earlier = pull("regular", True)
    earlier["pull_request"]["merged_at"] = stamp(OPENED - timedelta(days=100))
    github.pulls.append(pull("regular", True, role=role))
    github.history["regular"] = [earlier]
    assert github.health()["newcomers"]["pulls_checked"] == 5


def test_rejected_newcomers_lower_the_share(github):
    github.pulls += [pull(f"no{n}", False, role="NONE") for n in range(5)]
    assert github.health()["newcomers"] == {
        "score": 50, "pulls_checked": 10, "pulls_merged": 5,
    }


def test_unclear_cases_are_left_out(github):
    github.more_pages = True
    github.comments[1] = [comment(1, role="NONE")]  # a reply may be on page 2
    health = github.health()
    assert health["replies"]["issues_checked"] == 4
    assert health["newcomers"]["pulls_checked"] == 0


def test_no_recent_commits_still_shows_the_last_one(github):
    github.commit_count = 0
    activity = github.health()["activity"]
    assert activity == {
        "score": 0, "commits_last_90_days": 0, "last_commit_at": "2026-05-30T00:00:00Z",
    }


def test_empty_repo(github):
    github.issues, github.pulls, github.empty = [], [], True
    health = github.health()
    assert health["score"] is None
    assert health["activity"]["last_commit_at"] is None


def test_archived_repo_is_pointed_out(github):
    github.archived = True
    assert "archived" in describe(github.health())[1]


def test_incomplete_search_is_an_error_not_a_score(github):
    github.incomplete = True
    with pytest.raises(GitHubError, match="timed out"):
        github.health()
