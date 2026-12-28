# IssueScout

IssueScout helps beginners find Python open-source projects on GitHub that are likely to welcome them. You can:

- search Python projects by words, stars, recent updates and number of good first issues
- see a project's open issues, with a filter for beginner labels
- check a health score that shows the numbers behind it

It has a web page for phone and laptop, a web API and two small command-line programs.

## Setup

You need Git and Python. IssueScout was built and tested with Python 3.14 on Windows.

1. Clone this repository and open a terminal in its folder.

2. Create a virtual environment and install the packages.

   Windows (PowerShell):

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements.txt
   ```

   macOS or Linux:

   ```
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   ```

3. Copy `.env.example` to a new file named `.env`. Create a [GitHub token](https://github.com/settings/personal-access-tokens) that can only read public repositories, and paste it after `GITHUB_TOKEN=`.

   Git ignores `.env`. Never commit it or share your token. IssueScout runs without a token, but GitHub then allows only 60 requests an hour instead of 5,000, which is about one health score.

## Use it

On macOS or Linux, write `.venv/bin/python` instead of `.venv\Scripts\python`.

Start the web page, then open http://127.0.0.1:8000:

```
.venv\Scripts\python -m uvicorn app:app
```

Or use the command line:

```
.venv\Scripts\python github_client.py pytest-dev/pytest --beginner
.venv\Scripts\python health.py pytest-dev/pytest
```

### Web API

Open http://127.0.0.1:8000/docs to see every option and try each address.

| Address | Returns |
|---|---|
| `/api/repos` | Python projects that match your filters |
| `/api/repos/{owner}/{name}/issues` | Open issues, beginner labels only unless you add `?beginner=false` |
| `/api/repos/{owner}/{name}/health` | The health score and its raw numbers |

## Run the tests

```
.venv\Scripts\python -m pytest
```

The tests use made-up GitHub responses, so they need no token or internet connection.

## Design

```
web page (static/)  ->  web API (app.py)  ->  repo_search.py    ->  github_client.py  ->  GitHub
                                              health.py
```

| File | Job |
|---|---|
| `github_client.py` | Sends requests to GitHub, handles errors and rate limits, and lists issues |
| `health.py` | Works out the health score |
| `repo_search.py` | Turns the search filters into a GitHub search |
| `app.py` | The web API, built with FastAPI. It also serves the web page |
| `static/` | The page, in plain HTML, CSS and JavaScript |
| `tests/` | The tests |

All GitHub requests go through one function in `github_client.py`, so errors and rate limits are handled the same way everywhere. The token stays on the server and is never sent to the web page.

### How the health score works

The score is the average of three parts, each from 0 to 100.

| Part | What is measured | Scores 100 | Scores 0 |
|---|---|---|---|
| Maintainer replies | Median wait for a maintainer's first comment on outsiders' issues. Unanswered issues count as endless waits | 1 day or less | 14 days or more |
| Newcomers' pull requests | Share of closed pull requests that were merged, from people with nothing merged there before | All merged | None merged |
| Recent activity | Commits in the last 90 days | 30 or more | None |

The first two parts use a sample: up to 20 issues and 30 pull requests, opened between 14 days and a year ago. Bots are left out. If either sample has fewer than 5 items, IssueScout says there is too little data and gives no overall score.

## Limits

- **The score is a rough guide.** The cut-offs above are judgement calls, and the samples are small.
- **Some replies are missed.** Maintainers can hide their role on GitHub, and closing an issue without a comment does not count as a reply.
- **Some merges are missed.** A few projects merge work without GitHub's merge button, which makes their newcomer score too low.
- **Commits by bots count as activity.**
- **Very big projects are only partly checked.** The issue list covers the newest 1,000 open issues and pull requests, and says when it stopped early.
- **Search counts only the label "good first issue".** The issue list knows more beginner labels, such as "easy" and "beginner friendly".
- **GitHub shows at most 1,000 results per search**, even when it reports more.
- **Health scores are slow.** One can take 20 seconds or more and about 55 GitHub requests. Scores are not stored yet.

If GitHub's rate limit is reached, IssueScout stops and tells you when to try again. It never fills gaps with guesses.

## AI assistance

This project was built with the help of an AI assistant, Claude Code by Anthropic. It wrote most of the code, the tests and this README, following the author's plan and instructions.
