"""CNC machine digital twin simulation package (Phases 2 & 3)."""

from simulation.cnc_machine import (
    ALLOWED_TRANSITIONS,
    CNCMachine,
    InvalidStateTransitionError,
    MachineState,
    VALID_MACHINE_TYPES,
)
from simulation.machine_manager import (
    DuplicateMachineError,
    MachineManager,
    MachineNotFoundError,
)
from simulation.sensor_generator import (
    AI4I_CALIBRATION,
    SensorGenerator,
    SimulationScenario,
)
from simulation.simulation_engine import (
    SimulationEngine,
    SingleMachineSimulationEngine,
)

__all__ = [
    "AI4I_CALIBRATION",
    "ALLOWED_TRANSITIONS",
    "CNCMachine",
    "DuplicateMachineError",
    "InvalidStateTransitionError",
    "MachineManager",
    "MachineNotFoundError",
    "MachineState",
    "SensorGenerator",
    "SimulationEngine",
    "SimulationScenario",
    "SingleMachineSimulationEngine",
    "VALID_MACHINE_TYPES",
]
