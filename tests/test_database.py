"""Database tests. They need PostgreSQL, but the GitHub data is made up.

Each test works in its own temporary schema, a separate area of the database,
so stored projects are never touched. Without a database these tests are
skipped, unless TEST_DATABASE_URL is set: then a missing database is a failure.
"""

import os
import uuid
from datetime import datetime, timezone

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

import app as app_module
import db
import refresh as refresh_module
from github_client import GitHubError, RateLimitError

LOCAL_URL = "postgresql://issuescout:issuescout@127.0.0.1:5433/issuescout"


@pytest.fixture(scope="session")
def server_url():
    chosen = os.getenv("TEST_DATABASE_URL")
    try:
        psycopg.connect(chosen or LOCAL_URL, connect_timeout=3).close()
    except psycopg.OperationalError:
        if chosen:
            raise
        pytest.skip("PostgreSQL is not running (docker compose up -d --wait db)")
    return chosen or LOCAL_URL


@pytest.fixture
def conn(server_url, monkeypatch):
    schema = f"test_{uuid.uuid4().hex}"
    with psycopg.connect(server_url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA {schema}")
        try:
            url = make_conninfo(server_url, options=f"-c search_path={schema}")
            monkeypatch.setenv("DATABASE_URL", url)
            with db.connect() as connection:
                db.create_tables(connection)
                yield connection
        finally:
            admin.execute(f"DROP SCHEMA {schema} CASCADE")


def repo(number=1, **changes):
    return {
        "id": number, "name": f"Owner/repo{number}", "url": f"https://github.com/o/{number}",
        "description": "A web tool", "stars": 100 * number, "topics": ["cli"],
        "pushed_at": "2026-01-01T00:00:00Z", **changes,
    }


def issue(number=1, **changes):
    return {
        "number": number, "title": "Fix docs", "url": "https://github.com/o/r/issues/1",
        "labels": ["easy"], "comments": 0, "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-01T00:00:00Z", **changes,
    }


def health(name, score):
    now = datetime.now(timezone.utc)
    return {"repo": name, "score": score, "checked_at": now.isoformat()}


def save(conn, number, score, issues=1, **changes):
    project = repo(number, **changes)
    db.save_repo(conn, project, [issue(n + 1) for n in range(issues)], True)
    db.save_health(conn, health(project["name"], score))


def count(conn, table):
    return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def test_saving_twice_updates_instead_of_duplicating(conn):
    for name, title, score in [("Owner/old", "Old", 10), ("Owner/new", "New", 20)]:
        db.save_repo(conn, repo(name=name), [issue(title=title)], True)
        db.save_health(conn, health("Owner/new", score))
    assert [count(conn, t) for t in ("repos", "issues", "health_scores")] == [1, 1, 1]
    assert conn.execute("SELECT name FROM repos").fetchone()["name"] == "Owner/new"
    assert conn.execute("SELECT title FROM issues").fetchone()["title"] == "New"
    assert db.load_health(conn, "owner/NEW")["score"] == 20


def test_closed_issues_are_removed(conn):
    db.save_repo(conn, repo(1), [issue(1), issue(2)], True)
    db.save_repo(conn, repo(2), [issue(1)], True)
    db.save_repo(conn, repo(1), [issue(2)], True)
    rows = conn.execute("SELECT repo_id, number FROM issues ORDER BY repo_id").fetchall()
    assert [tuple(row.values()) for row in rows] == [(1, 2), (2, 1)]
    db.save_repo(conn, repo(1), [], True)
    assert count(conn, "issues") == 1


def test_old_health_scores_are_not_used(conn):
    db.save_health(conn, health("o/r", 50))
    conn.execute("UPDATE health_scores SET checked_at = now() - interval '37 hours'")
    assert db.load_health(conn, "o/r") is None


def names(result):
    return [project["name"][-1] for project in result["repos"]]


def test_search_filters(conn):
    save(conn, 1, 90)
    save(conn, 2, 50, issues=3, description=None, topics=["games"])
    save(conn, 3, None)  # too little data for a score
    save(conn, 4, 70, pushed_at="2020-01-01T00:00:00Z")
    conn.execute("UPDATE repos SET pushed_at = now() WHERE id < 4")

    def search(min_score=0, **filters):
        return names(db.search_stored_repos(conn, min_score, **filters))

    assert search() == ["1", "4", "2"]  # best score first, and no 3
    assert search(60) == ["1", "4"]
    assert search(sort="stars") == ["4", "2", "1"]
    assert search(text="WEB tool") == ["1", "4"]
    assert search(text="games") == ["2"]
    assert search(text="web games") == []
    assert search(min_stars=200, max_stars=300) == ["2"]
    assert search(active_days=30) == ["1", "2"]
    assert search(min_beginner_issues=2) == ["2"]

    conn.execute("UPDATE repos SET refreshed_at = now() - interval '8 days' WHERE id = 1")
    assert search() == ["4", "2"]


def test_search_pages(conn):
    for number in range(1, 22):
        save(conn, number, 50)
    first = db.search_stored_repos(conn, 0)
    second = db.search_stored_repos(conn, 0, page=2)
    assert (first["total"], len(first["repos"]), first["has_next"]) == (21, 20, True)
    assert (len(second["repos"]), second["has_next"]) == (1, False)


@pytest.fixture
def fake_refresh(conn, monkeypatch):
    """Returns a function that runs a refresh with fake GitHub answers."""
    checked = []

    def run(problems=None):
        def get_health(client, name):
            checked.append(name)
            if problems and name in problems:
                raise problems[name]
            return health(name, 50)

        # The same project on two pages, as happens when results shift.
        pages = {1: [repo(1), repo(2)], 2: [repo(2), repo(3)]}
        monkeypatch.setattr(
            refresh_module, "search_repos",
            lambda client, page, **filters: {"repos": pages[page], "has_next": page == 1},
        )
        monkeypatch.setattr(
            refresh_module, "fetch_open_issues",
            lambda client, name, beginner_only: {"issues": [issue(1)], "complete": True},
        )
        monkeypatch.setattr(refresh_module, "get_health", get_health)
        checked.clear()
        return refresh_module.refresh(conn, None, limit=10), list(checked)

    return run


def test_refresh_twice_makes_no_duplicates(conn, fake_refresh):
    everything = ["Owner/repo1", "Owner/repo2", "Owner/repo3"]
    assert fake_refresh() == (True, everything)
    assert fake_refresh() == (True, [])  # all fresh, so GitHub is left alone
    conn.execute("UPDATE repos SET refreshed_at = now() - interval '1 day'")
    assert fake_refresh() == (True, everything)
    assert [count(conn, t) for t in ("repos", "issues", "health_scores")] == [3, 3, 3]


def test_daily_mode_refreshes_only_what_is_due(conn, fake_refresh, monkeypatch):
    fake_refresh()  # everything is saved, and the fake GitHub stays in place
    monkeypatch.setenv("GITHUB_TOKEN", "fake-token")
    monkeypatch.setattr("sys.argv", ["refresh.py", "--daily"])
    checked = []
    get_health = refresh_module.get_health
    monkeypatch.setattr(refresh_module, "get_health",
                        lambda client, name: checked.append(name) or get_health(client, name))
    history = []

    def an_hour_passes(seconds):
        assert seconds == 3600
        history.append(len(checked))
        if len(history) == 3:
            raise KeyboardInterrupt
        if len(history) == 2:  # as if the laptop had slept for a day
            conn.execute("UPDATE repos SET refreshed_at = now() - interval '1 day'")

    monkeypatch.setattr(refresh_module.time, "sleep", an_hour_passes)
    with pytest.raises(SystemExit):
        refresh_module.main()
    assert history == [0, 0, 3]


def test_refresh_without_a_token_does_nothing(capsys):
    assert refresh_module.refresh_once(limit=10) is False
    assert "GITHUB_TOKEN" in capsys.readouterr().out


def test_refresh_continues_after_one_bad_project(conn, fake_refresh):
    finished, checked = fake_refresh({"Owner/repo1": GitHubError("HTTP 500")})
    assert (finished, len(checked), count(conn, "repos")) == (False, 3, 2)


def test_refresh_stops_at_the_rate_limit_and_resumes(conn, fake_refresh):
    finished, checked = fake_refresh({"Owner/repo2": RateLimitError("wait")})
    assert (finished, len(checked), count(conn, "repos")) == (False, 2, 1)
    assert fake_refresh() == (True, ["Owner/repo2", "Owner/repo3"])


def test_api_uses_stored_projects_and_scores(conn, monkeypatch):
    save(conn, 1, 90)
    calls = []

    def get_health(client, name):
        calls.append(name)
        return health(name, 33)

    monkeypatch.setattr(app_module, "get_health", get_health)
    api = TestClient(app_module.app)
    data = api.get("/api/repos?min_score=80").json()
    assert (data["total"], data["repos"][0]["score"]) == (1, 90)
    assert api.get("/api/repos/owner/repo1/health").json()["score"] == 90
    assert calls == []
    for _ in range(2):  # worked out once, then stored
        assert api.get("/api/repos/new/project/health").json()["score"] == 33
    assert calls == ["new/project"]


def test_saving_issues(conn, monkeypatch):
    def github(request):
        if request.url.path == "/repos/old/name/issues/5":
            return httpx.Response(200, json={
                "repository_url": "https://api.github.com/repos/Owner/repo", "number": 5,
                "title": "Fix docs", "html_url": "https://github.com/Owner/repo/issues/5",
            })
        if request.url.path == "/repos/o/r/issues/6":
            return httpx.Response(200, json={"pull_request": {}})
        return httpx.Response(404)

    real_make_client = app_module.make_client
    monkeypatch.setattr(
        app_module, "make_client", lambda: real_make_client(httpx.MockTransport(github))
    )
    api = TestClient(app_module.app)
    for _ in range(2):  # saving twice must not make a copy
        assert api.put("/api/saved/old/name/5").status_code == 200
    assert api.put("/api/saved/o/r/6").status_code == 400  # a pull request
    assert api.put("/api/saved/o/r/7").status_code == 404

    [issue] = api.get("/api/saved").json()["issues"]
    assert (issue["repo"], issue["number"], issue["title"]) == ("Owner/repo", 5, "Fix docs")
    assert issue["status"] is None

    found = {"title": "New title", "open": False, "assigned": True, "fix_url": None}
    monkeypatch.setattr(app_module, "fetch_issue_status",
                        lambda client, issues: {("Owner/repo", 5): found})
    assert api.get("/api/saved?check_status=true").json()["issues"][0]["status"] == found

    for _ in range(2):  # removing twice is harmless
        assert api.delete("/api/saved/owner/REPO/5").status_code == 204
    assert api.get("/api/saved").json() == {"issues": []}


def test_database_problems_are_clear_and_leak_nothing(monkeypatch):
    api = TestClient(app_module.app)
    missing = api.get("/api/repos?min_score=1")
    assert missing.status_code == 503 and "DATABASE_URL" in missing.json()["detail"]
    monkeypatch.setenv("DATABASE_URL", "postgresql://sam:hunter2@127.0.0.1:1/x")
    down = api.get("/api/repos?min_score=1")
    assert down.status_code == 503 and "Could not reach" in down.json()["detail"]
    assert "hunter2" not in down.text and "sam" not in down.text
