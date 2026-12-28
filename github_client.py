"""Talk to the GitHub API. Run it directly to list a repo's open issues:

    python github_client.py pallets/flask --beginner
"""

import argparse
import re
import sys
from datetime import datetime, timezone

import httpx

from settings import get_setting

API_URL = "https://api.github.com"
PER_PAGE = 100  # the most GitHub allows
MAX_PAGES = 10  # stops one huge repo from using up the rate limit

# A label counts as "beginner" if it contains one of these as whole words.
BEGINNER_PHRASES = (
    "good first issue",
    "good first bug",
    "first timers only",
    "first timer",
    "beginner",
    "beginners",
    "newcomer",
    "newcomers",
    "starter",
    "easy",
    "low hanging fruit",
)


class GitHubError(Exception):
    """GitHub could not give us the data. The message is safe to show users."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status  # GitHub's HTTP status code, if it answered


class RepoNotFoundError(GitHubError):
    pass


class RateLimitError(GitHubError):
    pass


class InvalidRepoNameError(ValueError):
    pass


def make_client(transport=None):
    """Create the HTTP client. Tests pass a fake transport to avoid the network."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "IssueScout",
    }
    token = get_setting("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(
        base_url=API_URL,
        headers=headers,
        timeout=15,
        follow_redirects=True,  # renamed repos redirect to their new address
        transport=transport,
    )


def github_get(client, url, params=None):
    return send(client, "GET", url, params=params)


def github_post(client, url, data):
    return send(client, "POST", url, json=data)


def send(client, method, url, **options):
    """Make one request and turn failures into clear errors."""
    try:
        response = client.request(method, url, **options)
    except httpx.RequestError as error:
        raise GitHubError("Could not reach GitHub. Check your connection.") from error

    if response.is_success:
        return response
    if is_rate_limited(response):
        raise RateLimitError(rate_limit_message(response))
    if response.status_code == 401:
        raise GitHubError("GitHub rejected the token. Check GITHUB_TOKEN in .env.")
    if response.status_code == 404:
        raise RepoNotFoundError("Repository not found, or it is private.")
    raise GitHubError(
        f"GitHub returned an error (HTTP {response.status_code}).", response.status_code
    )


def is_rate_limited(response):
    if response.status_code == 429:
        return True
    return response.status_code == 403 and (
        response.headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in response.headers
        or "rate limit" in response.text.lower()
    )


def rate_limit_message(response):
    message = "GitHub rate limit reached."
    retry_after = response.headers.get("retry-after", "")
    reset = response.headers.get("x-ratelimit-reset", "")
    if retry_after.isdigit():
        message += f" Try again in {retry_after} seconds."
    elif response.headers.get("x-ratelimit-remaining") == "0" and reset.isdigit():
        reset_time = datetime.fromtimestamp(int(reset), timezone.utc)
        message += f" Try again after {reset_time:%Y-%m-%d %H:%M} UTC."
    else:
        message += " Wait at least a minute before trying again."
    if "authorization" not in response.request.headers:
        message += " Adding GITHUB_TOKEN to .env gives you a higher limit."
    return message


def check_repo_name(repo):
    """Accept only 'owner/name', so odd input can't reach other API addresses."""
    valid = re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo)
    if not valid or repo.split("/")[1] in (".", ".."):
        raise InvalidRepoNameError("Write the repository as owner/name, like pallets/flask.")


def is_beginner_label(name):
    # "Good-First-Issue" and "difficulty: easy" become plain lowercase words.
    words = " ".join(re.findall(r"[a-z0-9]+", name.lower()))
    return any(f" {phrase} " in f" {words} " for phrase in BEGINNER_PHRASES)


def fetch_open_issues(client, repo, beginner_only=False):
    """Return {"issues": [...], "complete": bool}, newest issues first.

    "complete" is False when the repo has more pages than MAX_PAGES,
    meaning older issues were not checked.
    """
    check_repo_name(repo)
    url = f"/repos/{repo}/issues"
    params = {"state": "open", "per_page": PER_PAGE}
    issues = []

    for _ in range(MAX_PAGES):
        response = github_get(client, url, params)
        for item in response.json():
            if "pull_request" in item:  # GitHub lists pull requests as issues too
                continue
            labels = [label["name"] for label in item["labels"]]
            if beginner_only and not any(is_beginner_label(name) for name in labels):
                continue
            issues.append(
                {
                    "number": item["number"],
                    "title": item["title"],
                    "url": item["html_url"],
                    "labels": labels,
                    "assigned": bool(item["assignees"]),
                    "comments": item["comments"],
                    "created_at": item["created_at"],
                    "updated_at": item["updated_at"],
                }
            )

        url = response.links.get("next", {}).get("url")
        params = None  # the "next" link already contains them
        if not url:
            return {"issues": issues, "complete": True}

    return {"issues": issues, "complete": False}


def fetch_issue(client, repo, number):
    """Get one issue's basic facts. Pull requests are refused."""
    check_repo_name(repo)
    item = github_get(client, f"/repos/{repo}/issues/{number}").json()
    if "pull_request" in item:
        raise GitHubError("That is a pull request, not an issue.", 400)
    return {
        # Read these from the answer: the repo may have been renamed.
        "repo": "/".join(item["repository_url"].split("/")[-2:]),
        "number": item["number"],
        "title": item["title"],
        "url": item["html_url"],
    }


def main():
    parser = argparse.ArgumentParser(description="List a repo's open issues.")
    parser.add_argument("repo", help="owner/name, for example pallets/flask")
    parser.add_argument("--beginner", action="store_true", help="beginner labels only")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # some consoles can't show emoji

    try:
        with make_client() as client:
            result = fetch_open_issues(client, args.repo, args.beginner)
    except (GitHubError, ValueError) as error:
        sys.exit(f"Error: {error}")

    for issue in result["issues"]:
        labels = ", ".join(issue["labels"]) or "no labels"
        print(f"#{issue['number']} {issue['title']} [{labels}]")
    print(f"\n{len(result['issues'])} matching open issues found.")
    if not result["complete"]:
        print(f"Only the newest {MAX_PAGES * PER_PAGE} issues and pull requests were checked.")


if __name__ == "__main__":
    main()
