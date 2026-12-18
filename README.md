# PBL-5 — AI-Driven Predictive Maintenance and Autonomous Control of CNC Machines Using Digital Twins

Full-stack industrial predictive maintenance platform combining AI4I 2020 CNC digital twin simulation, trained XGBoost failure prediction, TreeSHAP explainability, autonomous closed-loop control, SQLite persistence, role-based access control (RBAC), and a three-portal React + TypeScript web interface.

> **Simulation Prototype Notice:** This software simulates CNC digital twins using calibrated AI4I 2020 sensor profiles, saved XGBoost/TreeSHAP ML artifacts, a single-worker FastAPI server (`--workers 1`), and SQLite persistence. It is **not** a certified physical CNC safety controller.

## Repository Architecture

```text
PBL-5/
├── backend/                     # FastAPI REST & WebSocket server, Argon2id auth, RBAC, SQLite persistence
├── data/                        # AI4I 2020 dataset (data/raw/ai4i2020.csv) & runtime SQLite database
├── frontend/                    # React + TypeScript + Vite web application (Manager, Worker, Technician portals)
├── notebooks/                   # EDA, preprocessing, model training notebooks & saved ML artifacts
├── simulation/                  # CNC state machine, sensor generator, async engine & MachineManager
├── src/                         # Prediction service, TreeSHAP explainer, and closed-loop AI controller
├── tests/                       # Automated ML, SHAP, simulation, API, RBAC, maintenance & WS tests
├── FRONTEND_INTEGRATION_GUIDE.md
└── requirements.txt
```

See [frontend/README.md](frontend/README.md) for frontend specifics and [FRONTEND_INTEGRATION_GUIDE.md](FRONTEND_INTEGRATION_GUIDE.md) for the complete REST/WebSocket API contract.

---

## Requirements & Installation

- **Python**: 3.11+ (with `venv` already created at `./venv` or created via `python3 -m venv venv`)
- **Node.js & npm**: Node.js 18+ and npm 9+

### 1. Backend Dependencies

macOS / Linux:
```bash
./venv/bin/pip install -r requirements.txt
```

Windows (PowerShell):
```powershell
.\venv\Scripts\pip install -r requirements.txt
```

### 2. Initialize Database & Development Demo Accounts

Creates the SQLite schema (`data/pbl5.db` by default) and bootstraps 5 demo accounts (`manager1`, `worker1`, `worker2`, `tech1`, `tech2`).

> Passwords are never hardcoded silently in source control. Supply them via environment variables or omit them to generate one-time random passwords printed to stdout.

macOS / Linux:
```bash
PBL5_DEMO_MANAGER_PASS='ManagerDemo!123' \
PBL5_DEMO_WORKER_PASS='WorkerDemo!123' \
PBL5_DEMO_TECH_PASS='TechDemo!123' \
./venv/bin/python -m backend.database.initialization --demo-users
```

Windows (PowerShell):
```powershell
$env:PBL5_DEMO_MANAGER_PASS="ManagerDemo!123"
$env:PBL5_DEMO_WORKER_PASS="WorkerDemo!123"
$env:PBL5_DEMO_TECH_PASS="TechDemo!123"
.\venv\Scripts\python -m backend.database.initialization --demo-users
```

### 3. Frontend Dependencies

```bash
cd frontend
npm install
cd ..
```

---

## Environment Configuration (Optional)

| Variable | Component | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `PBL5_DB_PATH` | Backend | `data/pbl5.db` | Override SQLite database path |
| `PBL5_CORS_ORIGINS` | Backend | `http://127.0.0.1:5173,http://localhost:5173` | Allowed browser origins |
| `VITE_API_BASE_URL` | Frontend (`frontend/.env`) | `http://127.0.0.1:8000` | Backend target for Vite dev proxy (`/api`, `/ws`, `/health`) |

No `.env` file is required for standard local development (`127.0.0.1:8000` + `127.0.0.1:5173`).

---

## Running the Application

Run the FastAPI backend and Vite frontend in **two separate terminals**.

### Terminal 1 — FastAPI Backend (must use `--workers 1`)

macOS / Linux:
```bash
./venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Windows (PowerShell):
```powershell
.\venv\Scripts\python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Interactive backend endpoints:
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- Health Check: `http://127.0.0.1:8000/health`

### Terminal 2 — React Frontend

```bash
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open **`http://127.0.0.1:5173`** in your browser.

---

## Automated Verification Commands

### Backend & AI/Simulation Suite

```bash
./venv/bin/python -m unittest discover -s tests -v
```

### Frontend Type-Check, Production Build & Browser E2E Acceptance Suite

```bash
cd frontend
npm run typecheck
npm run build
npm run e2e
```
`npm run e2e` runs [`frontend/e2e/acceptance_e2e.mjs`](frontend/e2e/acceptance_e2e.mjs) in headless Chromium against an isolated temporary SQLite database, exercising real Manager/Worker/Technician login flows, autonomous degradation, preventive maintenance, incomplete-repair recovery blocking, multi-cycle recovery, RBAC enforcement, WebSocket reconnection across a backend restart, and desktop/tablet/mobile responsiveness.

---

## Guided Predictive Maintenance Workflow

Every portal guides operators through a structured 7-stage lifecycle instead of exposing all technical buttons at once:

```text
1. Initialize -> 2. Simulate -> 3. Monitor -> 4. Predict & Explain -> 5. Decide -> 6. Maintain -> 7. Recover
```

Every selected CNC twin displays:
1. **What is happening right now** (live operating state, lockout status, speed factor).
2. **Why it is happening** (active stress profile, AI failure risk classification, and plain-English SHAP factor drivers).
3. **What to do next** (one highlighted contextual action button, while invalid transitions are hidden/disabled and destructive actions require confirmation).

### Dashboard Controls by Role

| Portal | Login Account | Primary Capabilities |
| :--- | :--- | :--- |
| **Manager Portal** | `manager1` | Initialize demo fleet or register machines, assign workers & technicians, monitor fleet health & plain-English SHAP diagnostics, trigger manual slowdown or E-stop, run What-If failure simulations, manage alerts & user accounts. **Cannot** clear emergency lockouts or approve technician recovery. |
| **Worker Portal** | `worker1`, `worker2` | View assigned CNC twins with simplified health & speed/temp (K + °C)/tool-wear telemetry, `Start Machine` / `Stop Machine` (contextually shown), `Emergency Stop` (with confirmation), and `Report Issue`. |
| **Technician Portal** | `tech1`, `tech2` | Work through the 4-step maintenance checklist (`Accept Task` → `Enter Maintenance` → `Log Inspection Record` → `Approve Recovery` with optional tool-wear reset), inspect live SHAP diagnostics & AI action history. Only assigned technicians can clear an emergency lockout and return a machine to `IDLE`. |

### Machine Lifecycle, Autonomous Degradation & AI Control Policy

- **States:** `IDLE`, `RUNNING`, `SLOWED`, `STOPPED`, `MAINTENANCE` (plus persistent `emergency_lockout` flag).
- **Autonomous Multi-Factor Degradation (`normal` scenario):** Each CNC digital twin tracks independent, seed-reproducible synthetic health parameters (`mechanical_degradation`, `thermal_degradation`, `tool_wear`, `wear_acceleration_factor`, `operating_time_seconds`, and rotating `degradation_profile` across `balanced`, `mechanical`, `thermal`, `tool_wear`) that advance during active operation and pause when inactive. *(Synthetic digital twin approximation calibrated to AI4I 2020 bounds — not a validated physical CNC failure model.)*
- **Accelerated Demonstrations:** Managers can adjust `Simulation Degradation Speed` (`1x`–`10x` synthetic time compression) or switch manual fault-injection scenarios inside the collapsed `Simulation & Advanced Controls` drawer without altering XGBoost or control thresholds.
- **Targeted Maintenance & Recovery Validation:** Technicians log specific corrective actions (`Cutting Tool Replaced`, `Mechanical / Spindle Repair`, `Cooling System Serviced`, or `Complete Overhaul`) in Step 3 (`Log Inspection Record`). Inspection alone does not clear faults; normal recovery (`Approve Recovery`) rejects unresolved faults (`409 Conflict`) until required repairs are performed, clears lockout + resolved fault conditions, returns to `IDLE`, and permits future degradation to resume naturally on restart.
- **Risk Thresholds & Anti-Oscillation:** `< 20%` Normal (`CONTINUE`), `20%–49.9%` Warning (`MONITOR`), `50%–79.9%` Critical (`SLOW_DOWN` — AI scales speed to `0.5x` and holds `HOLD_SLOWED_MAINTENANCE` if degradation persists or slowdowns repeat), `>= 80%` Emergency (`EMERGENCY_STOP` — immediate shutdown, `emergency_lockout = true`, and `CRITICAL` maintenance ticket).
- **Persistence Across Restarts:** Machine state, degradation parameters, operating time, assignments, maintenance history, notifications, and emergency lockouts persist in SQLite (`data/pbl5.db` with automatic additive schema migrations). Running machines safely restore to `IDLE` without auto-resuming.
- **Explainable AI Presentation:** SHAP TreeExplainer outputs are summarized in plain English (e.g., naming the top risk-increasing and risk-stabilizing physical sensors), with raw log-odds values placed inside a collapsible `Technical Model Details (Log-Odds Space)` section.

---

## Live Faculty Demonstration Script

1. **Log in as Manager (`manager1`)**: Notice the empty-fleet onboarding screen -> click **Initialize Guided Demo Fleet (3 CNC Twins)** (`CNC-001` Normal, `CNC-002` Progressive Tool Wear, `CNC-003` Combined Stress).
2. **Start & Monitor (`CNC-001`)**: Click **Start Simulation** from the guided action bar. Verify live telemetry ticks, Celsius/Kelvin sensor readings, WebSocket `LIVE STREAM` indicator, and plain-English SHAP diagnostics in the **Diagnostics & Explainable AI** tab.
3. **Interactive ML & What-If Check**: Open **What-If Failure Simulator** and raise torque/tool wear sliders to demonstrate live XGBoost failure classification changes without affecting running machines.
4. **Simulate Abnormal Condition & Emergency Shutdown**: Switch `CNC-001` to **Combined Stress** (or click **Emergency Stop** and confirm) -> watch the machine transition into `STOPPED` + `Emergency Lockout`, receive a deduplicated `CRITICAL` alert modal, and auto-create an open `CRITICAL` maintenance request.
5. **Delegate to Worker & Technician**: In **Operations & Staffing**, assign `worker1` and `tech1` to `CNC-001` (and `worker1` to `CNC-002`).
6. **Verify Worker Safety Restrictions (`worker1`)**: Sign out and sign in as `worker1`. Confirm `CNC-001` blocks **Start Machine** with a clear lockout banner, start `CNC-002`, and submit an issue report via **Report Issue**.
7. **Technician 4-Step Recovery (`tech1`)**: Sign out and sign in as `tech1`. Follow the highlighted step buttons on `CNC-001`: **1. Accept Task** -> **2. Enter Maintenance** -> **3. Log Inspection Record** -> **4. Approve Recovery** (keep *Reset tool wear to 0* checked). Confirm lockout clears, `Tool Wear` resets to `0.00 min`, and the machine returns safely to `IDLE` awaiting explicit manual start.

---

## Troubleshooting

- **Port `8000` or `5173` already in use:** Stop existing `uvicorn` or `vite` processes before starting fresh (e.g., `lsof -ti :8000 | xargs kill` on macOS/Linux, or inspect Task Manager / `netstat -ano` on Windows).
- **Forgot generated demo passwords:** Delete `data/pbl5.db` (if safe to reset demo data) and re-run `backend.database.initialization --demo-users` with explicit `PBL5_DEMO_*_PASS` environment variables.
- **WebSocket shows `RECONNECTING` / `OFFLINE`:** Confirm Terminal 1 is running FastAPI with `--workers 1` on `127.0.0.1:8000` and `/health` responds `200 OK`.
- **Manager cannot clear Emergency Lockout:** Intentional RBAC safety enforcement — only an assigned `TECHNICIAN` can execute `Approve Recovery`.
