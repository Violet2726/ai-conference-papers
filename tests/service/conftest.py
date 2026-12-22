import pytest
from fastapi.testclient import TestClient
from scripts.test_support import LocalOpenAIModel

from scisvc.app import create_app
from tests.service.support import configure


@pytest.fixture
def local(tmp_path):
    model = LocalOpenAIModel()
    try:
        settings, tokens = configure(tmp_path / "service", model)
        with TestClient(create_app(settings)) as client:
            yield client, *tokens, model
    finally:
        model.close()
