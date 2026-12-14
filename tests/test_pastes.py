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


def test_view_count_increments_on_html_view_only(client):
    created = create(client, "count me")
    pid = created["id"]

    client.get(f"/p/{pid}")  # 1 view
    client.get(f"/p/{pid}")  # 2 views
    client.get(f"/p/{pid}/raw")  # raw does NOT count
    client.get(f"/p/{pid}/raw")

    view = client.get(f"/p/{pid}")  # 3rd HTML view
    assert "3 views" in view.text


# --- Expiry -----------------------------------------------------------------


def test_expired_paste_returns_410(client, fresh_db):
    """Insert a paste whose expiry is already in the past, straight into
    the DB (the API itself never lets you create one)."""
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(fresh_db) as conn:
        conn.execute(
            "INSERT INTO pastes (id, title, content, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?)",
            ("old12345", "Old", "stale content", now, past),
        )
        conn.commit()

    assert client.get("/p/old12345").status_code == 410
    assert client.get("/p/old12345/raw").status_code == 410


def test_sweep_removes_expired_from_home_listing(client, fresh_db):
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(fresh_db) as conn:
        conn.execute(
            "INSERT INTO pastes (id, title, content, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?)",
            ("old12345", "Old paste", "stale", now, past),
        )
        conn.commit()
    home = client.get("/")
    assert "Old paste" not in home.text  # swept when the home page loaded


# --- Errors -----------------------------------------------------------------


def test_unknown_id_returns_404(client):
    assert client.get("/p/doesnotexist").status_code == 404
    assert client.get("/p/doesnotexist/raw").status_code == 404


def test_empty_content_rejected(client):
    assert client.post("/pastes", json={"content": ""}).status_code == 422
    assert client.post("/pastes", json={"content": "   "}).status_code == 422


def test_bad_expiry_rejected(client):
    assert client.post("/pastes", json={
        "content": "x", "expires_in": "1y"}).status_code == 422


# --- Home page --------------------------------------------------------------


def test_home_page_lists_pastes(client):
    created = create(client, "listed", "Listed paste")
    home = client.get("/")
    assert home.status_code == 200
    assert "Listed paste" in home.text
    assert f"/p/{created['id']}" in home.text
    assert "<form" in home.text


# --- Security regressions ---------------------------------------------------


def test_home_page_escapes_paste_titles(client):
    """A paste title with HTML must show escaped on the home page —
    never as a live tag (stored XSS)."""
    payload = "<script>alert(1)</script>"
    create(client, "harmless body", payload)
    home = client.get("/")
    assert home.status_code == 200
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in home.text
    assert payload not in home.text


def test_paste_ids_have_128_bit_entropy(client):
    """token_urlsafe(16) → 22 url-safe chars (~128 bits)."""
    created = create(client, "id check")
    assert len(created["id"]) == 22
    assert all(c.isalnum() or c in "-_" for c in created["id"])
