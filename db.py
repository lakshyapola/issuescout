"""Store projects, beginner issues and health scores in PostgreSQL."""

from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from repo_search import RESULTS_PER_PAGE, clean_text
from settings import get_setting

HEALTH_HOURS = 36  # a stored score older than this is worked out again
REPO_DAYS = 7  # projects not refreshed for this long are hidden from results
SETUP_LOCK = 48151623  # any fixed number; stops two programs creating tables at once


class DatabaseNotSetUpError(Exception):
    pass


def is_set_up():
    return bool(get_setting("DATABASE_URL"))


@contextmanager
def connect():
    url = get_setting("DATABASE_URL")
    if not url:
        raise DatabaseNotSetUpError("This needs the database. Add DATABASE_URL to .env.")
    # autocommit: nothing stays locked while we wait for GitHub. Saves that
    # belong together use conn.transaction().
    with psycopg.connect(url, autocommit=True, connect_timeout=5, row_factory=dict_row) as conn:
        create_tables(conn)
        yield conn


def create_tables(conn):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", [SETUP_LOCK])
        conn.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))


def save_repo(conn, repo, issues, complete):
    """Save a project and its beginner issues, replacing what was stored before."""
    with conn.transaction():
        conn.execute(
            """
            INSERT INTO repos VALUES (%(id)s, %(name)s, %(url)s, %(description)s, %(stars)s,
                                      %(topics)s, %(pushed_at)s, %(complete)s, now())
            ON CONFLICT (id) DO UPDATE SET
                name = excluded.name, url = excluded.url, description = excluded.description,
                stars = excluded.stars, topics = excluded.topics, pushed_at = excluded.pushed_at,
                issues_complete = excluded.issues_complete, refreshed_at = excluded.refreshed_at
            """,
            {**repo, "complete": complete},
        )
        # Issues that were closed or lost their beginner label should not stay.
        conn.execute(
            "DELETE FROM issues WHERE repo_id = %s AND number <> ALL(%s::integer[])",
            [repo["id"], [issue["number"] for issue in issues]],
        )
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO issues VALUES (%(repo_id)s, %(number)s, %(title)s, %(url)s, %(labels)s,
                                           %(comments)s, %(created_at)s, %(updated_at)s)
                ON CONFLICT (repo_id, number) DO UPDATE SET
                    title = excluded.title, url = excluded.url, labels = excluded.labels,
                    comments = excluded.comments, updated_at = excluded.updated_at
                """,
                [{**issue, "repo_id": repo["id"]} for issue in issues],
            )


def save_health(conn, health):
    conn.execute(
        """
        INSERT INTO health_scores VALUES (%s, %s, %s, %s)
        ON CONFLICT (repo_name) DO UPDATE SET
            score = excluded.score, details = excluded.details, checked_at = excluded.checked_at
        """,
        [health["repo"].lower(), health["score"], Jsonb(health), health["checked_at"]],
    )


def load_health(conn, repo_name):
    """Return a stored health score, or None if there is no recent one."""
    row = conn.execute(
        """
        SELECT details FROM health_scores
        WHERE repo_name = %s AND checked_at > now() - make_interval(hours => %s)
        """,
        [repo_name.lower(), HEALTH_HOURS],
    ).fetchone()
    return row["details"] if row else None


def save_issue(conn, issue):
    """Save an issue. Saving it again only updates its title and address."""
    conn.execute(
        """
        INSERT INTO saved_issues (repo_name, number, repo, title, url)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (repo_name, number) DO UPDATE SET
            repo = excluded.repo, title = excluded.title, url = excluded.url
        """,
        [issue["repo"].lower(), issue["number"], issue["repo"], issue["title"], issue["url"]],
    )


def remove_saved_issue(conn, repo, number):
    conn.execute(
        "DELETE FROM saved_issues WHERE repo_name = %s AND number = %s", [repo.lower(), number]
    )


def list_saved_issues(conn):
    return conn.execute(
        "SELECT repo, number, title, url, saved_at FROM saved_issues ORDER BY saved_at DESC"
    ).fetchall()


def recently_refreshed(conn, hours):
    rows = conn.execute(
        "SELECT id FROM repos WHERE refreshed_at > now() - make_interval(hours => %s)", [hours]
    )
    return {row["id"] for row in rows}


SORT_COLUMNS = {
    "best-match": "health.score",
    "stars": "repos.stars",
    "updated": "repos.pushed_at",
}


def search_stored_repos(conn, min_score, text="", min_stars=0, max_stars=None, active_days=None,
                        min_beginner_issues=1, sort="best-match", page=1):
    """Search stored projects that have a health score of at least min_score."""
    rows = conn.execute(
        f"""
        SELECT repos.id, name, url, description, stars, topics, pushed_at, health.score,
               count(*) OVER () AS total
        FROM repos
        JOIN health_scores AS health ON health.repo_name = lower(repos.name)
        WHERE health.score >= %(min_score)s
          AND refreshed_at > now() - make_interval(days => %(repo_days)s)
          AND stars >= %(min_stars)s
          AND (%(max_stars)s::bigint IS NULL OR stars <= %(max_stars)s)
          AND (%(active_days)s::integer IS NULL
               OR pushed_at > now() - make_interval(days => %(active_days)s))
          AND (SELECT count(*) FROM issues WHERE repo_id = repos.id) >= %(min_beginner_issues)s
          AND NOT EXISTS (  -- every search word must appear somewhere
              SELECT 1 FROM unnest(%(words)s::text[]) AS word
              WHERE strpos(lower(concat_ws(' ', name, description,
                                           array_to_string(topics, ' '))), word) = 0)
        ORDER BY {SORT_COLUMNS[sort]} DESC, repos.id
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {
            "min_score": min_score,
            "repo_days": REPO_DAYS,
            "min_stars": min_stars,
            "max_stars": max_stars,
            "active_days": active_days,
            "min_beginner_issues": min_beginner_issues,
            "words": clean_text(text).split(),
            "limit": RESULTS_PER_PAGE,
            "offset": (page - 1) * RESULTS_PER_PAGE,
        },
    ).fetchall()
    total = rows[0].pop("total") if rows else 0
    for row in rows[1:]:
        del row["total"]
    return {
        "total": total,
        "page": page,
        "has_next": page * RESULTS_PER_PAGE < total,
        "complete": True,
        "repos": rows,
    }
