# PBL-5 React Frontend

Role-based React + TypeScript + Vite web interface for the **PBL-5 AI-Driven Predictive Maintenance and Autonomous Control of CNC Machines Using Digital Twins** platform.

> **Simulation Prototype Notice:** Connects exclusively to the authoritative FastAPI backend (`127.0.0.1:8000`). No ML inference, control logic, or sensor fabrication happens in the browser.

## Prerequisites

- **Node.js 18+** and **npm 9+**
- FastAPI backend running in `--workers 1` mode at `http://127.0.0.1:8000` (see root [README.md](../README.md))

## Installation & Development

1. Install JavaScript dependencies:
   ```bash
   cd frontend
   npm install
   ```

2. *(Optional)* Only create `frontend/.env` if your backend is not at `http://127.0.0.1:8000`:
   ```env
   VITE_API_BASE_URL=http://127.0.0.1:8000
   ```
   `vite.config.ts` already proxies `/api`, `/ws`, and `/health` to `http://127.0.0.1:8000` by default.

3. Start the Vite development server:
   ```bash
   npm run dev -- --host 127.0.0.1 --port 5173
   ```

4. Open `http://127.0.0.1:5173` in your browser.

## Build, Type-Check & E2E Acceptance Verification

```bash
cd frontend
npm run typecheck
npm run build
npm run e2e
```
`npm run e2e` executes [`e2e/acceptance_e2e.mjs`](e2e/acceptance_e2e.mjs) against an isolated temporary SQLite database and live FastAPI + Vite processes.

## Portal Architecture & Guided UX

| Route | Role | Purpose |
| :--- | :--- | :--- |
| `/login` | Public | Authenticated sign-in with password visibility toggle and automatic role routing |
| `/worker` | `WORKER` | Assigned CNC machines, simplified health/telemetry (`K` + `°C`), Start/Stop/E-Stop, issue reporting |
| `/manager` | `MANAGER` | Empty-state demo fleet onboarding, guided 7-stage lifecycle workbench, assignments, user & alert oversight, What-If predictor |
| `/technician` | `TECHNICIAN` | Assigned 4-step maintenance queue (`Accept` -> `Enter Maintenance` -> `Log Inspection` -> `Approve Recovery`), diagnostics & plain-English SHAP |

### Key UX & Safety Behaviors

- **Guided 7-Stage Lifecycle (`GuidedLifecycleCard`):** Shows current stage (`Initialize` -> `Simulate` -> `Monitor` -> `Predict & Explain` -> `Decide` -> `Maintain` -> `Recover`), answers *What is happening / Why / What to do next*, and highlights one contextual action while placing scenario/debug controls inside a collapsible drawer.
- **Plain-English Explainable AI (`MachineDiagnosticsPanel`, `WhatIfPredictorPanel`):** Summarizes TreeSHAP sensor contributions in plain language above the chart; keeps raw log-odds values in a collapsible technical drawer.
- **Protected Destructive Actions (`ConfirmDialog`):** Emergency Stops and machine deletions require explicit confirmation; backend RBAC prevents managers or unassigned users from clearing emergency lockouts.
- **Session Isolation (`FleetContext`):** WebSocket state versions, event deduplication caches, and temporary toast notifications are cleared on sign-out so alerts never leak between accounts.
