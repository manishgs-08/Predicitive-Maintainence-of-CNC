"""Phase 2 unit tests for the single CNC machine digital twin."""

from __future__ import annotations

import asyncio
import unittest

from simulation.cnc_machine import (
    CNCMachine,
    InvalidStateTransitionError,
    MachineState,
)
from simulation.sensor_generator import (
    AI4I_CALIBRATION,
    SensorGenerator,
    SimulationScenario,
)
from simulation.simulation_engine import SingleMachineSimulationEngine


class TestCNCMachineStateTransitions(unittest.TestCase):
    def test_initialization_and_type_validation(self) -> None:
        machine = CNCMachine(
            machine_id="CNC-001",
            machine_name="Mill Alpha",
            machine_type="m",
        )
        self.assertEqual(machine.machine_type, "M")
        self.assertEqual(machine.current_status, MachineState.IDLE)
        self.assertEqual(machine.rotational_speed, 0.0)
        self.assertFalse(machine.emergency_lockout)

        with self.assertRaises(ValueError):
            CNCMachine(machine_id="CNC-BAD", machine_name="Bad", machine_type="X")

        with self.assertRaises(ValueError):
            CNCMachine(machine_id="", machine_name="No ID", machine_type="M")

    def test_valid_lifecycle_transitions(self) -> None:
        machine = CNCMachine(machine_id="CNC-001", machine_name="Mill Alpha")

        self.assertEqual(machine.start(session_id="sess-1"), MachineState.RUNNING)
        self.assertEqual(machine.current_session_id, "sess-1")

        self.assertEqual(machine.reduce_speed(0.5), MachineState.SLOWED)
        self.assertEqual(machine.speed_factor, 0.5)

        self.assertEqual(machine.start(), MachineState.RUNNING)
        self.assertEqual(machine.speed_factor, 1.0)

        self.assertEqual(machine.stop(), MachineState.STOPPED)
        self.assertEqual(machine.rotational_speed, 0.0)
        self.assertEqual(machine.torque, 0.0)

        self.assertEqual(machine.enter_maintenance(), MachineState.MAINTENANCE)
        self.assertEqual(machine.approve_recovery(notes="Checked spindle"), MachineState.IDLE)

    def test_invalid_transitions_are_rejected(self) -> None:
        machine = CNCMachine(machine_id="CNC-001", machine_name="Mill Alpha")

        # Cannot reduce speed or approve recovery from IDLE.
        with self.assertRaises(InvalidStateTransitionError):
            machine.reduce_speed(0.5)
        with self.assertRaises(InvalidStateTransitionError):
            machine.approve_recovery()

        # Cannot enter maintenance directly while RUNNING or SLOWED.
        machine.start()
        with self.assertRaises(InvalidStateTransitionError):
            machine.enter_maintenance()
        with self.assertRaises(InvalidStateTransitionError):
            machine.start()  # RUNNING -> RUNNING invalid

        machine.reduce_speed(0.5)
        with self.assertRaises(InvalidStateTransitionError):
            machine.enter_maintenance()

        # Cannot stop twice or reduce speed while STOPPED.
        machine.stop()
        with self.assertRaises(InvalidStateTransitionError):
            machine.stop()
        with self.assertRaises(InvalidStateTransitionError):
            machine.reduce_speed(0.5)

    def test_emergency_lockout_and_recovery(self) -> None:
        machine = CNCMachine(machine_id="CNC-001", machine_name="Mill Alpha")
        machine.start()
        machine.update_sensors(
            air_temperature=302.0,
            process_temperature=312.5,
            rotational_speed=1400.0,
            torque=65.0,
            tool_wear=210.0,
        )

        machine.stop(emergency=True, reason="High failure risk")
        self.assertEqual(machine.current_status, MachineState.STOPPED)
        self.assertTrue(machine.emergency_lockout)
        self.assertTrue(machine.maintenance_required)
        self.assertEqual(machine.rotational_speed, 0.0)

        # Normal start must be rejected while emergency lockout is active.
        with self.assertRaises(InvalidStateTransitionError):
            machine.start()

        # Maintenance + recovery clears lockout and permits restart.
        machine.enter_maintenance()
        machine.approve_recovery(notes="Replaced tool", reset_tool_wear=True)
        self.assertFalse(machine.emergency_lockout)
        self.assertFalse(machine.maintenance_required)
        self.assertEqual(machine.tool_wear, 0.0)
        self.assertEqual(machine.current_status, MachineState.IDLE)
        self.assertEqual(machine.start(), MachineState.RUNNING)


class TestSensorGenerator(unittest.TestCase):
    def test_reproducibility_with_seed(self) -> None:
        m1 = CNCMachine(machine_id="CNC-001", machine_name="M1", machine_type="M")
        m2 = CNCMachine(machine_id="CNC-002", machine_name="M2", machine_type="M")
        m1.start()
        m2.start()

        g1 = SensorGenerator(seed=123)
        g2 = SensorGenerator(seed=123)

        seq1 = [g1.step(m1, scenario=SimulationScenario.NORMAL) for _ in range(10)]
        seq2 = [g2.step(m2, scenario=SimulationScenario.NORMAL) for _ in range(10)]
        self.assertEqual(seq1, seq2)

        # Different seed produces different stream.
        m3 = CNCMachine(machine_id="CNC-003", machine_name="M3", machine_type="M")
        m3.start()
        g3 = SensorGenerator(seed=999)
        seq3 = [g3.step(m3, scenario=SimulationScenario.NORMAL) for _ in range(10)]
        self.assertNotEqual(seq1, seq3)

    def test_model_input_keys_and_dataset_bounds(self) -> None:
        machine = CNCMachine(machine_id="CNC-001", machine_name="M1", machine_type="L")
        machine.start()
        gen = SensorGenerator(seed=42)

        expected_keys = {
            "Type",
            "Air temperature [K]",
            "Process temperature [K]",
            "Rotational speed [rpm]",
            "Torque [Nm]",
            "Tool wear [min]",
        }

        for scenario in SimulationScenario:
            m = CNCMachine(machine_id="CNC-T", machine_name="Test", machine_type="M")
            m.start()
            g = SensorGenerator(seed=42)
            for _ in range(25):
                reading = g.step(m, scenario=scenario)
                self.assertEqual(set(reading.keys()), expected_keys)
                self.assertGreaterEqual(
                    reading["Air temperature [K]"],
                    AI4I_CALIBRATION["Air temperature [K]"]["min"],
                )
                self.assertLessEqual(
                    reading["Air temperature [K]"],
                    AI4I_CALIBRATION["Air temperature [K]"]["max"],
                )
                self.assertGreaterEqual(
                    reading["Process temperature [K]"],
                    reading["Air temperature [K]"],
                )
                self.assertLessEqual(
                    reading["Process temperature [K]"],
                    AI4I_CALIBRATION["Process temperature [K]"]["max"],
                )
                self.assertGreaterEqual(
                    reading["Torque [Nm]"],
                    AI4I_CALIBRATION["Torque [Nm]"]["min"],
                )
                self.assertLessEqual(
                    reading["Torque [Nm]"],
                    AI4I_CALIBRATION["Torque [Nm]"]["max"],
                )
                self.assertGreaterEqual(reading["Tool wear [min]"], 0.0)
                self.assertLessEqual(
                    reading["Tool wear [min]"],
                    AI4I_CALIBRATION["Tool wear [min]"]["max"],
                )

    def test_scenario_trends_and_slowed_speed_reduction(self) -> None:
        def run_ticks(scenario: SimulationScenario, ticks: int = 20) -> CNCMachine:
            m = CNCMachine(machine_id="CNC-S", machine_name="Scenario", machine_type="M")
            m.start()
            g = SensorGenerator(seed=7)
            for _ in range(ticks):
                g.step(m, scenario=scenario)
            return m

        normal_m = run_ticks(SimulationScenario.NORMAL)
        wear_m = run_ticks(SimulationScenario.INCREASING_TOOL_WEAR)
        torque_m = run_ticks(SimulationScenario.HIGH_TORQUE)
        temp_m = run_ticks(SimulationScenario.TEMPERATURE_STRESS)
        combined_m = run_ticks(SimulationScenario.COMBINED_STRESS)

        self.assertGreater(wear_m.tool_wear, normal_m.tool_wear)
        self.assertGreater(torque_m.torque, normal_m.torque)
        self.assertLess(torque_m.rotational_speed, normal_m.rotational_speed)
        self.assertGreater(temp_m.air_temperature, normal_m.air_temperature)
        self.assertGreater(temp_m.process_temperature, normal_m.process_temperature)
        self.assertGreater(combined_m.torque, normal_m.torque)
        self.assertGreater(combined_m.tool_wear, normal_m.tool_wear)
        self.assertGreater(combined_m.process_temperature, normal_m.process_temperature)

        # SLOWED state reduces rotational speed relative to RUNNING.
        running_speed = normal_m.rotational_speed
        normal_m.reduce_speed(0.5)
        g = SensorGenerator(seed=7)
        for _ in range(5):
            g.step(normal_m, scenario=SimulationScenario.NORMAL)
        self.assertLess(normal_m.rotational_speed, running_speed * 0.75)

    def test_stop_pauses_tool_wear_and_cools_temperatures(self) -> None:
        machine = CNCMachine(machine_id="CNC-001", machine_name="Cooler", machine_type="M")
        machine.start()
        gen = SensorGenerator(seed=42)

        for _ in range(15):
            gen.step(machine, scenario=SimulationScenario.COMBINED_STRESS)

        wear_at_stop = machine.tool_wear
        proc_temp_at_stop = machine.process_temperature
        air_temp_at_stop = machine.air_temperature

        self.assertGreater(wear_at_stop, 0.0)
        self.assertGreater(proc_temp_at_stop, air_temp_at_stop)

        machine.stop()
        self.assertEqual(machine.rotational_speed, 0.0)
        self.assertEqual(machine.torque, 0.0)

        for _ in range(10):
            gen.step(machine, scenario=SimulationScenario.COMBINED_STRESS)
            self.assertEqual(machine.rotational_speed, 0.0)
            self.assertEqual(machine.torque, 0.0)
            self.assertEqual(machine.tool_wear, wear_at_stop)

        self.assertLess(machine.process_temperature, proc_temp_at_stop)
        self.assertGreaterEqual(machine.process_temperature, machine.air_temperature)


class TestSingleMachineSimulationEngine(unittest.IsolatedAsyncioTestCase):
    def test_engine_independence_between_instances(self) -> None:
        m1 = CNCMachine(machine_id="CNC-001", machine_name="Alpha")
        m2 = CNCMachine(machine_id="CNC-002", machine_name="Beta")
        m1.start()
        m2.start()

        e1 = SingleMachineSimulationEngine(m1, SensorGenerator(seed=10))
        e2 = SingleMachineSimulationEngine(m2, SensorGenerator(seed=10))

        for _ in range(5):
            e1.step()
            e2.step()

        m1.stop()
        wear_m1_stopped = m1.tool_wear

        for _ in range(5):
            e1.step()
            e2.step()

        self.assertEqual(m1.current_status, MachineState.STOPPED)
        self.assertEqual(m1.tool_wear, wear_m1_stopped)
        self.assertEqual(m2.current_status, MachineState.RUNNING)
        self.assertGreater(m2.tool_wear, wear_m1_stopped)

    async def test_async_engine_run_and_stop(self) -> None:
        machine = CNCMachine(machine_id="CNC-ASYNC", machine_name="Async Mill")
        machine.start()
        ticks_seen: list[int] = []

        engine = SingleMachineSimulationEngine(
            machine=machine,
            sensor_generator=SensorGenerator(seed=42),
            scenario=SimulationScenario.NORMAL,
            tick_interval_seconds=0.01,
            on_tick=lambda snap: ticks_seen.append(snap["status"]["tick_count"]),
        )

        snapshots = await engine.run(max_ticks=5)
        self.assertEqual(len(snapshots), 5)
        self.assertEqual(ticks_seen, [1, 2, 3, 4, 5])
        self.assertFalse(engine.is_loop_running)

        # Verify stop_engine stops an unbounded async loop cleanly.
        task = asyncio.create_task(engine.run())
        await asyncio.sleep(0.03)
        engine.stop_engine()
        await asyncio.wait_for(task, timeout=1.0)
        self.assertFalse(engine.is_loop_running)
        self.assertGreater(machine.tick_count, 5)


if __name__ == "__main__":
    unittest.main()
