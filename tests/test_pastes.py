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


def test_create_view_raw_flow(client):
    created = create(client, "print('hello')", "My snippet", "7d")
    assert created["id"]
    assert created["url"].endswith(f"/p/{created['id']}")
    assert created["raw_url"].endswith(f"/p/{created['id']}/raw")
    assert created["expires_at"] is not None

    view = client.get(f"/p/{created['id']}")
    assert view.status_code == 200
    assert "My snippet" in view.text
    # Content is HTML-escaped in the page (quotes become &#x27;), so check
    # the escaped form — this also proves pastes cannot inject HTML.
    assert "print(&#x27;hello&#x27;)" in view.text
    assert "1 views" in view.text

    raw = client.get(f"/p/{created['id']}/raw")
    assert raw.status_code == 200
    assert raw.text == "print('hello')"
    assert "text/plain" in raw.headers["content-type"]


def test_never_expiry_has_null_expires_at(client):
    created = create(client, "keep me", expires_in="never")
    assert created["expires_at"] is None


def test_default_expiry_is_1d(client):
    resp = client.post("/pastes", json={"content": "x"})
    assert resp.status_code == 201
    expires = datetime.fromisoformat(resp.json()["expires_at"])
    delta = expires - datetime.now(timezone.utc)
    # Should expire roughly 24h from now (allow a few seconds of slack).
    assert timedelta(hours=23, minutes=59) < delta < timedelta(hours=24, minutes=1)


# --- View counter ---------------------------------------------------------


