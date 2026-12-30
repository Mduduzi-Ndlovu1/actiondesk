import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from actiondesk.config import Settings  # noqa: E402
from actiondesk.db import Database  # noqa: E402
from actiondesk.editors import HouseEditor  # noqa: E402
from actiondesk.engine import Engine  # noqa: E402
from actiondesk.tools import ToolRegistry  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=str(tmp_path / "desk.db"), engine="house", demo_mode=True)


@pytest.fixture
def db(settings):
    database = Database(settings.db_path)
    database.init()
    database.seed()
    yield database
    database.close()


@pytest.fixture
def registry(db):
    return ToolRegistry(db)


@pytest.fixture
def engine(db, settings, registry):
    return Engine(db, settings, HouseEditor(), registry=registry)


@pytest.fixture
def client(settings):
    from fastapi.testclient import TestClient

    from actiondesk.app import create_app

    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client
