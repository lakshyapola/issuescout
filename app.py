"""The IssueScout web API.

    python -m uvicorn app:app --reload

Then open http://127.0.0.1:8000 for the page, or /docs to try the API.
"""

from pathlib import Path
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi import Path as PathValue
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import db
from github_client import (
    GitHubError,
    InvalidRepoNameError,
    RateLimitError,
    RepoNotFoundError,
    fetch_issue,
    fetch_open_issues,
    make_client,
)
from health import get_health
from issue_status import fetch_issue_status
from repo_search import MAX_RESULTS, RESULTS_PER_PAGE, search_repos

app = FastAPI(title="IssueScout")

MAX_STATUS_CHECKS = 200  # keeps huge lists quick
IssueNumber = Annotated[int, PathValue(ge=1, le=2**31 - 1)]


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
    elif error.status == 400:
        status = 400
    elif isinstance(error, RateLimitError):
        status = 503  # we are out of requests; the visitor did nothing wrong
    else:
        status = 502
    return JSONResponse({"detail": str(error)}, status_code=status)


@app.exception_handler(db.DatabaseNotSetUpError)
@app.exception_handler(psycopg.OperationalError)
def show_database_error(request: Request, error: Exception):
    if isinstance(error, db.DatabaseNotSetUpError):
        message = str(error)
    else:  # the original message can include connection details
        message = "Could not reach the database. Is it running?"
    return JSONResponse({"detail": message}, status_code=503)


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
    min_score: Annotated[
        int | None,
        Query(ge=0, le=100, description="Search only stored projects with this health score"),
    ] = None,
    sort: Literal["best-match", "stars", "updated"] = "best-match",
    page: Annotated[int, Query(ge=1, le=MAX_RESULTS // RESULTS_PER_PAGE)] = 1,
):
    """Search GitHub for Python repos that are not archived.

    With min_score, search the projects saved by the daily refresh instead.
    Best match then means highest score first.
    """
    if max_stars is not None and max_stars < min_stars:
        return JSONResponse(
            {"detail": "max_stars must be at least min_stars."}, status_code=400
        )
    filters = {
        "sort": sort,
        "page": page,
        "text": q,
        "min_stars": min_stars,
        "max_stars": max_stars,
        "active_days": active_days,
        "min_beginner_issues": min_beginner_issues,
    }
    if min_score is None:
        return search_repos(client, **filters)
    with db.connect() as conn:
        return db.search_stored_repos(conn, min_score, **filters)


@app.get("/api/repos/{owner}/{name}/issues")
def list_issues(
    client: GitHub,
    owner: str,
    name: str,
    beginner: Annotated[bool, Query(description="Beginner labels only")] = True,
    q: Annotated[str, Query(max_length=100, description="Text in the title")] = "",
):
    """List a repo's open issues, without pull requests.

    fix_checked is false when we could not look for an open fix.
    """
    repo = f"{owner}/{name}"
    result = fetch_open_issues(client, repo, beginner_only=beginner)
    wanted = q.strip().lower()
    issues = [issue for issue in result["issues"] if wanted in issue["title"].lower()]
    status = fetch_issue_status(
        client, [(repo, issue["number"]) for issue in issues[:MAX_STATUS_CHECKS]]
    )
    for issue in issues:
        found = status.get((repo, issue["number"]))
        issue["fix_checked"] = found is not None
        issue["fix_url"] = found["fix_url"] if found else None
    return {"issues": issues, "complete": result["complete"]}


@app.get("/api/repos/{owner}/{name}/health")
def repo_health(client: GitHub, owner: str, name: str):
    """Return the stored health score, or work it out if there is no recent one.

    Working it out can use about 55 GitHub requests.
    """
    repo = f"{owner}/{name}"
    if not db.is_set_up():
        return get_health(client, repo)
    with db.connect() as conn:
        stored = db.load_health(conn, repo)
    if stored:
        return stored
    health = get_health(client, repo)
    with db.connect() as conn:
        db.save_health(conn, health)
    return health


@app.get("/api/saved")
def list_saved(
    client: GitHub,
    check_status: Annotated[bool, Query(description="Ask GitHub for each status")] = False,
):
    """List saved issues, newest first. status is null if it was not checked."""
    with db.connect() as conn:
        issues = db.list_saved_issues(conn)
    status = {}
    if check_status:
        status = fetch_issue_status(client, [(i["repo"], i["number"]) for i in issues])
    for issue in issues:
        issue["status"] = status.get((issue["repo"], issue["number"]))
    return {"issues": issues}


@app.put("/api/saved/{owner}/{name}/{number}")
def save(client: GitHub, owner: str, name: str, number: IssueNumber):
    """Save an issue. Its details come from GitHub, not from the visitor."""
    issue = fetch_issue(client, f"{owner}/{name}", number)
    with db.connect() as conn:
        db.save_issue(conn, issue)
    return issue


@app.delete("/api/saved/{owner}/{name}/{number}", status_code=204)
def remove_saved(owner: str, name: str, number: IssueNumber):
    with db.connect() as conn:
        db.remove_saved_issue(conn, f"{owner}/{name}", number)
    return Response(status_code=204)


# This catches every other address, so it must come after the API ones.
app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
