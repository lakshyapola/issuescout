# Contributing to IssueScout

Thank you for helping. First contributions are welcome, and small ones count: fixing a typo, making an error message clearer or adding a missing test.

## Report a problem or suggest an idea

[Open an issue](https://github.com/lakshyapola/issuescout/issues). For a problem, say what you did, what you expected and what happened instead. If a health score looks wrong, include the project's name and the raw numbers shown.

Never paste your GitHub token or your `.env` file into an issue.

## Make a change

For anything bigger than a small fix, open an issue first so we can agree on the idea before you spend time on it.

1. Fork the repository on GitHub, then clone your fork.

2. Set it up by following [Run it without Docker](README.md#run-it-without-docker) in the README.

3. Create a branch:

   ```
   git switch -c short-name-for-your-change
   ```

4. Make your change, and add or update a test for it.

5. Start the database and run all the tests. On macOS or Linux, write `.venv/bin/python` instead of `.venv\Scripts\python`.

   ```
   docker compose up -d --wait db
   .venv\Scripts\python -m pytest
   ```

   If the database is not running, the database tests are skipped, so check that the last line does not say "skipped".

6. If you changed the web page, look at it at phone and laptop width.

7. Commit, push your branch and open a pull request. Say what you changed and why. If it solves an issue, write `Fixes #12` with the issue's number, so others can see it is being worked on.

GitHub runs the tests on every pull request.

## Project rules

- **Never invent data.** If GitHub did not give us something, say it is missing or could not be checked. Do not guess.
- **Show the numbers behind a score**, and say so when there is too little data.
- **Keep tokens private.** Never print, log or commit one.
- **Tests must not contact GitHub.** Use made-up responses, as the existing tests do.
- **Send GitHub requests through `github_client.py`**, so errors and rate limits are handled in one place.
- **Treat text from GitHub as untrusted.** On the page, add it with `textContent`, never as HTML.
- **Keep it simple.** Beginners should be able to read the code. Avoid new packages unless they are really needed.

If you used an AI tool, say so in the pull request, and make sure you understand and have tested what you submit.

## Licence

By contributing, you agree that your work is shared under the project's [MIT licence](LICENSE).
