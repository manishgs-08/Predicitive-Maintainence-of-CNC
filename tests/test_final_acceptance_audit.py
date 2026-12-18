"""Comprehensive final acceptance audit tests covering ML validation, control, preventive maintenance,
3-cycle recovery, partial-repair isolation, concurrency, crash recovery, security, performance & edge cases."""

from __future__ import annotations

import asyncio
from pathlib import Path
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from fastapi.testclient import TestClient
import httpx

from backend.database.connection import DatabaseManager
from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app
from simulation.cnc_machine import CNCMachine, MachineState
from simulation.machine_manager import MachineManager
from simulation.sensor_generator import SensorGenerator, SimulationScenario
from simulation.simulation_engine import SingleMachineSimulationEngine
from src.control_system import ClosedLoopController, determine_machine_action
from src.explainability import explain_prediction
from src.prediction import features as MODEL_FEATURES, predict_machine_failure

_PASSWORDS = {
    "MANAGER": "MgrAudit!123",
    "WORKER": "WrkAudit!123",
    "TECHNICIAN": "TchAudit!123",
}


def _login_all(client: TestClient, app) -> tuple[dict[str, dict[str, str]], dict[str, dict]]:
    bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
    headers: dict[str, dict[str, str]] = {}
    users: dict[str, dict] = {}
    for uname, role_key in (
        ("manager1", "MANAGER"),
        ("worker1", "WORKER"),
        ("worker2", "WORKER"),
        ("tech1", "TECHNICIAN"),
        ("tech2", "TECHNICIAN"),
    ):
        resp = client.post("/api/v1/auth/login", json={"username": uname, "password": _PASSWORDS[role_key]})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        headers[uname] = {"Authorization": f"Bearer {body['access_token']}"}
        users[uname] = body["user"]
    return headers, users


class TestMLAndControlAcceptance(unittest.TestCase):
    def test_ml_boundaries_feature_order_types_malformed_and_api_consistency(self) -> None:
        """Phase 2: Verify exact ML feature order, threshold boundaries, L/M/H types, and malformed input handling."""
        self.assertEqual(
            MODEL_FEATURES,
            [
                "Type",
                "Air temperature [K]",
                "Process temperature [K]",
                "Rotational speed [rpm]",
                "Torque [Nm]",
                "Tool wear [min]",
            ],
        )

        # Boundary checks
        expected_boundaries = [
            (19.99, "NORMAL"),
            (20.0, "WARNING"),
            (49.99, "WARNING"),
            (50.0, "CRITICAL"),
            (79.99, "CRITICAL"),
            (80.0, "EMERGENCY"),
        ]
        for prob, expected in expected_boundaries:
            self.assertEqual(determine_machine_action(prob)["status"], expected)

        app = create_app(warm_up_ml=True, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, _ = _login_all(client, app)
            mgr_h = headers["manager1"]

            for mtype in ("L", "M", "H"):
                sample = {
                    "Type": mtype,
                    "Air temperature [K]": 301.2,
                    "Process temperature [K]": 311.1,
                    "Rotational speed [rpm]": 1420.0,
                    "Torque [Nm]": 52.0,
                    "Tool wear [min]": 165.0,
                    "include_shap": True,
                }
                direct = predict_machine_failure({k: v for k, v in sample.items() if k != "include_shap"})
                expl = explain_prediction({k: v for k, v in sample.items() if k != "include_shap"})
                api_res = client.post("/api/v1/predict", json=sample, headers=mgr_h)
                self.assertEqual(api_res.status_code, 200)
                body = api_res.json()
                self.assertEqual(body["prediction"]["failure_probability"], direct["failure_probability"])
                self.assertEqual(body["explanation"]["shap_probability"], expl["shap_probability"])

            # Malformed / out-of-range inputs cleanly rejected (422, no 500)
            bad_payloads = [
                {"Type": "Z", "Air temperature [K]": 300.0, "Process temperature [K]": 310.0, "Rotational speed [rpm]": 1500.0, "Torque [Nm]": 40.0, "Tool wear [min]": 10.0},
                {"Type": "M", "Air temperature [K]": 300.0, "Process temperature [K]": 310.0, "Rotational speed [rpm]": -10.0, "Torque [Nm]": 40.0, "Tool wear [min]": 10.0},
                {"Type": "M", "Air temperature [K]": 300.0, "Process temperature [K]": 310.0, "Rotational speed [rpm]": 1500.0},
                {"Type": "M", "Air temperature [K]": 300.0, "Process temperature [K]": 310.0, "Rotational speed [rpm]": 1500.0, "Torque [Nm]": 40.0, "Tool wear [min]": 10.0, "extra_field": 123},
            ]
            for bad in bad_payloads:
                self.assertEqual(client.post("/api/v1/predict", json=bad, headers=mgr_h).status_code, 422)

    def test_temporary_disturbance_recovery_and_immediate_emergency_override(self) -> None:
        """Phase 4: Repeated unrelated temporary disturbances restore speed cleanly; >=80% fires immediate E-stop even if latched."""
        machine = CNCMachine("CNC-TMP", "Temp Disturbance Mill", machine_type="M")
        machine.start()
        ctrl = ClosedLoopController(critical_confirm_ticks=2, recovery_confirm_ticks=3)

        # Disturbance 1: 2x CRITICAL -> SLOWED -> 3x NORMAL -> RESUME_NORMAL_SPEED
        for p in (60.0, 62.0):
            ctrl.evaluate_and_apply(machine, {"failure_probability": p})
        self.assertEqual(machine.current_status, MachineState.SLOWED)
        for p in (10.0, 12.0, 11.0):
            ctrl.evaluate_and_apply(machine, {"failure_probability": p})
        self.assertEqual(machine.current_status, MachineState.RUNNING)
        self.assertEqual(machine.speed_factor, 1.0)

        # 12 healthy ticks prove earlier disturbance was transient
        for _ in range(12):
            ctrl.evaluate_and_apply(machine, {"failure_probability": 8.0})

        # Unrelated Disturbance 2 (long after 1st): must still recover instead of permanently latching!
        for p in (58.0, 64.0):
            ctrl.evaluate_and_apply(machine, {"failure_probability": p})
        self.assertEqual(machine.current_status, MachineState.SLOWED)
        for p in (9.0, 10.0, 11.0):
            ctrl.evaluate_and_apply(machine, {"failure_probability": p})
        self.assertEqual(machine.current_status, MachineState.RUNNING)

        # Rapid relapse (<10 ticks after resume): must latch HOLD_SLOWED_MAINTENANCE
        for p in (61.0, 63.0):
            ctrl.evaluate_and_apply(machine, {"failure_probability": p})
        self.assertEqual(machine.current_status, MachineState.SLOWED)
        d_hold = ctrl.evaluate_and_apply(machine, {"failure_probability": 9.0})
        self.assertEqual(d_hold["executed_action"], "HOLD_SLOWED_MAINTENANCE")
        self.assertEqual(machine.current_status, MachineState.SLOWED)

        # Mandatory Emergency test: valid >=80% fires immediate EMERGENCY_STOP regardless of latch/streaks
        d_emg = ctrl.evaluate_and_apply(machine, {"failure_probability": 82.5})
        self.assertEqual(d_emg["executed_action"], "EMERGENCY_STOP")
        self.assertEqual(machine.current_status, MachineState.STOPPED)
        self.assertTrue(machine.emergency_lockout)

    def test_prediction_failure_isolation_never_crashes_machine_loop(self) -> None:
        """Phase 16: Prediction failure enters conservative PREDICTION_FAULT_HOLD / FAILSAFE_REDUCE_SPEED gracefully."""
        machine = CNCMachine("CNC-FAULT", "Fault Mill", machine_type="M")
        machine.start()

        def broken_pred(_readings: dict) -> dict:
            raise FileNotFoundError("Simulated missing model artifact")

        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=5),
            scenario=SimulationScenario.NORMAL,
            predictor_fn=broken_pred,
            shap_enabled=False,
            control_enabled=True,
            controller=ClosedLoopController(prediction_failure_slow_ticks=2),
        )
        s1 = engine.step()
        self.assertEqual(s1["status"]["current_risk_level"], "UNKNOWN")
        self.assertEqual(s1["control_decision"]["executed_action"], "PREDICTION_FAULT_HOLD")
        s2 = engine.step()
        self.assertEqual(s2["status"]["current_status"], "SLOWED")
        self.assertEqual(s2["control_decision"]["executed_action"], "FAILSAFE_REDUCE_SPEED")


class TestPreventivePartialAndMultiCycleMaintenance(unittest.TestCase):
    def test_preventive_maintenance_before_emergency_lockout_real_model(self) -> None:
        """Phase 5: Real XGBoost NORMAL degradation triggers WARNING/CRITICAL -> stopped safely -> targeted repair -> sustained run."""
        app = create_app(warm_up_ml=True, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_all(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-PREV",
                    "machine_name": "Preventive Twin",
                    "machine_type": "M",
                    "scenario": "normal",
                    "degradation_profile": "mechanical",
                    "degradation_rate_multiplier": 5.0,
                    "tick_interval": 0.05,
                    "seed": 42,
                    "ai_enabled": True,
                    "control_enabled": True,
                    "shap_enabled": False,
                },
                headers=mgr_h,
            )
            client.post("/api/v1/assignments", json={"machine_id": "CNC-PREV", "technician_id": tech1_id}, headers=mgr_h)
            client.post("/api/v1/machines/CNC-PREV/start", headers=mgr_h)

            # Wait for legitimate WARNING or CRITICAL BEFORE hitting emergency lockout
            elevated = None
            for _ in range(120):
                time.sleep(0.05)
                cur = client.get("/api/v1/machines/CNC-PREV", headers=mgr_h).json()
                if cur["risk_level"] in ("WARNING", "CRITICAL") and not cur["emergency_lockout"]:
                    elevated = cur
                    # Pause immediately once elevated preventive risk is reached
                    client.post("/api/v1/machines/CNC-PREV/stop", json={"emergency": False, "stop_task": True}, headers=mgr_h)
                    break
            self.assertIsNotNone(elevated, "Did not capture WARNING/CRITICAL state before lockout")
            self.assertFalse(elevated["emergency_lockout"])
            time.sleep(0.25)

            reqs = [
                r
                for r in client.get("/api/v1/maintenance/requests?machine_id=CNC-PREV", headers=tech_h).json()
                if r["status"] not in ("COMPLETED", "CANCELLED")
            ]
            self.assertGreaterEqual(len(reqs), 1)
            req_id = reqs[0]["request_id"]
            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/accept", headers=tech_h).status_code, 200)
            self.assertEqual(client.post(f"/api/v1/maintenance/requests/{req_id}/start", headers=tech_h).status_code, 200)

            cur_deg = client.get("/api/v1/machines/CNC-PREV", headers=tech_h).json()
            need_wear = cur_deg["latest_sensor_readings"]["Tool wear [min]"] >= 150.0
            self.assertEqual(
                client.post(
                    f"/api/v1/maintenance/requests/{req_id}/records",
                    json={
                        "inspection_notes": "Preventive check before emergency shutdown",
                        "diagnosed_issue": "Rising mechanical spindle load",
                        "maintenance_performed": "Serviced bearings and lubricated spindle",
                        "tool_replaced": need_wear,
                        "mechanical_repair": True,
                        "cooling_serviced": False,
                        "full_overhaul": False,
                        "awaiting_recovery": True,
                    },
                    headers=tech_h,
                ).status_code,
                201,
            )
            rec = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={"notes": "Preventive maintenance complete", "confirm_recovery": True},
                headers=tech_h,
            )
            self.assertEqual(rec.status_code, 200, rec.text)
            rec_body = rec.json()
            self.assertEqual(rec_body["current_status"], "IDLE")
            self.assertEqual(rec_body["degradation_state"]["mechanical_degradation"], 0.0)
            self.assertIsNone(rec_body["failure_probability"])

            # Restart and verify sustained healthy operation
            client.post("/api/v1/machines/CNC-PREV/start", headers=mgr_h)
            time.sleep(0.5)
            post = client.get("/api/v1/machines/CNC-PREV", headers=mgr_h).json()
            self.assertEqual(post["current_status"], "RUNNING")
            self.assertFalse(post["emergency_lockout"])
            self.assertEqual(post["risk_level"], "NORMAL")
            self.assertLess(post["failure_probability"], 20.0)
            client.post("/api/v1/machines/CNC-PREV/stop", json={"stop_task": True}, headers=mgr_h)

    def test_partial_repairs_do_not_silently_clear_unrelated_degradation_and_three_cycles(self) -> None:
        """Phase 6: Partial repairs stay strictly isolated, and 3 consecutive real-model cycles work cleanly."""
        app = create_app(warm_up_ml=True, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_all(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-3CYC",
                    "machine_type": "M",
                    "scenario": "normal",
                    "degradation_profile": "auto",
                    "degradation_rate_multiplier": 6.0,
                    "tick_interval": 0.04,
                    "seed": 11,
                    "ai_enabled": True,
                    "control_enabled": True,
                    "shap_enabled": False,
                },
                headers=mgr_h,
            )
            client.post("/api/v1/assignments", json={"machine_id": "CNC-3CYC", "technician_id": tech1_id}, headers=mgr_h)

            # 1) Partial repair isolation check (<0.40 thresholds so partial repair is valid)
            m_obj = app.state.machine_manager.get_machine("CNC-3CYC")
            m_obj.mechanical_degradation = 0.25
            m_obj.thermal_degradation = 0.28
            m_obj.tool_wear = 175.0
            client.post("/api/v1/machines/CNC-3CYC/maintenance", headers=mgr_h)
            req_iso = client.get("/api/v1/maintenance/requests?machine_id=CNC-3CYC", headers=tech_h).json()[0]
            client.post(
                f"/api/v1/maintenance/requests/{req_iso['request_id']}/records",
                json={
                    "inspection_notes": "Tool swap only",
                    "diagnosed_issue": "Wear near threshold",
                    "maintenance_performed": "Replaced insert only",
                    "tool_replaced": True,
                    "mechanical_repair": False,
                    "cooling_serviced": False,
                    "full_overhaul": False,
                },
                headers=tech_h,
            )
            iso_rec = client.post(
                f"/api/v1/maintenance/requests/{req_iso['request_id']}/recover",
                json={"confirm_recovery": True},
                headers=tech_h,
            ).json()
            self.assertEqual(iso_rec["latest_sensor_readings"]["Tool wear [min]"], 0.0)
            self.assertEqual(iso_rec["degradation_state"]["mechanical_degradation"], 0.25)
            self.assertEqual(iso_rec["degradation_state"]["thermal_degradation"], 0.28)

            # 2) Run 3 consecutive full fault -> maintenance -> overhaul -> restart cycles
            seen_profiles = []
            for cycle in range(1, 4):
                client.post("/api/v1/machines/CNC-3CYC/start", headers=mgr_h)
                locked = False
                for _ in range(120):
                    time.sleep(0.05)
                    cur = client.get("/api/v1/machines/CNC-3CYC", headers=mgr_h).json()
                    if cur["emergency_lockout"]:
                        locked = True
                        seen_profiles.append(cur["degradation_state"]["degradation_profile"])
                        break
                self.assertTrue(locked, f"Cycle {cycle} did not enter lockout")
                time.sleep(0.25)

                reqs = [
                    r
                    for r in client.get("/api/v1/maintenance/requests?machine_id=CNC-3CYC", headers=tech_h).json()
                    if r["status"] not in ("COMPLETED", "CANCELLED")
                ]
                crit_req = next(r for r in reqs if r["priority"] == "CRITICAL")
                rid = crit_req["request_id"]
                if crit_req["status"] == "ASSIGNED":
                    client.post(f"/api/v1/maintenance/requests/{rid}/accept", headers=tech_h)
                client.post(f"/api/v1/maintenance/requests/{rid}/start", headers=tech_h)
                client.post(
                    f"/api/v1/maintenance/requests/{rid}/records",
                    json={
                        "inspection_notes": f"Cycle {cycle} full inspection",
                        "diagnosed_issue": f"Cycle {cycle} autonomous degradation fault",
                        "maintenance_performed": f"Cycle {cycle} complete overhaul",
                        "full_overhaul": True,
                    },
                    headers=tech_h,
                )
                rec = client.post(
                    f"/api/v1/maintenance/requests/{rid}/recover",
                    json={"notes": f"Cycle {cycle} overhaul approved", "confirm_recovery": True},
                    headers=tech_h,
                )
                self.assertEqual(rec.status_code, 200, rec.text)
                rb = rec.json()
                self.assertEqual(rb["current_status"], "IDLE")
                self.assertEqual(rb["latest_sensor_readings"]["Tool wear [min]"], 0.0)
                self.assertEqual(rb["degradation_state"]["mechanical_degradation"], 0.0)
                self.assertEqual(rb["degradation_state"]["thermal_degradation"], 0.0)

            self.assertEqual(len(seen_profiles), 3)
            self.assertGreaterEqual(len(set(seen_profiles)), 2, "Expected diverse fault profiles across cycles")


class TestSecurityConcurrencyAndCrashPersistence(unittest.TestCase):
    def test_security_injection_idor_override_authorization_and_secrets_check(self) -> None:
        """Phase 12: Direct API enforcement against SQLi, XSS payloads, unauthorized overrides, and hash leakage."""
        app = create_app(warm_up_ml=False, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _login_all(client, app)
            mgr_h = headers["manager1"]
            wrk1_h = headers["worker1"]
            wrk2_h = headers["worker2"]
            tech1_h = headers["tech1"]
            tech2_h = headers["tech2"]

            client.post("/api/v1/machines", json={"machine_id": "CNC-SEC", "machine_type": "M", "ai_enabled": False}, headers=mgr_h)
            client.post(
                "/api/v1/assignments",
                json={
                    "machine_id": "CNC-SEC",
                    "worker_id": users["worker1"]["user_id"],
                    "technician_id": users["tech1"]["user_id"],
                },
                headers=mgr_h,
            )

            # Worker2 (unassigned) cannot view or control CNC-SEC
            self.assertEqual(client.get("/api/v1/machines/CNC-SEC", headers=wrk2_h).status_code, 403)
            self.assertEqual(client.post("/api/v1/machines/CNC-SEC/start", headers=wrk2_h).status_code, 403)

            # SQLi / malformed query strings safely parameterized
            sqli_req = client.get("/api/v1/maintenance/requests?machine_id=CNC-SEC' OR '1'='1", headers=mgr_h)
            self.assertEqual(sqli_req.status_code, 200)
            self.assertEqual(sqli_req.json(), [])

            # XSS payload stored as plain text (React escapes by default, API rejects nothing unsafe)
            xss_desc = "<script>alert('xss')</script> bearing noise"
            issue = client.post(
                "/api/v1/maintenance/requests",
                json={"machine_id": "CNC-SEC", "issue_category": "Vibration", "issue_description": xss_desc, "priority": "HIGH"},
                headers=wrk1_h,
            )
            self.assertEqual(issue.status_code, 201)
            rid = issue.json()["request_id"]
            self.assertEqual(issue.json()["issue_description"], xss_desc)

            # Unauthorized users (worker1, manager1, unassigned tech2) cannot approve recovery EVEN with allow_unresolved_override=True
            client.post("/api/v1/machines/CNC-SEC/stop", json={"emergency": True}, headers=mgr_h)
            for h in (wrk1_h, mgr_h, tech2_h):
                r = client.post(
                    f"/api/v1/maintenance/requests/{rid}/recover",
                    json={"allow_unresolved_override": True, "confirm_recovery": True},
                    headers=h,
                )
                self.assertEqual(r.status_code, 403)

            # Verify no password_hash leaks anywhere in /users or /auth/me, and SQLite stores $argon2id$
            users_json = client.get("/api/v1/users", headers=mgr_h).json()
            self.assertTrue(all("password_hash" not in u for u in users_json))
            me_json = client.get("/api/v1/auth/me", headers=tech1_h).json()
            self.assertNotIn("password_hash", me_json)
            raw_hash = app.state.users_repo.get_by_login("manager1", include_hash=True)["password_hash"]
            self.assertTrue(raw_hash.startswith("$argon2id$"))

    def test_unexpected_sigkill_crash_recovery_preserves_lockout_and_recent_degradation(self) -> None:
        """Phase 8: Real subprocess uvicorn process killed with SIGKILL -> restarted against same DB retains safety state."""
        with tempfile.TemporaryDirectory() as td:
            db_path = str(Path(td) / "sigkill_test.db")
            env = {
                **os.environ,
                "PBL5_DB_PATH": db_path,
                "PBL5_DEMO_MANAGER_PASS": _PASSWORDS["MANAGER"],
                "PBL5_DEMO_WORKER_PASS": _PASSWORDS["WORKER"],
                "PBL5_DEMO_TECH_PASS": _PASSWORDS["TECHNICIAN"],
            }
            subprocess.run(
                [sys.executable, "-m", "backend.database.initialization", "--db-path", db_path, "--demo-users"],
                check=True,
                env=env,
                stdout=subprocess.DEVNULL,
            )

            port = 8019
            proc = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                for _ in range(40):
                    try:
                        if httpx.get(f"{base}/health", timeout=0.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.15)
                mgr_tok = httpx.post(
                    f"{base}/api/v1/auth/login",
                    json={"username": "manager1", "password": _PASSWORDS["MANAGER"]},
                ).json()["access_token"]
                mgr_h = {"Authorization": f"Bearer {mgr_tok}"}

                httpx.post(
                    f"{base}/api/v1/machines",
                    json={"machine_id": "CNC-RUN", "machine_type": "M", "degradation_rate_multiplier": 6.0, "tick_interval": 0.08, "ai_enabled": False},
                    headers=mgr_h,
                )
                httpx.post(
                    f"{base}/api/v1/machines",
                    json={"machine_id": "CNC-LOCK", "machine_type": "H", "ai_enabled": False},
                    headers=mgr_h,
                )
                httpx.post(f"{base}/api/v1/machines/CNC-RUN/start", headers=mgr_h)
                httpx.post(f"{base}/api/v1/machines/CNC-LOCK/stop", json={"emergency": True, "reason": "Crash drill"}, headers=mgr_h)
                time.sleep(0.6)  # Allow WS periodic sync loop (0.15s) to persist ticks

                # Abrupt SIGKILL crash!
                proc.send_signal(signal.SIGKILL)
                proc.wait(timeout=5)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()

            # Boot new app against same SQLite DB after crash
            app2 = create_app(warm_up_ml=False, db_path=db_path, bootstrap_demo=False)
            with TestClient(app2) as c2:
                tok2 = c2.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]}).json()["access_token"]
                h2 = {"Authorization": f"Bearer {tok2}"}
                m_run = c2.get("/api/v1/machines/CNC-RUN", headers=h2).json()
                m_lock = c2.get("/api/v1/machines/CNC-LOCK", headers=h2).json()

                # Running machine restored to IDLE (no auto-start), retained wear/degradation
                self.assertEqual(m_run["current_status"], "IDLE")
                self.assertFalse(m_run["task_running"])
                self.assertGreater(m_run["latest_sensor_readings"]["Tool wear [min]"], 0.0)
                self.assertGreater(m_run["tick_count"], 0)

                # Locked-out machine remains STOPPED + emergency_lockout=True
                self.assertEqual(m_lock["current_status"], "STOPPED")
                self.assertTrue(m_lock["emergency_lockout"])
                self.assertEqual(c2.post("/api/v1/machines/CNC-LOCK/start", headers=h2).status_code, 409)

    def test_10_machine_concurrency_capacity_and_clean_shutdown(self) -> None:
        """Phase 7 & 15: Run 10 concurrent machines with AI enabled, measure latency & verify zero lingering tasks."""
        app = create_app(warm_up_ml=True, max_machines=12, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, _ = _login_all(client, app)
            mgr_h = headers["manager1"]

            for idx in range(1, 11):
                r = client.post(
                    "/api/v1/machines",
                    json={
                        "machine_id": f"CNC-{idx:03d}",
                        "machine_type": ("L", "M", "H")[idx % 3],
                        "degradation_profile": "auto",
                        "tick_interval": 0.1,
                        "ai_enabled": True,
                        "control_enabled": True,
                        "shap_enabled": True,
                    },
                    headers=mgr_h,
                )
                self.assertEqual(r.status_code, 201)
                self.assertEqual(client.post(f"/api/v1/machines/CNC-{idx:03d}/start", headers=mgr_h).status_code, 200)
                # Rapid duplicate start must be idempotent
                self.assertEqual(client.post(f"/api/v1/machines/CNC-{idx:03d}/start", headers=mgr_h).status_code, 200)

            time.sleep(0.6)
            t0 = time.perf_counter()
            fleet = client.get("/api/v1/machines", headers=mgr_h)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(fleet.status_code, 200)
            self.assertEqual(len(fleet.json()), 10)
            self.assertLess(elapsed_ms, 500.0)

            profiles = {m["degradation_state"]["degradation_profile"] for m in fleet.json()}
            self.assertGreaterEqual(len(profiles), 2)

            for idx in range(1, 11):
                client.post(f"/api/v1/machines/CNC-{idx:03d}/stop", json={"stop_task": True}, headers=mgr_h)

            summary = client.get("/api/v1/system/summary", headers=mgr_h).json()
            self.assertEqual(summary["active_simulation_tasks"], 0)
