# Pastebin Service

Create a text paste, get a short shareable link, and let the paste expire on its own — no account, no storage that lives forever.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) ![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) ![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688) ![Tests: 12 passing](https://img.shields.io/badge/tests-12%20passing-brightgreen)

```text
$ curl -X POST localhost:8000/pastes -H 'Content-Type: application/json' \
    -d '{"content": "print(\"hello\")", "title": "Hello snippet", "expires_in": "1d"}'
{"id":"T-iUkpTS","url":"http://localhost:8000/p/T-iUkpTS",
 "raw_url":"http://localhost:8000/p/T-iUkpTS/raw",
 "expires_at":"2026-12-04T04:19:55.527257+00:00"}

$ curl localhost:8000/p/T-iUkpTS/raw
print("hello")

$ curl -o /dev/null -w "%{http_code}\n" localhost:8000/p/old12345
410
```

## What it is

Sharing a snippet of text (a log, a config, a code sample) usually means pasting it into a chat where it gets buried, or into a file nobody can find. A pastebin gives the text a short URL and a raw-text URL, counts how many times it was viewed, and — the part most toy pastebins skip — deletes it automatically after its expiry so stale content does not linger. That makes it safe to share something time-sensitive (a one-day debug log, an interview note) without remembering to clean up.

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Then open `http://127.0.0.1:8000` in a browser. The database file `app/pastes.db` is created automatically on first start.

## API

| Method | Endpoint | Description |
| ------ | -------- | ----------- |
| POST | `/pastes` | Create a paste. Body: `{content, title?, expires_in?}`. `expires_in` is `1h` / `1d` / `7d` / `never` (default `1d`). Returns `{id, url, raw_url, expires_at}`. |
| GET | `/` | HTML form to create a paste + list of recent pastes. |
| POST | `/pastes/form` | Same as `POST /pastes`, from the HTML form — redirects (303) to the new paste. |
| GET | `/p/{id}` | HTML page: title, content in `<pre>`, view count, expiry. Increments the view counter. |
| GET | `/p/{id}/raw` | Plain-text content. Does **not** increment the view counter. |

Error behaviour: empty content → **422**; bad `expires_in` → **422**; unknown id → **404**; expired paste → **410 Gone**.

## How expiry works

- Every paste stores an `expires_at` timestamp (`NULL` for `never`).
- Viewing an expired paste returns **410 Gone** — the row still exists at that moment, so the server can tell "this existed and expired" apart from "this never existed" (404).
- Expired rows are swept (deleted) at startup and whenever the home page or a paste is created, so they disappear from listings and never accumulate. Views deliberately do **not** sweep first — sweeping on view would turn every expired paste into a 404 and the 410 would be unreachable.

Paste content is HTML-escaped when rendered, so a paste can never inject markup into the view page. Paste ids are 8 random URL-safe characters.

## Example session

Real output from a live run on 3 Dec 2026:

```bash
$ curl -s -X POST localhost:8000/pastes -H 'Content-Type: application/json' \
    -d '{"content": "print(\"hello\")", "title": "Hello snippet", "expires_in": "1d"}'
{"id":"T-iUkpTS","url":"http://localhost:8000/p/T-iUkpTS",
 "raw_url":"http://localhost:8000/p/T-iUkpTS/raw",
 "expires_at":"2026-12-04T04:19:55.527257+00:00"}

$ curl -s localhost:8000/p/T-iUkpTS/raw
print("hello")

$ curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/p/nope1234
404

$ curl -s -X POST localhost:8000/pastes -H 'Content-Type: application/json' \
    -d '{"content": ""}' -o /dev/null -w "%{http_code}\n"
422

# An expired paste (row inserted directly into the DB with an expiry in the past):
$ curl -s -o /dev/null -w "%{http_code}\n" localhost:8000/p/old12345
410
```

## Tech stack

| Layer | Technology | Why |
| ----- | ---------- | --- |
| HTTP | FastAPI 0.165.0 + Uvicorn | JSON API plus small server-rendered HTML pages |
| Storage | SQLite via stdlib `sqlite3` | No ORM, plain SQL |
| Tests | pytest 9.2.0 + FastAPI TestClient | Tests run against a throwaway database, never the real one |

## Project structure

```text
pastebin-service/
├── app/
│   ├── __init__.py
│   └── main.py          # API, HTML pages, expiry + sweep logic
├── tests/
│   └── test_pastes.py   # 12 tests: create/view/raw, view counter, expiry, errors, XSS escaping, ID entropy
├── requirements.txt
└── .gitignore           # *.db, __pycache__, .venv
```

## Testing

```bash
pytest tests/ -v
```

12 tests, all passing (verified 14 Dec 2026, FastAPI 0.165.0, pytest 9.2.0): the create → view → raw flow; the default 1-day expiry and `never` expiry; the view counter incrementing on HTML views only (raw views do not count); an expired paste returning 410 (created by inserting a past-expiry row directly into the test DB); expired pastes being swept out of the home listing; unknown ids returning 404; and empty content / bad expiry values returning 422; a script-tag paste title rendering escaped on the home page; and paste IDs carrying 128 bits of entropy (22 url-safe characters).

## Limits

- No accounts or authentication — anyone with a paste's link can read it.
- Paste ids are random and unguessable, but a link shared publicly is public.
- Expiry is checked on view and swept on create/home/startup; there is no background sweeper process.
- Runs locally only — it is not deployed anywhere.

## Contributing

A personal project by Vinod Guruswamy. Issues and suggestions are welcome.

## License

MIT — see [LICENSE](LICENSE).
