-- Each table's primary key is what makes duplicates impossible.

CREATE TABLE IF NOT EXISTS repos (
    id bigint PRIMARY KEY,  -- GitHub's own number, which survives renames
    name text NOT NULL,
    url text NOT NULL,
    description text,
    stars integer NOT NULL,
    topics text[] NOT NULL,
    pushed_at timestamptz NOT NULL,
    issues_complete boolean NOT NULL,  -- false if the repo was too big to check fully
    refreshed_at timestamptz NOT NULL
);

-- Open issues with a beginner label.
CREATE TABLE IF NOT EXISTS issues (
    repo_id bigint NOT NULL REFERENCES repos (id) ON DELETE CASCADE,
    number integer NOT NULL,
    title text NOT NULL,
    url text NOT NULL,
    labels text[] NOT NULL,
    comments integer NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    PRIMARY KEY (repo_id, number)
);

CREATE TABLE IF NOT EXISTS health_scores (
    repo_name text PRIMARY KEY,  -- lowercase owner/name
    score integer,  -- empty when there is too little data
    details jsonb NOT NULL,
    checked_at timestamptz NOT NULL
);

-- Issues saved from the web page. Their status is always checked live.
CREATE TABLE IF NOT EXISTS saved_issues (
    repo_name text NOT NULL,  -- lowercase owner/name
    number integer NOT NULL,
    repo text NOT NULL,  -- owner/name as GitHub writes it
    title text NOT NULL,
    url text NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (repo_name, number)
);
