import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import RecordingActions
from vegapunk.app import create_app
from vegapunk.config import Settings
from vegapunk.db import connect, migrate, prepare_data_dir


@pytest.fixture(autouse=True)
def _no_real_container_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    """`create_app` without `make_actions` gets `RecordingActions`, so starting an app in a
    test never asks the real Docker for Vegapunk's own id. A test that passes
    `make_actions` keeps its own."""
    monkeypatch.setattr("vegapunk.app.ContainerActions", RecordingActions)


_client_init = TestClient.__init__


def _client_with_app_header(self, *args, **kwargs) -> None:
    _client_init(self, *args, **kwargs)
    self.headers.setdefault("X-Requested-With", "vegapunk")


@pytest.fixture(autouse=True)
def _app_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test client sends the app header, as the frontend does on every write. A test
    of its absence sends `NO_APP_HEADER` with the request."""
    monkeypatch.setattr(TestClient, "__init__", _client_with_app_header)


# The header the frontend sends on every write, and request headers that drop it from a
# test client that sends it by default.
APP_HEADER = {"X-Requested-With": "vegapunk"}
NO_APP_HEADER = {"X-Requested-With": ""}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", static_dir=None, secure_cookies=False)


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


@pytest.fixture
def conn(settings: Settings, client: TestClient) -> Iterator[sqlite3.Connection]:
    c = connect(settings.db_path)
    migrate(c)
    yield c
    c.close()


CREDENTIALS = {"username": "admin", "password": "correct horse"}


@pytest.fixture
def signed_in(client: TestClient) -> TestClient:
    assert client.post("/api/setup/admin", json=CREDENTIALS).status_code == 201
    return client


@pytest.fixture
def admin_client(signed_in: TestClient) -> TestClient:
    signed_in.cookies.clear()
    return signed_in


@pytest.fixture
def db_path(settings: Settings) -> Path:
    """A created, migrated database, with no app running against it."""
    prepare_data_dir(settings)
    c = connect(settings.db_path)
    migrate(c)
    c.close()
    return settings.db_path
