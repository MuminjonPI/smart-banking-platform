# Smart Banking Platform - Asset Management (Python)

A Python implementation of a Smart Banking / Smart Office asset management system that covers asset lifecycle, ownership, history, audit logs, analytics, and optional AI-like recommendations.

## What is implemented

- **Asset management**: add/list assets with name, type, category, serial number, description, image URL.
- **Categories**: create category entries (IT, Office, Security, etc.).
- **Lifecycle statuses**: `REGISTERED`, `ASSIGNED`, `IN_REPAIR`, `LOST`, `WRITTEN_OFF`.
- **Transition rules**: terminal statuses (`LOST`, `WRITTEN_OFF`) cannot be reassigned.
- **Assignment & responsibility**: assign assets to employee/department/branch owner records, one active owner at a time.
- **Return flow**: return asset and auto-update status back to `REGISTERED`.
- **History**: full assignment history per asset.
- **Audit**: separate audit log mechanism with actor/time/reason/details.
- **QR support**: QR-style SVG data URL generation endpoint with serial/status payload.
- **Analytics**: summary by status/category and outdated asset detection.
- **Bonus AI endpoint**: keyword-based category recommendation from description.

## Tech choices

- Python 3
- Built-in `http.server` for REST API (no third-party runtime dependency)
- SQLite (`sqlite3`) for persistence
- Pytest for tests

## Run

```bash
python -m app.main
```

API base URL: `http://127.0.0.1:8000`

## Main API endpoints

- `GET /health`
- `POST /categories`
- `POST /owners` (owner_type: EMPLOYEE / DEPARTMENT / BRANCH)
- `POST /assets`
- `GET /assets?status=...&q=...`
- `POST /assets/{id}/assign`
- `POST /assets/{id}/return`
- `POST /assets/{id}/status`
- `GET /assets/{id}/history`
- `GET /assets/{id}/qr`
- `GET /audit`
- `GET /analytics`
- `POST /ai/recommend-category`

## Test

```bash
pytest -q
```
