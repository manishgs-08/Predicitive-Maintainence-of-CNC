import { useState } from 'react';
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Gauge,
  OctagonAlert,
  Play,
  Sliders,
  Square,
  Trash2,
  Wrench,
} from 'lucide-react';
import type {
  MachineResponse,
  MaintenanceRequest,
  ScenarioInfo,
  ShapExplanation,
  UserRole,
} from '../types/api';
import {
  buildGuidedLifecycle,
  formatNumber,
  formatProbability,
  formatScenarioLabel,
  kelvinToCelsius,
  LIFECYCLE_STAGES,
  normalizeReadings,
  type GuidedPrimaryAction,
} from '../utils/formatters';
import { MachineStateBadge, RiskLevelBadge } from './Badges';

export function GuidedLifecycleCard({
  machine,
  role,
  openRequest,
  hasInspectionForOpenRequest,
  explanation,
  scenarios,
  isAssignedToUser,
  busyAction,
  onPrimaryAction,
  onStop,
  onEmergencyStop,
  onManualSlow,
  onEnterMaintenance,
  onScenarioChange,
  onDegradationRateChange,
  onRemoveMachine,
}: {
  machine: MachineResponse;
  role: UserRole;
  openRequest?: MaintenanceRequest | null;
  hasInspectionForOpenRequest: boolean;
  explanation?: ShapExplanation | null;
  scenarios: ScenarioInfo[];
  isAssignedToUser: boolean;
  busyAction: string | null;
  onPrimaryAction: (action: GuidedPrimaryAction) => void;
  onStop: () => void;
  onEmergencyStop: () => void;
  onManualSlow: () => void;
  onEnterMaintenance: () => void;
  onScenarioChange: (scenario: string) => void;
  onDegradationRateChange?: (rate: number) => void;
  onRemoveMachine?: () => void;
}) {
  const [showAdvanced, setShowAdvanced] = useState(false);

  const guided = buildGuidedLifecycle({
    machine,
    role,
    openRequest,
    hasInspectionForOpenRequest,
    explanation,
    isAssignedToUser,
  });

  const readings = normalizeReadings(machine.latest_sensor_readings);
  const procC = kelvinToCelsius(readings.processTempK);

  const canModifyOps = role === 'MANAGER' || isAssignedToUser;
  const isRunningOrSlowed =
    machine.current_status === 'RUNNING' || machine.current_status === 'SLOWED';
  const canStop = canModifyOps && isRunningOrSlowed;
  const canEmergency =
    canModifyOps &&
    !machine.emergency_lockout &&
    machine.current_status !== 'STOPPED' &&
    machine.current_status !== 'MAINTENANCE';
  const canSlow =
    (role === 'MANAGER' || (role === 'TECHNICIAN' && isAssignedToUser)) && isRunningOrSlowed;
  const canEnterMaint =
    (role === 'MANAGER' || (role === 'TECHNICIAN' && isAssignedToUser)) &&
    (machine.current_status === 'IDLE' || machine.current_status === 'STOPPED');
  const canDelete =
    role === 'MANAGER' && !machine.emergency_lockout && machine.current_status !== 'MAINTENANCE';
  const isBusy = busyAction !== null;

  const primaryButtonClass =
    guided.primaryAction === 'start' || guided.primaryAction === 'approve_recovery'
      ? 'btn btn-success'
      : guided.primaryAction === 'enter_maintenance' || guided.primaryAction === 'log_inspection'
        ? 'btn btn-warning'
        : 'btn btn-primary';

  return (
    <div
      className="card"
      style={{
        borderLeft:
          machine.emergency_lockout || machine.risk_level === 'EMERGENCY'
            ? '4px solid var(--status-emergency)'
            : machine.risk_level === 'CRITICAL' || machine.current_status === 'SLOWED'
              ? '4px solid var(--status-critical)'
              : machine.risk_level === 'WARNING'
                ? '4px solid var(--status-warning)'
                : '4px solid var(--accent)',
      }}
    >
      <div className="card-header">
        <div>
          <h3 className="card-title">
            {machine.machine_name} (<span className="mono">{machine.machine_id}</span>)
          </h3>
          <p className="card-subtitle">
            Type {machine.machine_type} · {formatScenarioLabel(machine.scenario)} · Tick #
            {machine.tick_count} · Speed {Math.round(machine.speed_factor * 100)}%
          </p>
        </div>
        <div className="row-actions">
          <MachineStateBadge
            state={machine.current_status}
            emergencyLockout={machine.emergency_lockout}
          />
          <RiskLevelBadge risk={machine.risk_level} />
        </div>
      </div>

      {/* Continuous Lifecycle Stepper */}
      <div className="lifecycle-stepper" aria-label="Predictive Maintenance Lifecycle">
        {LIFECYCLE_STAGES.map((st, idx) => {
          const stateCls =
            idx < guided.stageIndex ? 'done' : idx === guided.stageIndex ? 'current' : '';
          return (
            <div key={st.id} className={`lifecycle-step ${stateCls}`}>
              {idx < guided.stageIndex ? <CheckCircle2 size={12} /> : <span>{idx + 1}.</span>}
              <span>{st.label}</span>
            </div>
          );
        })}
      </div>

      {/* Three Mandatory Operator Questions */}
      <div className="guidance-grid">
        <div className="guidance-box">
          <span className="guidance-box-label">1. What Is Happening Right Now</span>
          <span className="guidance-box-text">{guided.whatHappening}</span>
        </div>
        <div className="guidance-box">
          <span className="guidance-box-label">2. Why It Is Happening</span>
          <span className="guidance-box-text">{guided.whyHappening}</span>
        </div>
        <div className="guidance-box">
          <span className="guidance-box-label">3. What To Do Next</span>
          <span className="guidance-box-text">{guided.nextStep}</span>
        </div>
      </div>

      {/* Key Live Snapshot */}
      <div className="sensor-grid" style={{ marginBottom: 14 }}>
        <div className="sensor-tile">
          <span className="sensor-label">Failure Risk</span>
          <span className="sensor-value mono">{formatProbability(machine.failure_probability)}</span>
        </div>
        <div className="sensor-tile">
          <span className="sensor-label">Spindle Speed</span>
          <span className="sensor-value mono">{formatNumber(readings.rotationalSpeedRpm, 0)} rpm</span>
        </div>
        <div className="sensor-tile">
          <span className="sensor-label">Cutting Torque</span>
          <span className="sensor-value mono">{formatNumber(readings.torqueNm, 1)} Nm</span>
        </div>
        <div className="sensor-tile">
          <span className="sensor-label">Process Temp</span>
          <span className="sensor-value mono">
            {formatNumber(readings.processTempK, 1)} K
            {procC !== null ? ` (${procC.toFixed(1)} °C)` : ''}
          </span>
        </div>
        <div className="sensor-tile">
          <span className="sensor-label">Tool Wear</span>
          <span className="sensor-value mono">{formatNumber(readings.toolWearMin, 1)} min</span>
        </div>
      </div>

      {/* Focused Primary Action + Contextual Halt */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          gap: 10,
          flexWrap: 'wrap',
        }}
      >
        <div className="row-actions">
          {guided.primaryAction !== 'none' && (
            <button
              type="button"
              className={primaryButtonClass}
              disabled={isBusy}
              onClick={() => onPrimaryAction(guided.primaryAction)}
            >
              {guided.primaryAction === 'start' ? <Play size={15} /> : <Gauge size={15} />}
              {guided.primaryLabel}
            </button>
          )}
          {canStop && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={isBusy}
              onClick={onStop}
            >
              <Square size={14} />
              Pause Simulation
            </button>
          )}
          {canEmergency && (
            <button
              type="button"
              className="btn btn-danger"
              disabled={isBusy}
              onClick={onEmergencyStop}
            >
              <OctagonAlert size={14} />
              Emergency Stop
            </button>
          )}
        </div>

        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => setShowAdvanced((s) => !s)}
        >
          {showAdvanced ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
          <Sliders size={14} />
          Simulation &amp; Advanced Controls
        </button>
      </div>

      {showAdvanced && (
        <div className="advanced-drawer">
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'flex-end',
              flexWrap: 'wrap',
              gap: 12,
            }}
          >
            {role === 'MANAGER' && (
              <>
                <div className="form-field" style={{ minWidth: 220, flex: 1 }}>
                  <label className="form-label">
                    Simulated Operating Scenario (for fault / wear demonstrations)
                  </label>
                  <select
                    className="select"
                    value={machine.scenario}
                    disabled={machine.emergency_lockout || isBusy}
                    title={
                      machine.emergency_lockout
                        ? 'Scenario changes blocked during emergency lockout'
                        : 'Select simulated operating condition'
                    }
                    onChange={(e) => onScenarioChange(e.target.value)}
                  >
                    {(scenarios.length > 0 ? scenarios : [{ name: machine.scenario, description: '' }]).map(
                      (sc) => (
                        <option key={sc.name} value={sc.name}>
                          {formatScenarioLabel(sc.name)}
                        </option>
                      ),
                    )}
                  </select>
                </div>

                {onDegradationRateChange && (
                  <div className="form-field" style={{ minWidth: 190 }}>
                    <label className="form-label">
                      Simulation Degradation Speed
                    </label>
                    <select
                      className="select"
                      value={String(machine.degradation_state?.degradation_rate_multiplier ?? 1)}
                      disabled={machine.emergency_lockout || isBusy}
                      title="Synthetic time-compression factor for faster demo wear; does not alter AI thresholds"
                      onChange={(e) => onDegradationRateChange(Number(e.target.value))}
                    >
                      <option value="1">1x (Normal Autonomous)</option>
                      <option value="3">3x (Moderate Demo)</option>
                      <option value="6">6x (Fast Demo)</option>
                      <option value="10">10x (Rapid Demo)</option>
                    </select>
                  </div>
                )}
              </>
            )}

            <div className="row-actions">
              {(role === 'MANAGER' || role === 'TECHNICIAN') && (
                <>
                  <button
                    type="button"
                    className="btn btn-warning btn-sm"
                    disabled={!canSlow || isBusy}
                    title={
                      canSlow
                        ? 'Manually reduce machine speed factor'
                        : 'Manual slowdown is only valid while machine is RUNNING or SLOWED'
                    }
                    onClick={onManualSlow}
                  >
                    Reduce Speed
                  </button>
                  {machine.current_status === 'SLOWED' && !machine.ai_slowed && (
                    <button
                      type="button"
                      className="btn btn-success btn-sm"
                      disabled={isBusy}
                      title="Restore manual SLOWED machine back to 100% RUNNING speed"
                      onClick={() => onPrimaryAction('start')}
                    >
                      <Play size={13} />
                      Restore 100% Speed
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={!canEnterMaint || isBusy}
                    title={
                      canEnterMaint
                        ? 'Transition IDLE or STOPPED machine into MAINTENANCE mode'
                        : 'Stop machine first before entering MAINTENANCE mode'
                    }
                    onClick={onEnterMaintenance}
                  >
                    <Wrench size={13} />
                    Enter Maintenance
                  </button>
                </>
              )}

              {role === 'MANAGER' && onRemoveMachine && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  disabled={!canDelete || isBusy}
                  title={
                    canDelete
                      ? 'Remove digital twin from active fleet'
                      : 'Cannot remove while machine is in emergency lockout or maintenance'
                  }
                  onClick={onRemoveMachine}
                >
                  <Trash2 size={13} />
                  Remove Machine
                </button>
              )}
            </div>
          </div>
          <span className="card-subtitle">
            Note: Stress scenarios simulate elevated sensor conditions; failure probabilities and
            lockout actions are still computed live by the XGBoost model and closed-loop controller.
          </span>
        </div>
      )}
    </div>
  );
}
