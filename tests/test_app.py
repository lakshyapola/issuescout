"""API tests. All GitHub responses here are made up."""

from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

import app as app_module
from github_client import make_client
from repo_search import build_query, clean_text

REPO = {
    "id": 1,
    "full_name": "o/r",
    "html_url": "https://github.com/o/r",
    "description": None,
    "stargazers_count": 12,
    "topics": ["web"],
    "pushed_at": "2026-05-01T00:00:00Z",
}


@pytest.fixture
def api():
    """Returns a function: give it a fake GitHub, get a client for our API."""

    def connect(handler):
        def fake_github():
            with make_client(httpx.MockTransport(handler)) as client:
                yield client

        app_module.app.dependency_overrides[app_module.github] = fake_github
        return TestClient(app_module.app)

    yield connect
    app_module.app.dependency_overrides.clear()


def no_requests(request):
    raise AssertionError("no request should reach GitHub")


def search_answer(total=1, incomplete=False, seen=None):
    def handler(request):
        if seen is not None:
            seen.update(request.url.params)
        return httpx.Response(
            200, json={"total_count": total, "incomplete_results": incomplete, "items": [REPO]}
        )

    return handler


def test_search_returns_repos(api):
    data = api(search_answer()).get("/api/repos").json()
    assert data["repos"] == [
        {
            "id": 1,
            "name": "o/r",
            "url": "https://github.com/o/r",
            "description": None,
            "stars": 12,
            "topics": ["web"],
            "pushed_at": "2026-05-01T00:00:00Z",
        }
    ]
    assert (data["total"], data["has_next"], data["complete"]) == (1, False, True)


def test_search_sends_the_filters_to_github(api):
    seen = {}
    query = "q=web&min_stars=10&max_stars=500&min_beginner_issues=3&sort=stars&page=2"
    assert api(search_answer(seen=seen)).get(f"/api/repos?{query}").status_code == 200
    assert seen["q"] == (
        "web language:python archived:false stars:10..500 good-first-issues:>=3"
    )
    assert (seen["sort"], seen["page"]) == ("stars", "2")


def test_recent_activity_filter():
    query = build_query(active_days=30, now=datetime(2026, 6, 1, tzinfo=timezone.utc))
    assert query.endswith("pushed:>=2026-05-02")


@pytest.mark.parametrize(
    "typed, sent",
    [
        ("Web Scraping", "web scraping"),
        ("scikit-learn", "scikit-learn"),
        ("language:java", "language java"),
        ('-django "x" NOT y', "django x not y"),
        ("--- ()", ""),
    ],
)
def test_typed_text_cannot_change_the_filters(typed, sent):
    assert clean_text(typed) == sent


def test_paging_and_incomplete_results(api):
    client = api(search_answer(total=5000, incomplete=True))
    first = client.get("/api/repos").json()
    assert first["has_next"] is True
    assert first["complete"] is False
    assert client.get("/api/repos?page=50").json()["has_next"] is False


@pytest.mark.parametrize(
    "query, status",
    [("page=51", 422), ("sort=random", 422), ("min_stars=-1", 422),
     ("min_stars=9&max_stars=1", 400)],
)
def test_bad_filters_are_refused(api, query, status):
    assert api(no_requests).get(f"/api/repos?{query}").status_code == status


def test_issue_filters(api):
    def item(number, title, label):
        return {
            "number": number, "title": title, "html_url": "https://github.com/o/r/issues/1",
            "labels": [{"name": label}], "assignees": [], "comments": 0,
            "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z",
        }

    items = [
        item(1, "Fix docs", "good first issue"),
        item(2, "Add test", "good first issue"),
        item(3, "Docs crash", "bug"),
    ]
    client = api(lambda request: httpx.Response(200, json=items))

    def numbers(query):
        issues = client.get(f"/api/repos/o/r/issues?{query}").json()["issues"]
        return [issue["number"] for issue in issues]

    assert numbers("") == [1, 2]  # beginner labels only, unless told otherwise
    assert numbers("beginner=false") == [1, 2, 3]
    assert numbers("beginner=false&q=DOCS") == [1, 3]


def test_health_address(api, monkeypatch):
    monkeypatch.setattr(app_module, "get_health", lambda client, repo: {"repo": repo})
    assert api(no_requests).get("/api/repos/o/r/health").json() == {"repo": "o/r"}


@pytest.mark.parametrize(
    "answer, status, text",
    [
        (httpx.Response(404), 404, "not found"),
        (httpx.Response(429, headers={"retry-after": "60"}), 503, "60 seconds"),
        (httpx.Response(500), 502, "HTTP 500"),
    ],
)
def test_github_problems_become_clear_errors(api, answer, status, text):
    response = api(lambda request: answer).get("/api/repos/o/r/issues")
    assert response.status_code == status
    assert text in response.json()["detail"]


def test_bad_repo_name(api):
    response = api(no_requests).get("/api/repos/o/bad name/issues")
    assert response.status_code == 400
    assert "owner/name" in response.json()["detail"]


@pytest.mark.parametrize(
    "path, kind", [("/", "text/html"), ("/style.css", "text/css"), ("/app.js", "javascript")]
)
def test_web_page_files_are_served(api, path, kind):
    response = api(no_requests).get(path)
    assert response.status_code == 200
    assert kind in response.headers["content-type"]
