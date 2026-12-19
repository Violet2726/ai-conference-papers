import hashlib

import pytest

from scisvc.config import Settings
from scisvc.database import Database

TOKEN_ONE = "client-token-one-not-a-provider-key"
TOKEN_TWO = "client-token-two-not-a-provider-key"


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "private")


@pytest.fixture
def clients(settings):
    database = Database(settings.database_path)
    database.initialize()
    database.create_client(
        "researcher-one", "Researcher One", hashlib.sha256(TOKEN_ONE.encode()).hexdigest()
    )
    database.create_client(
        "researcher-two", "Researcher Two", hashlib.sha256(TOKEN_TWO.encode()).hexdigest()
    )
    return database
