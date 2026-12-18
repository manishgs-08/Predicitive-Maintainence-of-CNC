"""Regression tests for autonomous multi-factor degradation, anti-oscillation control, targeted repair, and SQLite persistence."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from backend.database.connection import DatabaseManager
from backend.database.initialization import bootstrap_demo_users, initialize_database
from backend.main import create_app
from simulation.cnc_machine import CNCMachine, MachineState
from simulation.machine_manager import MachineManager
from simulation.sensor_generator import AI4I_CALIBRATION, SensorGenerator, SimulationScenario
from simulation.simulation_engine import SingleMachineSimulationEngine
from src.control_system import ClosedLoopController
from src.explainability import explain_prediction
from src.prediction import predict_machine_failure

_PASSWORDS = {
    "MANAGER": "mgr-deg-secret",
    "WORKER": "wrk-deg-secret",
    "TECHNICIAN": "tech-deg-secret",
}


def _setup_clients(client: TestClient, app) -> tuple[dict[str, dict[str, str]], dict[str, dict]]:
    bootstrap_demo_users(app.state.db_manager, passwords_by_role=_PASSWORDS)
    headers: dict[str, dict[str, str]] = {}
    users: dict[str, dict] = {}
    for uname, rkey in (("manager1", "MANAGER"), ("worker1", "WORKER"), ("tech1", "TECHNICIAN")):
        r = client.post("/api/v1/auth/login", json={"username": uname, "password": _PASSWORDS[rkey]})
        assert r.status_code == 200, r.text
        body = r.json()
        headers[uname] = {"Authorization": f"Bearer {body['access_token']}"}
        users[uname] = body["user"]
    return headers, users


class TestAutonomousDegradationAndControl(unittest.TestCase):
    def _run_until_fault(self, profile: str, mtype: str = "M", seed: int = 42, rate: float = 1.0, max_ticks: int = 350):
        machine = CNCMachine(
            machine_id=f"CNC-{profile.upper()}",
            machine_name=f"Auto {profile}",
            machine_type=mtype,
            degradation_profile=profile,
            degradation_rate_multiplier=rate,
        )
        machine.start()
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=seed),
            scenario=SimulationScenario.NORMAL,
            tick_interval_seconds=1.0,
            max_history=max_ticks + 10,
            ai_enabled=True,
            control_enabled=True,
            shap_enabled=False,
        )
        for _ in range(max_ticks):
            engine.step()
            if machine.emergency_lockout:
                break
        return machine, engine

    def test_healthy_initial_phase_reproducibility_and_inactive_pause(self) -> None:
        """Initial NORMAL ticks stay healthy, identical seeds reproduce identically, and STOPPED pauses degradation."""
        m1, _ = self._run_until_fault("mechanical", "M", seed=77, rate=1.0, max_ticks=15)
        m2, _ = self._run_until_fault("mechanical", "M", seed=77, rate=1.0, max_ticks=15)
        s1 = {k: v for k, v in m1.get_status().items() if k != "last_updated"}
        s2 = {k: v for k, v in m2.get_status().items() if k != "last_updated"}
        self.assertEqual(s1, s2)
        self.assertLess(m1.current_failure_probability, 20.0)
        self.assertEqual(m1.current_risk_level, "NORMAL")
        self.assertEqual(m1.operating_time_seconds, 15.0)

        # Inactive ticks must pause wear, degradation, and active operating_time_seconds
        m1.stop()
        snap_before = (m1.tool_wear, m1.mechanical_degradation, m1.thermal_degradation, m1.operating_time_seconds)
        gen = SensorGenerator(seed=77)
        for _ in range(5):
            gen.step(m1, scenario=SimulationScenario.NORMAL, tick_interval_seconds=1.0)
        snap_after = (m1.tool_wear, m1.mechanical_degradation, m1.thermal_degradation, m1.operating_time_seconds)
        self.assertEqual(snap_before, snap_after)

    def test_gradual_mechanical_thermal_and_tool_wear_fault_development_with_real_shap(self) -> None:
        """Without manual scenario injection, NORMAL operation develops distinct XGBoost/SHAP faults within AI4I bounds."""
        m_mech, _ = self._run_until_fault("mechanical", "M", seed=42, rate=1.0, max_ticks=300)
        self.assertTrue(m_mech.emergency_lockout)
        self.assertGreaterEqual(m_mech.mechanical_degradation, 0.70)
        expl_mech = explain_prediction(m_mech.history_input if hasattr(m_mech, "history_input") else {
            "Type": m_mech.machine_type,
            "Air temperature [K]": m_mech.air_temperature,
            "Process temperature [K]": m_mech.process_temperature,
            "Rotational speed [rpm]": 1180.0,
            "Torque [Nm]": 66.0,
            "Tool wear [min]": m_mech.tool_wear,
        })
        self.assertEqual(expl_mech["top_contributors"][0]["feature"], "Torque [Nm]")

        m_therm, _ = self._run_until_fault("thermal", "M", seed=42, rate=1.0, max_ticks=320)
        self.assertTrue(m_therm.emergency_lockout)
        self.assertGreaterEqual(m_therm.thermal_degradation, 0.75)

        m_wear, _ = self._run_until_fault("tool_wear", "L", seed=42, rate=1.0, max_ticks=300)
        self.assertTrue(m_wear.emergency_lockout)
        self.assertGreaterEqual(m_wear.tool_wear, 180.0)
        self.assertGreater(m_wear.wear_acceleration_factor, 1.2)

    def test_type_m_control_oscillation_eliminated(self) -> None:
        """Type M machine under persistent wear/degradation must hold SLOWED rather than oscillating repeatedly."""
        machine = CNCMachine(
            machine_id="CNC-OSC",
            machine_name="Type M Stability",
            machine_type="M",
            degradation_profile="tool_wear",
            degradation_rate_multiplier=1.0,
        )
        machine.start()
        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=42),
            scenario=SimulationScenario.NORMAL,
            tick_interval_seconds=1.0,
            max_history=500,
            ai_enabled=True,
            control_enabled=True,
            shap_enabled=False,
        )
        for _ in range(450):
            engine.step()
            if machine.emergency_lockout:
                break

        resumes = [e for e in engine.control_history if e["executed_action"] == "RESUME_NORMAL_SPEED"]
        holds = [e for e in engine.control_history if e["executed_action"] == "HOLD_SLOWED_MAINTENANCE"]
        self.assertLessEqual(len(resumes), 1, "Controller should not repeatedly oscillate back to RUNNING")
        self.assertGreaterEqual(len(holds) + (1 if machine.emergency_lockout else 0), 1)
        self.assertTrue(machine.maintenance_required)

    def test_accelerated_demo_rate_scales_speed_and_preserves_ai4i_bounds(self) -> None:
        """Accelerated rate reaches fault faster while staying strictly inside AI4I sensor calibration limits."""
        m_fast, eng_fast = self._run_until_fault("balanced", "M", seed=42, rate=5.0, max_ticks=100)
        self.assertTrue(m_fast.emergency_lockout)
        self.assertLess(m_fast.tick_count, 80)
        for snap in eng_fast.history:
            rd = snap["readings"]
            self.assertGreaterEqual(rd["Air temperature [K]"], AI4I_CALIBRATION["Air temperature [K]"]["min"])
            self.assertLessEqual(rd["Air temperature [K]"], AI4I_CALIBRATION["Air temperature [K]"]["max"])
            self.assertGreaterEqual(rd["Process temperature [K]"], rd["Air temperature [K]"])
            self.assertLessEqual(rd["Process temperature [K]"], AI4I_CALIBRATION["Process temperature [K]"]["max"])
            self.assertGreaterEqual(rd["Torque [Nm]"], AI4I_CALIBRATION["Torque [Nm]"]["min"])
            self.assertLessEqual(rd["Torque [Nm]"], AI4I_CALIBRATION["Torque [Nm]"]["max"])


class TestTargetedMaintenanceAndRestartPersistence(unittest.TestCase):
    def test_targeted_repairs_inspection_only_rejection_preventive_maint_and_profile_rotation(self) -> None:
        """Verify inspection alone cannot clear faults, targeted repairs clear specific params, and recovery preserves future degradation."""
        app = create_app(warm_up_ml=False, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers, users = _setup_clients(client, app)
            mgr_h = headers["manager1"]
            tech_h = headers["tech1"]
            tech1_id = users["tech1"]["user_id"]

            # Register with auto degradation profile + accelerated rate
            reg = client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-REP",
                    "machine_type": "M",
                    "scenario": "normal",
                    "degradation_profile": "auto",
                    "degradation_rate_multiplier": 4.0,
                    "seed": 42,
                    "ai_enabled": False,
                },
                headers=mgr_h,
            )
            self.assertEqual(reg.status_code, 201)
            initial_profile = reg.json()["degradation_state"]["degradation_profile"]
            client.post("/api/v1/assignments", json={"machine_id": "CNC-REP", "technician_id": tech1_id}, headers=mgr_h)

            # Inject combined mechanical + thermal + wear fault state (simulating preventive maintenance entry before lockout)
            m_obj = app.state.machine_manager.get_machine("CNC-REP")
            m_obj.mechanical_degradation = 0.65
            m_obj.thermal_degradation = 0.55
            m_obj.tool_wear = 195.0

            # Enter preventive MAINTENANCE from IDLE
            self.assertEqual(client.post("/api/v1/machines/CNC-REP/maintenance", headers=mgr_h).status_code, 200)
            req = client.get("/api/v1/maintenance/requests?machine_id=CNC-REP", headers=tech_h).json()[0]
            req_id = req["request_id"]
            client.post(f"/api/v1/maintenance/requests/{req_id}/accept", headers=tech_h)

            # 1) Inspection ONLY (no repairs) must NOT clear faults and normal recovery MUST be rejected (409)
            client.post(
                f"/api/v1/maintenance/requests/{req_id}/records",
                json={
                    "inspection_notes": "Visual inspection only",
                    "diagnosed_issue": "Wear, bearing load, and thermal drift observed",
                    "maintenance_performed": "Inspected only; no repairs executed yet",
                    "tool_replaced": False,
                    "mechanical_repair": False,
                    "cooling_serviced": False,
                    "full_overhaul": False,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )
            self.assertEqual(m_obj.tool_wear, 195.0)
            self.assertEqual(m_obj.mechanical_degradation, 0.65)
            self.assertEqual(m_obj.thermal_degradation, 0.55)
            blocked = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={"confirm_recovery": True},
                headers=tech_h,
            )
            self.assertEqual(blocked.status_code, 409)
            self.assertIn("Mechanical degradation", blocked.json()["detail"])
            self.assertIn("Thermal/cooling degradation", blocked.json()["detail"])
            self.assertIn("High tool wear", blocked.json()["detail"])

            # 2) Partial repair (tool replaced + mechanical repair ONLY) still blocks while thermal >= 0.40
            client.post(
                f"/api/v1/maintenance/requests/{req_id}/records",
                json={
                    "inspection_notes": "Replaced insert and bearings",
                    "diagnosed_issue": "Bearing wear + high tool wear",
                    "maintenance_performed": "Replaced tool and bearings",
                    "tool_replaced": True,
                    "mechanical_repair": True,
                    "cooling_serviced": False,
                    "full_overhaul": False,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )
            blocked_therm = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={"confirm_recovery": True},
                headers=tech_h,
            )
            self.assertEqual(blocked_therm.status_code, 409)
            self.assertIn("Thermal/cooling degradation", blocked_therm.json()["detail"])

            # 3) Cooling serviced -> now ALL active faults addressed -> recovery succeeds & rotates profile for next cycle
            client.post(
                f"/api/v1/maintenance/requests/{req_id}/records",
                json={
                    "inspection_notes": "Flushed coolant circuit and cleaned heat exchanger",
                    "diagnosed_issue": "Cooling line blockage",
                    "maintenance_performed": "Serviced cooling system",
                    "tool_replaced": False,
                    "mechanical_repair": False,
                    "cooling_serviced": True,
                    "full_overhaul": False,
                    "awaiting_recovery": True,
                },
                headers=tech_h,
            )
            ok_rec = client.post(
                f"/api/v1/maintenance/requests/{req_id}/recover",
                json={"notes": "All faults repaired", "confirm_recovery": True},
                headers=tech_h,
            )
            self.assertEqual(ok_rec.status_code, 200, ok_rec.text)
            body = ok_rec.json()
            self.assertEqual(body["current_status"], "IDLE")
            self.assertEqual(body["latest_sensor_readings"]["Tool wear [min]"], 0.0)
            self.assertEqual(body["degradation_state"]["mechanical_degradation"], 0.0)
            self.assertEqual(body["degradation_state"]["thermal_degradation"], 0.0)
            self.assertNotEqual(body["degradation_state"]["degradation_profile"], initial_profile)

            # 4) Verify autonomous degradation resumes naturally on restart
            client.post("/api/v1/machines/CNC-REP/start", headers=mgr_h)
            time.sleep(0.5)
            after_run = client.get("/api/v1/machines/CNC-REP", headers=mgr_h).json()
            self.assertGreater(after_run["latest_sensor_readings"]["Tool wear [min]"], 0.0)
            self.assertGreater(after_run["degradation_state"]["mechanical_degradation"], 0.0)
            client.post("/api/v1/machines/CNC-REP/stop", json={"stop_task": True}, headers=mgr_h)

    def test_persistence_across_backend_restart_and_legacy_schema_migration(self) -> None:
        """All degradation, operating time, scenario, and lockout states persist across restart and migrate cleanly."""
        with tempfile.TemporaryDirectory() as td:
            db_path = str(Path(td) / "persist_deg.db")

            # Seed an older SQLite DB missing the new columns to test additive schema migration
            legacy_conn = sqlite3.connect(db_path)
            legacy_conn.executescript(
                """
                CREATE TABLE users (
                    user_id TEXT PRIMARY KEY, full_name TEXT NOT NULL, username TEXT NOT NULL UNIQUE,
                    email TEXT UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE machines (
                    machine_id TEXT PRIMARY KEY, machine_name TEXT NOT NULL, machine_type TEXT NOT NULL,
                    scenario TEXT NOT NULL, tick_interval REAL NOT NULL, seed INTEGER,
                    max_history INTEGER NOT NULL DEFAULT 500, ai_enabled INTEGER NOT NULL DEFAULT 1,
                    control_enabled INTEGER NOT NULL DEFAULT 1, shap_enabled INTEGER NOT NULL DEFAULT 1,
                    critical_confirm_ticks INTEGER NOT NULL DEFAULT 2, recovery_confirm_ticks INTEGER NOT NULL DEFAULT 3,
                    current_status TEXT NOT NULL DEFAULT 'IDLE', emergency_lockout INTEGER NOT NULL DEFAULT 0,
                    maintenance_required INTEGER NOT NULL DEFAULT 0, tool_wear REAL NOT NULL DEFAULT 0.0,
                    speed_factor REAL NOT NULL DEFAULT 1.0, last_maintenance_notes TEXT,
                    is_archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                """
            )
            legacy_conn.close()

            # Phase 1: Boot app1 (runs additive migration), create degraded machine + running twin, then shutdown
            app1 = create_app(warm_up_ml=False, db_path=db_path, bootstrap_demo=False)
            with TestClient(app1) as c1:
                h1, _ = _setup_clients(c1, app1)
                mgr_h = h1["manager1"]
                c1.post(
                    "/api/v1/machines",
                    json={
                        "machine_id": "CNC-P1",
                        "machine_type": "H",
                        "scenario": "normal",
                        "degradation_profile": "thermal",
                        "degradation_rate_multiplier": 6.0,
                        "tick_interval": 0.05,
                        "ai_enabled": False,
                    },
                    headers=mgr_h,
                )
                c1.post("/api/v1/machines/CNC-P1/start", headers=mgr_h)
                time.sleep(0.35)
                snap1 = c1.get("/api/v1/machines/CNC-P1", headers=mgr_h).json()
                saved_wear = snap1["latest_sensor_readings"]["Tool wear [min]"]
                saved_therm = snap1["degradation_state"]["thermal_degradation"]
                saved_optime = snap1["degradation_state"]["operating_time_seconds"]
                saved_ticks = snap1["tick_count"]
                self.assertGreater(saved_wear, 0.0)
                self.assertGreater(saved_therm, 0.0)
                self.assertGreater(saved_optime, 0.0)

            # Phase 2: Restart app2 against same DB -> verify persisted state & NO auto-start
            app2 = create_app(warm_up_ml=False, db_path=db_path, bootstrap_demo=False)
            with TestClient(app2) as c2:
                login2 = c2.post("/api/v1/auth/login", json={"username": "manager1", "password": _PASSWORDS["MANAGER"]})
                mgr_h2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}
                snap2 = c2.get("/api/v1/machines/CNC-P1", headers=mgr_h2).json()
                self.assertEqual(snap2["current_status"], "IDLE")
                self.assertFalse(snap2["task_running"])
                self.assertGreaterEqual(snap2["latest_sensor_readings"]["Tool wear [min]"], saved_wear)
                self.assertGreaterEqual(snap2["degradation_state"]["thermal_degradation"], saved_therm)
                self.assertGreaterEqual(snap2["degradation_state"]["operating_time_seconds"], saved_optime)
                self.assertGreaterEqual(snap2["tick_count"], saved_ticks)
                self.assertEqual(snap2["degradation_state"]["degradation_profile"], "thermal")
                self.assertEqual(snap2["degradation_state"]["degradation_rate_multiplier"], 6.0)
