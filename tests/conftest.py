from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from ember.app import create_app
from ember.core import connect
from ember.demo import provision


@pytest.fixture(scope="session")
def template(tmp_path_factory):
    root = tmp_path_factory.mktemp("template")
    create_app(root)
    provision(root, password="Test-pass-1234")
    return root


@pytest.fixture
def root(template, tmp_path):
    with closing(connect(template)) as source, closing(connect(tmp_path)) as target:
        source.backup(target)
    return tmp_path


@pytest.fixture
def client(root):
    with TestClient(create_app(root)) as test_client:
        yield test_client


@pytest.fixture
def headers(client):
    credentials = {}

    def for_user(name):
        if name not in credentials:
            res = client.post("/api/login", json={"username": name, "password": "Test-pass-1234"})
            assert res.status_code == 200, res.text
            credentials[name] = {"Authorization": "Bearer " + res.json()["token"]}
        return credentials[name].copy()

    return for_user
