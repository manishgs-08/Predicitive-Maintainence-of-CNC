import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Activity,
  ChevronDown,
  ChevronRight,
  Cpu,
  Download,
  FileText,
  Gauge,
  OctagonAlert,
  Play,
  PlusCircle,
  ShieldCheck,
  Sliders,
  Square,
  Trash2,
  UserPlus,
  Users,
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
import { useFleet } from '../context/FleetContext';
import type {
  AuditRecordResponse,
  MachineResponse,
  MachineType,
  MaintenanceRecord,
  MaintenanceRequest,
  SystemStatusResponse,
  UserResponse,
} from '../types/api';
import {
  exportRowsToCsv,
  formatNumber,
  formatProbability,
  formatTimestamp,
  normalizeReadings,
} from '../utils/formatters';

type ManagerSection =
  | 'overview'
  | 'register'
  | 'diagnostics'
  | 'whatif'
  | 'maintenance'
  | 'users'
  | 'audit';

export function ManagerDashboard() {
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

  const [activeSection, setActiveSection] = useState<ManagerSection>('overview');
  const [selectedMachineId, setSelectedMachineId] = useState<string>('');
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);

  // Manager extra datasets
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);
  const [users, setUsers] = useState<UserResponse[]>([]);
  const [records, setRecords] = useState<MaintenanceRecord[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditRecordResponse[]>([]);
  const [auditMachineFilter, setAuditMachineFilter] = useState('');
  const [auditOpFilter, setAuditOpFilter] = useState('');

  // Machine registration form
  const [regId, setRegId] = useState('');
  const [regName, setRegName] = useState('');
  const [regType, setRegType] = useState<MachineType>('M');
  const [regScenario, setRegScenario] = useState('normal');
  const [showAdvancedReg, setShowAdvancedReg] = useState(false);
  const [regTickInterval, setRegTickInterval] = useState('1.0');
  const [regSeed, setRegSeed] = useState('42');
  const [regMaxHistory, setRegMaxHistory] = useState('500');
  const [regAiEnabled, setRegAiEnabled] = useState(true);
  const [regControlEnabled, setRegControlEnabled] = useState(true);
  const [regShapEnabled, setRegShapEnabled] = useState(true);
  const [regCritTicks, setRegCritTicks] = useState('2');
  const [regRecTicks, setRegRecTicks] = useState('3');

  // Slow speed modal
  const [slowTarget, setSlowTarget] = useState<MachineResponse | null>(null);
  const [slowFactor, setSlowFactor] = useState('0.5');

  // Issue report modal
  const [issueModalOpen, setIssueModalOpen] = useState(false);

  // Assign technician modal
  const [assignReqTarget, setAssignReqTarget] = useState<MaintenanceRequest | null>(null);
  const [assignTechId, setAssignTechId] = useState('');
  const [assignPriority, setAssignPriority] = useState('');
  const [assignNotes, setAssignNotes] = useState('');

  // Log inspection record modal (Manager or Tech)
  const [recordTargetReq, setRecordTargetReq] = useState<MaintenanceRequest | null>(null);
  const [inspNotes, setInspNotes] = useState('');
  const [diagIssue, setDiagIssue] = useState('');
  const [maintPerformed, setMaintPerformed] = useState('');
  const [toolReplaced, setToolReplaced] = useState(false);
  const [awaitingRecovery, setAwaitingRecovery] = useState(true);

  // Create Worker form
  const [newFullName, setNewFullName] = useState('');
  const [newUsername, setNewUsername] = useState('');
  const [newEmail, setNewEmail] = useState('');
  const [newPassword, setNewPassword] = useState('');

  // Machine Assignment form
  const [assignMachineId, setAssignMachineId] = useState('');
  const [assignWorkerId, setAssignWorkerId] = useState('');
  const [assignMachineTechId, setAssignMachineTechId] = useState('');

  useEffect(() => {
    if (!selectedMachineId && machines.length > 0) {
      setSelectedMachineId(machines[0].machine_id);
    } else if (selectedMachineId && !machines.some((m) => m.machine_id === selectedMachineId)) {
      setSelectedMachineId(machines[0]?.machine_id || '');
    }
    if (!assignMachineId && machines.length > 0) {
      setAssignMachineId(machines[0].machine_id);
    }
  }, [machines, selectedMachineId, assignMachineId]);

  const loadManagerExtras = useCallback(async () => {
    try {
      const [statusRes, usersRes, recsRes] = await Promise.all([
        api.fetchSystemStatus(),
        api.fetchUsers(),
        api.fetchMaintenanceRecords(),
      ]);
      setSystemStatus(statusRes);
      setUsers(usersRes);
      setRecords(recsRes);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed loading manager data');
    }
  }, []);

  const loadAudit = useCallback(async () => {
    try {
      const logs = await api.fetchAuditLogs({
        machine_id: auditMachineFilter.trim() || undefined,
        operation: auditOpFilter.trim() || undefined,
        limit: 200,
      });
      setAuditLogs(logs);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Failed loading audit log');
    }
  }, [auditMachineFilter, auditOpFilter]);

  useEffect(() => {
    void loadManagerExtras();
  }, [loadManagerExtras]);

  useEffect(() => {
    if (activeSection === 'audit') {
      void loadAudit();
    }
  }, [activeSection, loadAudit]);

  const workers = useMemo(() => users.filter((u) => u.role === 'WORKER'), [users]);
  const technicians = useMemo(
    () => users.filter((u) => u.role === 'TECHNICIAN' && u.is_active),
    [users],
  );

  const selectedMachine = useMemo(
    () => machines.find((m) => m.machine_id === selectedMachineId) || machines[0] || null,
    [machines, selectedMachineId],
  );

  const riskChartData = useMemo(() => {
    const counts = summary?.counts_by_risk_level ?? {};
    return [
      { risk: 'NORMAL', count: counts.NORMAL ?? 0, color: '#16a34a' },
      { risk: 'WARNING', count: counts.WARNING ?? 0, color: '#d97706' },
      { risk: 'CRITICAL', count: counts.CRITICAL ?? 0, color: '#ea580c' },
      { risk: 'EMERGENCY', count: counts.EMERGENCY ?? 0, color: '#dc2626' },
      { risk: 'UNKNOWN', count: counts.UNKNOWN ?? 0, color: '#64748b' },
    ];
  }, [summary]);

  const probChartData = useMemo(
    () =>
      machines.map((m) => ({
        machine_id: m.machine_id,
        probability: m.failure_probability ?? 0,
        risk: m.risk_level,
      })),
    [machines],
  );

  const openMaintenanceCount = useMemo(
    () => maintenanceRequests.filter((r) => r.status !== 'COMPLETED' && r.status !== 'CANCELLED').length,
    [maintenanceRequests],
  );

  const sections: NavSection[] = [
    { id: 'overview', label: 'Fleet Overview', icon: <Activity size={16} />, badge: machines.length },
    { id: 'register', label: 'Register Machine', icon: <PlusCircle size={16} /> },
    { id: 'diagnostics', label: 'AI & SHAP Diagnostics', icon: <Gauge size={16} /> },
    { id: 'whatif', label: 'What-If Predictor', icon: <Sliders size={16} /> },
    {
      id: 'maintenance',
      label: 'Maintenance Triage',
      icon: <Wrench size={16} />,
      badge: openMaintenanceCount,
    },
    { id: 'users', label: 'Users & Assignments', icon: <Users size={16} /> },
    { id: 'audit', label: 'Audit & System Log', icon: <FileText size={16} /> },
  ];

  const runMachineAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key);
    setActionError(null);
    try {
      await fn();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Operation failed');
    } finally {
      setBusyKey(null);
    }
  };

  const handleRegisterMachine = async (e: React.FormEvent) => {
    e.preventDefault();
    await runMachineAction('register', async () => {
      const created = await api.registerMachine({
        machine_id: regId.trim(),
        machine_name: regName.trim() || undefined,
        machine_type: regType,
        scenario: regScenario,
        tick_interval: Number(regTickInterval) || 1.0,
        seed: regSeed.trim() === '' ? null : Number(regSeed),
        max_history: Number(regMaxHistory) || 500,
        ai_enabled: regAiEnabled,
        control_enabled: regControlEnabled,
        shap_enabled: regShapEnabled,
        critical_confirm_ticks: Number(regCritTicks) || 2,
        recovery_confirm_ticks: Number(regRecTicks) || 3,
      });
      updateMachineLocal(created);
      setSelectedMachineId(created.machine_id);
      setRegId('');
      setRegName('');
      pushToast({
        severity: 'SUCCESS',
        title: `Registered ${created.machine_id}`,
        message: `${created.machine_name} (${created.machine_type}) is ready in IDLE state.`,
      });
      await Promise.all([reconcileAll(), loadManagerExtras()]);
      setActiveSection('overview');
    });
  };

  const handleCreateWorker = async (e: React.FormEvent) => {
    e.preventDefault();
    await runMachineAction('create-user', async () => {
      const created = await api.createUser({
        full_name: newFullName.trim(),
        username: newUsername.trim(),
        email: newEmail.trim() || null,
        password: newPassword,
        role: 'WORKER',
      });
      setNewFullName('');
      setNewUsername('');
      setNewEmail('');
      setNewPassword('');
      await loadManagerExtras();
      pushToast({
        severity: 'SUCCESS',
        title: 'Worker Account Created',
        message: `Created ${created.username} (${created.role}).`,
      });
    });
  };

  const handleToggleUserActive = async (u: UserResponse) => {
    await runMachineAction(`user-${u.user_id}`, async () => {
      await api.updateUser(u.user_id, { is_active: !u.is_active });
      await loadManagerExtras();
      pushToast({
        severity: 'INFO',
        title: 'Account Updated',
        message: `${u.username} is now ${!u.is_active ? 'active' : 'deactivated'}.`,
      });
    });
  };

  const handleSaveAssignment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignMachineId) return;
    await runMachineAction('save-assignment', async () => {
      await api.createAssignment({
        machine_id: assignMachineId,
        worker_id: assignWorkerId || null,
        technician_id: assignMachineTechId || null,
      });
      await reconcileAll();
      pushToast({
        severity: 'SUCCESS',
        title: 'Assignment Saved',
        message: `Updated operators for ${assignMachineId}.`,
      });
    });
  };

  const handleExportFleetCsv = () => {
    exportRowsToCsv(
      'cnc_fleet_snapshot.csv',
      [
        'machine_id',
        'machine_name',
        'machine_type',
        'scenario',
        'current_status',
        'speed_factor',
        'emergency_lockout',
        'maintenance_required',
        'failure_probability',
        'risk_level',
        'tick_count',
        'Air temperature [K]',
        'Process temperature [K]',
        'Rotational speed [rpm]',
        'Torque [Nm]',
        'Tool wear [min]',
        'timestamp',
      ],
      machines.map((m) => {
        const r = normalizeReadings(m.latest_sensor_readings);
        return [
          m.machine_id,
          m.machine_name,
          m.machine_type,
          m.scenario,
          m.current_status,
          m.speed_factor,
          m.emergency_lockout,
          m.maintenance_required,
          m.failure_probability ?? '',
          m.risk_level,
          m.tick_count,
          r.airTempK,
          r.processTempK,
          r.rotationalSpeedRpm,
          r.torqueNm,
          r.toolWearMin,
          m.timestamp,
        ];
      }),
    );
  };

  return (
    <PortalShell
      portalTitle="Plant Operations & AI Fleet Control"
      portalSubtitle="Manager Portal"
      sections={sections}
      activeSection={activeSection}
      onSelectSection={(id) => setActiveSection(id as ManagerSection)}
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
        <div className="card loading-box">Loading plant telemetry and fleet data...</div>
      ) : activeSection === 'overview' ? (
        <>
          <div className="kpi-grid">
            <div className="kpi-card">
              <span className="kpi-label">Registered Machines</span>
              <span className="kpi-value mono">
                {summary?.total_registered_machines ?? machines.length}
              </span>
              <span className="kpi-sub">
                Capacity max {systemStatus?.max_machines ?? 25} ·{' '}
                {summary?.active_simulation_tasks ?? 0} active tasks
              </span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Running / Slowed</span>
              <span className="kpi-value mono">
                {summary?.running_machines ?? 0} / {summary?.slowed_machines ?? 0}
              </span>
              <span className="kpi-sub">IDLE: {summary?.idle_machines ?? 0}</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">Maintenance / Stopped</span>
              <span className="kpi-value mono">
                {summary?.maintenance_machines ?? 0} / {summary?.stopped_machines ?? 0}
              </span>
              <span className="kpi-sub">
                Maint flagged: {summary?.maintenance_required_machines ?? 0}
              </span>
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
              <span className="kpi-sub">Requires assigned technician recovery</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">ML &amp; WS Engine</span>
              <span className="kpi-value" style={{ fontSize: '1.05rem' }}>
                {systemStatus?.model_loaded ? 'XGBoost Ready' : 'Model Warming'}
              </span>
              <span className="kpi-sub">
                SHAP: {systemStatus?.explainer_warmed ? 'Warmed' : 'Pending'} · WS Clients:{' '}
                {systemStatus?.websocket_clients ?? '—'}
              </span>
            </div>
          </div>

          <div className="grid-2">
            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Fleet Risk Level Distribution</h3>
              </div>
              <div style={{ width: '100%', height: 220 }}>
                <ResponsiveContainer>
                  <BarChart data={riskChartData}>
                    <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                    <XAxis dataKey="risk" tick={{ fontSize: 11 }} />
                    <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Bar dataKey="count" radius={[4, 4, 0, 0]}>
                      {riskChartData.map((item) => (
                        <Cell key={item.risk} fill={item.color} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Latest Failure Probability by Machine (%)</h3>
              </div>
              {probChartData.length === 0 ? (
                <div className="empty-state">Register a machine to monitor risk probabilities.</div>
              ) : (
                <div style={{ width: '100%', height: 220 }}>
                  <ResponsiveContainer>
                    <BarChart data={probChartData}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                      <XAxis dataKey="machine_id" tick={{ fontSize: 11 }} />
                      <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11 }} />
                      <Tooltip formatter={(v) => [`${Number(v ?? 0).toFixed(2)}%`, 'Failure Prob']} />
                      <Bar dataKey="probability" fill="#2563eb" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <Cpu size={17} />
                  Registered CNC Fleet ({machines.length})
                </h3>
                <p className="card-subtitle">
                  Real-time machine lifecycle control, scenario switching, and AI risk overview.
                </p>
              </div>
              <div className="row-actions">
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={handleExportFleetCsv}
                  disabled={machines.length === 0}
                >
                  <Download size={14} />
                  Export Fleet CSV
                </button>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => setActiveSection('register')}
                >
                  <PlusCircle size={14} />
                  Register Machine
                </button>
              </div>
            </div>

            {machines.length === 0 ? (
              <div className="empty-state">
                No machines registered yet. Click &ldquo;Register Machine&rdquo; to create your
                first CNC digital twin.
              </div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Machine</th>
                      <th>Status</th>
                      <th>Risk / Prob</th>
                      <th>Tick / Speed</th>
                      <th>Key Sensors</th>
                      <th>Scenario</th>
                      <th>Controls</th>
                    </tr>
                  </thead>
                  <tbody>
                    {machines.map((m) => {
                      const r = normalizeReadings(m.latest_sensor_readings);
                      const isBusy = busyKey?.startsWith(m.machine_id);
                      const canStart =
                        !m.emergency_lockout &&
                        (m.current_status === 'IDLE' || m.current_status === 'STOPPED');
                      const canStop =
                        m.current_status === 'RUNNING' ||
                        m.current_status === 'SLOWED' ||
                        m.current_status === 'IDLE';
                      const canSlow =
                        m.current_status === 'RUNNING' || m.current_status === 'SLOWED';
                      const canMaint =
                        m.current_status === 'IDLE' || m.current_status === 'STOPPED';
                      const canDelete =
                        !m.emergency_lockout && m.current_status !== 'MAINTENANCE';

                      return (
                        <tr key={m.machine_id}>
                          <td>
                            <div style={{ fontWeight: 700 }}>{m.machine_id}</div>
                            <div className="card-subtitle">
                              {m.machine_name} (Type {m.machine_type})
                            </div>
                          </td>
                          <td>
                            <MachineStateBadge
                              state={m.current_status}
                              emergencyLockout={m.emergency_lockout}
                            />
                          </td>
                          <td>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                              <RiskLevelBadge risk={m.risk_level} />
                              <span className="mono" style={{ fontSize: '0.8rem' }}>
                                {formatProbability(m.failure_probability)}
                              </span>
                            </div>
                          </td>
                          <td className="mono">
                            #{m.tick_count}
                            <div className="card-subtitle">{Math.round(m.speed_factor * 100)}%</div>
                          </td>
                          <td className="mono" style={{ fontSize: '0.78rem' }}>
                            {formatNumber(r.rotationalSpeedRpm, 0)} rpm · {formatNumber(r.torqueNm, 1)}{' '}
                            Nm
                            <div className="card-subtitle">
                              Wear {formatNumber(r.toolWearMin, 1)}m · {formatNumber(r.processTempK, 1)}K
                            </div>
                          </td>
                          <td>
                            <select
                              className="select"
                              style={{ minWidth: 160 }}
                              value={m.scenario}
                              disabled={m.emergency_lockout || Boolean(isBusy)}
                              onChange={(e) =>
                                void runMachineAction(`${m.machine_id}-scenario`, async () => {
                                  const updated = await api.changeMachineScenario(
                                    m.machine_id,
                                    e.target.value,
                                  );
                                  updateMachineLocal(updated);
                                })
                              }
                            >
                              {(scenariosMeta?.scenarios ?? [{ name: m.scenario, description: '' }]).map(
                                (sc) => (
                                  <option key={sc.name} value={sc.name}>
                                    {sc.name}
                                  </option>
                                ),
                              )}
                            </select>
                          </td>
                          <td>
                            <div className="row-actions">
                              <button
                                type="button"
                                className="btn btn-success btn-sm"
                                disabled={!canStart || Boolean(isBusy)}
                                onClick={() =>
                                  void runMachineAction(`${m.machine_id}-start`, async () => {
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
                                  void runMachineAction(`${m.machine_id}-stop`, async () => {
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
                                  void runMachineAction(`${m.machine_id}-maint`, async () => {
                                    const updated = await api.enterMaintenance(m.machine_id);
                                    updateMachineLocal(updated);
                                    await reconcileAll();
                                  })
                                }
                              >
                                <Wrench size={12} />
                                Maint
                              </button>
                              <button
                                type="button"
                                className="btn btn-danger btn-sm"
                                disabled={m.emergency_lockout || m.current_status === 'STOPPED' || m.current_status === 'MAINTENANCE' || Boolean(isBusy)}
                                onClick={() =>
                                  void runMachineAction(`${m.machine_id}-emg`, async () => {
                                    const updated = await api.stopMachine(m.machine_id, {
                                      emergency: true,
                                      stop_task: true,
                                      reason: 'Manager triggered emergency stop',
                                    });
                                    updateMachineLocal(updated);
                                    await reconcileAll();
                                  })
                                }
                              >
                                <OctagonAlert size={12} />
                                E-Stop
                              </button>
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => {
                                  setSelectedMachineId(m.machine_id);
                                  setActiveSection('diagnostics');
                                }}
                              >
                                Inspect
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                disabled={!canDelete || Boolean(isBusy)}
                                title={
                                  canDelete
                                    ? 'Remove machine'
                                    : 'Cannot remove while in lockout or maintenance'
                                }
                                onClick={() =>
                                  void runMachineAction(`${m.machine_id}-del`, async () => {
                                    await api.removeMachine(m.machine_id);
                                    await Promise.all([reconcileAll(), loadManagerExtras()]);
                                  })
                                }
                              >
                                <Trash2 size={13} />
                              </button>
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
        </>
      ) : activeSection === 'register' ? (
        <div className="card" style={{ maxWidth: 740 }}>
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <PlusCircle size={17} />
                Register Virtual CNC Machine
              </h3>
              <p className="card-subtitle">
                Creates a new digital twin backed by AI4I 2020 sensor simulation and SQLite state.
              </p>
            </div>
          </div>
          <form
            onSubmit={(e) => void handleRegisterMachine(e)}
            style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
          >
            <div className="form-grid">
              <div className="form-field">
                <label className="form-label">Machine ID *</label>
                <input
                  className="input mono"
                  placeholder="e.g. CNC-001"
                  pattern="^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"
                  required
                  value={regId}
                  onChange={(e) => setRegId(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Machine Name</label>
                <input
                  className="input"
                  placeholder="e.g. Mill Alpha"
                  value={regName}
                  onChange={(e) => setRegName(e.target.value)}
                />
              </div>
              <div className="form-field">
                <label className="form-label">Quality Variant (Type)</label>
                <select
                  className="select"
                  value={regType}
                  onChange={(e) => setRegType(e.target.value as MachineType)}
                >
                  <option value="L">L (Low)</option>
                  <option value="M">M (Medium)</option>
                  <option value="H">H (High)</option>
                </select>
              </div>
              <div className="form-field">
                <label className="form-label">Initial Simulation Scenario</label>
                <select
                  className="select"
                  value={regScenario}
                  onChange={(e) => setRegScenario(e.target.value)}
                >
                  {(scenariosMeta?.scenarios ?? [{ name: 'normal', description: '' }]).map((s) => (
                    <option key={s.name} value={s.name}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setShowAdvancedReg((s) => !s)}
              >
                {showAdvancedReg ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                Advanced Simulation &amp; Hysteresis Settings
              </button>

              {showAdvancedReg && (
                <div
                  className="card"
                  style={{ marginTop: 8, background: 'var(--bg-surface-alt)', padding: 14 }}
                >
                  <div className="form-grid">
                    <div className="form-field">
                      <label className="form-label">Tick Interval (s)</label>
                      <input
                        className="input mono"
                        type="number"
                        step="0.1"
                        min={0.1}
                        max={3600}
                        value={regTickInterval}
                        onChange={(e) => setRegTickInterval(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label className="form-label">RNG Seed (optional)</label>
                      <input
                        className="input mono"
                        type="number"
                        value={regSeed}
                        onChange={(e) => setRegSeed(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label className="form-label">Max History (1–5000)</label>
                      <input
                        className="input mono"
                        type="number"
                        min={1}
                        max={5000}
                        value={regMaxHistory}
                        onChange={(e) => setRegMaxHistory(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label className="form-label">Critical Confirm Ticks (1–20)</label>
                      <input
                        className="input mono"
                        type="number"
                        min={1}
                        max={20}
                        value={regCritTicks}
                        onChange={(e) => setRegCritTicks(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label className="form-label">Recovery Confirm Ticks (1–20)</label>
                      <input
                        className="input mono"
                        type="number"
                        min={1}
                        max={20}
                        value={regRecTicks}
                        onChange={(e) => setRegRecTicks(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="row-actions" style={{ marginTop: 12 }}>
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={regAiEnabled}
                        onChange={(e) => setRegAiEnabled(e.target.checked)}
                      />
                      AI Prediction Enabled
                    </label>
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={regControlEnabled}
                        onChange={(e) => setRegControlEnabled(e.target.checked)}
                      />
                      Autonomous Control Enabled
                    </label>
                    <label className="checkbox-row">
                      <input
                        type="checkbox"
                        checked={regShapEnabled}
                        onChange={(e) => setRegShapEnabled(e.target.checked)}
                      />
                      SHAP Explanations Enabled
                    </label>
                  </div>
                </div>
              )}
            </div>

            <div className="row-actions">
              <button type="submit" className="btn btn-primary" disabled={busyKey === 'register'}>
                <PlusCircle size={15} />
                {busyKey === 'register' ? 'Registering...' : 'Register Machine'}
              </button>
            </div>
          </form>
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
      ) : activeSection === 'maintenance' ? (
        <>
          <div className="banner banner-info">
            <span>
              <strong>Governance Rule:</strong> Managers can create, triage, assign technicians, enter
              maintenance mode, log inspection records, and complete non-lockout tasks. Only an{' '}
              <strong>assigned Technician</strong> can approve emergency lockout recovery (
              <code>POST /recover</code>).
            </span>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Maintenance Requests ({maintenanceRequests.length})</h3>
                <p className="card-subtitle">
                  AI-deduplicated incidents and operator/manager maintenance requests.
                </p>
              </div>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={machines.length === 0}
                onClick={() => setIssueModalOpen(true)}
              >
                Create Request
              </button>
            </div>

            {maintenanceRequests.length === 0 ? (
              <div className="empty-state">No maintenance requests found.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Machine</th>
                      <th>Source / Category</th>
                      <th>Description</th>
                      <th>Priority</th>
                      <th>Status</th>
                      <th>Technician</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {maintenanceRequests.map((req) => {
                      const isClosed = req.status === 'COMPLETED' || req.status === 'CANCELLED';
                      const canAssign =
                        req.status === 'OPEN' ||
                        req.status === 'ASSIGNED' ||
                        req.status === 'ACCEPTED';
                      return (
                        <tr key={req.request_id}>
                          <td className="mono">
                            {req.machine_id}
                            <div className="card-subtitle">×{req.occurrence_count}</div>
                          </td>
                          <td>
                            <div>{req.issue_category}</div>
                            <div className="card-subtitle">{req.request_source}</div>
                          </td>
                          <td style={{ maxWidth: 280 }}>{req.issue_description}</td>
                          <td>
                            <PriorityBadge priority={req.priority} />
                          </td>
                          <td>
                            <MaintenanceStatusBadge status={req.status} />
                          </td>
                          <td>{req.assigned_technician_name || 'Unassigned'}</td>
                          <td>
                            <div className="row-actions">
                              {canAssign && (
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  onClick={() => {
                                    setAssignReqTarget(req);
                                    setAssignTechId(
                                      req.assigned_technician_id || technicians[0]?.user_id || '',
                                    );
                                    setAssignPriority(req.priority);
                                    setAssignNotes('');
                                  }}
                                >
                                  Assign Tech
                                </button>
                              )}
                              {!isClosed && req.status !== 'IN_PROGRESS' && req.status !== 'AWAITING_RECOVERY' && (
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() =>
                                    void runMachineAction(`start-${req.request_id}`, async () => {
                                      await api.startMaintenanceTask(req.request_id);
                                      await reconcileAll();
                                    })
                                  }
                                >
                                  Start Maint
                                </button>
                              )}
                              {!isClosed && (
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => setRecordTargetReq(req)}
                                >
                                  Log Record
                                </button>
                              )}
                              {!isClosed && (
                                <button
                                  type="button"
                                  className="btn btn-success btn-sm"
                                  onClick={() =>
                                    void runMachineAction(`complete-${req.request_id}`, async () => {
                                      await api.completeMaintenanceRequest(req.request_id);
                                      await reconcileAll();
                                    })
                                  }
                                >
                                  Complete
                                </button>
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

          <div className="card">
            <div className="card-header">
              <h3 className="card-title">Inspection &amp; Recovery Records ({records.length})</h3>
            </div>
            {records.length === 0 ? (
              <div className="empty-state">No maintenance records logged yet.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Machine</th>
                      <th>Technician</th>
                      <th>Diagnosis</th>
                      <th>Action Performed</th>
                      <th>Tool Replaced / Reset</th>
                      <th>Recovery</th>
                      <th>Logged</th>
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
                          {r.tool_replaced ? 'Replaced' : 'Kept'} ·{' '}
                          {r.tool_wear_reset ? 'Wear Reset' : 'No Reset'}
                        </td>
                        <td>{r.recovery_decision}</td>
                        <td>{formatTimestamp(r.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : activeSection === 'users' ? (
        <div className="grid-2">
          <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
            <div className="card">
              <div className="card-header">
                <div>
                  <h3 className="card-title">
                    <UserPlus size={17} />
                    Create Worker Account
                  </h3>
                  <p className="card-subtitle">
                    API enforces WORKER-only creation; Manager/Technician roles cannot be escalated
                    via API.
                  </p>
                </div>
              </div>
              <form
                onSubmit={(e) => void handleCreateWorker(e)}
                style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}
              >
                <div className="form-grid">
                  <div className="form-field">
                    <label className="form-label">Full Name</label>
                    <input
                      className="input"
                      required
                      value={newFullName}
                      onChange={(e) => setNewFullName(e.target.value)}
                    />
                  </div>
                  <div className="form-field">
                    <label className="form-label">Username</label>
                    <input
                      className="input"
                      minLength={2}
                      required
                      value={newUsername}
                      onChange={(e) => setNewUsername(e.target.value)}
                    />
                  </div>
                  <div className="form-field">
                    <label className="form-label">Email (optional)</label>
                    <input
                      className="input"
                      type="email"
                      value={newEmail}
                      onChange={(e) => setNewEmail(e.target.value)}
                    />
                  </div>
                  <div className="form-field">
                    <label className="form-label">Password (min 4 chars)</label>
                    <input
                      className="input"
                      type="password"
                      minLength={4}
                      required
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                    />
                  </div>
                </div>
                <div className="row-actions">
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={busyKey === 'create-user'}
                  >
                    Create Worker
                  </button>
                </div>
              </form>
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Registered Accounts ({users.length})</h3>
              </div>
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Role</th>
                      <th>Status</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => (
                      <tr key={u.user_id}>
                        <td>
                          <div style={{ fontWeight: 600 }}>{u.full_name}</div>
                          <div className="card-subtitle">@{u.username}</div>
                        </td>
                        <td>
                          <span className="badge badge-info">{u.role}</span>
                        </td>
                        <td>
                          <span className={`badge ${u.is_active ? 'badge-normal' : 'badge-neutral'}`}>
                            {u.is_active ? 'ACTIVE' : 'DISABLED'}
                          </span>
                        </td>
                        <td>
                          {u.role !== 'MANAGER' && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={busyKey === `user-${u.user_id}`}
                              onClick={() => void handleToggleUserActive(u)}
                            >
                              {u.is_active ? 'Deactivate' : 'Activate'}
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
            <div className="card">
              <div className="card-header">
                <div>
                  <h3 className="card-title">
                    <ShieldCheck size={17} />
                    Assign Machine Operators &amp; Technicians
                  </h3>
                  <p className="card-subtitle">
                    Workers only see and control machines assigned to them here.
                  </p>
                </div>
              </div>
              <form
                onSubmit={(e) => void handleSaveAssignment(e)}
                style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}
              >
                <div className="form-field">
                  <label className="form-label">Machine</label>
                  <select
                    className="select"
                    value={assignMachineId}
                    onChange={(e) => setAssignMachineId(e.target.value)}
                    required
                  >
                    {machines.map((m) => (
                      <option key={m.machine_id} value={m.machine_id}>
                        {m.machine_name} ({m.machine_id})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-grid">
                  <div className="form-field">
                    <label className="form-label">Worker</label>
                    <select
                      className="select"
                      value={assignWorkerId}
                      onChange={(e) => setAssignWorkerId(e.target.value)}
                    >
                      <option value="">(Unassigned)</option>
                      {workers
                        .filter((w) => w.is_active)
                        .map((w) => (
                          <option key={w.user_id} value={w.user_id}>
                            {w.full_name} (@{w.username})
                          </option>
                        ))}
                    </select>
                  </div>
                  <div className="form-field">
                    <label className="form-label">Technician</label>
                    <select
                      className="select"
                      value={assignMachineTechId}
                      onChange={(e) => setAssignMachineTechId(e.target.value)}
                    >
                      <option value="">(Unassigned)</option>
                      {technicians.map((t) => (
                        <option key={t.user_id} value={t.user_id}>
                          {t.full_name} (@{t.username})
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <div className="row-actions">
                  <button
                    type="submit"
                    className="btn btn-primary btn-sm"
                    disabled={!assignMachineId || busyKey === 'save-assignment'}
                  >
                    Save Assignment
                  </button>
                </div>
              </form>
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Active Machine Assignments ({assignments.length})</h3>
              </div>
              {assignments.length === 0 ? (
                <div className="empty-state">No active machine assignments configured.</div>
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Machine</th>
                        <th>Worker</th>
                        <th>Technician</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {assignments.map((a) => (
                        <tr key={a.assignment_id}>
                          <td className="mono">{a.machine_id}</td>
                          <td>{a.worker_name || '—'}</td>
                          <td>{a.technician_name || '—'}</td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() =>
                                void runMachineAction(`del-assign-${a.assignment_id}`, async () => {
                                  await api.deleteAssignment(a.assignment_id);
                                  await reconcileAll();
                                })
                              }
                            >
                              <Trash2 size={13} />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>
      ) : (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <FileText size={17} />
                System Security &amp; Operational Audit Log
              </h3>
              <p className="card-subtitle">
                Persistent SQLite audit trail across auth, controls, maintenance, and recovery.
              </p>
            </div>
            <div className="row-actions">
              <input
                className="input"
                style={{ width: 140 }}
                placeholder="Machine ID"
                value={auditMachineFilter}
                onChange={(e) => setAuditMachineFilter(e.target.value)}
              />
              <input
                className="input"
                style={{ width: 170 }}
                placeholder="Operation"
                value={auditOpFilter}
                onChange={(e) => setAuditOpFilter(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void loadAudit()}
              >
                Filter
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={auditLogs.length === 0}
                onClick={() =>
                  exportRowsToCsv(
                    'cnc_audit_log.csv',
                    ['timestamp', 'username', 'role', 'machine_id', 'operation', 'result', 'metadata'],
                    auditLogs.map((a) => [
                      a.timestamp,
                      a.acting_username ?? '',
                      a.acting_role ?? '',
                      a.machine_id ?? '',
                      a.operation,
                      a.operation_result,
                      JSON.stringify(a.metadata),
                    ]),
                  )
                }
              >
                <Download size={13} />
                Export CSV
              </button>
            </div>
          </div>
          {auditLogs.length === 0 ? (
            <div className="empty-state">No audit records match the current filter.</div>
          ) : (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Actor</th>
                    <th>Machine</th>
                    <th>Operation</th>
                    <th>Result</th>
                    <th>Metadata</th>
                  </tr>
                </thead>
                <tbody>
                  {auditLogs.map((log) => (
                    <tr key={log.audit_id}>
                      <td>{formatTimestamp(log.timestamp)}</td>
                      <td>
                        {log.acting_username || 'SYSTEM'}{' '}
                        <span className="card-subtitle">({log.acting_role || '—'})</span>
                      </td>
                      <td className="mono">{log.machine_id || '—'}</td>
                      <td className="mono">{log.operation}</td>
                      <td>
                        <span
                          className={`badge ${
                            log.operation_result === 'SUCCESS'
                              ? 'badge-normal'
                              : log.operation_result === 'DENIED'
                                ? 'badge-warning'
                                : 'badge-emergency'
                          }`}
                        >
                          {log.operation_result}
                        </span>
                      </td>
                      <td className="mono" style={{ fontSize: '0.75rem', maxWidth: 280 }}>
                        {JSON.stringify(log.metadata)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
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
                  void runMachineAction(`${slowTarget.machine_id}-slow`, async () => {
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

      {/* Assign Technician Modal */}
      {assignReqTarget && (
        <div className="modal-backdrop" onClick={() => setAssignReqTarget(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">
              Assign Technician — {assignReqTarget.machine_id}
            </h3>
            <div className="form-field">
              <label className="form-label">Technician</label>
              <select
                className="select"
                value={assignTechId}
                onChange={(e) => setAssignTechId(e.target.value)}
              >
                {technicians.map((t) => (
                  <option key={t.user_id} value={t.user_id}>
                    {t.full_name} (@{t.username})
                  </option>
                ))}
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Priority</label>
              <select
                className="select"
                value={assignPriority}
                onChange={(e) => setAssignPriority(e.target.value)}
              >
                <option value="LOW">LOW</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="HIGH">HIGH</option>
                <option value="CRITICAL">CRITICAL</option>
              </select>
            </div>
            <div className="form-field">
              <label className="form-label">Supervisor Notes (Optional)</label>
              <input
                className="input"
                value={assignNotes}
                onChange={(e) => setAssignNotes(e.target.value)}
              />
            </div>
            <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setAssignReqTarget(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!assignTechId}
                onClick={() =>
                  void runMachineAction(`assign-${assignReqTarget.request_id}`, async () => {
                    await api.assignMaintenanceTechnician(assignReqTarget.request_id, {
                      technician_id: assignTechId,
                      priority: assignPriority || undefined,
                      notes: assignNotes.trim() || undefined,
                    });
                    setAssignReqTarget(null);
                    await reconcileAll();
                  })
                }
              >
                Confirm Assignment
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Log Inspection Record Modal */}
      {recordTargetReq && (
        <div className="modal-backdrop" onClick={() => setRecordTargetReq(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">Log Inspection Record — {recordTargetReq.machine_id}</h3>
            <div className="form-field">
              <label className="form-label">Diagnosed Issue *</label>
              <input
                className="input"
                minLength={2}
                required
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
                Tool / Cutting Insert Replaced
              </label>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={awaitingRecovery}
                  onChange={(e) => setAwaitingRecovery(e.target.checked)}
                />
                Move Request to Awaiting Recovery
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
              <button
                type="button"
                className="btn btn-primary"
                onClick={() =>
                  void runMachineAction(`rec-${recordTargetReq.request_id}`, async () => {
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
                    await Promise.all([reconcileAll(), loadManagerExtras()]);
                  })
                }
              >
                Save Record
              </button>
            </div>
          </div>
        </div>
      )}

      {issueModalOpen && (
        <ReportIssueModal
          machines={machines}
          onClose={() => setIssueModalOpen(false)}
          onCreated={() => {
            void reconcileAll();
            pushToast({
              severity: 'SUCCESS',
              title: 'Maintenance Request Created',
              message: 'New maintenance task added to queue.',
            });
          }}
        />
      )}
    </PortalShell>
  );
}
