import pytest

import github_client


@pytest.fixture(autouse=True)
def no_real_token(monkeypatch):
    """Keep the real .env and token out of every test."""
    monkeypatch.setattr(github_client, "load_dotenv", lambda path: None)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
