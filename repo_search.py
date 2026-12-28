"""Find Python repos on GitHub that may suit beginners."""

import re
from datetime import datetime, timedelta, timezone

from github_client import github_get

RESULTS_PER_PAGE = 20
MAX_RESULTS = 1000  # GitHub never returns more than this for one search


def clean_text(text):
    """Keep plain search words only.

    GitHub's search has its own commands, such as "language:java" or "NOT".
    Removing them stops typed text from undoing our filters.
    """
    words = re.sub(r"[^\w\s.-]", " ", text.lower()).split()
    return " ".join(word.lstrip("-.") for word in words if word.strip("-."))


def build_query(text="", min_stars=0, max_stars=None, active_days=None, min_beginner_issues=1,
                now=None):
    parts = [clean_text(text), "language:python", "archived:false"]
    parts.append(f"stars:{min_stars}..{'*' if max_stars is None else max_stars}")
    if min_beginner_issues:
        # GitHub counts only open issues labelled exactly "good first issue" here.
        parts.append(f"good-first-issues:>={min_beginner_issues}")
    if active_days:
        since = (now or datetime.now(timezone.utc)) - timedelta(days=active_days)
        parts.append(f"pushed:>={since:%Y-%m-%d}")
    return " ".join(part for part in parts if part)


def search_repos(client, sort="best-match", page=1, **filters):
    params = {
        "q": build_query(**filters),
        "per_page": RESULTS_PER_PAGE,
        "page": page,
    }
    if sort != "best-match":  # best match is what GitHub does when sort is left out
        params["sort"] = sort
        params["order"] = "desc"
    data = github_get(client, "/search/repositories", params).json()
    reachable = min(data["total_count"], MAX_RESULTS)
    return {
        "total": data["total_count"],
        "page": page,
        "has_next": page * RESULTS_PER_PAGE < reachable,
        "complete": not data["incomplete_results"],
        "repos": [
            {
                "id": item["id"],
                "name": item["full_name"],
                "url": item["html_url"],
                "description": item["description"],
                "stars": item["stargazers_count"],
                "topics": item.get("topics", []),
                "pushed_at": item["pushed_at"],
            }
            for item in data["items"]
        ],
    }
