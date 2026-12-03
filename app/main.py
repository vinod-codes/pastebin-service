"""
Pastebin service.

Create a text paste, get a short link, share it. Pastes can expire
(1h / 1d / 7d / never). Expired pastes are gone for good.

Stack: FastAPI + stdlib sqlite3 (no ORM — plain SQL, easy to explain).
Storage: a SQLite file (pastes.db) created next to this module.

Run:
    uvicorn app.main:app --reload
"""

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


