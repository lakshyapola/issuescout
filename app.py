"""The IssueScout web API.

    python -m uvicorn app:app --reload

Then open http://127.0.0.1:8000 for the page, or /docs to try the API.
"""

from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from github_client import (
    GitHubError,
    InvalidRepoNameError,
    RateLimitError,
    RepoNotFoundError,
    fetch_open_issues,
    make_client,
)
from health import get_health
from repo_search import MAX_RESULTS, RESULTS_PER_PAGE, search_repos

app = FastAPI(title="IssueScout")


def github():
    with make_client() as client:
        yield client


GitHub = Annotated[object, Depends(github)]


@app.exception_handler(GitHubError)
@app.exception_handler(InvalidRepoNameError)
def show_error(request: Request, error: Exception):
    if isinstance(error, InvalidRepoNameError):
        status = 400
    elif isinstance(error, RepoNotFoundError):
        status = 404
    elif isinstance(error, RateLimitError):
        status = 503  # we are out of requests; the visitor did nothing wrong
    else:
        status = 502
    return JSONResponse({"detail": str(error)}, status_code=status)


@app.get("/api/repos")
def find_repos(
    client: GitHub,
    q: Annotated[str, Query(max_length=100, description="Words to look for")] = "",
    min_stars: Annotated[int, Query(ge=0)] = 0,
    max_stars: Annotated[int | None, Query(ge=0)] = None,
    active_days: Annotated[
        int | None, Query(ge=1, le=3650, description="Code pushed within this many days")
    ] = None,
    min_beginner_issues: Annotated[
        int, Query(ge=0, description='Open issues labelled "good first issue"')
    ] = 1,
    sort: Literal["best-match", "stars", "updated"] = "best-match",
    page: Annotated[int, Query(ge=1, le=MAX_RESULTS // RESULTS_PER_PAGE)] = 1,
):
    """Search GitHub for Python repos that are not archived."""
    if max_stars is not None and max_stars < min_stars:
        return JSONResponse(
            {"detail": "max_stars must be at least min_stars."}, status_code=400
        )
    return search_repos(
        client,
        sort=sort,
        page=page,
        text=q,
        min_stars=min_stars,
        max_stars=max_stars,
        active_days=active_days,
        min_beginner_issues=min_beginner_issues,
    )


@app.get("/api/repos/{owner}/{name}/issues")
def list_issues(
    client: GitHub,
    owner: str,
    name: str,
    beginner: Annotated[bool, Query(description="Beginner labels only")] = True,
    q: Annotated[str, Query(max_length=100, description="Text in the title")] = "",
):
    """List a repo's open issues, without pull requests."""
    result = fetch_open_issues(client, f"{owner}/{name}", beginner_only=beginner)
    wanted = q.strip().lower()
    issues = [issue for issue in result["issues"] if wanted in issue["title"].lower()]
    return {"issues": issues, "complete": result["complete"]}


@app.get("/api/repos/{owner}/{name}/health")
def repo_health(client: GitHub, owner: str, name: str):
    """Work out the health score. This can use about 50 GitHub requests."""
    return get_health(client, f"{owner}/{name}")


# This catches every other address, so it must come after the API ones.
app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
