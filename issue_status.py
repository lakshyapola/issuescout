"""Check whether issues are closed, assigned, or already have an open fix."""

from github_client import (
    GitHubError,
    RateLimitError,
    check_repo_name,
    github_post,
    rate_limit_message,
)

BATCH = 50  # issues per request

# "Closed by" means a pull request that will close the issue when merged: one
# that says "fixes #12", or that was linked by hand. A mention is not enough.
# The repository is needed to ignore pull requests inside people's own copies.
FIELDS = """
    title state repository { id }
    assignees(first: 1) { totalCount }
    closedByPullRequestsReferences(first: 10) { nodes { url state repository { id } } }
"""


def fetch_issue_status(client, issues):
    """Look up (repo, number) pairs. Returns a dict with those pairs as keys.

    Issues that could not be checked are missing from the answer. Without a
    token that is all of them, because this part of GitHub's API needs one.
    """
    if "authorization" not in client.headers:
        return {}
    status = {}
    for start in range(0, len(issues), BATCH):
        status.update(fetch_batch(client, issues[start : start + BATCH]))
    return status


def fetch_batch(client, issues):
    parts = []
    for position, (repo, number) in enumerate(issues):
        check_repo_name(repo)  # also keeps odd text out of the query
        owner, name = repo.split("/")
        parts.append(
            f'i{position}: repository(owner: "{owner}", name: "{name}") '
            f"{{ issue(number: {int(number)}) {{ {FIELDS} }} }}"
        )
    response = github_post(client, "/graphql", {"query": f"{{ {' '.join(parts)} }}"})
    answer = response.json()

    # This API reports problems inside a normal answer.
    problems = {error.get("type") for error in answer.get("errors", [])}
    if problems & {"RATE_LIMITED", "RATE_LIMIT"}:
        raise RateLimitError(rate_limit_message(response))
    if problems - {"NOT_FOUND"} or "data" not in answer:
        raise GitHubError("GitHub could not check the status of these issues.")

    status = {}
    for position, key in enumerate(issues):
        found = (answer.get("data") or {}).get(f"i{position}")
        issue = found and found["issue"]
        if not issue:  # deleted, moved or made private
            continue
        fixes = [
            pull["url"]
            for pull in issue["closedByPullRequestsReferences"]["nodes"]
            if pull and pull["state"] == "OPEN" and pull["repository"] == issue["repository"]
        ]
        status[key] = {
            "title": issue["title"],
            "open": issue["state"] == "OPEN",
            "assigned": issue["assignees"]["totalCount"] > 0,
            "fix_url": fixes[0] if fixes else None,
        }
    return status
