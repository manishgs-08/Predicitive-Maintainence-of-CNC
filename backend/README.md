# CNC Predictive Maintenance Digital Twin — FastAPI Backend

FastAPI REST and WebSocket backend exposing the AI-driven CNC digital twin simulation (`simulation/`), XGBoost failure prediction (`src/prediction.py`), TreeSHAP explainability (`src/explainability.py`), autonomous closed-loop control (`src/control_system.py`), Argon2id session authentication, backend-enforced RBAC, persistent SQLite maintenance/notification/audit workflows, and role-scoped real-time WebSockets.

> **Prototype & Safety Notice:** This backend is a **local software simulation prototype**. It controls simulated CNC digital twins using a single Uvicorn worker and SQLite persistence, and is **not** a certified industrial safety controller. Never connect it to physical CNC hardware.

---

## 1. Backend Architecture

```text
backend/
├── __init__.py
├── main.py                    # FastAPI app factory, lifespan persistence restore, CORS & WebSockets
├── schemas.py                 # Pydantic v2 request/response models and NaN/NumPy-safe serialization
├── dependencies.py            # Shared app.state dependencies and response/summary builders
├── websocket_manager.py       # Role-aware, bounded-queue async WebSocket broadcaster
├── auth/
│   ├── security.py            # Argon2id hashing, opaque token digests, rate limiter, WS tickets
│   ├── authentication.py      # AuthService, session TTL validation, Bearer/WS auth dependencies
│   └── permissions.py         # Backend RBAC matrix & anti-bypass authorization policies
├── database/
│   ├── connection.py          # Thread-safe SQLite WAL connection & transaction manager
│   ├── models.py              # Schema DDL & status/transition/severity enums
│   ├── repositories.py        # Users, sessions, machines, assignments, maintenance, notifications, audit
│   └── initialization.py      # Schema setup & explicit dev demo-user CLI bootstrap
├── services/
│   ├── user_service.py        # Safe user creation/updates (no privilege escalation)
│   ├── assignment_service.py  # Worker/technician machine ownership validation
│   ├── maintenance_service.py # Maintenance lifecycle, incident deduplication & technician-only recovery
│   ├── notification_service.py# Persistent recipient-scoped notifications & acknowledgments
│   ├── event_service.py       # Synchronized SQLite + notification + WebSocket incident dispatcher
│   └── audit_service.py       # Immutable-intent security & operational audit records
└── routers/
    ├── auth.py                # /api/v1/auth/{login,logout,me,ws-ticket}
    ├── users.py               # /api/v1/users (Manager only, WORKER provisioning)
    ├── assignments.py         # /api/v1/assignments
    ├── maintenance.py         # /api/v1/maintenance/requests & inspection/recovery workflow
    ├── notifications.py       # /api/v1/notifications read/acknowledge endpoints
    ├── system.py              # /health, /api/v1/system/{status,summary,scenarios,audit}
    ├── machines.py            # /api/v1/machines CRUD, lifecycle, telemetry, prediction, SHAP, history
    └── predictions.py         # Stateless /api/v1/predict manual inference + SHAP endpoint
```

### Runtime Design
- **Single Shared `MachineManager`:** Initialized once in FastAPI `lifespan` on `app.state.machine_manager`; startup restores registered machines and preserves any unresolved `emergency_lockout=true` state without auto-restarting running loops.
- **Non-Blocking ML Warmup:** Background warmup loads XGBoost artifacts and `shap.TreeExplainer` via `_SHAP_EXECUTOR` without blocking API startup.
- **Bounded Thread Pools:** Fast XGBoost inference runs on `_PREDICTION_EXECUTOR` (8 workers); slower SHAP computations run asynchronously on `_SHAP_EXECUTOR` (4 workers) so SHAP never delays control or blocks peer machines.
- **Clean Shutdown:** Lifespan teardown cancels background warmup, closes active WebSocket clients (`code=1001`), stops the WebSocket broadcaster, calls `await manager.shutdown()`, and closes SQLite cleanly.

---

## 2. Installation & Startup

Use the existing project virtual environment:

```bash
./venv/bin/pip install -r requirements.txt
./venv/bin/python -m backend.database.initialization --demo-users
```

Start the backend using a **single worker** (required because active simulation loops run in-process):

```bash
./venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Interactive documentation is available at:
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

For complete frontend integration details (authentication, RBAC matrix, full REST payloads, WebSocket ticket handshake, and event envelopes), see [`../FRONTEND_INTEGRATION_GUIDE.md`](../FRONTEND_INTEGRATION_GUIDE.md).

---

## 3. Core Lifecycle & Safety Rules

- **States:** `IDLE`, `RUNNING`, `SLOWED`, `STOPPED`, `MAINTENANCE`.
- **AI Control Thresholds:**
  - `< 20%`: `NORMAL` — continue normal operation (`100%`).
  - `20% to < 50%`: `WARNING` — maintenance warning and alert generated (`100%`).
  - `50% to < 80%`: `CRITICAL` — transition `RUNNING -> SLOWED` (`50%`) after `critical_confirm_ticks` (default `2`) consecutive readings.
  - `>= 80%`: `EMERGENCY` — immediate `EMERGENCY_STOP` (`STOPPED`, `emergency_lockout=true`).
- **Recovery & RBAC Rules:**
  - All REST and WebSocket routes require authentication (`Authorization: Bearer <token>` for REST; `POST /api/v1/auth/ws-ticket` single-use 30s ticket, Bearer header, or legacy `?token=` for WebSockets — avoid `?token=` in browser URLs due to URL/access-log exposure).
  - Locked-out machines reject `/start` with HTTP `409 Conflict` and reject `DELETE` or scenario changes with `409`.
  - Recovery approval (`/api/v1/machines/{id}/recover` or `/api/v1/maintenance/requests/{id}/recover`) is enforced exclusively for an **assigned `TECHNICIAN`** with at least one logged inspection record. Managers receive `403 Forbidden`.
  - Recovery returns the machine to `IDLE` and **never** automatically restarts it.
  - Acknowledging notifications never clears `emergency_lockout`.

---

## 4. Testing Commands

Run the complete backend, authentication/RBAC, maintenance persistence, notification/sync, ML/SHAP, simulation, and WebSocket test suite:

```bash
./venv/bin/python -m unittest discover -s tests -v
```
