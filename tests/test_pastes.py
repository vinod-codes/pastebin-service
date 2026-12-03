"""Tests for the Pastebin service.

Each test runs against a fresh, empty temporary database so tests never
touch the real pastes.db and never depend on each other's data.
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import DB_PATH, app, init_db


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Point the app at a throwaway DB file for every test."""
    test_db = tmp_path / "test_pastes.db"
    monkeypatch.setattr("app.main.DB_PATH", test_db)
    init_db(test_db)
    yield test_db


@pytest.fixture
def client():
    return TestClient(app)


def create(client, content="hello world", title="Test", expires_in="1d"):
    resp = client.post("/pastes", json={
        "content": content, "title": title, "expires_in": expires_in})
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- Create → view → raw --------------------------------------------------


