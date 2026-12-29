# IssueScout

[![Tests](https://github.com/lakshyapola/issuescout/actions/workflows/tests.yml/badge.svg)](https://github.com/lakshyapola/issuescout/actions/workflows/tests.yml)

IssueScout helps beginners find Python open-source projects on GitHub that are likely to welcome them. You can:

- search Python projects by words, stars, recent updates and number of good first issues
- see a project's open issues, with a filter for beginner labels
- spot issues that are already assigned or have an open fix
- save issues to come back to
- check a health score that shows the numbers behind it
- filter by health score among projects that a daily refresh has already checked

It has a web page for phone and laptop, a web API and two small command-line programs.

## Quick start

You need Git and [Docker](https://docs.docker.com/get-started/get-docker/).

1. Get the code:

   ```
   git clone https://github.com/lakshyapola/issuescout.git
   cd issuescout
   ```

2. Recommended: copy `.env.example` to a new file named `.env`. Create a [GitHub token](https://github.com/settings/personal-access-tokens) that can only read public repositories, and paste it after `GITHUB_TOKEN=`.

   Git and the Docker image both ignore `.env`. Never commit it or share your token.

3. Start everything:

   ```
   docker compose up
   ```

4. Open http://127.0.0.1:8010.

This starts the web page, the database and the daily refresh. The first refresh checks 40 projects and takes about 15 minutes, and the health score filter fills up as it goes.

Without a token, search still works, but GitHub allows only 60 requests an hour instead of 5,000. That is about one health score. The daily refresh and the open fix check are turned off.

Press Ctrl+C to stop. To run it in the background, use `docker compose up -d`, and stop it with `docker compose down`. Your saved issues are kept either way. After changing `.env`, run `docker compose up` again. After changing the code, add `--build`.

If port 8010 is taken, add a line such as `ISSUESCOUT_PORT=8020` to `.env`.

## Run it without Docker

This is handy when you are changing the code. IssueScout was built and tested with Python 3.14 on Windows.

1. Create a virtual environment and install the packages.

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

   In the commands below, macOS and Linux users should write `.venv/bin/python` instead of `.venv\Scripts\python`.

2. Create `.env` as described above, then start only the database:

   ```
   docker compose up -d --wait db
   ```

   To go without a database, delete the `DATABASE_URL` line from `.env`. Everything except saved issues and the health score filter still works.

3. Start the web page, then open http://127.0.0.1:8000:

   ```
   .venv\Scripts\python -m uvicorn app:app --reload
   ```

   If another program is using port 8000, add `--port 8020` and open that port instead.

You can also use the command line:

```
.venv\Scripts\python github_client.py pytest-dev/pytest --beginner
.venv\Scripts\python health.py pytest-dev/pytest
```

### Daily refresh

Docker Compose runs this for you. Without Docker, `refresh.py` updates the stored projects once, and `refresh.py --daily` repeats it every day for as long as you leave it running:

```
.venv\Scripts\python refresh.py --daily
```

It picks active Python projects with 100 to 20,000 stars and at least 5 good first issues, most stars first. The filters are at the top of `refresh.py`.

### Web API

Add `/docs` to the page's address, as in http://127.0.0.1:8010/docs, to see every option and try each address.

| Address | Returns |
|---|---|
| `/api/repos` | Python projects that match your filters. Adding `min_score` searches only stored projects |
| `/api/repos/{owner}/{name}/issues` | Open issues, beginner labels only unless you add `?beginner=false` |
| `/api/saved` | Saved issues. Add `?check_status=true` to ask GitHub for each one's current status |
| `/api/saved/{owner}/{name}/{number}` | Saves an issue (`PUT`) or removes it (`DELETE`) |
| `/api/repos/{owner}/{name}/health` | The health score and its raw numbers, stored for up to 36 hours |

## Run the tests

```
.venv\Scripts\python -m pytest
```

The tests use made-up GitHub responses, so they need no token or internet connection. The database tests need the database (`docker compose up -d --wait db`) and are skipped if it is not running. They use their own temporary area, so your stored projects are safe.

GitHub Actions runs all the tests, including the database ones, on every push and pull request.

## Design

```
web page (static/)  ->  web API (app.py)  ->  repo_search.py    ->  github_client.py  ->  GitHub
                                              health.py
                                 |
                                 v
                                db.py  ->  PostgreSQL  <-  refresh.py (daily)
```

| File | Job |
|---|---|
| `github_client.py` | Sends requests to GitHub, handles errors and rate limits, and lists issues |
| `health.py` | Works out the health score |
| `issue_status.py` | Checks whether issues are closed, assigned or have an open fix |
| `repo_search.py` | Turns the search filters into a GitHub search |
| `db.py`, `schema.sql` | Save and search projects, beginner issues and health scores in PostgreSQL |
| `refresh.py` | Updates the stored projects from GitHub |
| `Dockerfile`, `compose.yaml` | Run the page, the refresh and the database together |
| `settings.py` | Reads `.env` |
| `app.py` | The web API, built with FastAPI. It also serves the web page |
| `static/` | The page, in plain HTML, CSS and JavaScript |
| `tests/` | The tests |

All GitHub requests go through one function in `github_client.py`, so errors and rate limits are handled the same way everywhere. The token stays on the server and is never sent to the web page.

### How storage avoids duplicates

Every table has a primary key: GitHub's own id for a project, the project and issue number for an issue, the project name and issue number for a saved issue, and the project name for a health score. Saving something that already exists updates it, so running the refresh twice is safe. Issues that were closed or lost their beginner label are removed at the next refresh.

If the rate limit stops a refresh, the next run skips projects refreshed in the last 23 hours and carries on with the rest. With `--daily`, IssueScout looks every hour for projects that are due, so it also catches up after your computer has been asleep.

### How the health score works

The score is the average of three parts, each from 0 to 100.

| Part | What is measured | Scores 100 | Scores 0 |
|---|---|---|---|
| Maintainer replies | Median wait for a maintainer's first comment on outsiders' issues. Unanswered issues count as endless waits | 1 day or less | 14 days or more |
| Newcomers' pull requests | Share of closed pull requests that were merged, from people with nothing merged there before | All merged | None merged |
| Recent activity | Commits in the last 90 days | 30 or more | None |

The first two parts use a sample: up to 20 issues and 30 pull requests, opened between 14 days and a year ago. Bots are left out, and so are replies within 5 minutes, because some bots use normal accounts. If either sample has fewer than 5 items, IssueScout says there is too little data and gives no overall score.

## Limits

- **The score is a rough guide.** The cut-offs above are judgement calls, and the samples are small.
- **Some replies are missed.** A real reply within 5 minutes is taken for an automatic one. Maintainers can hide their role on GitHub, and closing an issue without a comment does not count as a reply.
- **Some merges are missed.** A few projects merge work without GitHub's merge button, which makes their newcomer score too low.
- **An open fix is found only if it is linked to the issue**, for example with "fixes #12" in the pull request. Someone may be working on an issue without either sign, so read its comments first. This check needs a token and covers the first 200 issues in a list.
- **Saved issues are shared.** There are no user accounts, so everyone who uses the same copy of IssueScout sees the same list. It is meant to run on your own computer.
- **Commits by bots count as activity.**
- **Very big projects are only partly checked.** The issue list covers the newest 1,000 open issues and pull requests, and says when it stopped early.
- **Search counts only the label "good first issue".** The issue list knows more beginner labels, such as "easy" and "beginner friendly".
- **GitHub shows at most 1,000 results per search**, even when it reports more.
- **Health scores are slow.** One can take 20 seconds or more and about 55 GitHub requests, unless a recent score is stored.
- **The health score filter covers only stored projects**, not all of GitHub. Projects that have not been refreshed for 7 days are hidden from it.

If GitHub's rate limit is reached, IssueScout stops and tells you when to try again. It never fills gaps with guesses.

## AI assistance

This project was built with the help of an AI assistant, Claude Code by Anthropic. It wrote most of the code, the tests and this README, following the author's plan and instructions.

## Contributing

Contributions are welcome, including first ones. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

IssueScout is shared under the [MIT licence](LICENSE).
