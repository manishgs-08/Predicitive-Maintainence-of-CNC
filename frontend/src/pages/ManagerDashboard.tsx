import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  ChevronDown,
  ChevronRight,
  Cpu,
  Download,
  FileText,
  Gauge,
  HelpCircle,
  PlusCircle,
  ShieldCheck,
  Sliders,
  Sparkles,
  Trash2,
  UserPlus,
  Users,
  Wrench,
  X,
} from 'lucide-react';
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
import * as api from '../api/endpoints';
import {
  MachineStateBadge,
  MaintenanceStatusBadge,
  PriorityBadge,
  RiskLevelBadge,
} from '../components/Badges';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { GuidedLifecycleCard } from '../components/GuidedLifecycleCard';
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
  ShapExplanation,
  SystemStatusResponse,
  UserResponse,
} from '../types/api';
import {
  exportRowsToCsv,
  formatNumber,
  formatProbability,
  formatScenarioLabel,
  formatTimestamp,
  normalizeReadings,
  type GuidedPrimaryAction,
} from '../utils/formatters';

type ManagerSection = 'overview' | 'diagnostics' | 'maintenance' | 'users' | 'audit';

const GUIDED_DEMO_FLEET: Array<{
  machine_id: string;
  machine_name: string;
  machine_type: MachineType;
  scenario: string;
}> = [
  {
    machine_id: 'CNC-001',
    machine_name: 'Haas Mill Alpha (Normal)',
    machine_type: 'L',
    scenario: 'normal',
  },
  {
    machine_id: 'CNC-002',
    machine_name: 'Mazak Lathe Beta (Tool Wear)',
    machine_type: 'M',
    scenario: 'increasing_tool_wear',
  },
  {
    machine_id: 'CNC-003',
    machine_name: 'DMG Mori Gamma (High Torque)',
    machine_type: 'H',
    scenario: 'high_torque',
  },
];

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
  const [diagTab, setDiagTab] = useState<'live' | 'whatif'>('live');
  const [selectedMachineId, setSelectedMachineId] = useState<string>('');
  const [selectedExplanation, setSelectedExplanation] = useState<ShapExplanation | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [showDemoGuide, setShowDemoGuide] = useState(false);

  // Manager extra datasets
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);
  const [users, setUsers] = useState<UserResponse[]>([]);
  const [records, setRecords] = useState<MaintenanceRecord[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditRecordResponse[]>([]);
  const [auditMachineFilter, setAuditMachineFilter] = useState('');
  const [auditOpFilter, setAuditOpFilter] = useState('');

  // Machine registration modal
  const [registerModalOpen, setRegisterModalOpen] = useState(false);
  const [regId, setRegId] = useState('');
  const [regName, setRegName] = useState('');
  const [regType, setRegType] = useState<MachineType>('M');
  const [regScenario, setRegScenario] = useState('normal');
  const [showAdvancedReg, setShowAdvancedReg] = useState(false);
  const [regTickInterval, setRegTickInterval] = useState('1.0');
  const [regSeed, setRegSeed] = useState('');
  const [regMaxHistory, setRegMaxHistory] = useState('500');
  const [regAiEnabled, setRegAiEnabled] = useState(true);
  const [regControlEnabled, setRegControlEnabled] = useState(true);
  const [regShapEnabled, setRegShapEnabled] = useState(true);
  const [regCritTicks, setRegCritTicks] = useState('2');
  const [regRecTicks, setRegRecTicks] = useState('3');

  // Consequential action confirmations & modals
  const [estopTarget, setEstopTarget] = useState<MachineResponse | null>(null);
  const [estopReason, setEstopReason] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<MachineResponse | null>(null);
  const [slowTarget, setSlowTarget] = useState<MachineResponse | null>(null);
  const [slowFactor, setSlowFactor] = useState('0.5');
  const [issueModalOpen, setIssueModalOpen] = useState(false);

  // Assign technician modal
  const [assignReqTarget, setAssignReqTarget] = useState<MaintenanceRequest | null>(null);
  const [assignTechId, setAssignTechId] = useState('');
  const [assignPriority, setAssignPriority] = useState('');
  const [assignNotes, setAssignNotes] = useState('');

  // Log inspection record modal
  const [recordTargetReq, setRecordTargetReq] = useState<MaintenanceRequest | null>(null);
  const [inspNotes, setInspNotes] = useState('');
  const [diagIssue, setDiagIssue] = useState('');
  const [maintPerformed, setMaintPerformed] = useState('');
  const [toolReplaced, setToolReplaced] = useState(false);
  const [mechanicalRepair, setMechanicalRepair] = useState(false);
  const [coolingServiced, setCoolingServiced] = useState(false);
  const [fullOverhaul, setFullOverhaul] = useState(false);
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
    } else if (assignMachineId && !machines.some((m) => m.machine_id === assignMachineId)) {
      setAssignMachineId(machines[0]?.machine_id || '');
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

  useEffect(() => {
    if (!selectedMachine || activeSection !== 'overview') {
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

  const activeQueue = useMemo(
    () =>
      maintenanceRequests.filter(
        (r) => r.status !== 'COMPLETED' && r.status !== 'CANCELLED',
      ),
    [maintenanceRequests],
  );

  const selectedOpenRequest = useMemo(
    () =>
      selectedMachine
        ? activeQueue.find((r) => r.machine_id === selectedMachine.machine_id) || null
        : null,
    [activeQueue, selectedMachine],
  );

  const hasInspectionForSelectedOpen = useMemo(
    () =>
      selectedOpenRequest
        ? records.some((rec) => rec.maintenance_request_id === selectedOpenRequest.request_id)
        : false,
    [records, selectedOpenRequest],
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

  const sections: NavSection[] = [
    {
      id: 'overview',
      label: 'Fleet & Guided Control',
      icon: <Activity size={16} />,
      badge: machines.length,
    },
    {
      id: 'diagnostics',
      label: 'AI Diagnostics & What-If',
      icon: <Gauge size={16} />,
    },
    {
      id: 'maintenance',
      label: 'Maintenance Workflow',
      icon: <Wrench size={16} />,
      badge: activeQueue.length,
    },
    { id: 'users', label: 'People & Assignments', icon: <Users size={16} /> },
    { id: 'audit', label: 'Reports & Audit Log', icon: <FileText size={16} /> },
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

  const handleInitializeDemoFleet = async () => {
    await runMachineAction('demo-fleet', async () => {
      const existingIds = new Set(machines.map((m) => m.machine_id));
      const defaultWorker = workers.find((w) => w.is_active)?.user_id ?? null;
      const defaultTech = technicians[0]?.user_id ?? null;
      let createdCount = 0;
      const failures: string[] = [];

      for (const spec of GUIDED_DEMO_FLEET) {
        if (existingIds.has(spec.machine_id)) continue;
        try {
          const created = await api.registerMachine({
            machine_id: spec.machine_id,
            machine_name: spec.machine_name,
            machine_type: spec.machine_type,
            scenario: spec.scenario,
            tick_interval: 1.0,
            seed: null,
            max_history: 500,
            ai_enabled: true,
            control_enabled: true,
            shap_enabled: true,
            critical_confirm_ticks: 2,
            recovery_confirm_ticks: 3,
          });
          createdCount += 1;
          updateMachineLocal(created);
          if (defaultWorker || defaultTech) {
            await api.createAssignment({
              machine_id: created.machine_id,
              worker_id: defaultWorker,
              technician_id: defaultTech,
            });
          }
        } catch (err) {
          failures.push(
            `${spec.machine_id}: ${err instanceof Error ? err.message : 'failed'}`,
          );
        }
      }

      await Promise.all([reconcileAll(), loadManagerExtras()]);
      if (createdCount > 0) {
        setSelectedMachineId(GUIDED_DEMO_FLEET[0].machine_id);
        pushToast({
          severity: 'SUCCESS',
          title: 'Demo Digital Twin Fleet Ready',
          message: `Created ${createdCount} CNC twin(s). Select any machine and click Start Simulation.`,
        });
      }
      if (failures.length > 0) {
        setActionError(`Some demo machines could not be created: ${failures.join('; ')}`);
      }
    });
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
      setRegisterModalOpen(false);
      pushToast({
        severity: 'SUCCESS',
        title: `Registered ${created.machine_id}`,
        message: `${created.machine_name} (${created.machine_type}) is ready. Click Start Simulation to begin.`,
      });
      await Promise.all([reconcileAll(), loadManagerExtras()]);
      setActiveSection('overview');
    });
  };

  const handlePrimaryLifecycleAction = (action: GuidedPrimaryAction) => {
    if (!selectedMachine) return;
    if (action === 'start') {
      void runMachineAction(`${selectedMachine.machine_id}-start`, async () => {
        const updated = await api.startMachine(selectedMachine.machine_id);
        updateMachineLocal(updated);
      });
    } else if (action === 'inspect_ai') {
      setDiagTab('live');
      setActiveSection('diagnostics');
    } else if (action === 'assign_tech' && selectedOpenRequest) {
      setAssignReqTarget(selectedOpenRequest);
      setAssignTechId(selectedOpenRequest.assigned_technician_id || technicians[0]?.user_id || '');
      setAssignPriority(selectedOpenRequest.priority);
      setAssignNotes('');
    } else if (action === 'enter_maintenance') {
      void runMachineAction(`${selectedMachine.machine_id}-maint`, async () => {
        const updated = await api.enterMaintenance(selectedMachine.machine_id);
        updateMachineLocal(updated);
        await reconcileAll();
      });
    } else if (action === 'complete_task' && selectedOpenRequest) {
      void runMachineAction(`complete-${selectedOpenRequest.request_id}`, async () => {
        await api.completeMaintenanceRequest(selectedOpenRequest.request_id);
        await reconcileAll();
      });
    }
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

  const handleSaveInspectionRecord = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!recordTargetReq) return;
    await runMachineAction(`rec-${recordTargetReq.request_id}`, async () => {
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
      await Promise.all([reconcileAll(), loadManagerExtras()]);
      pushToast({
        severity: 'SUCCESS',
        title: 'Inspection Record Saved',
        message: 'Record added to maintenance history.',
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
              <span className="kpi-label">Registered Twins</span>
              <span className="kpi-value mono">
                {summary?.total_registered_machines ?? machines.length}
              </span>
              <span className="kpi-sub">
                {summary?.active_simulation_tasks ?? 0} simulating live (max{' '}
                {systemStatus?.max_machines ?? 25})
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
              <span className="kpi-label">Open Maintenance</span>
              <span className="kpi-value mono">{activeQueue.length}</span>
              <span className="kpi-sub">
                In Maint Mode: {summary?.maintenance_machines ?? 0}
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
              <span className="kpi-sub">Requires technician recovery</span>
            </div>
            <div className="kpi-card">
              <span className="kpi-label">AI &amp; Explainability</span>
              <span className="kpi-value" style={{ fontSize: '1.02rem' }}>
                {systemStatus?.model_loaded ? 'XGBoost Ready' : 'Model Warming'}
              </span>
              <span className="kpi-sub">
                SHAP: {systemStatus?.explainer_warmed ? 'Ready' : 'Pending'}
              </span>
            </div>
          </div>

          {/* Faculty / Live Demo Walkthrough Toggle */}
          <div className="card" style={{ padding: '12px 18px' }}>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 10,
                flexWrap: 'wrap',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <HelpCircle size={16} color="var(--accent)" />
                <span style={{ fontSize: '0.86rem', fontWeight: 600 }}>
                  Predictive Maintenance Workflow: Initialize → Simulate → Monitor → Predict &amp;
                  Explain → Decide → Maintain → Recover
                </span>
              </div>
              <div className="row-actions">
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setShowDemoGuide((v) => !v)}
                >
                  {showDemoGuide ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  Demonstration Guide
                </button>
                {machines.length < 3 && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={busyKey === 'demo-fleet'}
                    onClick={() => void handleInitializeDemoFleet()}
                  >
                    <Sparkles size={14} />
                    {busyKey === 'demo-fleet' ? 'Setting up...' : 'Add Guided Demo Twins'}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => setRegisterModalOpen(true)}
                >
                  <PlusCircle size={14} />
                  Register Machine
                </button>
              </div>
            </div>

            {showDemoGuide && (
              <div className="advanced-drawer" style={{ marginTop: 10 }}>
                <strong style={{ fontSize: '0.84rem' }}>
                  Suggested Live Demonstration Steps (Software Simulation):
                </strong>
                <ol
                  style={{
                    margin: 0,
                    paddingLeft: 18,
                    fontSize: '0.82rem',
                    lineHeight: 1.6,
                    color: 'var(--text-secondary)',
                  }}
                >
                  <li>
                    Click <strong>Add Guided Demo Twins</strong> (or <strong>Register Machine</strong>
                    ) to initialize simulated CNC machines.
                  </li>
                  <li>
                    Select a machine below and click <strong>Start Simulation</strong> — live
                    sensors, XGBoost failure prediction, and SHAP explanations begin automatically.
                  </li>
                  <li>
                    Open <strong>AI Diagnostics &amp; What-If</strong> to show live telemetry charts
                    and plain-English SHAP factor drivers (or run the What-If stress preset).
                  </li>
                  <li>
                    In <strong>Simulation &amp; Advanced Controls</strong>, switch a running machine
                    to <em>Combined Stress</em> or trigger a controlled <em>Emergency Stop</em> to
                    demonstrate closed-loop lockout protection.
                  </li>
                  <li>
                    Under <strong>Maintenance Workflow</strong>, assign an active Technician, then
                    sign in as <code>tech1</code> to accept, inspect, log a maintenance record, and
                    approve recovery returning the machine safely to <code>IDLE</code>.
                  </li>
                </ol>
              </div>
            )}
          </div>

          {/* Empty State Onboarding vs Fleet Selector + Guided Workbench */}
          {machines.length === 0 ? (
            <div className="card" style={{ textAlign: 'center', padding: '36px 24px' }}>
              <Cpu size={36} style={{ opacity: 0.6, marginBottom: 10 }} />
              <h3 style={{ fontSize: '1.1rem', marginBottom: 6 }}>
                Welcome to the CNC Predictive Maintenance Control Center
              </h3>
              <p
                className="card-subtitle"
                style={{ maxWidth: 620, margin: '0 auto 18px', lineHeight: 1.5 }}
              >
                No virtual CNC machines are registered yet. Initialize the 3-machine demo fleet to
                start monitoring simulated machining, XGBoost failure predictions, SHAP explanations,
                and autonomous maintenance control immediately, or create a custom machine.
              </p>
              <div className="row-actions" style={{ justifyContent: 'center' }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busyKey === 'demo-fleet'}
                  onClick={() => void handleInitializeDemoFleet()}
                >
                  <Sparkles size={16} />
                  {busyKey === 'demo-fleet'
                    ? 'Initializing Demo Fleet...'
                    : 'Initialize Guided Demo Fleet'}
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setRegisterModalOpen(true)}
                >
                  <PlusCircle size={15} />
                  Register Custom Machine
                </button>
              </div>
            </div>
          ) : (
            <>
              {selectedMachine && (
                <GuidedLifecycleCard
                  machine={selectedMachine}
                  role="MANAGER"
                  openRequest={selectedOpenRequest}
                  hasInspectionForOpenRequest={hasInspectionForSelectedOpen}
                  explanation={selectedExplanation}
                  scenarios={scenariosMeta?.scenarios ?? []}
                  isAssignedToUser
                  busyAction={busyKey}
                  onPrimaryAction={handlePrimaryLifecycleAction}
                  onStop={() =>
                    void runMachineAction(`${selectedMachine.machine_id}-stop`, async () => {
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
                    void runMachineAction(`${selectedMachine.machine_id}-maint`, async () => {
                      const updated = await api.enterMaintenance(selectedMachine.machine_id);
                      updateMachineLocal(updated);
                      await reconcileAll();
                    })
                  }
                  onScenarioChange={(scenario) =>
                    void runMachineAction(`${selectedMachine.machine_id}-scenario`, async () => {
                      const updated = await api.changeMachineScenario(
                        selectedMachine.machine_id,
                        scenario,
                      );
                      updateMachineLocal(updated);
                    })
                  }
                  onDegradationRateChange={(rate) =>
                    void runMachineAction(`${selectedMachine.machine_id}-rate`, async () => {
                      const updated = await api.changeMachineScenario(
                        selectedMachine.machine_id,
                        selectedMachine.scenario,
                        rate,
                      );
                      updateMachineLocal(updated);
                    })
                  }
                  onRemoveMachine={() => setDeleteTarget(selectedMachine)}
                />
              )}

              <div className="card">
                <div className="card-header">
                  <div>
                    <h3 className="card-title">
                      <Cpu size={17} />
                      Registered CNC Fleet ({machines.length})
                    </h3>
                    <p className="card-subtitle">
                      Select any machine row to focus its Guided Control Workbench above.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={handleExportFleetCsv}
                  >
                    <Download size={14} />
                    Export Fleet CSV
                  </button>
                </div>

                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Machine</th>
                        <th>Status</th>
                        <th>Risk / Prob</th>
                        <th>Simulated Condition</th>
                        <th>Key Readings</th>
                        <th>Assigned Team</th>
                        <th>View</th>
                      </tr>
                    </thead>
                    <tbody>
                      {machines.map((m) => {
                        const r = normalizeReadings(m.latest_sensor_readings);
                        const assign = assignments.find((a) => a.machine_id === m.machine_id);
                        const isSelected = selectedMachine?.machine_id === m.machine_id;
                        return (
                          <tr
                            key={m.machine_id}
                            className={isSelected ? 'machine-row-selected' : undefined}
                            style={{ cursor: 'pointer' }}
                            onClick={() => setSelectedMachineId(m.machine_id)}
                          >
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
                            <td>{formatScenarioLabel(m.scenario)}</td>
                            <td className="mono" style={{ fontSize: '0.78rem' }}>
                              {formatNumber(r.rotationalSpeedRpm, 0)} rpm ·{' '}
                              {formatNumber(r.torqueNm, 1)} Nm
                              <div className="card-subtitle">
                                Wear {formatNumber(r.toolWearMin, 1)}m ·{' '}
                                {formatNumber(r.processTempK, 1)}K
                              </div>
                            </td>
                            <td style={{ fontSize: '0.78rem' }}>
                              <div>Op: {assign?.worker_name || 'Unassigned'}</div>
                              <div className="card-subtitle">
                                Tech: {assign?.technician_name || 'Unassigned'}
                              </div>
                            </td>
                            <td>
                              <button
                                type="button"
                                className={`btn btn-sm ${isSelected ? 'btn-primary' : 'btn-secondary'}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedMachineId(m.machine_id);
                                }}
                              >
                                {isSelected ? 'Selected' : 'Select'}
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="grid-2">
                <div className="card">
                  <div className="card-header">
                    <h3 className="card-title">Fleet Risk Level Distribution</h3>
                  </div>
                  <div style={{ width: '100%', height: 210 }}>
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
                  <div style={{ width: '100%', height: 210 }}>
                    <ResponsiveContainer>
                      <BarChart data={probChartData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="var(--border-subtle)" />
                        <XAxis dataKey="machine_id" tick={{ fontSize: 11 }} />
                        <YAxis domain={[0, 100]} unit="%" tick={{ fontSize: 11 }} />
                        <Tooltip
                          formatter={(v) => [`${Number(v ?? 0).toFixed(2)}%`, 'Failure Prob']}
                        />
                        <Bar dataKey="probability" fill="#2563eb" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>
            </>
          )}
        </>
      ) : activeSection === 'diagnostics' ? (
        <>
          <div className="card" style={{ padding: '12px 18px' }}>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <div className="row-actions">
                <button
                  type="button"
                  className={`btn btn-sm ${diagTab === 'live' ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => setDiagTab('live')}
                >
                  <Gauge size={14} />
                  Live Machine Telemetry &amp; SHAP
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${diagTab === 'whatif' ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => setDiagTab('whatif')}
                >
                  <Sliders size={14} />
                  What-If AI Simulator
                </button>
              </div>

              {diagTab === 'live' && machines.length > 0 && (
                <div className="row-actions">
                  <label className="form-label" style={{ marginRight: 4 }}>
                    Machine:
                  </label>
                  <select
                    className="select"
                    style={{ minWidth: 230 }}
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
              )}
            </div>
          </div>

          {diagTab === 'whatif' ? (
            <WhatIfPredictorPanel />
          ) : selectedMachine ? (
            <MachineDiagnosticsPanel machine={selectedMachine} allowCsvExport />
          ) : (
            <div className="card empty-state">
              No machines registered yet. Return to Fleet &amp; Guided Control to initialize a
              machine.
            </div>
          )}
        </>
      ) : activeSection === 'maintenance' ? (
        <>
          <div className="banner banner-info">
            <span>
              <strong>Safety Separation:</strong> Managers triage issues, assign technicians, initiate
              maintenance, and close non-lockout tasks. Only an{' '}
              <strong>assigned Technician</strong> can approve emergency lockout recovery (
              <code>POST /recover</code>).
            </span>
          </div>

          <div className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Maintenance Requests ({maintenanceRequests.length})</h3>
                <p className="card-subtitle">
                  Each request shows only valid next actions for its current stage.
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
                      <th>Next Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {maintenanceRequests.map((req) => {
                      const machine = machines.find((m) => m.machine_id === req.machine_id);
                      const isClosed = req.status === 'COMPLETED' || req.status === 'CANCELLED';
                      const canAssign =
                        req.status === 'OPEN' ||
                        req.status === 'ASSIGNED' ||
                        req.status === 'ACCEPTED';
                      const canStartMaint =
                        !isClosed &&
                        (req.status === 'OPEN' ||
                          req.status === 'ASSIGNED' ||
                          req.status === 'ACCEPTED') &&
                        machine &&
                        (machine.current_status === 'IDLE' || machine.current_status === 'STOPPED');
                      const canComplete =
                        (req.status === 'IN_PROGRESS' || req.status === 'AWAITING_RECOVERY') &&
                        machine &&
                        !machine.emergency_lockout &&
                        machine.current_status !== 'MAINTENANCE';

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
                                  {req.assigned_technician_id ? 'Reassign Tech' : 'Assign Tech'}
                                </button>
                              )}
                              {canStartMaint && (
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
                                  Enter Maint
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
                              {canComplete && (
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
                              {!isClosed &&
                                !canComplete &&
                                (machine?.emergency_lockout ||
                                  machine?.current_status === 'MAINTENANCE') && (
                                  <span className="card-subtitle">Technician recovery required</span>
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
                    Creates WORKER operator accounts; Manager/Technician roles are provisioned via
                    trusted backend bootstrap.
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
                    Workers and technicians only operate or recover machines assigned to them.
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
                              aria-label={`Remove assignment for ${a.machine_id}`}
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
                Export Audit CSV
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

      {/* Register Machine Modal */}
      {registerModalOpen && (
        <div className="modal-backdrop" onClick={() => setRegisterModalOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="card-header" style={{ marginBottom: 0 }}>
              <div>
                <h3 className="card-title">
                  <PlusCircle size={17} />
                  Register Virtual CNC Machine
                </h3>
                <p className="card-subtitle">
                  Creates a simulated CNC digital twin calibrated to AI4I 2020.
                </p>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setRegisterModalOpen(false)}
              >
                <X size={16} />
              </button>
            </div>
            <form
              onSubmit={(e) => void handleRegisterMachine(e)}
              style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
            >
              <div className="form-grid">
                <div className="form-field">
                  <label className="form-label">Machine ID *</label>
                  <input
                    className="input mono"
                    placeholder="e.g. CNC-004"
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
                        {formatScenarioLabel(s.name)}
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
                  Advanced Simulation Settings
                </button>
                {showAdvancedReg && (
                  <div className="advanced-drawer">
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
                        <label className="form-label">Critical Confirm Ticks</label>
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
                        <label className="form-label">Recovery Confirm Ticks</label>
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
                    <div className="row-actions">
                      <label className="checkbox-row">
                        <input
                          type="checkbox"
                          checked={regAiEnabled}
                          onChange={(e) => setRegAiEnabled(e.target.checked)}
                        />
                        AI Prediction
                      </label>
                      <label className="checkbox-row">
                        <input
                          type="checkbox"
                          checked={regControlEnabled}
                          onChange={(e) => setRegControlEnabled(e.target.checked)}
                        />
                        Autonomous Control
                      </label>
                      <label className="checkbox-row">
                        <input
                          type="checkbox"
                          checked={regShapEnabled}
                          onChange={(e) => setRegShapEnabled(e.target.checked)}
                        />
                        SHAP Explainability
                      </label>
                    </div>
                  </div>
                )}
              </div>

              <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setRegisterModalOpen(false)}
                >
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={busyKey === 'register'}>
                  {busyKey === 'register' ? 'Registering...' : 'Register Machine'}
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

      {/* Log Inspection Record Modal (Validated Form) */}
      {recordTargetReq && (
        <div className="modal-backdrop" onClick={() => setRecordTargetReq(null)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <h3 className="card-title">Log Inspection Record — {recordTargetReq.machine_id}</h3>
            <form
              onSubmit={(e) => void handleSaveInspectionRecord(e)}
              style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}
            >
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
              <div className="row-actions" style={{ flexWrap: 'wrap', gap: 10 }}>
                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={toolReplaced || fullOverhaul}
                    disabled={fullOverhaul}
                    onChange={(e) => setToolReplaced(e.target.checked)}
                  />
                  Tool / Cutting Insert Replaced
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
                  Complete Overhaul (All)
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
                <button type="submit" className="btn btn-primary">
                  Save Record
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={estopTarget !== null}
        title={`Confirm Emergency Stop — ${estopTarget?.machine_id ?? ''}`}
        description="Triggering an emergency stop immediately halts the CNC twin and activates emergency lockout. An assigned technician must complete inspection and approve recovery before restart."
        confirmLabel="Confirm Emergency Stop"
        confirmVariant="danger"
        busy={busyKey === `${estopTarget?.machine_id}-emg`}
        reasonLabel="Reason (Optional)"
        reasonValue={estopReason}
        reasonPlaceholder="e.g. Controlled emergency drill or overload check"
        onReasonChange={setEstopReason}
        onCancel={() => setEstopTarget(null)}
        onConfirm={() => {
          if (!estopTarget) return;
          const target = estopTarget;
          void runMachineAction(`${target.machine_id}-emg`, async () => {
            const updated = await api.stopMachine(target.machine_id, {
              emergency: true,
              stop_task: true,
              reason: estopReason.trim() || 'Manager triggered emergency stop',
            });
            updateMachineLocal(updated);
            setEstopTarget(null);
            await reconcileAll();
          });
        }}
      />

      <ConfirmDialog
        open={deleteTarget !== null}
        title={`Remove Machine — ${deleteTarget?.machine_id ?? ''}`}
        description={`Removing "${deleteTarget?.machine_name ?? ''}" stops its simulation task and archives it from the active fleet. This cannot be done while in emergency lockout or maintenance.`}
        confirmLabel="Remove Machine"
        confirmVariant="danger"
        busy={busyKey === `${deleteTarget?.machine_id}-del`}
        onCancel={() => setDeleteTarget(null)}
        onConfirm={() => {
          if (!deleteTarget) return;
          const target = deleteTarget;
          void runMachineAction(`${target.machine_id}-del`, async () => {
            await api.removeMachine(target.machine_id);
            setDeleteTarget(null);
            await Promise.all([reconcileAll(), loadManagerExtras()]);
          });
        }}
      />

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
