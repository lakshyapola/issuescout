import httpx


def fetch_issues(repo):
    url = f"https://api.github.com/repos/{repo}/issues"
    response = httpx.get(url)
    response.raise_for_status()
    return response.json()


for issue in fetch_issues("pallets/flask"):
    print(issue["number"], issue["title"])