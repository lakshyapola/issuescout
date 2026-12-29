"""Update the stored projects from GitHub.

    python refresh.py            refresh once
    python refresh.py --daily    keep running, and refresh each project daily

It is safe to run twice: projects refreshed in the last 23 hours are skipped,
and saving a project again updates it instead of adding a copy.
"""

import argparse
import sys
import time

import psycopg

import db
from github_client import GitHubError, RateLimitError, fetch_open_issues, make_client
from health import get_health
from repo_search import search_repos
from settings import get_setting

DEFAULT_LIMIT = 40  # about 55 GitHub requests each, well under 5,000 an hour
SKIP_HOURS = 23

# With --daily we look every hour for projects that are due, using the times in
# the database. One long sleep would be simpler, but it stops counting while a
# laptop is asleep, so refreshes would come days late.
CHECK_EVERY = 60 * 60

# Active, mid-sized projects with several beginner issues. The most famous
# repos are left out because many are huge or are lists of links, not software.
FILTERS = {
    "min_stars": 100,
    "max_stars": 20000,
    "active_days": 30,
    "min_beginner_issues": 5,
    "sort": "stars",
}


def find_projects(client, limit):
    found = {}  # keyed by id, because results can shift between pages
    page = 1
    while len(found) < limit:
        result = search_repos(client, page=page, **FILTERS)
        found.update((repo["id"], repo) for repo in result["repos"])
        if not result["has_next"]:
            break
        page += 1
    return list(found.values())[:limit]


def refresh(conn, client, limit=DEFAULT_LIMIT):
    """Refresh projects one by one. Returns True if none were missed."""
    missed = 0
    try:
        projects = find_projects(client, limit)
        done = db.recently_refreshed(conn, SKIP_HOURS)
        waiting = [repo for repo in projects if repo["id"] not in done]
        print(f"{len(projects)} projects found, {len(waiting)} need a refresh.", flush=True)
        for repo in waiting:
            try:
                issues = fetch_open_issues(client, repo["name"], beginner_only=True)
                health = get_health(client, repo["name"])
            except RateLimitError:
                raise
            except GitHubError as error:
                print(f"Skipped {repo['name']}: {error}", flush=True)
                missed += 1
                continue
            with conn.transaction():
                db.save_repo(conn, repo, issues["issues"], issues["complete"])
                db.save_health(conn, health)
            print(f"Saved {repo['name']}", flush=True)
    except GitHubError as error:
        print(f"Stopped early: {error}", flush=True)
        return False
    return missed == 0


def refresh_once(limit):
    if not get_setting("GITHUB_TOKEN"):
        # 60 requests an hour is about one project, and would leave none for the page.
        print("The refresh needs GITHUB_TOKEN in .env. Nothing was changed.", flush=True)
        return False
    try:
        with db.connect() as conn, make_client() as client:
            return refresh(conn, client, limit)
    except psycopg.OperationalError:
        print("Could not reach the database. Is it running?", flush=True)
        return False


def main():
    parser = argparse.ArgumentParser(description="Update the stored projects from GitHub.")
    parser.add_argument("--daily", action="store_true", help="keep running and refresh daily")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="number of projects")
    args = parser.parse_args()
    try:
        finished = refresh_once(args.limit)
        while args.daily:
            time.sleep(CHECK_EVERY)
            finished = refresh_once(args.limit)
    except db.DatabaseNotSetUpError as error:
        sys.exit(f"Error: {error}")
    except KeyboardInterrupt:
        sys.exit("Stopped.")
    sys.exit(0 if finished else 1)


if __name__ == "__main__":
    main()
