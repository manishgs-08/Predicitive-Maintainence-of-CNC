import { useState } from 'react';
import {
  AlertTriangle,
  ClipboardList,
  Cpu,
  Gauge,
  OctagonAlert,
  Play,
  Square,
  Wrench,
} from 'lucide-react';
import * as api from '../api/endpoints';
import {
  MachineStateBadge,
  MaintenanceStatusBadge,
  PriorityBadge,
  RiskLevelBadge,
} from '../components/Badges';
import { PortalShell, type NavSection } from '../components/PortalShell';
import { ReportIssueModal } from '../components/ReportIssueModal';
import { useFleet } from '../context/FleetContext';
import type { MachineResponse } from '../types/api';
import {
  formatNumber,
  formatRelativeTime,
  formatTimestamp,
  getWorkerInstruction,
  kelvinToCelsius,
  normalizeReadings,
} from '../utils/formatters';

export function WorkerDashboard() {
  const {
    machines,
    summary,
    assignments,
    maintenanceRequests,
    initialLoading,
    updateMachineLocal,
    pushToast,
    reconcileAll,
  } = useFleet();

  const [activeSection, setActiveSection] = useState<'machines' | 'requests'>('machines');
  const [busyMachineId, setBusyMachineId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [issueModalMachineId, setIssueModalMachineId] = useState<string | null>(null);
  const [emergencyTarget, setEmergencyTarget] = useState<MachineResponse | null>(null);
  const [emergencyReason, setEmergencyReason] = useState('');

  const sections: NavSection[] = [
    {
      id: 'machines',
      label: 'My Assigned Machines',
      icon: <Cpu size={16} />,
      badge: machines.length,
    },
    {
      id: 'requests',
      label: 'My Issue Reports',
      icon: <ClipboardList size={16} />,
      badge: maintenanceRequests.filter((r) => r.status !== 'COMPLETED' && r.status !== 'CANCELLED')
        .length,
    },
  ];

  const handleStart = async (machine: MachineResponse) => {
    setBusyMachineId(machine.machine_id);
    setActionError(null);
    try {
      const updated = await api.startMachine(machine.machine_id);
      updateMachineLocal(updated);
      pushToast({
        severity: 'SUCCESS',
        title: `Started ${machine.machine_id}`,
        message: `${machine.machine_name} is now running.`,
      });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to start machine');
    } finally {
      setBusyMachineId(null);
    }
  };

  const handleNormalStop = async (machine: MachineResponse) => {
    setBusyMachineId(machine.machine_id);
    setActionError(null);
    try {
      const updated = await api.stopMachine(machine.machine_id, {
        emergency: false,
        stop_task: true,
      });
      updateMachineLocal(updated);
      pushToast({
        severity: 'INFO',
        title: `Stopped ${machine.machine_id}`,
        message: `${machine.machine_name} stopped safely.`,
      });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to stop machine');
    } finally {
      setBusyMachineId(null);
    }
  };

  const handleEmergencyStopConfirm = async () => {
    if (!emergencyTarget) return;
    setBusyMachineId(emergencyTarget.machine_id);
    setActionError(null);
    try {
      const updated = await api.stopMachine(emergencyTarget.machine_id, {
        emergency: true,
        stop_task: true,
        reason: emergencyReason.trim() || 'Operator triggered emergency stop',
      });
      updateMachineLocal(updated);
      setEmergencyTarget(null);
      setEmergencyReason('');
      await reconcileAll();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Unable to trigger emergency stop');
    } finally {
      setBusyMachineId(null);
    }
  };

  return (
    <PortalShell
      portalTitle="Operator Console"
      portalSubtitle="Worker Portal"
      sections={sections}
      activeSection={activeSection}
      onSelectSection={(id) => setActiveSection(id as 'machines' | 'requests')}
    >
      {actionError && (
        <div className="banner banner-danger" role="alert">
          <span>{actionError}</span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setActionError(null)}
          >
            Dismiss
          </button>
        </div>
      )}

      {initialLoading ? (
        <div className="card loading-box">Loading your assigned machines...</div>
      ) : activeSection === 'machines' ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <span className="kpi-label">Assigned Machines</span>
              <span className="kpi-value mono">{machines.length}</span>
              <span className="kpi-sub">Active shift scope</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Running / Slowed</span>
              <span className="kpi-value mono">
                {(summary?.running_machines ?? 0) + (summary?.slowed_machines ?? 0)}
              </span>
              <span className="kpi-sub">
                {summary?.slowed_machines ?? 0} slowed by safety/AI
              </span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Maintenance / Stopped</span>
              <span className="kpi-value mono">
                {(summary?.stopped_machines ?? 0) + (summary?.maintenance_machines ?? 0)}
              </span>
              <span className="kpi-sub">
                {summary?.emergency_lockout_machines ?? 0} emergency lockout
              </span>
            </div>
          </div>

          {machines.length === 0 ? (
            <div className="card empty-state">
              <Cpu size={28} style={{ opacity: 0.5, marginBottom: 8 }} />
              <div>No CNC machines are currently assigned to your account.</div>
              <div className="card-subtitle" style={{ marginTop: 4 }}>
                Ask your Plant Manager to assign a machine to your operator profile.
              </div>
            </div>
          ) : (
            <div className="grid-2">
              {machines.map((machine) => {
                const readings = normalizeReadings(machine.latest_sensor_readings);
                const procC = kelvinToCelsius(readings.processTempK);
                const instruction = getWorkerInstruction(machine);
                const assign = assignments.find((a) => a.machine_id === machine.machine_id);
                const canStart =
                  !machine.emergency_lockout &&
                  (machine.current_status === 'IDLE' || machine.current_status === 'STOPPED');
                const canStop =
                  machine.current_status === 'RUNNING' ||
                  machine.current_status === 'SLOWED';
                const canEmergency =
                  !machine.emergency_lockout &&
                  machine.current_status !== 'STOPPED' &&
                  machine.current_status !== 'MAINTENANCE';
                const isBusy = busyMachineId === machine.machine_id;

                return (
                  <div key={machine.machine_id} className="card">
                    <div className="card-header">
                      <div>
                        <h3 className="card-title">
                          {machine.machine_name} ({machine.machine_id})
                        </h3>
                        <p className="card-subtitle">
                          Type {machine.machine_type} · Speed {Math.round(machine.speed_factor * 100)}
                          % · Updated {formatRelativeTime(machine.timestamp)}
                          {assign?.technician_name ? ` · Tech: ${assign.technician_name}` : ''}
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

                    <div
                      className={`banner ${
                        instruction.tone === 'danger'
                          ? 'banner-danger'
                          : instruction.tone === 'warning'
                            ? 'banner-warning'
                            : instruction.tone === 'success'
                              ? 'banner-success'
                              : 'banner-info'
                      }`}
                      style={{ marginBottom: '14px' }}
                    >
                      <div>
                        <strong style={{ display: 'block', marginBottom: 4 }}>
                          {instruction.headline}
                        </strong>
                        <span>{instruction.guidance}</span>
                      </div>
                    </div>

                    <div className="sensor-grid" style={{ marginBottom: '14px' }}>
                      <div className="sensor-tile">
                        <span className="sensor-label">Spindle Speed</span>
                        <span className="sensor-value mono">
                          {formatNumber(readings.rotationalSpeedRpm, 0)} rpm
                        </span>
                      </div>
                      <div className="sensor-tile">
                        <span className="sensor-label">Torque</span>
                        <span className="sensor-value mono">
                          {formatNumber(readings.torqueNm, 1)} Nm
                        </span>
                      </div>
                      <div className="sensor-tile">
                        <span className="sensor-label">Process Temp</span>
                        <span className="sensor-value mono">
                          {formatNumber(readings.processTempK, 1)} K
                          {procC !== null ? ` (${procC.toFixed(0)} °C)` : ''}
                        </span>
                      </div>
                      <div className="sensor-tile">
                        <span className="sensor-label">Air Temp</span>
                        <span className="sensor-value mono">
                          {formatNumber(readings.airTempK, 1)} K
                        </span>
                      </div>
                      <div className="sensor-tile">
                        <span className="sensor-label">Tool Wear</span>
                        <span className="sensor-value mono">
                          {formatNumber(readings.toolWearMin, 1)} min
                        </span>
                      </div>
                      <div className="sensor-tile">
                        <span className="sensor-label">Cycle Ticks</span>
                        <span className="sensor-value mono">#{machine.tick_count}</span>
                      </div>
                    </div>

                    <div className="row-actions">
                      {canStart && (
                        <button
                          type="button"
                          className="btn btn-success"
                          disabled={isBusy}
                          onClick={() => void handleStart(machine)}
                          title="Start CNC simulation & live health monitoring"
                        >
                          <Play size={15} />
                          {isBusy ? 'Starting...' : 'Start Machine'}
                        </button>
                      )}
                      {canStop && (
                        <button
                          type="button"
                          className="btn btn-secondary"
                          disabled={isBusy}
                          onClick={() => void handleNormalStop(machine)}
                          title="Pause operation safely without emergency lockout"
                        >
                          <Square size={14} />
                          {isBusy ? 'Stopping...' : 'Stop Machine'}
                        </button>
                      )}
                      {!canStart && !canStop && (
                        <span className="card-subtitle" style={{ fontWeight: 600 }}>
                          {machine.emergency_lockout
                            ? 'Locked: Technician clearance required before restart.'
                            : 'Operation locked during maintenance.'}
                        </span>
                      )}
                      {canEmergency && (
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          disabled={isBusy}
                          onClick={() => setEmergencyTarget(machine)}
                        >
                          <OctagonAlert size={14} />
                          Emergency Stop
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-warning btn-sm"
                        disabled={isBusy}
                        onClick={() => setIssueModalMachineId(machine.machine_id)}
                      >
                        <Wrench size={14} />
                        Report Issue
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      ) : (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <Gauge size={17} />
                Maintenance &amp; Issue Requests (Assigned Machines)
              </h3>
              <p className="card-subtitle">
                Track AI-detected alerts and operator issue reports for your machines.
              </p>
            </div>
            {machines.length > 0 && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => setIssueModalMachineId(machines[0].machine_id)}
              >
                Report Issue
              </button>
            )}
          </div>

          {maintenanceRequests.length === 0 ? (
            <div className="empty-state">No maintenance requests for your assigned machines.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Machine</th>
                    <th>Category</th>
                    <th>Description</th>
                    <th>Priority</th>
                    <th>Status</th>
                    <th>Technician</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {maintenanceRequests.map((req) => (
                    <tr key={req.request_id}>
                      <td className="mono">{req.machine_id}</td>
                      <td>{req.issue_category}</td>
                      <td>{req.issue_description}</td>
                      <td>
                        <PriorityBadge priority={req.priority} />
                      </td>
                      <td>
                        <MaintenanceStatusBadge status={req.status} />
                      </td>
                      <td>{req.assigned_technician_name || 'Unassigned'}</td>
                      <td>{formatTimestamp(req.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {issueModalMachineId !== null && (
        <ReportIssueModal
          machines={machines}
          defaultMachineId={issueModalMachineId}
          onClose={() => setIssueModalMachineId(null)}
          onCreated={() => {
            void reconcileAll();
            pushToast({
              severity: 'SUCCESS',
              title: 'Issue Logged',
              message: 'Maintenance request submitted to Plant Manager.',
            });
          }}
        />
      )}

      {emergencyTarget && (
        <div className="modal-backdrop" onClick={() => setEmergencyTarget(null)}>
          <div className="modal-card modal-critical" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', color: '#dc2626' }}>
              <AlertTriangle size={22} />
              <h3 style={{ fontSize: '1.05rem' }}>
                Confirm Emergency Stop — {emergencyTarget.machine_id}
              </h3>
            </div>
            <p style={{ fontSize: '0.88rem', color: 'var(--text-secondary)' }}>
              Triggering an emergency stop places the machine into{' '}
              <strong>emergency lockout</strong>. It cannot be restarted until an assigned
              technician logs an inspection record and approves recovery.
            </p>
            <div className="form-field">
              <label className="form-label">Reason (Optional)</label>
              <input
                className="input"
                placeholder="e.g. Unusual spindle noise or vibration"
                value={emergencyReason}
                onChange={(e) => setEmergencyReason(e.target.value)}
              />
            </div>
            <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setEmergencyTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-danger"
                disabled={busyMachineId === emergencyTarget.machine_id}
                onClick={() => void handleEmergencyStopConfirm()}
              >
                Confirm Emergency Stop
              </button>
            </div>
          </div>
        </div>
      )}
    </PortalShell>
  );
}
