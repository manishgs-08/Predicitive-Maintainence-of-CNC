# CNC Predictive Maintenance Digital Twin — FastAPI Backend

FastAPI REST and WebSocket backend exposing the AI-driven CNC digital twin simulation (`simulation/`), XGBoost failure prediction (`src/prediction.py`), TreeSHAP explainability (`src/explainability.py`), and autonomous closed-loop control (`src/control_system.py`).

> **Prototype & Safety Notice:** This backend is a **local software simulation prototype**. It controls simulated CNC digital twins, stores state in process-local memory, uses a single Uvicorn worker, and does **not** implement authentication or certified industrial safety control. Do not connect it to physical CNC hardware or treat `authorized_by` as verified authentication.

---

## 1. Backend Architecture

```text
backend/
├── __init__.py
├── main.py                # FastAPI app factory, lifespan startup/shutdown, exception handlers, WebSockets
├── schemas.py             # Pydantic v2 request/response models and NaN/NumPy-safe serialization
├── dependencies.py        # Shared app.state dependencies and response/summary builders
├── websocket_manager.py   # Bounded-queue async WebSocket broadcaster (/ws/machines, /ws/machines/{id})
└── routers/
    ├── __init__.py
    ├── system.py          # /health, /api/v1/system/{status,summary,scenarios}
    ├── machines.py        # /api/v1/machines CRUD, lifecycle, telemetry, prediction, SHAP, control history
    └── predictions.py     # Stateless /api/v1/predict manual inference + SHAP endpoint
```

### Runtime Design
- **Single Shared `MachineManager`:** Initialized once in FastAPI `lifespan` on `app.state.machine_manager`.
- **Non-Blocking ML Warmup:** Background warmup loads the XGBoost artifacts and `shap.TreeExplainer` via `_SHAP_EXECUTOR` without blocking API startup.
- **Bounded Thread Pools:** Fast XGBoost inference runs on `_PREDICTION_EXECUTOR` (8 workers); slower SHAP computations run asynchronously on `_SHAP_EXECUTOR` (4 workers) so SHAP never delays control or blocks peer machines.
- **Clean Shutdown:** Lifespan teardown cancels background warmup, closes active WebSocket clients (`code=1001`), stops the WebSocket broadcaster, and calls `await manager.shutdown()` to cancel/clean up all simulation and SHAP tasks.

---

## 2. Installation & Startup

Use the existing project virtual environment:

```bash
./venv/bin/pip install -r requirements.txt
```

Start the backend using a **single worker** (required because machine state lives in process-local memory):

```bash
./venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Interactive documentation is available at:
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

---

## 3. API Endpoint Reference

### System Endpoints
| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Application health check |
| `GET` | `/api/v1/system/status` | Simulation, ML warmup, and WebSocket status |
| `GET` | `/api/v1/system/summary` | Live fleet counts, risk breakdown, and probabilities |
| `GET` | `/api/v1/system/scenarios` | Supported scenarios, machine states, and machine types |

### Machine Management & Lifecycle
| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/machines` | Register a new virtual CNC machine (`201`) |
| `GET` | `/api/v1/machines` | List all registered machines |
| `GET` | `/api/v1/machines/{machine_id}` | Get machine status, AI risk, and freshness metadata |
| `DELETE` | `/api/v1/machines/{machine_id}` | Stop tasks and remove machine (`204`) |
| `POST` | `/api/v1/machines/{machine_id}/start` | Start or resume machine simulation |
| `POST` | `/api/v1/machines/{machine_id}/stop` | Stop machine (optional `emergency=true` lockout) |
| `POST` | `/api/v1/machines/{machine_id}/slow` | Manually reduce speed (`0.1 <= speed_factor < 1.0`) |
| `POST` | `/api/v1/machines/{machine_id}/maintenance` | Transition `IDLE`/`STOPPED` machine to `MAINTENANCE` |
| `POST` | `/api/v1/machines/{machine_id}/recover` | Approve recovery, clear lockout, return to `IDLE` |
| `PATCH` | `/api/v1/machines/{machine_id}/scenario` | Change simulation scenario |

### Telemetry, Prediction, SHAP & Control History
| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/v1/machines/{machine_id}/telemetry` | Latest sensor readings |
| `GET` | `/api/v1/machines/{machine_id}/telemetry/history?limit=100` | Bounded sensor history (`1..1000`) |
| `GET` | `/api/v1/machines/{machine_id}/prediction` | Latest prediction and freshness status |
| `GET` | `/api/v1/machines/{machine_id}/prediction/history?limit=100` | Bounded prediction history (`1..1000`) |
| `GET` | `/api/v1/machines/{machine_id}/explanation` | Latest SHAP explanation tied to its prediction tick |
| `GET` | `/api/v1/machines/{machine_id}/control/history?limit=100` | Bounded deduplicated control event history |

### Stateless Manual Prediction
| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/v1/predict` | Run XGBoost + optional SHAP without modifying machines |

> **SHAP Output Space Note:** Raw SHAP values represent additive contributions in XGBoost **log-odds (margin)** space relative to `base_value`, not percentage-point changes in failure probability. Older explanations are never returned as explanations for newer pending prediction ticks.

---

## 4. Example Requests & `curl` Commands

### Register a Machine (`POST /api/v1/machines`)
```bash
curl -X POST http://127.0.0.1:8000/api/v1/machines \
  -H "Content-Type: application/json" \
  -d '{
    "machine_id": "CNC-001",
    "machine_name": "Mill Alpha",
    "machine_type": "M",
    "scenario": "normal",
    "tick_interval": 1.0,
    "control_enabled": true,
    "shap_enabled": true
  }'
```

### Start, Inspect, and Check Fleet Summary
```bash
curl -X POST http://127.0.0.1:8000/api/v1/machines/CNC-001/start
curl http://127.0.0.1:8000/api/v1/machines/CNC-001
curl http://127.0.0.1:8000/api/v1/machines/CNC-001/explanation
curl http://127.0.0.1:8000/api/v1/machines/CNC-001/control/history?limit=50
curl http://127.0.0.1:8000/api/v1/system/summary
```

### Maintenance & Lockout Recovery (`POST /api/v1/machines/{id}/recover`)
```bash
curl -X POST http://127.0.0.1:8000/api/v1/machines/CNC-001/maintenance
curl -X POST http://127.0.0.1:8000/api/v1/machines/CNC-001/recover \
  -H "Content-Type: application/json" \
  -d '{
    "authorized_by": "operator-01",
    "notes": "Spindle inspected and tool replaced",
    "reset_tool_wear": true
  }'
```

### Manual Stateless Prediction (`POST /api/v1/predict`)
```bash
curl -X POST http://127.0.0.1:8000/api/v1/predict \
  -H "Content-Type: application/json" \
  -d '{
    "Type": "M",
    "Air temperature [K]": 300.2,
    "Process temperature [K]": 310.4,
    "Rotational speed [rpm]": 1450,
    "Torque [Nm]": 42.5,
    "Tool wear [min]": 120
  }'
```

---

## 5. WebSocket Communication

- **Fleet stream:** `ws://127.0.0.1:8000/ws/machines`
- **Single-machine stream:** `ws://127.0.0.1:8000/ws/machines/{machine_id}` (closes with `4404` if unregistered)

### Message Envelope
```json
{
  "event": "machine_update",
  "timestamp": "2026-12-17T10:00:00+00:00",
  "machine_id": "CNC-001",
  "data": {}
}
```

### Supported Events & Delivery Guarantees
- Events: `initial_snapshot`, `machine_registered`, `machine_removed`, `telemetry_update`, `prediction_update`, `shap_explanation_update`, `machine_state_change`, `maintenance_warning`, `emergency_shutdown`, `recovery_approval`, `simulation_error`, `machine_update`.
- **Broadcaster interval:** `0.15s` polling in-memory snapshots without re-running ML inference.
- **Backpressure:** Each client uses a bounded `asyncio.Queue(maxsize=32)`; slow clients drop their oldest queued message and failing/timed-out senders disconnect independently without blocking simulation or other clients.
- All emergency and control transitions remain recorded in `/api/v1/machines/{machine_id}/control/history`.

---

## 6. Machine Lifecycle, Control Thresholds & Lockout Rules

- **States:** `IDLE`, `RUNNING`, `SLOWED`, `STOPPED`, `MAINTENANCE`.
- **Thresholds:**
  - `< 20%`: `NORMAL` — continue normal operation (`100%`).
  - `20% to < 50%`: `WARNING` — continue operation with maintenance flag.
  - `50% to < 80%`: `CRITICAL` — transition `RUNNING -> SLOWED` (`50%`) after `critical_confirm_ticks` (default `2`) consecutive readings.
  - `>= 80%`: `EMERGENCY` — immediate `EMERGENCY_STOP` (`STOPPED`, `emergency_lockout=true`, zero hysteresis delay).
- **Recovery & Safety Rules:**
  - Locked-out machines reject `/start` with HTTP `409 Conflict`.
  - Recovery requires `/maintenance` -> `/recover`, returns the machine to `IDLE`, and **does not** automatically restart it.
  - Tool wear is preserved unless `reset_tool_wear=true` is explicitly passed.
  - Manual `/slow` is never overridden by AI recovery.

---

## 7. Testing Commands

Run all simulation, AI/SHAP, closed-loop control, REST API, and WebSocket tests:

```bash
./venv/bin/python -m unittest discover -s tests -v
```

---

## 8. Limitations & Connecting the Future Streamlit Dashboard

### Current Limitations
- Machine state and histories are stored **in memory**; restarting the backend clears registered machines and history.
- Must run with **1 Uvicorn worker** (`--workers 1`).
- **No authentication, RBAC, or TLS** is implemented; intended for trusted local development only.

### Connecting Streamlit (`dashboard/app.py`)
1. Start the backend on `http://127.0.0.1:8000`.
2. Use `httpx` or `requests` from Streamlit against `/api/v1/system/summary`, `/api/v1/machines`, `/api/v1/machines/{id}/{telemetry,prediction,explanation,control/history}`, lifecycle endpoints (`/start`, `/stop`, `/slow`, `/maintenance`, `/recover`), and `/api/v1/predict`.
3. Optionally consume `ws://127.0.0.1:8000/ws/machines` for live push updates or poll `/api/v1/machines` + `/api/v1/system/summary` cleanly using REST endpoints.
