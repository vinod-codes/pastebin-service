"""
Pastebin service.

Create a text paste, get a short link, share it. Pastes can expire
(1h / 1d / 7d / never). Expired pastes are gone for good.

Stack: FastAPI + stdlib sqlite3 (no ORM — plain SQL, easy to explain).
Storage: a SQLite file (pastes.db) created next to this module.

Run:
    uvicorn app.main:app --reload
"""

import html
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

DB_PATH = Path(__file__).with_name("pastes.db")

# Expiry options: how long each choice lasts. None = never expires.
EXPIRIES = {
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "7d": timedelta(days=7),
    "never": None,
}


def init_db(path: Path = DB_PATH) -> None:
    """Create the pastes table if it does not exist yet."""
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pastes (
                id         TEXT PRIMARY KEY,   -- random url-safe id, 22 chars
                title      TEXT    NOT NULL DEFAULT '',
                content    TEXT    NOT NULL,
                created_at TEXT    NOT NULL,   -- ISO 8601 UTC
                expires_at TEXT,                -- NULL = never expires
                views      INTEGER NOT NULL DEFAULT 0
            )
            """
        )


@contextmanager
def get_conn():
    """Yield a connection with dict-like rows, always closed afterwards."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def sweep_expired(conn: sqlite3.Connection) -> None:
    """Delete rows whose expiry has passed. Called at startup and on the
    home page / paste creation, so expired pastes never linger in listings.
    (Views deliberately do NOT sweep first: /p/{id} must be able to answer
    410 Gone for a paste that has just expired instead of a plain 404.)"""
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM pastes WHERE expires_at IS NOT NULL AND expires_at <= ?",
                 (now,))
    conn.commit()


def new_id() -> str:
    """22 URL-safe characters from 16 random bytes (128 bits) — paste
    links are public-by-link, so IDs must not be guessable."""
    return secrets.token_urlsafe(16)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class PasteIn(BaseModel):
    """Payload for POST /pastes."""

    content: str = Field(..., min_length=1, max_length=100_000)
    title: str = ""
    expires_in: str = "1d"

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("content must not be blank")
        return v

    @field_validator("expires_in")
    @classmethod
    def valid_expiry(cls, v: str) -> str:
        if v not in EXPIRIES:
            raise ValueError("expires_in must be one of: 1h, 1d, 7d, never")
        return v


class PasteOut(BaseModel):
    id: str
    url: str
    raw_url: str
    expires_at: str | None


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="Pastebin Service")


@app.on_event("startup")
def _startup() -> None:
    init_db()
    with get_conn() as conn:
        sweep_expired(conn)


def base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def make_paste(conn, content: str, title: str, expires_in: str) -> dict:
    """Insert a paste row and return its public fields."""
    delta = EXPIRIES[expires_in]
    now = datetime.now(timezone.utc)
    expires_at = now + delta if delta else None
    # A random ID can (very rarely) collide with an existing one —
    # regenerate and retry instead of failing the request.
    for _ in range(5):
        paste_id = new_id()
        try:
            conn.execute(
                "INSERT INTO pastes (id, title, content, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (paste_id, title, content, now.isoformat(), iso(expires_at)),
            )
            conn.commit()
            break
        except sqlite3.IntegrityError:
            conn.rollback()
    else:
        raise HTTPException(status_code=500, detail="could not allocate paste id")
    return {"id": paste_id, "expires_at": iso(expires_at)}


def fetch_paste(paste_id: str) -> sqlite3.Row | None:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM pastes WHERE id = ?", (paste_id,)
        ).fetchone()


def paste_or_404(paste_id: str) -> sqlite3.Row:
    """A paste that is missing (or was swept as expired) is a 404 here.
    The 410 case only happens when a row still exists but is past expiry —
    that can only occur if the sweep has not run yet, so check explicitly."""
    row = fetch_paste(paste_id)
    if row is None:
        raise HTTPException(status_code=404, detail="paste not found")
    if row["expires_at"]:
        expires = datetime.fromisoformat(row["expires_at"])
        if expires <= datetime.now(timezone.utc):
            raise HTTPException(status_code=410, detail="paste has expired")
    return row


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


@app.post("/pastes", response_model=PasteOut, status_code=201)
def create_paste(payload: PasteIn, request: Request):
    """Create a paste. expires_in: 1h | 1d | 7d | never (default 1d)."""
    with get_conn() as conn:
        sweep_expired(conn)
        created = make_paste(conn, payload.content, payload.title,
                             payload.expires_in)
    base = base_url(request)
    return {
        "id": created["id"],
        "url": f"{base}/p/{created['id']}",
        "raw_url": f"{base}/p/{created['id']}/raw",
        "expires_at": created["expires_at"],
    }


# ---------------------------------------------------------------------------
# HTML pages
# ---------------------------------------------------------------------------

PAGE_CSS = """
body { font-family: system-ui, sans-serif; max-width: 720px; margin: 2rem auto;
       padding: 0 1rem; color: #222; }
pre { background: #f4f4f4; padding: 1rem; overflow-x: auto; white-space: pre-wrap;
      word-break: break-word; border-radius: 6px; }
textarea, input, select { width: 100%; padding: .5rem; margin: .25rem 0 1rem;
      box-sizing: border-box; font: inherit; }
button { padding: .6rem 1.2rem; font: inherit; cursor: pointer; }
.meta { color: #666; font-size: .9rem; }
a { color: #2563eb; }
"""


@app.get("/", response_class=HTMLResponse)
def home():
    """Form to create a paste + list of recent public pastes."""
    with get_conn() as conn:
        sweep_expired(conn)
        rows = conn.execute(
            "SELECT id, title, created_at, views FROM pastes"
            " ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    items = "".join(
        f'<li><a href="/p/{r["id"]}">{html.escape(r["title"] or r["id"])}</a>'
        f' <span class="meta">({r["views"]} views, {r["created_at"][:16]} UTC)</span></li>'
        for r in rows
    ) or "<li>No pastes yet — be the first.</li>"
    return f"""<!DOCTYPE html>
<html><head><title>Pastebin</title><style>{PAGE_CSS}</style></head>
<body>
<h1>Pastebin</h1>
<form action="/pastes/form" method="post">
  <label>Title (optional)<br><input name="title" maxlength="120"></label>
  <label>Content<br><textarea name="content" rows="10" required></textarea></label>
  <label>Expires in
    <select name="expires_in">
      <option value="1h">1 hour</option>
      <option value="1d" selected>1 day</option>
      <option value="7d">7 days</option>
      <option value="never">Never</option>
    </select></label>
  <button type="submit">Create paste</button>
</form>
<h2>Recent pastes</h2>
<ul>{items}</ul>
</body></html>"""


@app.post("/pastes/form")
def create_paste_form(
    content: str = Form(...),
    title: str = Form(""),
    expires_in: str = Form("1d"),
):
    """Same as POST /pastes, but from the HTML form — redirects to the paste."""
    if not content.strip():
        raise HTTPException(status_code=422, detail="content must not be blank")
    if expires_in not in EXPIRIES:
        raise HTTPException(status_code=422, detail="invalid expires_in")
    if len(content) > 100_000:
        raise HTTPException(status_code=422, detail="content too long")
    with get_conn() as conn:
        created = make_paste(conn, content, title, expires_in)
    return RedirectResponse(url=f"/p/{created['id']}", status_code=303)


@app.get("/p/{paste_id}", response_class=HTMLResponse)
def view_paste(paste_id: str):
    """HTML view. Increments the view counter — raw views do not count."""
    row = paste_or_404(paste_id)
    with get_conn() as conn:
        conn.execute("UPDATE pastes SET views = views + 1 WHERE id = ?",
                     (paste_id,))
        conn.commit()
        views = conn.execute(
            "SELECT views FROM pastes WHERE id = ?", (paste_id,)
        ).fetchone()["views"]
    # Escape user content so a paste can never inject HTML.
    import html as html_lib

    title = html_lib.escape(row["title"] or "Untitled paste")
    content = html_lib.escape(row["content"])
    expires = row["expires_at"] or "never"
    return f"""<!DOCTYPE html>
<html><head><title>{title} — Pastebin</title><style>{PAGE_CSS}</style></head>
<body>
<h1>{title}</h1>
<p class="meta">{views} views &middot; created {row["created_at"][:16]} UTC
&middot; expires {expires[:16] if expires != "never" else "never"}
&middot; <a href="/p/{paste_id}/raw">raw</a></p>
<pre>{content}</pre>
<p><a href="/">Create another paste</a></p>
</body></html>"""


@app.get("/p/{paste_id}/raw", response_class=PlainTextResponse)
def raw_paste(paste_id: str):
    """Plain-text content. Does NOT increment the view counter."""
    row = paste_or_404(paste_id)
    return PlainTextResponse(row["content"])
