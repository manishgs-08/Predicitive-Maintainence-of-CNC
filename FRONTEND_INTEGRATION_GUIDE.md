# PBL-5 Frontend Integration Guide

**Project:** AI-Driven Predictive Maintenance and Autonomous Control of CNC Machines Using Digital Twins
**Audience:** Frontend developer building a brand-new standalone `frontend/` application against the existing FastAPI backend.

> **Software Simulation Prototype Notice:** This platform models simulated CNC digital twins using calibrated AI4I 2020 sensor generation, XGBoost failure prediction, TreeSHAP explanations, and SQLite state persistence (`--workers 1`). It is **not** a certified physical CNC industrial safety controller. Never label or treat it as physical safety PLC hardware.

---

## 1. Backend Setup & Startup

### Runtime & Dependencies
- **Python version:** Verified on **Python 3.14.7** inside `./venv/`.
- **Install dependencies (inside `venv`):**
  ```bash
  ./venv/bin/pip install -r requirements.txt
  ```
- **SQLite database initialization & development demo users:**
  ```bash
  ./venv/bin/python -m backend.database.initialization --demo-users
  ```
  Wait: to supply deterministic local development passwords instead of random generated ones, set environment variables before running the bootstrap command (or before starting Uvicorn with `PBL5_BOOTSTRAP_DEMO=1`):
  ```bash
  export PBL5_BOOTSTRAP_DEMO=1
  export PBL5_DEMO_MANAGER_PASS="ManagerPass123!"
  export PBL5_DEMO_WORKER_PASS="WorkerPass123!"
  export PBL5_DEMO_TECH_PASS="TechPass123!"
  ```
  Demo usernames created by `backend/database/initialization.py`:
  - `manager1` (`MANAGER`)
  - `worker1`, `worker2` (`WORKER`)
  - `tech1`, `tech2` (`TECHNICIAN`)

### Environment Variables
| Variable | Default | Purpose |
|---|---|---|
| `PBL5_DB_PATH` | `data/runtime/cnc_platform.db` | Path to persistent SQLite database file (created automatically on startup). |
| `PBL5_BOOTSTRAP_DEMO` | `0` | Set to `1` in local development to auto-create the 5 demo accounts on startup if missing. |
| `PBL5_DEMO_MANAGER_PASS` | Random 16-char URL-safe token | Initial password used for `manager1` during demo bootstrap. |
| `PBL5_DEMO_WORKER_PASS` | Random 16-char URL-safe token | Initial password used for `worker1` / `worker2` during demo bootstrap. |
| `PBL5_DEMO_TECH_PASS` | Random 16-char URL-safe token | Initial password used for `tech1` / `tech2` during demo bootstrap. |
| `PBL5_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,http://localhost:4173,http://127.0.0.1:4173` | Comma-separated allowed CORS origins for browser frontends. |

### Starting the Backend
Active simulation tasks (`MachineManager`) live in process memory alongside SQLite persistence, so always run **exactly one worker**:
```bash
./venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

### Interactive API Documentation
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`
- **OpenAPI JSON:** `http://127.0.0.1:8000/openapi.json`

---

## 2. Authentication & Session Lifecycle

All `/api/v1/*` routes (except `/health` and `POST /api/v1/auth/login`) require a valid server-issued **Bearer token** (`Authorization: Bearer <access_token>`). Passwords are hashed with **Argon2id** (`argon2-cffi`); tokens are high-entropy opaque secrets stored as SHA-256 hashes in SQLite `sessions`.

### Login (`POST /api/v1/auth/login`)
- **Rate Limiting:** Sliding-window `LoginRateLimiter` (`8` failed attempts per `60s` window per IP + identifier -> returns `429 Too Many Requests`).
- **Session TTL:** `28800` seconds (8 hours) by default (`create_app(..., session_ttl_seconds=28800)`).
- **Disabled accounts:** Rejected with `403 Forbidden` both during login and on subsequent API calls.
- **Request:**
  ```json
  {
    "username": "manager1",
    "password": "ManagerPass123!"
  }
  ```
- **Response (`200 OK`):**
  ```json
  {
    "access_token": "opaque-urlsafe-session-token",
    "token_type": "bearer",
    "expires_at": "2026-12-17T18:00:00+00:00",
    "session_id": "uuid",
    "user": {
      "user_id": "uuid",
      "full_name": "Elena Vance (Plant Manager)",
      "username": "manager1",
      "email": "manager1@cnc-twin.local",
      "role": "MANAGER",
      "is_active": true,
      "created_at": "2026-12-17T10:00:00+00:00",
      "updated_at": "2026-12-17T10:00:00+00:00"
    }
  }
  ```
  *Never trust client-selected roles.* Redirect strictly using `user.role` returned from `/login` or `/api/v1/auth/me`.

### Current User (`GET /api/v1/auth/me`)
- Requires `Authorization: Bearer <token>`.
- Returns `UserResponse` (`200 OK`), or `401` if missing/revoked/expired, or `403` if deactivated.

### Logout (`POST /api/v1/auth/logout`)
- Requires `Authorization: Bearer <token>`.
- Revokes the active session in SQLite and returns `204 No Content`. Clear frontend auth/session caches on logout or `401`.

### WebSocket Handshake Ticket (`POST /api/v1/auth/ws-ticket`)
- Requires `Authorization: Bearer <token>`.
- Issues a short-lived (`30s`), **single-use** ticket so browsers do not need to put long-lived bearer session tokens into `ws://` URL query strings.
- **Response (`200 OK`):**
  ```json
  {
    "ticket": "single-use-urlsafe-ticket",
    "expires_in_seconds": 30
  }
  ```

### Standard Error Envelope
Custom exception handlers and validation errors return JSON `{"detail": "...", ...}`:
- `401 Unauthorized`: missing, invalid, revoked, or expired Bearer token / WS ticket.
- `403 Forbidden`: role lacks permission, user unassigned to machine, or disabled account.
- `404 Not Found`: unknown machine, user, assignment, maintenance request, or notification.
- `409 Conflict`: invalid machine/maintenance transition, active `emergency_lockout`, missing inspection record before recovery, or duplicate ID/username.
- `422 Unprocessable Content`: schema/validation error (e.g., invalid `machine_id`, `speed_factor`, or sensor range).
- `429 Too Many Requests`: machine capacity limit (`max_machines=25`) or login rate limit reached.
- `500` / `503`: internal error or manual ML predictor unavailable (`detail` contains safe message; no stack traces).

---

## 3. Complete REST API Reference

### 3.1 System & Observability (`/health`, `/api/v1/system`)

| Method | Path | Permitted Roles | Query / Body | Response (`200`) | Errors |
|---|---|---|---|---|---|
| `GET` | `/health` | Public (unauthenticated) | — | `HealthResponse` (`status`, `service`, `version`, `timestamp`, `registered_machines`, `active_simulation_tasks`, `prototype_notice`) | `500` |
| `GET` | `/api/v1/system/status` | `MANAGER` | — | `SystemStatusResponse` (`status`, `timestamp`, `total_machines`, `max_machines`, `active_simulation_tasks`, `websocket_clients`, `model_loaded`, `explainer_warmed`, `prototype_notice`) | `401, 403` |
| `GET` | `/api/v1/system/summary` | All authenticated (`WORKER` sees assigned subset) | — | `FleetSummaryResponse` (`total_registered_machines`, `running_machines`, `slowed_machines`, `stopped_machines`, `idle_machines`, `maintenance_machines`, `emergency_lockout_machines`, `maintenance_required_machines`, `active_simulation_tasks`, `counts_by_risk_level`, `latest_failure_probabilities`) | `401` |
| `GET` | `/api/v1/system/scenarios` | All authenticated | — | `ScenariosResponse` (`scenarios: [{name, description}]`, `machine_states`, `machine_types`) | `401` |
| `GET` | `/api/v1/system/audit` | `MANAGER` | `?machine_id=&operation=&limit=200` (`1..1000`) | `list[AuditRecordResponse]` | `401, 403` |

---

### 3.2 User Management (`/api/v1/users`) — Manager Only

| Method | Path | Permitted Roles | Payload / Params | Response | Errors |
|---|---|---|---|---|---|
| `GET` | `/api/v1/users` | `MANAGER` | `?role=WORKER\|MANAGER\|TECHNICIAN` | `list[UserResponse]` (`200`) | `401, 403` |
| `POST` | `/api/v1/users` | `MANAGER` (WORKER accounts only!) | `CreateUserRequest`: `{full_name, username, email?, password (>=4 chars), role="WORKER"}` | `UserResponse` (`201`) | `401, 403` (creating `MANAGER`/`TECHNICIAN` rejected!), `409`, `422` |
| `GET` | `/api/v1/users/{user_id}` | `MANAGER` | — | `UserResponse` (`200`) | `401, 403, 404` |
| `PATCH` | `/api/v1/users/{user_id}` | `MANAGER` (profile & active flag only) | `UpdateUserRequest`: `{full_name?, email?, is_active?}` | `UserResponse` (`200`) | `401, 403` (any `role` field or modifying a `MANAGER` rejected), `404, 409` |

---

### 3.3 Machine Assignments (`/api/v1/assignments`)

| Method | Path | Permitted Roles | Payload | Response | Errors |
|---|---|---|---|---|---|
| `GET` | `/api/v1/assignments` | All authenticated (Manager: all active; Worker/Tech: own active assignments) | — | `list[AssignmentResponse]` (`machine_id`, `worker_id`, `technician_id`, `worker_username`, `worker_name`, `technician_username`, `technician_name`, `assigned_by`, `assigned_at`, `updated_at`, `is_active`) | `401` |
| `POST` | `/api/v1/assignments` | `MANAGER` | `{machine_id, worker_id?, technician_id?}` | `AssignmentResponse` (`201`) | `401, 403, 404, 422` |
| `PATCH` | `/api/v1/assignments/{assignment_id}` | `MANAGER` | `{worker_id?, technician_id?}` | `AssignmentResponse` (`200`) | `401, 403, 404, 422` |
| `DELETE` | `/api/v1/assignments/{assignment_id}` | `MANAGER` | — | `204 No Content` | `401, 403, 404` |

---

### 3.4 Machine Management, Lifecycle & Telemetry (`/api/v1/machines`)

#### Registration & Listing
- **`POST /api/v1/machines`** (`MANAGER`, `201 Created`):
  - **Request (`MachineRegisterRequest`):**
    ```json
    {
      "machine_id": "CNC-001",
      "machine_name": "Mill Alpha",
      "machine_type": "M",
      "scenario": "normal",
      "tick_interval": 1.0,
      "seed": 42,
      "max_history": 500,
      "ai_enabled": true,
      "control_enabled": true,
      "shap_enabled": true,
      "critical_confirm_ticks": 2,
      "recovery_confirm_ticks": 3
    }
    ```
    Validation: `machine_id` matches `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`; `machine_type` in `L | M | H`; `tick_interval` `(0, 3600]`; `max_history` `[1, 5000]`; `critical_confirm_ticks` `[1, 20]`; `recovery_confirm_ticks` `[1, 20]`. Rejects with `409` if duplicate or unresolved lockout history exists for `machine_id`, and `429` if fleet capacity (`25`) is reached.
- **`GET /api/v1/machines`** (`MANAGER` / `TECHNICIAN`: all registered machines; `WORKER`: assigned machines only).
- **`GET /api/v1/machines/{machine_id}`** (`MANAGER` / `TECHNICIAN`: any; `WORKER`: assigned only -> `403` otherwise). Returns `MachineResponse`:
  ```json
  {
    "machine_id": "CNC-001",
    "machine_name": "Mill Alpha",
    "machine_type": "M",
    "scenario": "normal",
    "current_status": "IDLE",
    "task_running": false,
    "speed_factor": 1.0,
    "ai_slowed": false,
    "tick_count": 0,
    "timestamp": "2026-12-17T10:00:00+00:00",
    "latest_sensor_readings": {
      "Type": "M",
      "Air temperature [K]": 300.0,
      "Process temperature [K]": 300.0,
      "Rotational speed [rpm]": 0.0,
      "Torque [Nm]": 0.0,
      "Tool wear [min]": 0.0
    },
    "failure_probability": 0.0,
    "risk_level": "NORMAL",
    "ai_recommended_action": "IDLE",
    "executed_action": "IDLE",
    "maintenance_required": false,
    "emergency_lockout": false,
    "control_enabled": true,
    "shap_enabled": true,
    "shap_explanation_status": "unavailable",
    "prediction_freshness": "unavailable",
    "latest_prediction_tick": null,
    "latest_explanation_tick": null,
    "last_maintenance_notes": null,
    "last_error": null,
    "last_prediction_error": null,
    "last_explanation_error": null,
    "control_history_count": 0,
    "prototype_notice": "..."
  }
  ```
- **`DELETE /api/v1/machines/{machine_id}`** (`MANAGER`, `204 No Content`): Rejects with `409` while `emergency_lockout=true` or `current_status == "MAINTENANCE"`.

#### Control & Scenario Endpoints
| Method | Path | Permitted Roles | Body | Errors |
|---|---|---|---|---|
| `POST` | `/api/v1/machines/{id}/start` | `MANAGER` (all), `WORKER` / `TECHNICIAN` (assigned only) | Optional `{session_id?, max_ticks?}` | `403, 404, 409` (if `emergency_lockout` or `MAINTENANCE`) |
| `POST` | `/api/v1/machines/{id}/stop` | `MANAGER` (all), `WORKER` / `TECHNICIAN` (assigned only) | Optional `{emergency: bool=false, reason?, stop_task: bool=false}` | `403, 404, 409` |
| `POST` | `/api/v1/machines/{id}/slow` | `MANAGER` (all), `TECHNICIAN` (assigned only) | `{speed_factor}` (`0.1 <= x < 1.0`, default `0.5`) | `403, 404, 409, 422` |
| `POST` | `/api/v1/machines/{id}/maintenance` | `MANAGER` (all), `TECHNICIAN` (assigned only) | — | `403, 404, 409` (requires `IDLE`/`STOPPED`; auto-creates open `PLANNED_MAINTENANCE` request if none open) |
| `POST` | `/api/v1/machines/{id}/recover` | **Assigned `TECHNICIAN` ONLY** | `{request_id?, notes?, reset_tool_wear: bool=false, confirm_recovery: bool=true}` | `403, 404, 409` (requires `STOPPED`/`MAINTENANCE` + logged inspection record), `422` |
| `PATCH` | `/api/v1/machines/{id}/scenario` | `MANAGER` only | `{scenario}` | `403, 404, 409` (blocked if `emergency_lockout=true`), `422` |

#### Monitoring, Prediction, SHAP & Control History
| Method | Path | Permitted Roles | Query | Response Highlights |
|---|---|---|---|---|
| `GET` | `/api/v1/machines/{id}/telemetry` | `MANAGER`, `TECHNICIAN`, assigned `WORKER` | — | `TelemetryResponse` (`machine_id`, `tick_count`, `current_status`, `timestamp`, `readings`) |
| `GET` | `/api/v1/machines/{id}/telemetry/history` | `MANAGER`, `TECHNICIAN` (`WORKER` -> `403`) | `?limit=100` (`1..1000`) | `{machine_id, limit, total_available, items}` |
| `GET` | `/api/v1/machines/{id}/prediction` | `MANAGER`, `TECHNICIAN` (`WORKER` -> `403`) | — | `{machine_id, current_tick, prediction_tick, prediction_freshness, timestamp, prediction, failure_probability, risk_level, ai_recommended_action, shap_explanation_status, prediction_error}` |
| `GET` | `/api/v1/machines/{id}/prediction/history` | `MANAGER`, `TECHNICIAN` (`WORKER` -> `403`) | `?limit=100` (`1..1000`) | `{machine_id, limit, total_available, items}` |
| `GET` | `/api/v1/machines/{id}/explanation` | `MANAGER`, `TECHNICIAN` (`WORKER` -> `403`) | — | `{machine_id, current_tick, prediction_tick, explanation_tick, shap_explanation_status, output_space, explanation, explanation_error}` |
| `GET` | `/api/v1/machines/{id}/control/history` | `MANAGER`, `TECHNICIAN` (`WORKER` -> `403`) | `?limit=100` (`1..1000`) | `{machine_id, limit, total_available, items}` |

> **Important SHAP Rendering Rules for Frontend:**
> 1. Never display an older explanation (`explanation_tick != prediction_tick`) as matching the current prediction tick — the backend already returns `shap_explanation_status: "pending" | "available" | "error" | "disabled" | "unavailable"`.
> 2. Raw SHAP `shap_value` numbers are in **XGBoost log-odds (margin) space** relative to `base_value` (`output_space`), **not** percentage-point changes in failure probability! Also never claim SHAP proves physical causality.

---

### 3.5 Maintenance Workflow (`/api/v1/maintenance`)

| Method | Path | Permitted Roles | Payload / Params | Behavior / Response |
|---|---|---|---|---|
| `GET` | `/api/v1/maintenance/requests` | All authenticated (`MANAGER`: all; `TECHNICIAN`: assigned tasks/machines; `WORKER`: own reports/assigned machines) | `?machine_id=&status=` | `list[MaintenanceRequest]` |
| `POST` | `/api/v1/maintenance/requests` | All authenticated (`WORKER` / `TECHNICIAN`: assigned machine only; `MANAGER`: any) | `{machine_id, issue_category, issue_description, notes?, priority: "LOW"\|"MEDIUM"\|"HIGH"\|"CRITICAL"="MEDIUM"}` | Creates request (`201`) **without stopping running machine**; notifies Managers (`HIGH` or `WARNING`). |
| `GET` | `/api/v1/maintenance/requests/{request_id}` | Role-scoped owner/assignee/manager | — | Single request dict (`200`) or `403`/`404` |
| `GET` | `/api/v1/maintenance/records` | `MANAGER`, `TECHNICIAN` | `?machine_id=` | `list[MaintenanceRecord]` (`200`) |
| `POST` | `/api/v1/maintenance/requests/{request_id}/assign` | `MANAGER` only | `{technician_id, priority?, notes?}` | Transitions `OPEN`/`ASSIGNED`/`ACCEPTED` -> `ASSIGNED`, updates machine's technician assignment, notifies Tech/Worker/Manager (`200`). |
| `POST` | `/api/v1/maintenance/requests/{request_id}/accept` | Assigned `TECHNICIAN` only | — | Transitions `ASSIGNED` -> `ACCEPTED` (`200`). |
| `POST` | `/api/v1/maintenance/requests/{request_id}/start` | `MANAGER`, assigned `TECHNICIAN` | — | Places `IDLE`/`STOPPED` machine into `MAINTENANCE`, moves request to `IN_PROGRESS`, notifies users (`200`). |
| `POST` | `/api/v1/maintenance/requests/{request_id}/records` | `MANAGER`, assigned `TECHNICIAN` | `{inspection_notes, diagnosed_issue, maintenance_performed, tool_replaced: bool=false, awaiting_recovery: bool=true}` | Logs persistent inspection record (`201`) and moves request to `AWAITING_RECOVERY` (if `awaiting_recovery=true`) or `IN_PROGRESS`. |
| `POST` | `/api/v1/maintenance/requests/{request_id}/complete` | `MANAGER`, assigned `TECHNICIAN` | `{notes?}` | Completes non-lockout request (`409` if `emergency_lockout` or machine still in `MAINTENANCE`). |
| `POST` | `/api/v1/maintenance/requests/{request_id}/recover` | **Assigned `TECHNICIAN` ONLY** | `{notes?, reset_tool_wear: bool=false, confirm_recovery: bool=true}` | Validates inspection record exists, clears lockout, resets tool wear if requested, returns machine to **`IDLE`** (never auto-starts!), resolves critical incident notes, notifies Worker/Manager/Tech (`200`). |

---

### 3.6 Notifications (`/api/v1/notifications`)

Every notification is strictly recipient-scoped (`recipient_user_id == current_user.user_id`). Accessing another user's notification ID returns `404`.

| Method | Path | Permitted Roles | Query / Behavior | Response |
|---|---|---|---|---|
| `GET` | `/api/v1/notifications` | Caller's own only | `?unread_only=false&unacknowledged_only=false&severity=&machine_id=&limit=100` | `list[NotificationResponse]` (sorted by severity priority then timestamp when `unacknowledged_only=true`) |
| `GET` | `/api/v1/notifications/unread-count` | Caller's own only | — | `{"unread_count": int}` |
| `POST` | `/api/v1/notifications/{notification_id}/read` | Caller's own only | Marks `is_read=true`, `read_at` UTC | `NotificationResponse` |
| `POST` | `/api/v1/notifications/{notification_id}/acknowledge` | Caller's own only | Marks `is_acknowledged=true`, `is_read=true`, writes audit log | `NotificationResponse` |
| `POST` | `/api/v1/notifications/read-all` | Caller's own only | Marks all unread notifications read | `{"marked_read": int}` |

> **Safety Rule:** Acknowledging a notification (`POST /api/v1/notifications/{id}/acknowledge`) **never** clears `emergency_lockout` or changes machine state. Lockout can only be cleared via technician recovery approval.

---

### 3.7 Stateless What-If Prediction (`/api/v1/predict`)

- **`POST /api/v1/predict`** (`MANAGER` or `TECHNICIAN`; `WORKER` -> `403`):
  - Evaluates the 6 AI4I 2020 features without modifying any registered machine.
  - **Request (`ManualPredictRequest`):**
    ```json
    {
      "Type": "M",
      "Air temperature [K]": 300.2,
      "Process temperature [K]": 310.4,
      "Rotational speed [rpm]": 1450,
      "Torque [Nm]": 42.5,
      "Tool wear [min]": 120,
      "include_shap": true
    }
    ```
    Bounds: `Air temperature [K]` `[250, 350]`, `Process temperature [K]` `[250, 400]`, `Rotational speed [rpm]` `[0, 5000]`, `Torque [Nm]` `[0, 200]`, `Tool wear [min]` `[0, 500]`.
  - **Response (`ManualPredictResponse`):** `input`, `prediction`, `failure_probability`, `risk_level`, `recommended_action`, `speed_recommendation`, `maintenance_required`, `explanation_status` (`available|error|disabled`), `output_space`, `explanation`, `explanation_error`, `prototype_notice`.

---

## 4. WebSocket Integration

### Connection URLs
- **Fleet stream (recommended per portal session):** `ws://127.0.0.1:8000/ws/machines`
- **Single-machine stream:** `ws://127.0.0.1:8000/ws/machines/{machine_id}` (closes with `4404` if unregistered, `4403` if unassigned Worker).

### Browser Authentication Procedure
Browsers' native `new WebSocket(url)` cannot set custom `Authorization` headers, and long-lived Bearer session tokens should never be placed in browser URLs. The required browser flow is:
1. Call `POST /api/v1/auth/ws-ticket` with `Authorization: Bearer <access_token>` -> receive `{"ticket": "...", "expires_in_seconds": 30}`.
2. Open `new WebSocket("ws://127.0.0.1:8000/ws/machines?ticket=" + encodeURIComponent(ticket))` (or route via a reverse proxy / Vite dev proxy to `/ws/machines?ticket=...`).
3. Alternatively, non-browser clients (CLI scripts, integration tests) support the `Authorization: Bearer <token>` header or legacy `?token=<access_token>`.
4. Invalid, expired (`> 30s`), or replayed tickets and revoked/logged-out sessions close with WebSocket code **`4401`**. If `4401` is received, fetch a fresh ticket (if session is still valid) or force re-authentication rather than tight retry loops.

### Security Implications & Limitations of Query-String Authentication
- **Avoid `?token=<access_token>` in browsers:** Query-string bearer tokens expose long-lived session credentials (`8h` default TTL) in web-server/reverse-proxy access logs, browser DevTools URLs, and potential `Referer` headers. `?token=` is retained **only** for backwards compatibility with existing non-browser automated test clients and must not be used in browser frontends.
- **`?ticket=` single-use mitigations & constraints:** `POST /api/v1/auth/ws-ticket` isolates handshake credentials to a `30s`, single-use opaque ticket stored in memory (`WebSocketTicketStore`). Replay attempts fail immediately with `4401`, and revoking the parent session invalidates ticket redemption as well as periodic active WebSocket session checks (`4401`). However, `?ticket=` still relies on single-worker in-memory state (`--workers 1`) and requires TLS (`wss://`) plus query-parameter redaction in any external reverse proxy before non-local deployment.

### Initial Snapshot & Event Envelope
Immediately upon accept, `/ws/machines` emits `initial_snapshot`:
```json
{
  "event_id": "uuid",
  "event": "initial_snapshot",
  "timestamp": "2026-12-17T10:00:00+00:00",
  "machine_id": null,
  "data": {
    "machines": [ "...MachineResponse objects visible to user's role..." ],
    "summary": { "...FleetSummaryResponse..." },
    "unread_notifications": 2,
    "unacknowledged_notifications": [ "...NotificationResponse sorted by priority..." ]
  }
}
```
Subsequent authoritative events use the envelope:
```json
{
  "event_id": "uuid",
  "event": "emergency_shutdown",
  "timestamp": "2026-12-17T10:02:11+00:00",
  "machine_id": "CNC-005",
  "state_version": 14,
  "incident_id": "ai-emergency-CNC-005",
  "severity": "CRITICAL",
  "previous_state": "SLOWED",
  "new_state": "STOPPED",
  "action_source": "AI_CONTROLLER",
  "acting_user_id": null,
  "acting_username": null,
  "maintenance_request_id": "uuid",
  "data": { "...MachineResponse payload..." }
}
```
And personal notification pushes emit:
```json
{
  "event_id": "uuid",
  "event": "notification_created",
  "timestamp": "2026-12-17T10:02:11+00:00",
  "machine_id": "CNC-005",
  "severity": "CRITICAL",
  "data": { "...NotificationResponse..." }
}
```

### Supported Event Types
- **Stream lifecycle / polling deltas (every `0.15s` when state changes):** `initial_snapshot`, `telemetry_update`, `prediction_update`, `shap_explanation_update`, `machine_update`
- **Machine & control events:** `machine_registered`, `machine_removed`, `machine_state_change`, `maintenance_warning`, `emergency_shutdown`, `recovery_approval`, `simulation_error`
- **Assignment / maintenance / alert events:** `assignment_updated`, `maintenance_request_created`, `maintenance_assigned`, `maintenance_accepted`, `maintenance_progress`, `notification_created`

### Filtering, Reconnection & Deduplication
- **Role Filtering:** Workers only receive `initial_snapshot` machines, deltas, and events for machines assigned to them (`user_assignments`). Managers & Technicians receive fleet-wide telemetry/machine events; `notification_created` is delivered strictly to matching `recipient_user_id`.
- **Backpressure:** Server uses a `maxsize=32` bounded queue per client (slow consumers drop oldest message rather than stalling simulation).
- **Reconnection & Reconciliation:** Implement exponential backoff (`1s -> 2s -> 4s -> max 15s`), show a persistent connection-lost banner on disconnect, and upon reconnect reconcile full REST state (`GET /api/v1/machines`, `GET /api/v1/notifications`, `GET /api/v1/maintenance/requests`) + deduplicate events by `event_id` and `notification_id` while monotonic-checking `state_version` / `tick_count`.

---

## 5. Role Permission Matrix (Backend-Enforced)

| Capability | Worker | Manager | Technician |
|---|---|---|---|
| View assigned machines | Yes | Yes | Yes |
| View entire fleet / fleet analytics / prediction trends | **No (`403`)** | Yes | Yes |
| Start / Stop / Emergency Stop | Assigned only | All | Assigned only |
| Manual speed reduction (`/slow`) | **No (`403`)** | Yes | Assigned only |
| Enter maintenance mode (`/maintenance`) | **No (`403`)** | Yes | Assigned only |
| View basic sensor readings (`/telemetry`) | Assigned only | All | Yes |
| View detailed telemetry history / SHAP / control history / What-if (`/predict`) | **No (`403`)** | Yes | Yes |
| Report machine issue (`POST /maintenance/requests`) | Assigned only | All | Assigned only |
| Register / Remove machines & change scenarios | **No (`403`)** | Yes | **No (`403`)** |
| Manage user accounts (`WORKER` creation/activation) | **No (`403`)** | Yes (cannot create `MANAGER`/`TECHNICIAN` or change roles) | **No (`403`)** |
| Assign workers / technicians (`POST/PATCH/DELETE /assignments`, `/assign`) | **No (`403`)** | Yes | **No (`403`)** |
| Log inspection & maintenance records (`/records`) | **No (`403`)** | Yes | Assigned only |
| System health & audit logs (`/system/status`, `/system/audit`) | **No (`403`)** | Yes | **No (`403`)** |
| **Approve recovery / clear emergency lockout / reset tool wear on recovery** | **No (`403`)** | **No (`403`)** | **Assigned only** |

---

## 6. Machine Lifecycle & AI Thresholds

- **States:** `IDLE`, `RUNNING`, `SLOWED`, `STOPPED`, `MAINTENANCE`
- **Valid `ALLOWED_TRANSITIONS` (`simulation/cnc_machine.py`):**
  - `IDLE` -> `RUNNING`, `STOPPED`, `MAINTENANCE`
  - `RUNNING` -> `SLOWED`, `STOPPED`
  - `SLOWED` -> `RUNNING`, `STOPPED`
  - `STOPPED` -> `RUNNING` *(blocked if `emergency_lockout=true` -> `409`)*, `MAINTENANCE`
  - `MAINTENANCE` -> `IDLE` *(only via `/recover`)*, `STOPPED`
- **AI Risk Thresholds (`src/control_system.py`):**
  - `< 20%`: `NORMAL` (`100%` speed; AI resumes `SLOWED -> RUNNING` only if `ai_slowed=true` and after `recovery_confirm_ticks` consecutive `NORMAL` ticks)
  - `20% to < 50%`: `WARNING` (maintenance flag & alert issued; speed unchanged)
  - `50% to < 80%`: `CRITICAL` (`RUNNING -> SLOWED` at `50%` speed after `critical_confirm_ticks` consecutive `CRITICAL` readings)
  - `>= 80%`: `EMERGENCY` (immediate `STOPPED` + `emergency_lockout=true`)
- **Recovery Prerequisites:**
  1. Caller is an active `TECHNICIAN` actively assigned to the machine (directly or via open maintenance task).
  2. Machine is in `STOPPED` or `MAINTENANCE`.
  3. At least one maintenance inspection record exists (`POST /api/v1/maintenance/requests/{id}/records`).
  4. `confirm_recovery=true` is explicitly passed.
  5. Recovery returns the machine to **`IDLE`** (`emergency_lockout=false`); **explicit manual `/start` is always required afterward.**

---

## 7. Maintenance & Notification Lifecycles

### Maintenance Request Lifecycle
```text
[AI Alert (WARNING/CRITICAL/EMERGENCY)] ──(dedup via incident_key)──┐
[Worker/Manager/Tech Issue Report] ───────────────────────────────────┼──► OPEN
[Manual Enter Maintenance (if no open task)] ─────────────────────────┘     │
                                                                             ▼
                                 CANCELLED ◄── OPEN ──► ASSIGNED ──► ACCEPTED ──► IN_PROGRESS ──► AWAITING_RECOVERY ──► COMPLETED
```
- Worker-reported issues create an `OPEN` request **without halting a running machine**.
- AI alerts deduplicate repeated observations via `incident_key` (`ai-warning-{id}`, `ai-critical-{id}`, `ai-emergency-{id}`, `manual-emergency-{id}`, `maint-mode-{id}`), incrementing `occurrence_count` rather than flooding duplicate rows.

### Notification Rules
- **Severities (highest -> lowest priority):** `CRITICAL` (1), `HIGH` (2), `WARNING` (3), `SUCCESS` (4), `INFO` (5).
- **Recommended Frontend Presentation:**
  - `CRITICAL` (`emergency_shutdown`): persistent non-auto-dismissing modal per portal until explicitly acknowledged via `POST /notifications/{id}/acknowledge`.
  - `HIGH` (`ai_slowdown`, `worker_issue_reported`, `technician_assigned`, `simulation_error`): priority banner/actionable pop-up.
  - `WARNING` (`maintenance_warning`): warning toast/pop-up.
  - `SUCCESS` / `INFO` (`machine_started`, `machine_stopped`, `maintenance_started`, `recovery_approval`): routine dismissible toast + persistent drawer entry.

---

## 8. Agreed Frontend Architecture Requirements

When building the new `frontend/`:
1. **Three Distinct Role Portals + Common Authenticated Login:** `WORKER`, `MANAGER`, `TECHNICIAN` routes enforced after verified `/login` / `/auth/me` (never allow client-side role switching).
2. **Adaptive System Theme (`prefers-color-scheme`):** Support OS light & dark mode cleanly with shared semantic tokens, icons, and text labels (never color alone).
3. **Worker Portal Simplicity:** Show assigned machines only, simple Start / Stop / Emergency Stop controls, human-readable AI operating instructions, and Issue Reporting. Hide ML metrics, SHAP, registration, user admin, and technical configs.
4. **Manager Portal Control & Analytics:** Full fleet KPIs, machine registration (with collapsed advanced settings), user/assignment management, maintenance triage (without Approve Recovery), AI analytics/SHAP/What-If, and actual-data CSV reports.
5. **Technician Portal Workflow:** Prioritized maintenance queue, full telemetry/SHAP diagnostics, step-by-step inspection recording, and exclusive Recovery Approval returning machines safely to `IDLE` (never auto-restarting).
6. **Backend Single Source of Truth:** Zero duplicated XGBoost/SHAP/AI control logic, zero fabricated metrics, and non-optimistic state updates confirmed via backend responses + WebSocket sync.
