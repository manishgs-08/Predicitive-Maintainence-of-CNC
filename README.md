# PBL-5 — AI-Driven Predictive Maintenance and Autonomous Control of CNC Machines Using Digital Twins

Backend, machine learning, explainable AI, digital twin simulation, and persistence platform for multi-user industrial CNC monitoring and closed-loop predictive control.

> **Simulation Prototype Notice:** This repository simulates CNC digital twins using calibrated AI4I 2020 sensor data, trained XGBoost/TreeSHAP artifacts, a single-worker FastAPI server (`--workers 1`), and SQLite persistence. It is **not** a certified physical CNC safety controller.

## Current Repository Scope

The legacy Streamlit frontend has been removed so a separate team member can build and integrate a dedicated modern frontend against the completed backend and AI platform. See [`FRONTEND_INTEGRATION_GUIDE.md`](FRONTEND_INTEGRATION_GUIDE.md) for the complete API, WebSocket, RBAC, and workflow integration specification.

```text
PBL-5/
├── backend/                     # FastAPI REST & WebSocket server, Argon2id auth, RBAC, SQLite persistence
├── data/                        # AI4I 2020 dataset & runtime SQLite directory (ignored in Git)
├── notebooks/                   # EDA, preprocessing, model training notebooks & saved ML artifacts
├── simulation/                  # CNC state machine, sensor generator, async engine & MachineManager
├── src/                         # Prediction, TreeSHAP explainability, and closed-loop AI controller
├── tests/                       # Automated ML, SHAP, simulation, API, RBAC, maintenance & WS tests
├── FRONTEND_INTEGRATION_GUIDE.md
└── requirements.txt
```

## Quick Backend Setup & Run

1. Install Python dependencies inside the project virtual environment:
   ```bash
   ./venv/bin/pip install -r requirements.txt
   ```

2. Initialize the SQLite database and optional local development demo accounts (`1` manager, `2` workers, `2` technicians):
   ```bash
   ./venv/bin/python -m backend.database.initialization --demo-users
   ```

3. Start the FastAPI backend (must use `--workers 1` for in-process simulation tasks):
   ```bash
   ./venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
   ```

4. Access interactive API documentation:
   - Swagger UI: `http://127.0.0.1:8000/docs`
   - ReDoc: `http://127.0.0.1:8000/redoc`
   - Health Check: `http://127.0.0.1:8000/health`

## Running Automated Tests

```bash
./venv/bin/python -m unittest discover -s tests -v
```
