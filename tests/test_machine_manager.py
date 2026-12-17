"""Phase 3 unit tests for multi-machine concurrent simulation management."""

from __future__ import annotations

import asyncio
import unittest

from simulation import (
    DuplicateMachineError,
    InvalidStateTransitionError,
    MachineManager,
    MachineNotFoundError,
    MachineState,
    SimulationScenario,
)


class TestMachineManager(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.manager = MachineManager()

    async def asyncTearDown(self) -> None:
        await self.manager.shutdown()

    async def test_register_duplicate_and_unknown_machine_errors(self) -> None:
        status = self.manager.register_machine("CNC-001", "Mill 1", machine_type="M")
        self.assertEqual(status["machine_id"], "CNC-001")
        self.assertEqual(status["current_status"], "IDLE")

        with self.assertRaises(DuplicateMachineError):
            self.manager.register_machine("CNC-001", "Duplicate Mill")

        with self.assertRaises(ValueError):
            self.manager.register_machine("   ", "Blank ID")

        with self.assertRaises(MachineNotFoundError):
            self.manager.get_machine_status("CNC-999")
        with self.assertRaises(MachineNotFoundError):
            await self.manager.start_machine("CNC-999")
        with self.assertRaises(MachineNotFoundError):
            await self.manager.stop_machine("CNC-999")
        with self.assertRaises(MachineNotFoundError):
            await self.manager.remove_machine("CNC-999")

    async def test_three_machines_run_concurrently_and_independently(self) -> None:
        self.manager.register_machine(
            "CNC-001", "Mill Alpha", machine_type="L",
            scenario=SimulationScenario.NORMAL, seed=11, tick_interval_seconds=0.01,
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-002", "Mill Beta", machine_type="M",
            scenario=SimulationScenario.HIGH_TORQUE, seed=22, tick_interval_seconds=0.01,
            control_enabled=False,
        )
        self.manager.register_machine(
            "CNC-003", "Mill Gamma", machine_type="H",
            scenario=SimulationScenario.COMBINED_STRESS, seed=33, tick_interval_seconds=0.01,
            control_enabled=False,
        )

        # Start all three concurrently.
        await asyncio.gather(
            self.manager.start_machine("CNC-001", session_id="s1"),
            self.manager.start_machine("CNC-002", session_id="s2"),
            self.manager.start_machine("CNC-003", session_id="s3"),
        )

        await asyncio.sleep(0.08)

        statuses = {s["machine_id"]: s for s in self.manager.get_all_machines_status()}
        self.assertEqual(set(statuses.keys()), {"CNC-001", "CNC-002", "CNC-003"})

        for mid, s in statuses.items():
            self.assertEqual(s["current_status"], MachineState.RUNNING.value)
            self.assertTrue(s["task_running"], f"{mid} task should be running")
            self.assertGreater(s["tick_count"], 1)

        # Readings evolved independently across scenarios.
        self.assertGreater(statuses["CNC-002"]["torque"], statuses["CNC-001"]["torque"])
        self.assertGreater(statuses["CNC-003"]["tool_wear"], statuses["CNC-001"]["tool_wear"])

    async def test_stopping_or_removing_one_machine_does_not_affect_others(self) -> None:
        for idx, mid in enumerate(["CNC-001", "CNC-002", "CNC-003"], start=1):
            self.manager.register_machine(
                mid, f"Mill {idx}", machine_type="M",
                scenario=SimulationScenario.INCREASING_TOOL_WEAR,
                seed=idx * 10, tick_interval_seconds=0.01,
                control_enabled=False,
            )

        await asyncio.gather(
            self.manager.start_machine("CNC-001"),
            self.manager.start_machine("CNC-002"),
            self.manager.start_machine("CNC-003"),
        )
        await asyncio.sleep(0.05)

        # Stop CNC-001 (while keeping its cooling loop active) and verify others continue.
        await self.manager.stop_machine("CNC-001", reason="Planned check")
        s1_at_stop = self.manager.get_machine_status("CNC-001")
        s2_before = self.manager.get_machine_status("CNC-002")
        s3_before = self.manager.get_machine_status("CNC-003")

        await asyncio.sleep(0.06)
        s1_after = self.manager.get_machine_status("CNC-001")
        s2_after = self.manager.get_machine_status("CNC-002")
        s3_after = self.manager.get_machine_status("CNC-003")

        self.assertEqual(s1_after["current_status"], MachineState.STOPPED.value)
        self.assertEqual(s1_after["rotational_speed"], 0.0)
        self.assertEqual(s1_after["tool_wear"], s1_at_stop["tool_wear"])

        self.assertEqual(s2_after["current_status"], MachineState.RUNNING.value)
        self.assertEqual(s3_after["current_status"], MachineState.RUNNING.value)
        self.assertGreater(s2_after["tick_count"], s2_before["tick_count"])
        self.assertGreater(s3_after["tick_count"], s3_before["tick_count"])
        self.assertGreater(s2_after["tool_wear"], s2_before["tool_wear"])

        # Remove CNC-001 completely; CNC-002 and CNC-003 must remain active.
        removed = await self.manager.remove_machine("CNC-001")
        self.assertEqual(removed["machine_id"], "CNC-001")
        self.assertEqual(self.manager.list_machine_ids(), ["CNC-002", "CNC-003"])
        self.assertTrue(self.manager.is_task_running("CNC-002"))
        self.assertTrue(self.manager.is_task_running("CNC-003"))

    async def test_duplicate_start_requests_do_not_spawn_duplicate_tasks(self) -> None:
        self.manager.register_machine(
            "CNC-001", "Mill 1", tick_interval_seconds=0.02
        )

        # Fire multiple concurrent start calls at once.
        results = await asyncio.gather(
            self.manager.start_machine("CNC-001"),
            self.manager.start_machine("CNC-001"),
            self.manager.start_machine("CNC-001"),
        )
        task_ref = self.manager._machines["CNC-001"].task
        self.assertIsNotNone(task_ref)
        self.assertFalse(task_ref.done())
        for res in results:
            self.assertEqual(res["current_status"], MachineState.RUNNING.value)
            self.assertTrue(res["task_running"])

        # Subsequent duplicate start still reuses the exact same task.
        await self.manager.start_machine("CNC-001")
        self.assertIs(self.manager._machines["CNC-001"].task, task_ref)

    async def test_concurrent_operations_and_emergency_recovery(self) -> None:
        self.manager.register_machine("CNC-001", "Mill 1", tick_interval_seconds=0.01)
        self.manager.register_machine("CNC-002", "Mill 2", tick_interval_seconds=0.01)

        await self.manager.start_machine("CNC-001")
        await self.manager.start_machine("CNC-002")
        await asyncio.sleep(0.03)

        # Concurrent speed reduction on CNC-001 and emergency stop on CNC-002.
        await asyncio.gather(
            self.manager.reduce_machine_speed("CNC-001", speed_factor=0.5),
            self.manager.stop_machine("CNC-002", emergency=True, reason="Overload"),
        )

        s1 = self.manager.get_machine_status("CNC-001")
        s2 = self.manager.get_machine_status("CNC-002")
        self.assertEqual(s1["current_status"], MachineState.SLOWED.value)
        self.assertEqual(s2["current_status"], MachineState.STOPPED.value)
        self.assertTrue(s2["emergency_lockout"])

        # Locked-out machine cannot start until maintenance + recovery approval.
        with self.assertRaises(InvalidStateTransitionError):
            await self.manager.start_machine("CNC-002")

        await self.manager.enter_maintenance("CNC-002")
        await self.manager.approve_recovery("CNC-002", notes="Checked bearings", reset_tool_wear=True)
        await self.manager.start_machine("CNC-002")
        self.assertEqual(
            self.manager.get_machine_status("CNC-002")["current_status"],
            MachineState.RUNNING.value,
        )

    async def test_error_isolation_across_machines(self) -> None:
        def failing_callback(snapshot: dict) -> None:
            if snapshot["status"]["tick_count"] >= 2:
                raise RuntimeError("Simulated sensor fault")

        self.manager.register_machine(
            "CNC-ERR", "Faulty Mill", tick_interval_seconds=0.01, on_tick=failing_callback
        )
        self.manager.register_machine(
            "CNC-OK", "Healthy Mill", tick_interval_seconds=0.01
        )

        await asyncio.gather(
            self.manager.start_machine("CNC-ERR"),
            self.manager.start_machine("CNC-OK"),
        )

        # Wait deterministically (bounded) for CNC-ERR to fail/stop and CNC-OK to advance > 3 ticks,
        # avoiding Windows 15.6ms timer granularity flakiness from a fixed 80ms sleep.
        deadline = asyncio.get_running_loop().time() + 3.0
        while asyncio.get_running_loop().time() < deadline:
            err_status = self.manager.get_machine_status("CNC-ERR")
            ok_status = self.manager.get_machine_status("CNC-OK")
            if not err_status["task_running"] and ok_status["tick_count"] > 3:
                break
            await asyncio.sleep(0.02)

        err_status = self.manager.get_machine_status("CNC-ERR")
        ok_status = self.manager.get_machine_status("CNC-OK")

        self.assertFalse(err_status["task_running"])
        self.assertIsNotNone(err_status["last_error"])
        self.assertIn("Simulated sensor fault", err_status["last_error"])

        # Healthy machine keeps running completely unaffected.
        self.assertTrue(ok_status["task_running"])
        self.assertIsNone(ok_status["last_error"])
        self.assertGreater(ok_status["tick_count"], 3)


if __name__ == "__main__":
    unittest.main()
