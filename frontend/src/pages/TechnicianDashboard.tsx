import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CheckCircle2,
  ClipboardCheck,
  Gauge,
  ShieldCheck,
  Sliders,
  Wrench,
} from 'lucide-react';
import * as api from '../api/endpoints';
import {
  MachineStateBadge,
  MaintenanceStatusBadge,
  PriorityBadge,
} from '../components/Badges';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { GuidedLifecycleCard } from '../components/GuidedLifecycleCard';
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
  ShapExplanation,
} from '../types/api';
import {
  formatNumber,
  formatProbability,
  formatScenarioLabel,
  formatTimestamp,
  normalizeReadings,
  type GuidedPrimaryAction,
} from '../utils/formatters';

type TechSection = 'queue' | 'diagnostics' | 'whatif' | 'records';

export function TechnicianDashboard() {
  const { user } = useAuth();
  const {
    machines,
    summary,
    assignments,
    maintenanceRequests,
    scenariosMeta,
    initialLoading,
    reconcileAll,
    updateMachineLocal,
    pushToast,
  } = useFleet();

  const [activeSection, setActiveSection] = useState<TechSection>('queue');
  const [selectedMachineId, setSelectedMachineId] = useState<string>('');
  const [selectedExplanation, setSelectedExplanation] = useState<ShapExplanation | null>(null);
  const [records, setRecords] = useState<MaintenanceRecord[]>([]);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  // Inspection record modal
  const [recordTargetReq, setRecordTargetReq] = useState<MaintenanceRequest | null>(null);
  const [diagIssue, setDiagIssue] = useState('');
  const [inspNotes, setInspNotes] = useState('');
  const [maintPerformed, setMaintPerformed] = useState('');
  const [toolReplaced, setToolReplaced] = useState(false);
  const [mechanicalRepair, setMechanicalRepair] = useState(false);
  const [coolingServiced, setCoolingServiced] = useState(false);
  const [fullOverhaul, setFullOverhaul] = useState(false);
  const [awaitingRecovery, setAwaitingRecovery] = useState(true);

  // Recovery approval modal
  const [recoverTarget, setRecoverTarget] = useState<{
    machineId: string;
    requestId?: string | null;
  } | null>(null);
  const [recoverNotes, setRecoverNotes] = useState('');
  const [resetToolWear, setResetToolWear] = useState(false);
  const [resolveFaultScenario, setResolveFaultScenario] = useState(true);
  const [allowUnresolvedOverride, setAllowUnresolvedOverride] = useState(false);
  const [confirmRecovery, setConfirmRecovery] = useState(true);

  // Confirm dialogs & secondary modals
  const [estopTarget, setEstopTarget] = useState<MachineResponse | null>(null);
  const [estopReason, setEstopReason] = useState('');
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

  useEffect(() => {
    if (!selectedMachine || activeSection !== 'diagnostics') {
      setSelectedExplanation(null);
      return;
    }
    let cancelled = false;
    void api
      .fetchMachineExplanation(selectedMachine.machine_id)
      .then((res) => {
        if (!cancelled) {
          setSelectedExplanation(
            res.shap_explanation_status === 'available' ? res.explanation : null,
          );
        }
      })
      .catch(() => {
        if (!cancelled) setSelectedExplanation(null);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedMachine?.machine_id, selectedMachine?.latest_explanation_tick, activeSection]);

  const sections: NavSection[] = [
    {
      id: 'queue',
      label: 'Maintenance Tasks',
      icon: <Wrench size={16} />,
      badge: activeQueue.length,
    },
    {
      id: 'diagnostics',
      label: 'Machine Diagnostics & AI',
      icon: <Gauge size={16} />,
      badge: machines.length,
    },
    { id: 'whatif', label: 'What-If Simulator', icon: <Sliders size={16} /> },
    { id: 'records', label: 'Inspection History', icon: <ClipboardCheck size={16} /> },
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

  // Strictly match records belonging to THIS request_id so historical cycles never trigger 409 Conflict.
  const hasRecordForRequest = useCallback(
    (req: MaintenanceRequest) =>
      records.some((rec) => rec.maintenance_request_id === req.request_id),
    [records],
  );

  const selectedOpenRequest = useMemo(
    () =>
      selectedMachine
        ? activeQueue.find((r) => r.machine_id === selectedMachine.machine_id) || null
        : null,
    [activeQueue, selectedMachine],
  );

  const handleRecordSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recordTargetReq) return;
    await runTechAction(`record-${recordTargetReq.request_id}`, async () => {
      await api.createMaintenanceRecord(recordTargetReq.request_id, {
        diagnosed_issue: diagIssue.trim(),
        inspection_notes: inspNotes.trim(),
        maintenance_performed: maintPerformed.trim(),
        tool_replaced: toolReplaced || fullOverhaul,
        mechanical_repair: mechanicalRepair || fullOverhaul,
        cooling_serviced: coolingServiced || fullOverhaul,
        full_overhaul: fullOverhaul,
        awaiting_recovery: awaitingRecovery,
      });
      setRecordTargetReq(null);
      setDiagIssue('');
      setInspNotes('');
      setMaintPerformed('');
      setToolReplaced(false);
      setMechanicalRepair(false);
      setCoolingServiced(false);
      setFullOverhaul(false);
      await Promise.all([reconcileAll(), loadRecords()]);
      pushToast({
        severity: 'SUCCESS',
        title: 'Inspection Record Logged',
        message: 'Step 3 complete. You can now approve recovery or complete the task.',
      });
    });
  };

  const openRecoveryModal = (machineId: string, requestId?: string | null) => {
    const machine = machines.find((m) => m.machine_id === machineId);
    const wear = machine ? normalizeReadings(machine.latest_sensor_readings).toolWearMin : 0;
    const latestRec = requestId
      ? records.find((r) => r.maintenance_request_id === requestId)
      : records.find((r) => r.machine_id === machineId);
    setResetToolWear(
      Boolean(latestRec?.tool_replaced || latestRec?.full_overhaul) || (wear !== null && wear >= 120),
    );
    setResolveFaultScenario(true);
    setAllowUnresolvedOverride(false);
    setConfirmRecovery(true);
    setRecoverNotes('');
    setRecoverTarget({ machineId, requestId });
  };

  const handleRecoveryConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recoverTarget) return;
    await runTechAction(`recover-${recoverTarget.machineId}`, async () => {
      const payload = {
        notes: recoverNotes.trim() || null,
        reset_tool_wear: resetToolWear,
        resolve_fault_scenario: resolveFaultScenario,
        allow_unresolved_override: allowUnresolvedOverride,
        confirm_recovery: confirmRecovery,
      };
      const updated = recoverTarget.requestId
        ? await api.recoverMaintenanceRequest(recoverTarget.requestId, payload)
        : await api.recoverMachine(recoverTarget.machineId, payload);
      updateMachineLocal(updated);
      setRecoverTarget(null);
      setRecoverNotes('');
      setResetToolWear(false);
      setResolveFaultScenario(true);
      setAllowUnresolvedOverride(false);
      setConfirmRecovery(true);
      await Promise.all([reconcileAll(), loadRecords()]);
      pushToast({
        severity: 'SUCCESS',
        title: `Recovery Approved — ${updated.machine_id}`,
        message:
          'Emergency lockout cleared, resolved conditions reset, and machine returned to IDLE. Manual start is required.',
      });
    });
  };

  const handlePrimaryLifecycleAction = (action: GuidedPrimaryAction) => {
    if (!selectedMachine) return;
    if (action === 'start') {
      void runTechAction(`${selectedMachine.machine_id}-start`, async () => {
        const updated = await api.startMachine(selectedMachine.machine_id);
        updateMachineLocal(updated);
      });
    } else if (action === 'accept_task' && selectedOpenRequest) {
      void runTechAction(`accept-${selectedOpenRequest.request_id}`, async () => {
        await api.acceptMaintenanceTask(selectedOpenRequest.request_id);
        await reconcileAll();
      });
    } else if (action === 'enter_maintenance') {
      if (selectedOpenRequest) {
        void runTechAction(`start-maint-${selectedOpenRequest.request_id}`, async () => {
          await api.startMaintenanceTask(selectedOpenRequest.request_id);
          await reconcileAll();
        });
      } else {
        void runTechAction(`${selectedMachine.machine_id}-maint`, async () => {
          const updated = await api.enterMaintenance(selectedMachine.machine_id);
          updateMachineLocal(updated);
          await reconcileAll();
        });
      }
    } else if (action === 'log_inspection' && selectedOpenRequest) {
      setRecordTargetReq(selectedOpenRequest);
    } else if (action === 'approve_recovery') {
      openRecoveryModal(selectedMachine.machine_id, selectedOpenRequest?.request_id ?? null);
    } else if (action === 'complete_task' && selectedOpenRequest) {
      void runTechAction(`complete-${selectedOpenRequest.request_id}`, async () => {
        await api.completeMaintenanceRequest(selectedOpenRequest.request_id);
        await reconcileAll();
      });
    }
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
              <span className="kpi-label">Active Tasks</span>
              <span className="kpi-value mono">{activeQueue.length}</span>
              <span className="kpi-sub">Prioritized CRITICAL → LOW</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Assigned Machines</span>
              <span className="kpi-value mono">{assignedMachines.length}</span>
              <span className="kpi-sub">Of {machines.length} in plant fleet</span>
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
              <span className="kpi-sub">Technician clearance required</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Ready for Recovery</span>
              <span className="kpi-value mono">
                {activeQueue.filter((r) => hasRecordForRequest(r)).length}
              </span>
              <span className="kpi-sub">Inspection logged</span>
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <Wrench size={17} />
                  Guided Maintenance Queue ({activeQueue.length})
                </h3>
                <p className="card-subtitle">
                  Follow the highlighted step on each task: Accept → Enter Maintenance → Log
                  Inspection → Approve Recovery.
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
                <div>No active maintenance tasks right now.</div>
                <div className="card-subtitle" style={{ marginTop: 6 }}>
                  Use <strong>Machine Diagnostics &amp; AI</strong> to monitor live sensor trends
                  and SHAP explanations across the fleet.
                </div>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                {activeQueue.map((req) => {
                  const machine = machines.find((m) => m.machine_id === req.machine_id);
                  const isAssignedToMe =
                    assignedMachineIds.has(req.machine_id) ||
                    req.assigned_technician_id === user?.user_id;
                  const hasRecord = hasRecordForRequest(req);
                  const inMaint = machine?.current_status === 'MAINTENANCE';
                  const needsLockoutRecovery =
                    Boolean(machine?.emergency_lockout) || inMaint;

                  const stepDone = {
                    accepted:
                      req.status === 'ACCEPTED' ||
                      req.status === 'IN_PROGRESS' ||
                      req.status === 'AWAITING_RECOVERY',
                    maint: inMaint || hasRecord,
                    inspected: hasRecord,
                    recovered: false,
                  };

                  // Choose ONE obvious next primary action matching backend workflow rules
                  let nextAction:
                    | 'accept'
                    | 'enter_maint'
                    | 'log_record'
                    | 'approve_recovery'
                    | 'complete'
                    | 'wait' = 'wait';
                  let nextLabel = 'Awaiting Manager Assignment';

                  if (!isAssignedToMe) {
                    nextLabel = 'Not assigned to you';
                  } else if (req.status === 'ASSIGNED' && req.assigned_technician_id === user?.user_id) {
                    nextAction = 'accept';
                    nextLabel = '1. Accept Maintenance Task';
                  } else if (
                    !inMaint &&
                    machine &&
                    (machine.current_status === 'IDLE' || machine.current_status === 'STOPPED') &&
                    !hasRecord
                  ) {
                    nextAction = 'enter_maint';
                    nextLabel = '2. Enter Maintenance Mode';
                  } else if (!hasRecord) {
                    nextAction = 'log_record';
                    nextLabel =
                      req.status === 'OPEN' && !inMaint
                        ? 'Log Inspection Record'
                        : '3. Log Inspection Record';
                  } else if (
                    needsLockoutRecovery &&
                    machine &&
                    (machine.current_status === 'STOPPED' || machine.current_status === 'MAINTENANCE')
                  ) {
                    nextAction = 'approve_recovery';
                    nextLabel = '4. Approve Recovery (→ IDLE)';
                  } else if (
                    machine &&
                    !machine.emergency_lockout &&
                    machine.current_status !== 'MAINTENANCE' &&
                    (req.status === 'IN_PROGRESS' || req.status === 'AWAITING_RECOVERY')
                  ) {
                    nextAction = 'complete';
                    nextLabel = 'Complete Maintenance Task';
                  }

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
                          <div
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              gap: 8,
                              flexWrap: 'wrap',
                            }}
                          >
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
                            Updated {formatTimestamp(req.updated_at)}
                            {machine?.failure_probability !== null &&
                            machine?.failure_probability !== undefined
                              ? ` · Failure Risk: ${formatProbability(machine.failure_probability)}`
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
                          Inspect AI &amp; SHAP
                        </button>
                      </div>

                      <p style={{ fontSize: '0.88rem', marginBottom: 10 }}>
                        {req.issue_description}
                      </p>

                      {/* 4-Step Workflow Progress */}
                      <div
                        className="row-actions"
                        style={{ marginBottom: 12, fontSize: '0.76rem' }}
                      >
                        <span className={`badge ${stepDone.accepted ? 'badge-normal' : 'badge-neutral'}`}>
                          1. Accept
                        </span>
                        <span className={`badge ${stepDone.maint ? 'badge-normal' : 'badge-neutral'}`}>
                          2. Maintenance Mode
                        </span>
                        <span className={`badge ${stepDone.inspected ? 'badge-normal' : 'badge-neutral'}`}>
                          3. Inspection Record
                        </span>
                        <span className="badge badge-neutral">4. Recovery → IDLE</span>
                      </div>

                      <div className="row-actions">
                        {nextAction === 'accept' && (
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
                            {nextLabel}
                          </button>
                        )}
                        {nextAction === 'enter_maint' && (
                          <button
                            type="button"
                            className="btn btn-warning btn-sm"
                            disabled={busyKey === `start-${req.request_id}`}
                            onClick={() =>
                              void runTechAction(`start-${req.request_id}`, async () => {
                                await api.startMaintenanceTask(req.request_id);
                                await reconcileAll();
                              })
                            }
                          >
                            {nextLabel}
                          </button>
                        )}
                        {nextAction === 'log_record' && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => setRecordTargetReq(req)}
                          >
                            <ClipboardCheck size={14} />
                            {nextLabel}
                          </button>
                        )}
                        {nextAction === 'approve_recovery' && (
                          <>
                            <button
                              type="button"
                              className="btn btn-success btn-sm"
                              onClick={() => openRecoveryModal(req.machine_id, req.request_id)}
                            >
                              <ShieldCheck size={14} />
                              {nextLabel}
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => setRecordTargetReq(req)}
                            >
                              <ClipboardCheck size={14} />
                              Log Repair Action
                            </button>
                          </>
                        )}
                        {nextAction === 'complete' && (
                          <button
                            type="button"
                            className="btn btn-success btn-sm"
                            onClick={() =>
                              void runTechAction(`comp-${req.request_id}`, async () => {
                                await api.completeMaintenanceRequest(req.request_id);
                                await reconcileAll();
                              })
                            }
                          >
                            <CheckCircle2 size={14} />
                            {nextLabel}
                          </button>
                        )}
                        {nextAction === 'wait' && (
                          <span className="card-subtitle">{nextLabel}</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </>
      ) : activeSection === 'diagnostics' ? (
        <>
          <div className="card">
            <div className="card-header" style={{ marginBottom: 0 }}>
              <div className="row-actions">
                <label className="form-label" style={{ marginRight: 6 }}>
                  Inspect Machine:
                </label>
                <select
                  className="select"
                  style={{ minWidth: 260 }}
                  value={selectedMachine?.machine_id || ''}
                  onChange={(e) => setSelectedMachineId(e.target.value)}
                >
                  {machines.map((m) => (
                    <option key={m.machine_id} value={m.machine_id}>
                      {m.machine_name} ({m.machine_id}) — {m.current_status}
                      {assignedMachineIds.has(m.machine_id) ? ' [Assigned]' : ' [View Only]'}
                    </option>
                  ))}
                </select>
              </div>
              {selectedMachine && (
                <span className="badge badge-info">
                  {assignedMachineIds.has(selectedMachine.machine_id)
                    ? 'Assigned: Controls & Recovery Enabled'
                    : 'Unassigned: Read-Only Diagnostics'}
                </span>
              )}
            </div>
          </div>

          {selectedMachine ? (
            <>
              <GuidedLifecycleCard
                machine={selectedMachine}
                role="TECHNICIAN"
                openRequest={selectedOpenRequest}
                hasInspectionForOpenRequest={
                  selectedOpenRequest ? hasRecordForRequest(selectedOpenRequest) : false
                }
                explanation={selectedExplanation}
                scenarios={scenariosMeta?.scenarios ?? []}
                isAssignedToUser={assignedMachineIds.has(selectedMachine.machine_id)}
                busyAction={busyKey}
                onPrimaryAction={handlePrimaryLifecycleAction}
                onStop={() =>
                  void runTechAction(`${selectedMachine.machine_id}-stop`, async () => {
                    const updated = await api.stopMachine(selectedMachine.machine_id, {
                      emergency: false,
                      stop_task: true,
                    });
                    updateMachineLocal(updated);
                  })
                }
                onEmergencyStop={() => {
                  setEstopReason('');
                  setEstopTarget(selectedMachine);
                }}
                onManualSlow={() => setSlowTarget(selectedMachine)}
                onEnterMaintenance={() =>
                  void runTechAction(`${selectedMachine.machine_id}-maint`, async () => {
                    const updated = await api.enterMaintenance(selectedMachine.machine_id);
                    updateMachineLocal(updated);
                    await reconcileAll();
                  })
                }
                onScenarioChange={() => undefined}
              />
              <MachineDiagnosticsPanel machine={selectedMachine} allowCsvExport />
            </>
          ) : (
            <div className="card empty-state">No registered machines in fleet.</div>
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
              <div className="row-actions" style={{ flexWrap: 'wrap', gap: 10 }}>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={toolReplaced || fullOverhaul}
                    disabled={fullOverhaul}
                    onChange={(e) => setToolReplaced(e.target.checked)}
                  />
                  Cutting Tool Replaced
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={mechanicalRepair || fullOverhaul}
                    disabled={fullOverhaul}
                    onChange={(e) => setMechanicalRepair(e.target.checked)}
                  />
                  Mechanical / Spindle Repair
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={coolingServiced || fullOverhaul}
                    disabled={fullOverhaul}
                    onChange={(e) => setCoolingServiced(e.target.checked)}
                  />
                  Cooling System Serviced
                </label>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={fullOverhaul}
                    onChange={(e) => setFullOverhaul(e.target.checked)}
                  />
                  Complete Overhaul (Reset All)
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
      {recoverTarget && (() => {
        const recMachine = machines.find((m) => m.machine_id === recoverTarget.machineId) || null;
        const recReq =
          maintenanceRequests.find((r) => r.request_id === recoverTarget.requestId) || null;
        const recLogs = records.filter((r) =>
          recoverTarget.requestId
            ? r.maintenance_request_id === recoverTarget.requestId
            : r.machine_id === recoverTarget.machineId,
        );
        const recLog = recLogs[0] || null;
        const curWear = recMachine
          ? normalizeReadings(recMachine.latest_sensor_readings).toolWearMin
          : null;
        const deg = recMachine?.degradation_state;
        const mechDeg = deg?.mechanical_degradation ?? 0;
        const thermDeg = deg?.thermal_degradation ?? 0;
        const hasMechRep = recLogs.some((r) => r.mechanical_repair || r.full_overhaul);
        const hasCoolingRep = recLogs.some((r) => r.cooling_serviced || r.full_overhaul);
        const hasStressScenario = Boolean(recMachine && recMachine.scenario !== 'normal');

        const missingReqRepairs: string[] = [];
        if (curWear !== null && curWear >= 150.0 && !resetToolWear) {
          missingReqRepairs.push(`High tool wear (${curWear.toFixed(1)} min) requires Tool Wear Reset`);
        }
        if (mechDeg >= 0.4 && !hasMechRep) {
          missingReqRepairs.push(
            `Mechanical wear (${(mechDeg * 100).toFixed(0)}%) requires Mechanical Repair or Complete Overhaul`,
          );
        }
        if (thermDeg >= 0.4 && !hasCoolingRep) {
          missingReqRepairs.push(
            `Thermal drift (${(thermDeg * 100).toFixed(0)}%) requires Cooling System Servicing or Complete Overhaul`,
          );
        }
        if (hasStressScenario && !resolveFaultScenario) {
          missingReqRepairs.push(`Fault scenario (${formatScenarioLabel(recMachine?.scenario)}) remains active`);
        }
        const blockedByUnresolved = missingReqRepairs.length > 0 && !allowUnresolvedOverride;

        return (
          <div className="modal-backdrop" onClick={() => setRecoverTarget(null)}>
            <div className="modal-card" onClick={(e) => e.stopPropagation()}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <ShieldCheck size={22} color="#16a34a" />
                <h3 className="card-title">
                  Approve Maintenance Recovery — {recoverTarget.machineId}
                </h3>
              </div>

              <div className="guidance-box" style={{ gap: 6 }}>
                <div className="guidance-label">Pre-Recovery Safety Brief</div>
                <p className="guidance-text">
                  <strong>Original Trigger:</strong>{' '}
                  {recReq?.issue_description ||
                    recMachine?.last_maintenance_notes ||
                    'Safety lockout or planned maintenance.'}
                </p>
                {recLog && (
                  <p className="guidance-text">
                    <strong>Logged Repair:</strong> {recLog.diagnosed_issue} —{' '}
                    {recLog.maintenance_performed} (
                    {[
                      recLogs.some((r) => r.full_overhaul) && 'Complete Overhaul',
                      recLogs.some((r) => r.tool_replaced) && 'Tool Replaced',
                      recLogs.some((r) => r.mechanical_repair) && 'Mechanical Repair',
                      recLogs.some((r) => r.cooling_serviced) && 'Cooling Serviced',
                    ]
                      .filter(Boolean)
                      .join(', ') || 'Inspection Only — no repair logged'}
                    )
                  </p>
                )}
                {recMachine && (
                  <p className="guidance-text">
                    <strong>Active Conditions:</strong> Profile{' '}
                    <code>{formatScenarioLabel(recMachine.scenario)}</code> · Tool wear{' '}
                    <span className="mono">{formatNumber(curWear, 1)} min</span> · Mech wear{' '}
                    <span className="mono">{(mechDeg * 100).toFixed(0)}%</span> · Thermal drift{' '}
                    <span className="mono">{(thermDeg * 100).toFixed(0)}%</span>
                  </p>
                )}
              </div>

              {missingReqRepairs.length > 0 && (
                <div
                  className={`banner ${blockedByUnresolved ? 'banner-danger' : 'banner-warning'}`}
                  role="alert"
                  style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 8 }}
                >
                  <span>
                    {blockedByUnresolved
                      ? `Normal recovery blocked until resolved: ${missingReqRepairs.join('; ')}.`
                      : `Caution (Simulation Override Enabled): Recovery will clear lockout with unresolved condition(s): ${missingReqRepairs.join('; ')}.`}
                  </span>
                  {blockedByUnresolved && recReq && (
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setRecoverTarget(null);
                        setRecordTargetReq(recReq);
                      }}
                    >
                      <ClipboardCheck size={14} />
                      Log Required Repair Now
                    </button>
                  )}
                </div>
              )}

              <p style={{ fontSize: '0.86rem', color: 'var(--text-secondary)' }}>
                Approving recovery clears emergency lockout and returns the machine to{' '}
                <strong>IDLE</strong>. An explicit manual <code>Start</code> is required afterward.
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
                {hasStressScenario && (
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={resolveFaultScenario}
                      onChange={(e) => setResolveFaultScenario(e.target.checked)}
                    />
                    Fault repaired — reset operating profile from{' '}
                    <strong>{formatScenarioLabel(recMachine?.scenario)}</strong> back to Normal
                  </label>
                )}
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={resetToolWear}
                    onChange={(e) => setResetToolWear(e.target.checked)}
                  />
                  Reset accumulated tool wear to 0.0 min (current:{' '}
                  {formatNumber(curWear, 1)} min)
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

                <details style={{ fontSize: '0.8rem', color: 'var(--text-secondary)' }}>
                  <summary style={{ cursor: 'pointer' }}>
                    Advanced Simulation Testing (Unresolved Fault Override)
                  </summary>
                  <label className="checkbox-row" style={{ marginTop: 8 }}>
                    <input
                      type="checkbox"
                      checked={allowUnresolvedOverride}
                      onChange={(e) => setAllowUnresolvedOverride(e.target.checked)}
                    />
                    Allow recovery with unresolved fault conditions (for demonstrating post-recovery
                    AI re-lockout)
                  </label>
                </details>

                <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => setRecoverTarget(null)}
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    className="btn btn-success"
                    disabled={!confirmRecovery || blockedByUnresolved}
                  >
                    Approve Recovery
                  </button>
                </div>
              </form>
            </div>
          </div>
        );
      })()}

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

      <ConfirmDialog
        open={estopTarget !== null}
        title={`Confirm Emergency Stop — ${estopTarget?.machine_id ?? ''}`}
        description="Triggering an emergency stop halts the CNC twin and activates emergency lockout until an assigned technician completes inspection and approves recovery."
        confirmLabel="Confirm Emergency Stop"
        confirmVariant="danger"
        busy={busyKey === `${estopTarget?.machine_id}-emg`}
        reasonLabel="Reason (Optional)"
        reasonValue={estopReason}
        reasonPlaceholder="e.g. Unusual spindle load or thermal spike"
        onReasonChange={setEstopReason}
        onCancel={() => setEstopTarget(null)}
        onConfirm={() => {
          if (!estopTarget) return;
          const target = estopTarget;
          void runTechAction(`${target.machine_id}-emg`, async () => {
            const updated = await api.stopMachine(target.machine_id, {
              emergency: true,
              stop_task: true,
              reason: estopReason.trim() || 'Technician triggered emergency stop',
            });
            updateMachineLocal(updated);
            setEstopTarget(null);
            await reconcileAll();
          });
        }}
      />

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
