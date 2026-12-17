"""Comprehensive REST API and closed-loop backend tests using unittest."""

from __future__ import annotations

import asyncio
import json
import threading
import unittest

from fastapi.testclient import TestClient
import httpx

from backend.database.initialization import bootstrap_demo_users
from backend.main import create_app


_TEST_PASSWORDS = {
    "MANAGER": "mgr-test-pass",
    "WORKER": "wrk-test-pass",
    "TECHNICIAN": "tech-test-pass",
}


def _setup_auth_headers(client: TestClient, app) -> dict[str, dict[str, str]]:
    bootstrap_demo_users(app.state.db_manager, passwords_by_role=_TEST_PASSWORDS)
    headers: dict[str, dict[str, str]] = {}
    for key, uname, pwd in (
        ("manager", "manager1", _TEST_PASSWORDS["MANAGER"]),
        ("worker1", "worker1", _TEST_PASSWORDS["WORKER"]),
        ("tech1", "tech1", _TEST_PASSWORDS["TECHNICIAN"]),
    ):
        resp = client.post("/api/v1/auth/login", json={"username": uname, "password": pwd})
        assert resp.status_code == 200, resp.text
        headers[key] = {"Authorization": f"Bearer {resp.json()['access_token']}"}
    return headers


def _assign_tech_and_log_inspection(
    client: TestClient,
    app,
    headers: dict[str, dict[str, str]],
    machine_id: str,
) -> None:
    tech = app.state.users_repo.get_by_login("tech1")
    assign_resp = client.post(
        "/api/v1/assignments",
        json={"machine_id": machine_id, "technician_id": tech["user_id"]},
        headers=headers["manager"],
    )
    assert assign_resp.status_code == 201, assign_resp.text

    reqs = client.get(
        f"/api/v1/maintenance/requests?machine_id={machine_id}",
        headers=headers["tech1"],
    ).json()
    open_reqs = [r for r in reqs if r["status"] not in ("COMPLETED", "CANCELLED")]
    if not open_reqs:
        created = client.post(
            "/api/v1/maintenance/requests",
            json={
                "machine_id": machine_id,
                "issue_category": "INSPECTION",
                "issue_description": "Scheduled maintenance inspection",
                "priority": "HIGH",
            },
            headers=headers["manager"],
        )
        assert created.status_code == 201, created.text
        req_id = created.json()["request_id"]
        client.post(
            f"/api/v1/maintenance/requests/{req_id}/assign",
            json={"technician_id": tech["user_id"]},
            headers=headers["manager"],
        )
    else:
        req_id = open_reqs[0]["request_id"]

    rec = client.post(
        f"/api/v1/maintenance/requests/{req_id}/records",
        json={
            "inspection_notes": "Spindle and bearings inspected",
            "diagnosed_issue": "Verified safe for recovery",
            "maintenance_performed": "Replaced worn insert and cleared chips",
            "tool_replaced": True,
            "awaiting_recovery": True,
        },
        headers=headers["tech1"],
    )
    assert rec.status_code == 201, rec.text


def _mock_predictor_seq(probs: list[float]):
    idx = 0

    def _predict(_readings: dict) -> dict:
        nonlocal idx
        p = probs[min(idx, len(probs) - 1)]
        idx += 1
        return {
            "prediction": 1 if p >= 50.0 else 0,
            "failure_probability": p,
            "status": "FAILURE DETECTED" if p >= 50.0 else "NORMAL",
        }

    return _predict


def _mock_explainer(readings: dict) -> dict:
    return {
        "base_value": -2.5,
        "model_margin": -1.5,
        "shap_probability": 18.24,
        "contributions": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 0.4,
                "abs_shap_value": 0.4,
                "direction": "increases_risk",
                "impact_share_pct": 50.0,
                "impact_level": "high",
            }
        ],
        "top_contributors": [
            {
                "feature": "Torque [Nm]",
                "value": readings["Torque [Nm]"],
                "shap_value": 0.4,
                "abs_shap_value": 0.4,
                "direction": "increases_risk",
                "impact_share_pct": 50.0,
                "impact_level": "high",
            }
        ],
        "raw_encoded_contributions": {},
        "disclaimer": "Mock TreeSHAP explanation",
    }


class TestBackendLifecycleAndDocs(unittest.TestCase):
    def test_lifespan_startup_shutdown_and_openapi_docs(self) -> None:
        app = create_app(warm_up_ml=False, max_machines=5, db_path=":memory:", bootstrap_demo=False)
        with TestClient(app) as client:
            headers = _setup_auth_headers(client, app)
            manager = app.state.machine_manager
            self.assertIsNotNone(manager)

            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "ok")

            sys_status = client.get("/api/v1/system/status", headers=headers["manager"])
            self.assertEqual(sys_status.status_code, 200)
            self.assertEqual(sys_status.json()["max_machines"], 5)

            scenarios = client.get("/api/v1/system/scenarios", headers=headers["manager"])
            self.assertEqual(scenarios.status_code, 200)
            names = {s["name"] for s in scenarios.json()["scenarios"]}
            self.assertEqual(
                names,
                {
                    "normal",
                    "increasing_tool_wear",
                    "high_torque",
                    "temperature_stress",
                    "combined_stress",
                },
            )

            self.assertEqual(client.get("/docs").status_code, 200)
            self.assertEqual(client.get("/redoc").status_code, 200)
            openapi = client.get("/openapi.json")
            self.assertEqual(openapi.status_code, 200)
            self.assertIn("/api/v1/predict", openapi.json()["paths"])

            reg = client.post(
                "/api/v1/machines",
                json={
                    "machine_id": "CNC-LIFE",
                    "machine_type": "M",
                    "scenario": "normal",
                    "tick_interval": 0.05,
                    "ai_enabled": False,
                },
                headers=headers["manager"],
            )
            self.assertEqual(reg.status_code, 201)
            self.assertEqual(
                client.post("/api/v1/machines/CNC-LIFE/start", headers=headers["manager"]).status_code,
                200,
            )
            self.assertTrue(manager.is_task_running("CNC-LIFE"))

        self.assertFalse(app.state.machine_manager.is_task_running("CNC-LIFE"))


class TestBackendMachineManagementAndValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(warm_up_ml=False, max_machines=2, db_path=":memory:", bootstrap_demo=False)
        self.client_cm = TestClient(self.app)
        self.client = self.client_cm.__enter__()
        self.headers = _setup_auth_headers(self.client, self.app)

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)

    def test_crud_lifecycle_validation_and_capacity(self) -> None:
        mgr_h = self.headers["manager"]
        tech_h = self.headers["tech1"]

        r1 = self.client.post(
            "/api/v1/machines",
            json={
                "machine_id": "CNC-001",
                "machine_type": "M",
                "scenario": "normal",
                "tick_interval": 0.05,
                "ai_enabled": False,
            },
            headers=mgr_h,
        )
        self.assertEqual(r1.status_code, 201)
        body1 = r1.json()
        self.assertEqual(body1["machine_id"], "CNC-001")
        self.assertEqual(body1["current_status"], "IDLE")
        self.assertEqual(body1["shap_explanation_status"], "disabled")

        dup = self.client.post(
            "/api/v1/machines",
            json={"machine_id": "CNC-001", "machine_type": "M"},
            headers=mgr_h,
        )
        self.assertEqual(dup.status_code, 409)
        self.assertEqual(dup.json()["error_code"], "DUPLICATE_MACHINE")

        self.assertEqual(
            self.client.post(
                "/api/v1/machines",
                json={"machine_id": "bad id!", "machine_type": "M"},
                headers=mgr_h,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/machines",
                json={"machine_id": "CNC-BAD", "machine_type": "Z"},
                headers=mgr_h,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/machines",
                json={"machine_id": "CNC-BAD2", "scenario": "unknown_mode"},
                headers=mgr_h,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/machines",
                json={"machine_id": "CNC-BAD3", "tick_interval": -1.0},
                headers=mgr_h,
            ).status_code,
            422,
        )

        self.assertEqual(
            self.client.post(
                "/api/v1/machines",
                json={"machine_id": "CNC-002", "machine_type": "L", "ai_enabled": False},
                headers=mgr_h,
            ).status_code,
            201,
        )
        cap = self.client.post(
            "/api/v1/machines",
            json={"machine_id": "CNC-003", "machine_type": "H"},
            headers=mgr_h,
        )
        self.assertEqual(cap.status_code, 429)

        listing = self.client.get("/api/v1/machines", headers=mgr_h)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json()), 2)
        self.assertEqual(self.client.get("/api/v1/machines/CNC-001", headers=mgr_h).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/machines/CNC-404", headers=mgr_h).status_code, 404)

        self.assertEqual(self.client.post("/api/v1/machines/CNC-001/start", headers=mgr_h).status_code, 200)
        self.assertEqual(
            self.client.post(
                "/api/v1/machines/CNC-001/slow", json={"speed_factor": 1.5}, headers=mgr_h
            ).status_code,
            422,
        )
        slow_res = self.client.post(
            "/api/v1/machines/CNC-001/slow", json={"speed_factor": 0.5}, headers=mgr_h
        )
        self.assertEqual(slow_res.status_code, 200)
        self.assertEqual(slow_res.json()["current_status"], "SLOWED")

        self.assertEqual(
            self.client.post("/api/v1/machines/CNC-001/maintenance", headers=mgr_h).status_code,
            409,
        )

        self.assertEqual(
            self.client.post(
                "/api/v1/machines/CNC-001/stop",
                json={"emergency": False, "reason": "Shift end", "stop_task": True},
                headers=mgr_h,
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post("/api/v1/machines/CNC-001/stop", headers=mgr_h).status_code, 409)

        maint = self.client.post("/api/v1/machines/CNC-001/maintenance", headers=mgr_h)
        self.assertEqual(maint.status_code, 200)
        self.assertEqual(maint.json()["current_status"], "MAINTENANCE")

        # Manager recovery rejected (403); assigned technician with inspection record succeeds (200)
        self.assertEqual(
            self.client.post("/api/v1/machines/CNC-001/recover", json={}, headers=mgr_h).status_code,
            403,
        )
        _assign_tech_and_log_inspection(self.client, self.app, self.headers, "CNC-001")
        rec = self.client.post(
            "/api/v1/machines/CNC-001/recover",
            json={"reset_tool_wear": True, "confirm_recovery": True},
            headers=tech_h,
        )
        self.assertEqual(rec.status_code, 200)
        self.assertEqual(rec.json()["current_status"], "IDLE")

        scen = self.client.patch(
            "/api/v1/machines/CNC-001/scenario", json={"scenario": "high_torque"}, headers=mgr_h
        )
        self.assertEqual(scen.status_code, 200)
        self.assertEqual(scen.json()["scenario"], "high_torque")

        self.assertEqual(self.client.delete("/api/v1/machines/CNC-001", headers=mgr_h).status_code, 204)
        self.assertEqual(self.client.get("/api/v1/machines/CNC-001", headers=mgr_h).status_code, 404)


class TestBackendClosedLoopTelemetryAndManualPredict(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app(warm_up_ml=False, max_machines=10, db_path=":memory:", bootstrap_demo=False)
        self.client_cm = TestClient(self.app)
        self.client = self.client_cm.__enter__()
        self.headers = _setup_auth_headers(self.client, self.app)

    def tearDown(self) -> None:
        self.client_cm.__exit__(None, None, None)

    def test_manual_predict_does_not_alter_registered_machines(self) -> None:
        mgr_h = self.headers["manager"]
        self.client.post(
            "/api/v1/machines",
            json={"machine_id": "CNC-SAFE", "machine_type": "L", "ai_enabled": False},
            headers=mgr_h,
        )
        before = self.client.get("/api/v1/machines/CNC-SAFE", headers=mgr_h).json()

        payload = {
            "Type": "M",
            "Air temperature [K]": 303.2,
            "Process temperature [K]": 312.5,
            "Rotational speed [rpm]": 1350,
            "Torque [Nm]": 66.0,
            "Tool wear [min]": 220,
            "include_shap": True,
        }
        res = self.client.post("/api/v1/predict", json=payload, headers=mgr_h)
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertIn(body["risk_level"], {"NORMAL", "WARNING", "CRITICAL", "EMERGENCY"})
        self.assertEqual(body["explanation_status"], "available")
        self.assertEqual(len(body["explanation"]["contributions"]), 6)

        payload["include_shap"] = False
        res_no_shap = self.client.post("/api/v1/predict", json=payload, headers=mgr_h)
        self.assertEqual(res_no_shap.status_code, 200)
        self.assertEqual(res_no_shap.json()["explanation_status"], "disabled")
        self.assertIsNone(res_no_shap.json()["explanation"])

        bad_payload = dict(payload)
        bad_payload["Type"] = "X"
        self.assertEqual(self.client.post("/api/v1/predict", json=bad_payload, headers=mgr_h).status_code, 422)

        after = self.client.get("/api/v1/machines/CNC-SAFE", headers=mgr_h).json()
        self.assertEqual(before["current_status"], after["current_status"])
        self.assertEqual(before["tick_count"], after["tick_count"])

    def test_deterministic_slowdown_lockout_recovery_and_histories(self) -> None:
        mgr_h = self.headers["manager"]
        tech_h = self.headers["tech1"]
        manager = self.app.state.machine_manager
        machines_repo = self.app.state.machines_repo

        manager.register_machine(
            "CNC-SLOW",
            "Slow Mill",
            machine_type="M",
            tick_interval_seconds=0.05,
            predictor_fn=_mock_predictor_seq([62.0, 64.0, 65.0]),
            explainer_fn=_mock_explainer,
            critical_confirm_ticks=2,
        )
        machines_repo.upsert_machine(
            machine_id="CNC-SLOW",
            machine_name="Slow Mill",
            machine_type="M",
            scenario="normal",
            tick_interval=0.05,
            seed=42,
            max_history=500,
            ai_enabled=True,
            control_enabled=True,
            shap_enabled=True,
            critical_confirm_ticks=2,
            recovery_confirm_ticks=3,
        )
        manager.register_machine(
            "CNC-EMG",
            "Emergency Mill",
            machine_type="H",
            tick_interval_seconds=0.05,
            predictor_fn=_mock_predictor_seq([15.0, 91.0, 5.0]),
            explainer_fn=_mock_explainer,
        )
        machines_repo.upsert_machine(
            machine_id="CNC-EMG",
            machine_name="Emergency Mill",
            machine_type="H",
            scenario="normal",
            tick_interval=0.05,
            seed=42,
            max_history=500,
            ai_enabled=True,
            control_enabled=True,
            shap_enabled=True,
            critical_confirm_ticks=2,
            recovery_confirm_ticks=3,
        )

        async def _drive():
            await manager.start_machine("CNC-SLOW", max_ticks=3)
            await manager.start_machine("CNC-EMG", max_ticks=3)
            while manager.is_task_running("CNC-SLOW") or manager.is_task_running("CNC-EMG"):
                await asyncio.sleep(0.01)
            await manager._get_entry("CNC-SLOW").engine.cleanup_async(wait_timeout=1.0)
            await manager._get_entry("CNC-EMG").engine.cleanup_async(wait_timeout=1.0)

        self.client.portal.call(_drive)

        slow_st = self.client.get("/api/v1/machines/CNC-SLOW", headers=mgr_h).json()
        self.assertEqual(slow_st["current_status"], "SLOWED")
        self.assertTrue(slow_st["ai_slowed"])

        emg_st = self.client.get("/api/v1/machines/CNC-EMG", headers=mgr_h).json()
        self.assertEqual(emg_st["current_status"], "STOPPED")
        self.assertTrue(emg_st["emergency_lockout"])
        self.assertEqual(emg_st["risk_level"], "EMERGENCY")
        wear_before_recovery = emg_st["latest_sensor_readings"]["Tool wear [min]"]
        self.assertGreater(wear_before_recovery, 0.0)

        locked_start = self.client.post("/api/v1/machines/CNC-EMG/start", headers=mgr_h)
        self.assertEqual(locked_start.status_code, 409)

        tel = self.client.get("/api/v1/machines/CNC-EMG/telemetry", headers=mgr_h)
        self.assertEqual(tel.status_code, 200)
        self.assertEqual(tel.json()["readings"]["Rotational speed [rpm]"], 0.0)

        tel_hist = self.client.get("/api/v1/machines/CNC-EMG/telemetry/history?limit=2", headers=mgr_h)
        self.assertEqual(tel_hist.status_code, 200)
        self.assertEqual(len(tel_hist.json()["items"]), 2)
        self.assertEqual(tel_hist.json()["total_available"], 3)

        pred = self.client.get("/api/v1/machines/CNC-EMG/prediction", headers=mgr_h)
        self.assertEqual(pred.status_code, 200)
        self.assertEqual(pred.json()["prediction_freshness"], "current")

        pred_hist = self.client.get("/api/v1/machines/CNC-EMG/prediction/history?limit=2", headers=mgr_h)
        self.assertEqual(pred_hist.status_code, 200)
        self.assertEqual(len(pred_hist.json()["items"]), 2)

        expl = self.client.get("/api/v1/machines/CNC-EMG/explanation", headers=mgr_h)
        self.assertEqual(expl.status_code, 200)
        self.assertEqual(expl.json()["shap_explanation_status"], "available")
        self.assertEqual(expl.json()["explanation_tick"], expl.json()["prediction_tick"])

        ctrl_hist = self.client.get("/api/v1/machines/CNC-EMG/control/history?limit=10", headers=mgr_h)
        self.assertEqual(ctrl_hist.status_code, 200)
        actions = [item["executed_action"] for item in ctrl_hist.json()["items"]]
        self.assertIn("EMERGENCY_STOP", actions)

        summary = self.client.get("/api/v1/system/summary", headers=mgr_h).json()
        self.assertEqual(summary["total_registered_machines"], 2)
        self.assertEqual(summary["slowed_machines"], 1)
        self.assertEqual(summary["stopped_machines"], 1)
        self.assertEqual(summary["emergency_lockout_machines"], 1)

        self.assertEqual(self.client.post("/api/v1/machines/CNC-EMG/maintenance", headers=mgr_h).status_code, 200)
        _assign_tech_and_log_inspection(self.client, self.app, self.headers, "CNC-EMG")
        rec = self.client.post(
            "/api/v1/machines/CNC-EMG/recover",
            json={"reset_tool_wear": False, "confirm_recovery": True},
            headers=tech_h,
        ).json()
        self.assertEqual(rec["current_status"], "IDLE")
        self.assertFalse(rec["emergency_lockout"])
        self.assertEqual(rec["latest_sensor_readings"]["Tool wear [min]"], wear_before_recovery)

    def test_pending_and_error_shap_status_never_misrepresent_older_explanations(self) -> None:
        mgr_h = self.headers["manager"]
        manager = self.app.state.machine_manager
        shap_entered = threading.Event()
        release_shap = threading.Event()

        def blocking_shap(readings: dict) -> dict:
            shap_entered.set()
            release_shap.wait(timeout=3.0)
            return _mock_explainer(readings)

        def broken_shap(_readings: dict) -> dict:
            raise RuntimeError("Simulated SHAP fault")

        manager.register_machine(
            "CNC-PEND",
            "Pending SHAP",
            tick_interval_seconds=0.05,
            predictor_fn=_mock_predictor_seq([10.0, 12.0]),
            explainer_fn=blocking_shap,
        )
        manager.register_machine(
            "CNC-SHAP-ERR",
            "Error SHAP",
            tick_interval_seconds=0.05,
            predictor_fn=_mock_predictor_seq([10.0]),
            explainer_fn=broken_shap,
        )

        async def _step_pending():
            await manager.step_machine("CNC-PEND")
            await asyncio.to_thread(shap_entered.wait, 2.0)

        try:
            self.client.portal.call(_step_pending)
            expl_pending = self.client.get("/api/v1/machines/CNC-PEND/explanation", headers=mgr_h).json()
            self.assertEqual(expl_pending["shap_explanation_status"], "pending")
            self.assertIsNone(expl_pending["explanation"])
            self.assertIsNone(expl_pending["explanation_tick"])
        finally:
            release_shap.set()

        self.client.portal.call(
            lambda: manager._get_entry("CNC-PEND").engine.cleanup_async(wait_timeout=1.0)
        )
        expl_done = self.client.get("/api/v1/machines/CNC-PEND/explanation", headers=mgr_h).json()
        self.assertEqual(expl_done["shap_explanation_status"], "available")
        self.assertEqual(expl_done["explanation_tick"], 1)

        self.client.portal.call(lambda: manager.step_machine("CNC-SHAP-ERR"))
        self.client.portal.call(
            lambda: manager._get_entry("CNC-SHAP-ERR").engine.cleanup_async(wait_timeout=1.0)
        )
        expl_err = self.client.get("/api/v1/machines/CNC-SHAP-ERR/explanation", headers=mgr_h).json()
        self.assertEqual(expl_err["shap_explanation_status"], "error")
        self.assertIsNone(expl_err["explanation"])
        self.assertIn("Simulated SHAP fault", expl_err["explanation_error"])

    def test_real_xgboost_integration_via_rest_api(self) -> None:
        mgr_h = self.headers["manager"]
        r1 = self.client.post(
            "/api/v1/machines",
            json={
                "machine_id": "CNC-REAL-1",
                "machine_type": "L",
                "scenario": "normal",
                "seed": 1,
                "tick_interval": 0.01,
            },
            headers=mgr_h,
        )
        r2 = self.client.post(
            "/api/v1/machines",
            json={
                "machine_id": "CNC-REAL-2",
                "machine_type": "H",
                "scenario": "combined_stress",
                "seed": 3,
                "tick_interval": 0.01,
            },
            headers=mgr_h,
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 201)

        self.client.post("/api/v1/machines/CNC-REAL-1/start", json={"max_ticks": 6}, headers=mgr_h)
        self.client.post("/api/v1/machines/CNC-REAL-2/start", json={"max_ticks": 6}, headers=mgr_h)

        manager = self.app.state.machine_manager

        async def _wait_done():
            while manager.is_task_running("CNC-REAL-1") or manager.is_task_running("CNC-REAL-2"):
                await asyncio.sleep(0.01)
            await manager._get_entry("CNC-REAL-1").engine.cleanup_async(wait_timeout=1.0)
            await manager._get_entry("CNC-REAL-2").engine.cleanup_async(wait_timeout=1.0)

        self.client.portal.call(_wait_done)

        m1 = self.client.get("/api/v1/machines/CNC-REAL-1", headers=mgr_h).json()
        m2 = self.client.get("/api/v1/machines/CNC-REAL-2", headers=mgr_h).json()
        self.assertEqual(m1["current_status"], "RUNNING")
        self.assertIn(m2["current_status"], {"SLOWED", "STOPPED"})
        json.dumps(m1, allow_nan=False)
        json.dumps(m2, allow_nan=False)


class TestBackendConcurrentRequestsAsync(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_api_requests_and_start_stop_safety(self) -> None:
        app = create_app(warm_up_ml=False, max_machines=10, db_path=":memory:", bootstrap_demo=False)
        async with app.router.lifespan_context(app):
            bootstrap_demo_users(app.state.db_manager, passwords_by_role=_TEST_PASSWORDS)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
                login_resp = await ac.post(
                    "/api/v1/auth/login",
                    json={"username": "manager1", "password": _TEST_PASSWORDS["MANAGER"]},
                )
                mgr_h = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

                await asyncio.gather(
                    *(
                        ac.post(
                            "/api/v1/machines",
                            json={
                                "machine_id": f"CNC-{idx:03d}",
                                "machine_type": "M",
                                "tick_interval": 0.02,
                                "ai_enabled": False,
                            },
                            headers=mgr_h,
                        )
                        for idx in range(1, 5)
                    )
                )

                starts = await asyncio.gather(
                    ac.post("/api/v1/machines/CNC-001/start", headers=mgr_h),
                    ac.post("/api/v1/machines/CNC-001/start", headers=mgr_h),
                    ac.post("/api/v1/machines/CNC-002/start", headers=mgr_h),
                    ac.post("/api/v1/machines/CNC-003/start", headers=mgr_h),
                    ac.post("/api/v1/machines/CNC-004/start", headers=mgr_h),
                )
                for resp in starts:
                    self.assertEqual(resp.status_code, 200)

                results = await asyncio.gather(
                    ac.get("/api/v1/machines", headers=mgr_h),
                    ac.get("/api/v1/system/summary", headers=mgr_h),
                    ac.post("/api/v1/machines/CNC-002/stop", json={"stop_task": True}, headers=mgr_h),
                    ac.delete("/api/v1/machines/CNC-004", headers=mgr_h),
                )
                self.assertEqual(results[0].status_code, 200)
                self.assertEqual(results[1].status_code, 200)
                self.assertEqual(results[2].status_code, 200)
                self.assertEqual(results[3].status_code, 204)


if __name__ == "__main__":
    unittest.main()
