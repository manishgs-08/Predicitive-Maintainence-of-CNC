# CNC Digital Twin Frontend (`frontend/`)

React + TypeScript + Vite web application for **AI-Driven Predictive Maintenance and Autonomous Control of CNC Machines Using Digital Twins**.

> **Software Simulation Prototype Notice:** This frontend connects to the simulated FastAPI CNC digital twin backend (`--workers 1`). It is not a certified physical CNC industrial safety controller.

## Prerequisites on Windows

1. **Node.js (LTS 20+ or 22+) & npm** — Install from [https://nodejs.org/](https://nodejs.org/) or via `winget install OpenJS.NodeJS.LTS`.
2. **Python 3.11+ / 3.14+ virtual environment** for the FastAPI backend (see root `README.md`).

## 1. Configure Environment Variables (Windows PowerShell)

From `frontend/`:

```powershell
Copy-Item .env.example .env
```

Default `.env`:

```ini
VITE_API_BASE_URL=http://127.0.0.1:8000
```

## 2. Install Dependencies & Run Frontend (Windows PowerShell)

```powershell
cd frontend
npm install
npm run dev
```

The frontend runs on `http://127.0.0.1:5173` (already whitelisted in backend `PBL5_CORS_ORIGINS`).

To run a production typecheck + build:

```powershell
npm run build
npm run preview
```

## 3. Start the Backend API on Windows (Separate Terminal)

From the repository root:

```powershell
# 1. Create and activate venv (if not yet created)
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Set deterministic demo passwords & bootstrap demo users
$env:PBL5_BOOTSTRAP_DEMO = "1"
$env:PBL5_DEMO_MANAGER_PASS = "ManagerPass123!"
$env:PBL5_DEMO_WORKER_PASS = "WorkerPass123!"
$env:PBL5_DEMO_TECH_PASS = "TechPass123!"

python -m backend.database.initialization --demo-users

# 3. Start FastAPI with --workers 1 (required for in-process MachineManager & WS tickets)
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Demo accounts:
- Manager: `manager1`
- Workers: `worker1`, `worker2`
- Technicians: `tech1`, `tech2`

## Portals & Role Enforcement

- **`/login`** — Common login page; redirects strictly based on verified `GET /api/v1/auth/me` role.
- **`/worker`** — Assigned machines only, Start / Stop / Emergency Stop, plain-language AI guidance, basic sensor readouts, issue reporting, and critical alert acknowledgement.
- **`/manager`** — Full fleet KPIs & charts, machine registration, scenario updates, user creation (`WORKER` only) & machine assignments, maintenance triage, AI/SHAP diagnostics, What-If predictor, audit log, and CSV exports.
- **`/technician`** — Prioritized maintenance queue, full telemetry/SHAP diagnostics, What-If predictor, inspection record logging, and exclusive Recovery Approval (`POST /recover`) returning locked-out machines safely to `IDLE`.
