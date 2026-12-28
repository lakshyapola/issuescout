"""Score how welcoming a repo looks, using only what GitHub reports.

    python health.py pallets/flask

Three parts, each 0 to 100, averaged into one score:
  replies    how long maintainers take to first reply to outsiders' issues
  newcomers  share of newcomers' closed pull requests that were merged
  activity   commits in the last 90 days
If any part has too little data, there is no overall score.
"""

import argparse
import math
import statistics
import sys
from datetime import datetime, timedelta, timezone

import httpx

from github_client import GitHubError, check_repo_name, github_get, make_client

MAINTAINER_ROLES = {"OWNER", "MEMBER", "COLLABORATOR"}

ISSUE_SAMPLE = 20  # each may cost one request
PULL_SAMPLE = 30  # each different author may cost one request
MIN_SAMPLE = 5  # fewer than this is "too little data"

OLDEST_DAYS = 365
# Newer items are skipped: they have not had a fair chance of an answer yet.
SETTLE_DAYS = 14

# Some bots use normal accounts, but they reply almost at once. Replies this
# quick are treated as automatic and skipped.
AUTOMATIC_REPLY = timedelta(minutes=5)

FAST_REPLY_DAYS = 1  # this fast or faster scores 100
SLOW_REPLY_DAYS = 14  # this slow or slower scores 0
ACTIVITY_DAYS = 90
BUSY_COMMITS = 30  # this many commits in ACTIVITY_DAYS scores 100


def parse_time(text):
    return datetime.fromisoformat(text)


def is_bot(user):
    if not user:  # deleted account
        return False
    return user["type"] == "Bot" or user["login"].lower().endswith(("[bot]", "-bot"))


def is_outsider(item):
    return item["author_association"] not in MAINTAINER_ROLES and not is_bot(item["user"])


def search_items(client, repo, kind, now):
    """Up to 100 issues or pull requests from the sample period, newest first."""
    start = (now - timedelta(days=OLDEST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    end = (now - timedelta(days=SETTLE_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    params = {
        "q": f"repo:{repo} {kind} created:{start}..{end}",
        "sort": "created",
        "order": "desc",
        "per_page": 100,
    }
    data = github_get(client, "/search/issues", params).json()
    if data["incomplete_results"]:
        raise GitHubError("GitHub's search timed out. Please try again.")
    return data["items"]


def first_reply_days(client, repo, issue):
    """Days until a maintainer's first comment.

    Infinity means no maintainer replied. None means we could not tell.
    """
    if issue["comments"] == 0:
        return math.inf
    url = f"/repos/{repo}/issues/{issue['number']}/comments"
    response = github_get(client, url, {"per_page": 100})
    for comment in response.json():  # oldest first
        if comment["author_association"] in MAINTAINER_ROLES and not is_bot(comment["user"]):
            wait = parse_time(comment["created_at"]) - parse_time(issue["created_at"])
            if wait >= AUTOMATIC_REPLY:
                return wait.total_seconds() / 86400
    return None if "next" in response.links else math.inf


def measure_replies(client, repo, now):
    issues = [i for i in search_items(client, repo, "is:issue", now) if is_outsider(i)]
    waits = [first_reply_days(client, repo, issue) for issue in issues[:ISSUE_SAMPLE]]
    waits = [wait for wait in waits if wait is not None]
    result = {
        "score": None,
        "issues_checked": len(waits),
        "issues_replied": sum(wait != math.inf for wait in waits),
        "median_reply_days": None,
    }
    if len(waits) >= MIN_SAMPLE:
        # Unanswered issues count as endless waits, so ignoring people can't
        # improve the score.
        median = statistics.median(waits)
        if median == math.inf:
            result["score"] = 0
        else:
            result["median_reply_days"] = round(median, 2)
            speed = (SLOW_REPLY_DAYS - median) / (SLOW_REPLY_DAYS - FAST_REPLY_DAYS)
            result["score"] = round(100 * min(max(speed, 0), 1))
    return result


def fetch_merge_history(client, repo, login):
    """Return (merge times of this author's pull requests, whether we saw them all)."""
    params = {
        "creator": login,
        "state": "all",
        "sort": "created",
        "direction": "asc",
        "per_page": 100,
    }
    response = github_get(client, f"/repos/{repo}/issues", params)
    merged = [
        parse_time(item["pull_request"]["merged_at"])
        for item in response.json()
        if item.get("pull_request", {}).get("merged_at")
    ]
    return merged, "next" not in response.links


def measure_newcomers(client, repo, now):
    """A newcomer had no merged pull request here when they opened this one.

    GitHub's own "first-time contributor" tag can't be used on its own: it
    disappears once the pull request is merged.
    """
    pulls = [p for p in search_items(client, repo, "is:pr is:closed", now) if is_outsider(p)]
    histories = {}
    checked = merged = 0
    for pull in pulls[:PULL_SAMPLE]:
        was_merged = bool(pull["pull_request"].get("merged_at"))
        # Anyone else has nothing merged here, so there is no history to look up.
        if was_merged or pull["author_association"] == "CONTRIBUTOR":
            if not pull["user"]:
                continue  # deleted account, so we can't look up its history
            login = pull["user"]["login"]
            if login not in histories:
                histories[login] = fetch_merge_history(client, repo, login)
            merge_times, saw_all = histories[login]
            opened = parse_time(pull["created_at"])
            if any(time < opened for time in merge_times):
                continue  # not a newcomer
            if not saw_all:
                continue  # can't tell
        checked += 1
        merged += was_merged

    enough = checked >= MIN_SAMPLE
    return {
        "score": round(100 * merged / checked) if enough else None,
        "pulls_checked": checked,
        "pulls_merged": merged,
    }


def fetch_commits(client, repo, params):
    try:
        return github_get(client, f"/repos/{repo}/commits", {"per_page": 1, **params})
    except GitHubError as error:
        if error.status == 409:  # GitHub's answer for an empty repository
            return None
        raise


def measure_activity(client, repo, now):
    since = (now - timedelta(days=ACTIVITY_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    response = fetch_commits(client, repo, {"since": since})
    commits = response.json() if response else []
    count = len(commits)
    if response and "last" in response.links:
        # One commit per page, so the last page number is the commit count.
        count = int(httpx.URL(response.links["last"]["url"]).params["page"])
    if response and not commits:
        commits = fetch_commits(client, repo, {}).json()
    return {
        "score": round(100 * min(count / BUSY_COMMITS, 1)),
        "commits_last_90_days": count,
        "last_commit_at": commits[0]["commit"]["committer"]["date"] if commits else None,
    }


def get_health(client, repo, now=None):
    check_repo_name(repo)
    now = now or datetime.now(timezone.utc)
    details = github_get(client, f"/repos/{repo}").json()
    repo = details["full_name"]  # the current name, if the repo was renamed
    parts = {
        "replies": measure_replies(client, repo, now),
        "newcomers": measure_newcomers(client, repo, now),
        "activity": measure_activity(client, repo, now),
    }
    scores = [part["score"] for part in parts.values()]
    return {
        "repo": repo,
        "archived": details["archived"],
        "score": None if None in scores else round(statistics.mean(scores)),
        **parts,
        "checked_at": now.isoformat(),
    }


def describe(health):
    """The report as lines of text, raw numbers included."""

    def score_text(part):
        return "too little data" if part["score"] is None else f"{part['score']}/100"

    replies, newcomers, activity = (health[k] for k in ("replies", "newcomers", "activity"))
    lines = [f"{health['repo']}: {score_text(health)}"]
    if health["archived"]:
        lines.append("  This repo is archived, so it no longer accepts contributions.")

    lines.append(f"  Maintainer replies: {score_text(replies)}")
    lines.append(
        f"    {replies['issues_replied']} of {replies['issues_checked']} "
        "sampled issues got a maintainer reply"
    )
    if replies["median_reply_days"] is not None:
        lines.append(f"    median wait: {replies['median_reply_days']} days")
    elif replies["score"] is not None:
        lines.append("    no median wait: at least half got no reply")

    lines.append(f"  Newcomers' pull requests: {score_text(newcomers)}")
    lines.append(
        f"    {newcomers['pulls_merged']} of {newcomers['pulls_checked']} "
        "sampled closed pull requests were merged"
    )
    lines.append(f"  Recent activity: {score_text(activity)}")
    lines.append(f"    {activity['commits_last_90_days']} commits in the last 90 days")
    lines.append(f"    last commit: {activity['last_commit_at'] or 'none'}")
    return lines


def main():
    parser = argparse.ArgumentParser(description="Score how welcoming a repo looks.")
    parser.add_argument("repo", help="owner/name, for example pallets/flask")
    args = parser.parse_args()
    try:
        with make_client() as client:
            print("\n".join(describe(get_health(client, args.repo))))
    except (GitHubError, ValueError) as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
