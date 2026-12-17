import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  ClipboardCheck,
  Cpu,
  Gauge,
  OctagonAlert,
  Play,
  ShieldCheck,
  Sliders,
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
import { MachineDiagnosticsPanel } from '../components/MachineDiagnosticsPanel';
import { PortalShell, type NavSection } from '../components/PortalShell';
import { ReportIssueModal } from '../components/ReportIssueModal';
import { WhatIfPredictorPanel } from '../components/WhatIfPredictorPanel';
import { useAuth } from '../context/AuthContext';
import { useFleet } from '../context/FleetContext';
import type {
  MachineResponse,
  MaintenanceRecord,
  MaintenanceRequest,
} from '../types/api';
import {
  formatNumber,
  formatProbability,
  formatTimestamp,
  normalizeReadings,
} from '../utils/formatters';

type TechSection = 'queue' | 'fleet' | 'diagnostics' | 'whatif' | 'records';

export function TechnicianDashboard() {
  const { user } = useAuth();
  const {
    machines,
    summary,
    assignments,
    maintenanceRequests,
    initialLoading,
    reconcileAll,
    updateMachineLocal,
    pushToast,
  } = useFleet();

  const [activeSection, setActiveSection] = useState<TechSection>('queue');
  const [selectedMachineId, setSelectedMachineId] = useState<string>('');
  const [records, setRecords] = useState<MaintenanceRecord[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  // Inspection record modal
  const [recordTargetReq, setRecordTargetReq] = useState<MaintenanceRequest | null>(null);
  const [diagIssue, setDiagIssue] = useState('');
  const [inspNotes, setInspNotes] = useState('');
  const [maintPerformed, setMaintPerformed] = useState('');
  const [toolReplaced, setToolReplaced] = useState(false);
  const [awaitingRecovery, setAwaitingRecovery] = useState(true);

  // Recovery approval modal
  const [recoverTarget, setRecoverTarget] = useState<{
    machineId: string;
    requestId?: string | null;
  } | null>(null);
  const [recoverNotes, setRecoverNotes] = useState('');
  const [resetToolWear, setResetToolWear] = useState(false);
  const [confirmRecovery, setConfirmRecovery] = useState(true);

  // Slow modal & issue modal
  const [slowTarget, setSlowTarget] = useState<MachineResponse | null>(null);
  const [slowFactor, setSlowFactor] = useState('0.5');
  const [issueModalOpen, setIssueModalOpen] = useState(false);

  const loadRecords = useCallback(async () => {
    try {
      const list = await api.fetchMaintenanceRecords();
      setRecords(list);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed to load inspection records');
    }
  }, []);

  useEffect(() => {
    void loadRecords();
  }, [loadRecords]);

  useEffect(() => {
    if (!selectedMachineId && machines.length > 0) {
      setSelectedMachineId(machines[0].machine_id);
    } else if (selectedMachineId && !machines.some((m) => m.machine_id === selectedMachineId)) {
      setSelectedMachineId(machines[0]?.machine_id || '');
    }
  }, [machines, selectedMachineId]);

  // Technician assignment scope mirrors backend list_machine_ids_for_technician
  const assignedMachineIds = useMemo(() => {
    const ids = new Set<string>();
    for (const a of assignments) {
      if (a.is_active && a.technician_id === user?.user_id) {
        ids.add(a.machine_id);
      }
    }
    for (const r of maintenanceRequests) {
      if (
        r.status !== 'COMPLETED' &&
        r.status !== 'CANCELLED' &&
        r.assigned_technician_id === user?.user_id
      ) {
        ids.add(r.machine_id);
      }
    }
    return ids;
  }, [assignments, maintenanceRequests, user?.user_id]);

  const assignedMachines = useMemo(
    () => machines.filter((m) => assignedMachineIds.has(m.machine_id)),
    [machines, assignedMachineIds],
  );

  const activeQueue = useMemo(
    () =>
      maintenanceRequests.filter(
        (r) => r.status !== 'COMPLETED' && r.status !== 'CANCELLED',
      ),
    [maintenanceRequests],
  );

  const selectedMachine = useMemo(
    () => machines.find((m) => m.machine_id === selectedMachineId) || machines[0] || null,
    [machines, selectedMachineId],
  );

  const sections: NavSection[] = [
    {
      id: 'queue',
      label: 'Maintenance Queue',
      icon: <Wrench size={16} />,
      badge: activeQueue.length,
    },
    { id: 'fleet', label: 'Machine Fleet', icon: <Cpu size={16} />, badge: machines.length },
    { id: 'diagnostics', label: 'Telemetry & SHAP', icon: <Gauge size={16} /> },
    { id: 'whatif', label: 'What-If Predictor', icon: <Sliders size={16} /> },
    { id: 'records', label: 'Inspection Records', icon: <ClipboardCheck size={16} /> },
  ];

  const runTechAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key);
    setActionError(null);
    try {
      await fn();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Action failed');
    } finally {
      setBusyKey(null);
    }
  };

  const hasRecordForRequestOrMachine = useCallback(
    (req: MaintenanceRequest) =>
      records.some(
        (rec) =>
          rec.maintenance_request_id === req.request_id || rec.machine_id === req.machine_id,
      ),
    [records],
  );

  const handleRecordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recordTargetReq) return;
    await runTechAction(`record-${recordTargetReq.request_id}`, async () => {
      await api.createMaintenanceRecord(recordTargetReq.request_id, {
        diagnosed_issue: diagIssue.trim(),
        inspection_notes: inspNotes.trim(),
        maintenance_performed: maintPerformed.trim(),
        tool_replaced: toolReplaced,
        awaiting_recovery: awaitingRecovery,
      });
      setRecordTargetReq(null);
      setDiagIssue('');
      setInspNotes('');
      setMaintPerformed('');
      setToolReplaced(false);
      await Promise.all([reconcileAll(), loadRecords()]);
      pushToast({
        severity: 'SUCCESS',
        title: 'Inspection Record Logged',
        message: 'Inspection & maintenance work saved. Machine can now be cleared for recovery.',
      });
    });
  };

  const handleRecoveryConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recoverTarget) return;
    await runTechAction(`recover-${recoverTarget.machineId}`, async () => {
      const payload = {
        notes: recoverNotes.trim() || null,
        reset_tool_wear: resetToolWear,
        confirm_recovery: confirmRecovery,
      };
      const updated = recoverTarget.requestId
        ? await api.recoverMaintenanceRequest(recoverTarget.requestId, payload)
        : await api.recoverMachine(recoverTarget.machineId, payload);
      updateMachineLocal(updated);
      setRecoverTarget(null);
      setRecoverNotes('');
      setResetToolWear(false);
      setConfirmRecovery(true);
      await Promise.all([reconcileAll(), loadRecords()]);
      pushToast({
        severity: 'SUCCESS',
        title: `Recovery Approved — ${updated.machine_id}`,
        message:
          'Emergency lockout cleared and machine returned to IDLE. Manual start is required.',
      });
    });
  };

  return (
    <PortalShell
      portalTitle="Maintenance & Recovery Engineering"
      portalSubtitle="Technician Portal"
      sections={sections}
      activeSection={activeSection}
      onSelectSection={(id) => setActiveSection(id as TechSection)}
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
        <div className="card loading-box">Loading technician maintenance queue and diagnostics...</div>
      ) : activeSection === 'queue' ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <span className="kpi-label">Open Maintenance Tasks</span>
              <span className="kpi-value mono">{activeQueue.length}</span>
              <span className="kpi-sub">Sorted CRITICAL → LOW</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Assigned Machines</span>
              <span className="kpi-value mono">{assignedMachines.length}</span>
              <span className="kpi-sub">Of {machines.length} total in fleet</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Emergency Lockouts</span>
              <span
                className="kpi-value mono"
                style={{
                  color:
                    (summary?.emergency_lockout_machines ?? 0) > 0
                      ? 'var(--status-emergency)'
                      : undefined,
                }}
              >
                {summary?.emergency_lockout_machines ?? 0}
              </span>
              <span className="kpi-sub">Exclusive technician recovery clearance</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Awaiting Recovery</span>
              <span className="kpi-value mono">
                {activeQueue.filter((r) => r.status === 'AWAITING_RECOVERY').length}
              </span>
              <span className="kpi-sub">Inspection logged; ready for approval</span>
            </div>
          </div>

          <div className="banner banner-info">
            <span>
              <strong>Recovery Safety Protocol:</strong> 1) Accept task → 2) Start Maintenance
              (places IDLE/STOPPED machine in <code>MAINTENANCE</code>) → 3) Log Inspection Record
              → 4) Approve Recovery (returns machine to <code>IDLE</code>; never auto-restarts).
            </span>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <Wrench size={17} />
                  Prioritized Maintenance Queue ({activeQueue.length})
                </h3>
                <p className="card-subtitle">
                  Tasks assigned to you or targeting your assigned CNC machines.
                </p>
              </div>
              {assignedMachines.length > 0 && (
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setIssueModalOpen(true)}
                >
                  Log Issue on Assigned Machine
                </button>
              )}
            </div>

            {activeQueue.length === 0 ? (
              <div className="empty-state">
                All assigned maintenance requests are completed.
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                {activeQueue.map((req) => {
                  const machine = machines.find((m) => m.machine_id === req.machine_id);
                  const isAssignedToMe =
                    assignedMachineIds.has(req.machine_id) ||
                    req.assigned_technician_id === user?.user_id;
                  const hasRecord = hasRecordForRequestOrMachine(req);
                  const canAccept =
                    req.status === 'ASSIGNED' && req.assigned_technician_id === user?.user_id;
                  const canStartMaint =
                    isAssignedToMe &&
                    (req.status === 'OPEN' ||
                      req.status === 'ASSIGNED' ||
                      req.status === 'ACCEPTED') &&
                    machine &&
                    (machine.current_status === 'IDLE' || machine.current_status === 'STOPPED');
                  const canRecover =
                    isAssignedToMe &&
                    hasRecord &&
                    machine &&
                    (machine.current_status === 'STOPPED' ||
                      machine.current_status === 'MAINTENANCE');
                  const canCompleteNonLockout =
                    isAssignedToMe &&
                    machine &&
                    !machine.emergency_lockout &&
                    machine.current_status !== 'MAINTENANCE' &&
                    (req.status === 'IN_PROGRESS' || req.status === 'AWAITING_RECOVERY');

                  return (
                    <div
                      key={req.request_id}
                      className="card"
                      style={{
                        background: 'var(--bg-surface-alt)',
                        borderLeft: `4px solid ${
                          req.priority === 'CRITICAL'
                            ? '#dc2626'
                            : req.priority === 'HIGH'
                              ? '#ea580c'
                              : req.priority === 'MEDIUM'
                                ? '#d97706'
                                : '#0284c7'
                        }`,
                      }}
                    >
                      <div className="card-header" style={{ marginBottom: 8 }}>
                        <div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <strong className="mono">{req.machine_id}</strong>
                            <span>— {req.issue_category}</span>
                            <PriorityBadge priority={req.priority} />
                            <MaintenanceStatusBadge status={req.status} />
                            {machine && (
                              <MachineStateBadge
                                state={machine.current_status}
                                emergencyLockout={machine.emergency_lockout}
                              />
                            )}
                          </div>
                          <p className="card-subtitle" style={{ marginTop: 4 }}>
                            Source: {req.request_source} · Occurrences: {req.occurrence_count} ·
                            Updated {formatTimestamp(req.updated_at)}
                            {machine?.failure_probability !== null &&
                            machine?.failure_probability !== undefined
                              ? ` · Failure Prob: ${formatProbability(machine.failure_probability)}`
                              : ''}
                          </p>
                        </div>

                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => {
                            setSelectedMachineId(req.machine_id);
                            setActiveSection('diagnostics');
                          }}
                        >
                          <Gauge size={13} />
                          Inspect SHAP &amp; Telemetry
                        </button>
                      </div>

                      <p style={{ fontSize: '0.88rem', marginBottom: 12 }}>{req.issue_description}</p>

                      <div className="row-actions">
                        {canAccept && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            disabled={busyKey === `accept-${req.request_id}`}
                            onClick={() =>
                              void runTechAction(`accept-${req.request_id}`, async () => {
                                await api.acceptMaintenanceTask(req.request_id);
                                await reconcileAll();
                              })
                            }
                          >
                            1. Accept Task
                          </button>
                        )}
                        {canStartMaint && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={busyKey === `start-${req.request_id}`}
                            onClick={() =>
                              void runTechAction(`start-${req.request_id}`, async () => {
                                await api.startMaintenanceTask(req.request_id);
                                await reconcileAll();
                              })
                            }
                          >
                            2. Enter Maintenance
                          </button>
                        )}
                        {isAssignedToMe && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => setRecordTargetReq(req)}
                          >
                            <ClipboardCheck size={13} />
                            {hasRecord ? 'Add Another Record' : '3. Log Inspection Record'}
                          </button>
                        )}
                        {canRecover && (
                          <button
                            type="button"
                            className="btn btn-success btn-sm"
                            onClick={() =>
                              setRecoverTarget({
                                machineId: req.machine_id,
                                requestId: req.request_id,
                              })
                            }
                          >
                            <ShieldCheck size={14} />
                            4. Approve Recovery (Return to IDLE)
                          </button>
                        )}
                        {canCompleteNonLockout && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() =>
                              void runTechAction(`comp-${req.request_id}`, async () => {
                                await api.completeMaintenanceRequest(req.request_id);
                                await reconcileAll();
                              })
                            }
                          >
                            <CheckCircle2 size={13} />
                            Complete Task
                          </button>
                        )}
                        {!hasRecord &&
                          machine &&
                          (machine.emergency_lockout || machine.current_status === 'MAINTENANCE') && (
                            <span className="card-subtitle">
                              Log an inspection record first to unlock Recovery Approval.
                            </span>
                          )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      ) : activeSection === 'fleet' ? (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <Activity size={17} />
                Plant Fleet Status ({machines.length})
              </h3>
              <p className="card-subtitle">
                Full diagnostic visibility across all machines; control &amp; recovery actions apply
                to machines assigned to you.
              </p>
            </div>
          </div>
          {machines.length === 0 ? (
            <div className="empty-state">No registered machines in fleet.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Machine</th>
                    <th>Scope</th>
                    <th>Status</th>
                    <th>Risk / Prob</th>
                    <th>Sensors</th>
                    <th>Assigned Controls</th>
                  </tr>
                </thead>
                <tbody>
                  {machines.map((m) => {
                    const isAssigned = assignedMachineIds.has(m.machine_id);
                    const r = normalizeReadings(m.latest_sensor_readings);
                    const isBusy = busyKey?.startsWith(m.machine_id);
                    const canStart =
                      isAssigned &&
                      !m.emergency_lockout &&
                      (m.current_status === 'IDLE' || m.current_status === 'STOPPED');
                    const canStop =
                      isAssigned &&
                      (m.current_status === 'RUNNING' ||
                        m.current_status === 'SLOWED' ||
                        m.current_status === 'IDLE');
                    const canSlow =
                      isAssigned &&
                      (m.current_status === 'RUNNING' || m.current_status === 'SLOWED');
                    const canMaint =
                      isAssigned &&
                      (m.current_status === 'IDLE' || m.current_status === 'STOPPED');
                    const canDirectRecover =
                      isAssigned &&
                      (m.current_status === 'STOPPED' || m.current_status === 'MAINTENANCE') &&
                      records.some((rec) => rec.machine_id === m.machine_id);

                    return (
                      <tr key={m.machine_id}>
                        <td>
                          <div style={{ fontWeight: 700 }}>{m.machine_id}</div>
                          <div className="card-subtitle">{m.machine_name}</div>
                        </td>
                        <td>
                          <span className={`badge ${isAssigned ? 'badge-info' : 'badge-neutral'}`}>
                            {isAssigned ? 'ASSIGNED' : 'VIEW ONLY'}
                          </span>
                        </td>
                        <td>
                          <MachineStateBadge
                            state={m.current_status}
                            emergencyLockout={m.emergency_lockout}
                          />
                        </td>
                        <td>
                          <RiskLevelBadge risk={m.risk_level} />
                          <div className="mono" style={{ fontSize: '0.78rem', marginTop: 3 }}>
                            {formatProbability(m.failure_probability)}
                          </div>
                        </td>
                        <td className="mono" style={{ fontSize: '0.78rem' }}>
                          {formatNumber(r.rotationalSpeedRpm, 0)} rpm · {formatNumber(r.torqueNm, 1)}{' '}
                          Nm
                          <div className="card-subtitle">
                            Wear {formatNumber(r.toolWearMin, 1)}m · {formatNumber(r.processTempK, 1)}K
                          </div>
                        </td>
                        <td>
                          <div className="row-actions">
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => {
                                setSelectedMachineId(m.machine_id);
                                setActiveSection('diagnostics');
                              }}
                            >
                              Diagnostics
                            </button>
                            {isAssigned && (
                              <>
                                <button
                                  type="button"
                                  className="btn btn-success btn-sm"
                                  disabled={!canStart || Boolean(isBusy)}
                                  onClick={() =>
                                    void runTechAction(`${m.machine_id}-start`, async () => {
                                      const updated = await api.startMachine(m.machine_id);
                                      updateMachineLocal(updated);
                                    })
                                  }
                                >
                                  <Play size={12} />
                                  Start
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  disabled={!canStop || Boolean(isBusy)}
                                  onClick={() =>
                                    void runTechAction(`${m.machine_id}-stop`, async () => {
                                      const updated = await api.stopMachine(m.machine_id, {
                                        emergency: false,
                                        stop_task: true,
                                      });
                                      updateMachineLocal(updated);
                                    })
                                  }
                                >
                                  <Square size={12} />
                                  Stop
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-warning btn-sm"
                                  disabled={!canSlow || Boolean(isBusy)}
                                  onClick={() => setSlowTarget(m)}
                                >
                                  Slow
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  disabled={!canMaint || Boolean(isBusy)}
                                  onClick={() =>
                                    void runTechAction(`${m.machine_id}-maint`, async () => {
                                      const updated = await api.enterMaintenance(m.machine_id);
                                      updateMachineLocal(updated);
                                      await reconcileAll();
                                    })
                                  }
                                >
                                  Maint
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-danger btn-sm"
                                  disabled={
                                    m.emergency_lockout ||
                                    m.current_status === 'STOPPED' ||
                                    m.current_status === 'MAINTENANCE' ||
                                    Boolean(isBusy)
                                  }
                                  onClick={() =>
                                    void runTechAction(`${m.machine_id}-emg`, async () => {
                                      const updated = await api.stopMachine(m.machine_id, {
                                        emergency: true,
                                        stop_task: true,
                                        reason: 'Technician triggered emergency stop',
                                      });
                                      updateMachineLocal(updated);
                                      await reconcileAll();
                                    })
                                  }
                                >
                                  <OctagonAlert size={12} />
                                  E-Stop
                                </button>
                                {canDirectRecover && (
                                  <button
                                    type="button"
                                    className="btn btn-success btn-sm"
                                    onClick={() =>
                                      setRecoverTarget({ machineId: m.machine_id, requestId: null })
                                    }
                                  >
                                    <ShieldCheck size={12} />
                                    Recover
                                  </button>
                                )}
                              </>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : activeSection === 'diagnostics' ? (
        <>
          <div className="card">
            <div className="card-header" style={{ marginBottom: 0 }}>
              <div className="row-actions">
                <label className="form-label" style={{ marginRight: 6 }}>
                  Select Machine:
                </label>
                <select
                  className="select"
                  style={{ minWidth: 240 }}
                  value={selectedMachine?.machine_id || ''}
                  onChange={(e) => setSelectedMachineId(e.target.value)}
                >
                  {machines.map((m) => (
                    <option key={m.machine_id} value={m.machine_id}>
                      {m.machine_name} ({m.machine_id}) — {m.current_status}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>
          {selectedMachine ? (
            <MachineDiagnosticsPanel machine={selectedMachine} allowCsvExport />
          ) : (
            <div className="card empty-state">No registered machines to inspect.</div>
          )}
        </>
      ) : activeSection === 'whatif' ? (
        <WhatIfPredictorPanel />
      ) : (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              <ClipboardCheck size={17} />
              Maintenance Inspection &amp; Recovery History ({records.length})
            </h3>
          </div>
          {records.length === 0 ? (
            <div className="empty-state">No inspection records logged yet.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Machine</th>
                    <th>Technician</th>
                    <th>Diagnosed Issue</th>
                    <th>Maintenance Performed</th>
                    <th>Tool / Wear</th>
                    <th>Recovery Decision</th>
                    <th>Timestamp</th>
                  </tr>
                </thead>
                <tbody>
                  {records.map((r) => (
                    <tr key={r.record_id}>
                      <td className="mono">{r.machine_id}</td>
                      <td>{r.technician_name || r.technician_username || r.technician_id}</td>
                      <td>{r.diagnosed_issue}</td>
                      <td>{r.maintenance_performed}</td>
                      <td>
                        {r.tool_replaced ? 'Tool Replaced' : 'Tool Kept'} ·{' '}
                        {r.tool_wear_reset ? 'Wear Reset' : 'No Reset'}
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            r.recovery_decision === 'APPROVED' ? 'badge-normal' : 'badge-warning'
                          }`}
                        >
                          {r.recovery_decision}
                        </span>
                      </td>
                      <td>{formatTimestamp(r.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Inspection Record Modal */}
      {recordTargetReq && (
        <div className="modal-backdrop" onClick={() => setRecordTargetReq(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">
              Log Inspection &amp; Maintenance Record — {recordTargetReq.machine_id}
            </h3>
            <form
              onSubmit={(e) => void handleRecordSubmit(e)}
              style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
            >
              <div className="form-field">
                <label className="form-label">Diagnosed Issue *</label>
                <input
                  className="input"
                  minLength={2}
                  required
                  placeholder="e.g. Excessive tool flank wear and thermal drift"
                  value={diagIssue}
                  onChange={(e) => setDiagIssue(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Inspection Notes *</label>
                <textarea
                  className="textarea"
                  minLength={3}
                  required
                  placeholder="Physical/telemetry inspection observations..."
                  value={inspNotes}
                  onChange={(e) => setInspNotes(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Maintenance Performed *</label>
                <textarea
                  className="textarea"
                  minLength={2}
                  required
                  placeholder="Corrective steps completed..."
                  value={maintPerformed}
                  onChange={(e) => setMaintPerformed(e.target.value)}
                />
              </div>
              <div className="row-actions">
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={toolReplaced}
                    onChange={(e) => setToolReplaced(e.target.checked)}
                  />
                  Cutting Tool Replaced
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={awaitingRecovery}
                    onChange={(e) => setAwaitingRecovery(e.target.checked)}
                  />
                  Ready for Recovery Approval
                </label>
              </div>
              <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setRecordTargetReq(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary">
                  Save Inspection Record
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Exclusive Recovery Approval Modal */}
      {recoverTarget && (
        <div className="modal-backdrop" onClick={() => setRecoverTarget(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
              <ShieldCheck size={22} color="#16a34a" />
              <h3 className="card-title">
                Approve Maintenance Recovery — {recoverTarget.machineId}
              </h3>
            </div>
            <p style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
              Approving recovery clears any active emergency lockout and transitions the machine to{' '}
              <strong>IDLE</strong>. An explicit manual <code>Start</code> is always required
              afterward.
            </p>
            <form
              onSubmit={(e) => void handleRecoveryConfirm(e)}
              style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
            >
              <div className="form-field">
                <label className="form-label">Recovery Clearance Notes</label>
                <textarea
                  className="textarea"
                  placeholder="Summary of clearance verification..."
                  value={recoverNotes}
                  onChange={(e) => setRecoverNotes(e.target.value)}
                />
              </div>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={resetToolWear}
                  onChange={(e) => setResetToolWear(e.target.checked)}
                />
                Reset accumulated tool wear to 0.0 min (e.g. if cutting insert was replaced)
              </label>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={confirmRecovery}
                  onChange={(e) => setConfirmRecovery(e.target.checked)}
                  required
                />
                I confirm maintenance inspection is complete and machine is safe to return to IDLE
              </label>
              <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setRecoverTarget(null)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn btn-success" disabled={!confirmRecovery}>
                  Approve Recovery
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Manual Slow Modal */}
      {slowTarget && (
        <div className="modal-backdrop" onClick={() => setSlowTarget(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">Reduce Machine Speed — {slowTarget.machine_id}</h3>
            <div className="form-field">
              <label className="form-label">Speed Factor (0.10 to 0.99)</label>
              <input
                className="input mono"
                type="number"
                step="0.05"
                min={0.1}
                max={0.99}
                value={slowFactor}
                onChange={(e) => setSlowFactor(e.target.value)}
              />
            </div>
            <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setSlowTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-warning"
                onClick={() =>
                  void runTechAction(`${slowTarget.machine_id}-slow`, async () => {
                    const updated = await api.slowMachine(
                      slowTarget.machine_id,
                      Number(slowFactor),
                    );
                    updateMachineLocal(updated);
                    setSlowTarget(null);
                  })
                }
              >
                Apply Speed Reduction
              </button>
            </div>
          </div>
        </div>
      )}

      {issueModalOpen && (
        <ReportIssueModal
          machines={assignedMachines}
          onClose={() => setIssueModalOpen(false)}
          onCreated={() => {
            void reconcileAll();
            pushToast({
              severity: 'SUCCESS',
              title: 'Issue Logged',
              message: 'Maintenance request recorded.',
            });
          }}
        />
      )}
    </PortalShell>
  );
}
