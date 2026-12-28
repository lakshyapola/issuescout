import pytest

import settings


@pytest.fixture(autouse=True)
def no_real_token(monkeypatch):
    """Keep the real .env, token and database out of every test."""
    monkeypatch.setattr(settings, "load_dotenv", lambda path: None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
