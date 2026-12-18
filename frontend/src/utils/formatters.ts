import type {
  MachineResponse,
  MaintenanceRequest,
  SensorReadings,
  ShapExplanation,
  UserRole,
} from '../types/api';

export interface NormalizedReadings {
  type: string;
  airTempK: number;
  processTempK: number;
  rotationalSpeedRpm: number;
  torqueNm: number;
  toolWearMin: number;
}

export function normalizeReadings(readings?: SensorReadings | null): NormalizedReadings {
  if (!readings) {
    return {
      type: 'M',
      airTempK: 0,
      processTempK: 0,
      rotationalSpeedRpm: 0,
      torqueNm: 0,
      toolWearMin: 0,
    };
  }
  return {
    type: String(readings.Type ?? readings.machine_type ?? 'M'),
    airTempK: Number(readings['Air temperature [K]'] ?? readings.air_temperature ?? 0),
    processTempK: Number(readings['Process temperature [K]'] ?? readings.process_temperature ?? 0),
    rotationalSpeedRpm: Number(readings['Rotational speed [rpm]'] ?? readings.rotational_speed ?? 0),
    torqueNm: Number(readings['Torque [Nm]'] ?? readings.torque ?? 0),
    toolWearMin: Number(readings['Tool wear [min]'] ?? readings.tool_wear ?? 0),
  };
}

export function kelvinToCelsius(kelvin?: number | null): number | null {
  if (kelvin === null || kelvin === undefined || !Number.isFinite(kelvin) || kelvin <= 0) {
    return null;
  }
  return kelvin - 273.15;
}

export const SCENARIO_META: Record<string, { label: string; description: string }> = {
  normal: {
    label: 'Normal Production',
    description: 'Baseline nominal CNC machining calibrated to AI4I 2020.',
  },
  increasing_tool_wear: {
    label: 'Progressive Tool Wear (Simulated)',
    description: 'Simulates gradual cutting insert wear over time.',
  },
  high_torque: {
    label: 'High Cutting Torque (Simulated)',
    description: 'Simulates elevated cutting torque load and speed drop.',
  },
  temperature_stress: {
    label: 'Thermal Stress (Simulated)',
    description: 'Simulates rising ambient and spindle process temperature.',
  },
  combined_stress: {
    label: 'Combined Stress (Simulated)',
    description: 'Simulates simultaneous wear, torque, and thermal stress.',
  },
};

export function formatScenarioLabel(scenario?: string | null): string {
  if (!scenario) return 'Normal Production';
  return SCENARIO_META[scenario]?.label ?? scenario.replace(/_/g, ' ');
}

const FEATURE_PLAIN_NAMES: Record<string, string> = {
  'Air temperature [K]': 'Air temperature',
  'Process temperature [K]': 'Process temperature',
  'Rotational speed [rpm]': 'Spindle rotational speed',
  'Torque [Nm]': 'Cutting torque',
  'Tool wear [min]': 'Tool wear',
  Type: 'Machine quality grade',
};

export function buildPlainEnglishShapSummary(
  explanation: ShapExplanation | null | undefined,
  failureProbability: number | null | undefined,
  riskLevel: string,
  recommendedAction?: string | null,
): string | null {
  if (!explanation || !Array.isArray(explanation.contributions) || explanation.contributions.length === 0) {
    return null;
  }
  const topRaising = explanation.contributions
    .filter((c) => c.shap_value > 0)
    .sort((a, b) => b.shap_value - a.shap_value)
    .slice(0, 2);
  const topLowering = explanation.contributions
    .filter((c) => c.shap_value < 0)
    .sort((a, b) => a.shap_value - b.shap_value)
    .slice(0, 1);

  const probText =
    failureProbability !== null && failureProbability !== undefined && Number.isFinite(failureProbability)
      ? `${failureProbability.toFixed(1)}%`
      : `${explanation.shap_probability.toFixed(1)}%`;

  const lead =
    riskLevel === 'EMERGENCY' || riskLevel === 'CRITICAL'
      ? `The model flags ${riskLevel.toLowerCase()} failure risk (${probText}).`
      : riskLevel === 'WARNING'
        ? `The model indicates elevated caution (${probText}).`
        : `The model indicates low failure risk (${probText}, NORMAL).`;

  const driverPhrase =
    topRaising.length > 0
      ? ` Main factors increasing predicted risk: ${topRaising
          .map((c) => `${FEATURE_PLAIN_NAMES[c.feature] || c.feature} (${c.value})`)
          .join(' and ')}.`
      : topLowering.length > 0
        ? ` Current readings (notably ${FEATURE_PLAIN_NAMES[topLowering[0].feature] || topLowering[0].feature} at ${topLowering[0].value}) are keeping failure risk low.`
        : '';

  const actionPhrase = recommendedAction ? ` Recommended action: ${recommendedAction}.` : '';
  return `${lead}${driverPhrase}${actionPhrase}`;
}

export const LIFECYCLE_STAGES = [
  { id: 'initialize', label: 'Initialize' },
  { id: 'simulate', label: 'Simulate' },
  { id: 'monitor', label: 'Monitor' },
  { id: 'predict', label: 'Predict & Explain' },
  { id: 'decide', label: 'Decide' },
  { id: 'maintain', label: 'Maintain' },
  { id: 'recover', label: 'Recover' },
] as const;

export type LifecycleStageId = (typeof LIFECYCLE_STAGES)[number]['id'];

export type GuidedPrimaryAction =
  | 'start'
  | 'inspect_ai'
  | 'assign_tech'
  | 'accept_task'
  | 'enter_maintenance'
  | 'log_inspection'
  | 'approve_recovery'
  | 'complete_task'
  | 'none';

export interface GuidedLifecycleSummary {
  stage: LifecycleStageId;
  stageIndex: number;
  whatHappening: string;
  whyHappening: string;
  nextStep: string;
  primaryAction: GuidedPrimaryAction;
  primaryLabel: string;
  tone: 'normal' | 'warning' | 'critical' | 'emergency' | 'info';
}

export function buildGuidedLifecycle(params: {
  machine: MachineResponse;
  role: UserRole;
  openRequest?: MaintenanceRequest | null;
  hasInspectionForOpenRequest: boolean;
  explanation?: ShapExplanation | null;
  isAssignedToUser: boolean;
}): GuidedLifecycleSummary {
  const { machine, role, openRequest, hasInspectionForOpenRequest, explanation, isAssignedToUser } = params;
  const probText = formatProbability(machine.failure_probability);
  const shapPlain = buildPlainEnglishShapSummary(
    explanation,
    machine.failure_probability,
    machine.risk_level,
    machine.ai_recommended_action,
  );

  // 1. Emergency Lockout or Maintenance state -> Decide / Maintain / Recover
  if (machine.emergency_lockout || machine.current_status === 'MAINTENANCE') {
    const isMaint = machine.current_status === 'MAINTENANCE';
    const stage: LifecycleStageId = hasInspectionForOpenRequest
      ? 'recover'
      : isMaint || openRequest?.status === 'ACCEPTED' || openRequest?.status === 'IN_PROGRESS'
        ? 'maintain'
        : 'decide';

    const whatHappening = machine.emergency_lockout
      ? openRequest?.issue_description?.includes('Post-recovery re-lockout')
        ? `Post-Recovery Emergency Lockout on ${machine.machine_id} (${machine.current_status}). Starting production is blocked.`
        : `Emergency Lockout is active on ${machine.machine_id} (${machine.current_status}). Starting production is blocked.`
      : `${machine.machine_id} is currently in Maintenance mode.`;
    const whyHappening =
      machine.emergency_lockout &&
      openRequest?.issue_category === 'MANUAL_EMERGENCY_STOP' &&
      machine.risk_level !== 'EMERGENCY'
        ? `Manual emergency stop was triggered (${openRequest.issue_description}). AI failure risk at halt was ${probText} (${machine.risk_level}).`
        : openRequest?.issue_description?.includes('Post-recovery re-lockout')
          ? openRequest.issue_description
          : shapPlain ||
            openRequest?.issue_description ||
            machine.ai_recommended_action ||
            'Safety control or operator intervention halted operation pending maintenance clearance.';

    if (role === 'TECHNICIAN') {
      if (!isAssignedToUser) {
        return {
          stage,
          stageIndex: LIFECYCLE_STAGES.findIndex((s) => s.id === stage),
          whatHappening,
          whyHappening,
          nextStep: 'You are in read-only inspection scope for this machine; an assigned technician or manager must assign you before you perform maintenance or recovery.',
          primaryAction: 'none',
          primaryLabel: 'Assigned Technician Required',
          tone: machine.emergency_lockout ? 'emergency' : 'info',
        };
      }
      if (openRequest && openRequest.status === 'ASSIGNED') {
        return {
          stage: 'maintain',
          stageIndex: 5,
          whatHappening,
          whyHappening,
          nextStep: 'Step 1: Accept this assigned maintenance task to begin inspection.',
          primaryAction: 'accept_task',
          primaryLabel: '1. Accept Maintenance Task',
          tone: machine.emergency_lockout ? 'emergency' : 'warning',
        };
      }
      if (!isMaint && (machine.current_status === 'STOPPED' || machine.current_status === 'IDLE')) {
        return {
          stage: 'maintain',
          stageIndex: 5,
          whatHappening,
          whyHappening,
          nextStep: 'Step 2: Place the halted machine into MAINTENANCE mode before logging inspection work.',
          primaryAction: 'enter_maintenance',
          primaryLabel: '2. Enter Maintenance Mode',
          tone: machine.emergency_lockout ? 'emergency' : 'warning',
        };
      }
      if (!hasInspectionForOpenRequest) {
        return {
          stage: 'maintain',
          stageIndex: 5,
          whatHappening,
          whyHappening,
          nextStep: 'Step 3: Record your inspection notes, diagnosed issue, and maintenance action performed.',
          primaryAction: 'log_inspection',
          primaryLabel: '3. Log Inspection Record',
          tone: machine.emergency_lockout ? 'emergency' : 'warning',
        };
      }
      return {
        stage: 'recover',
        stageIndex: 6,
        whatHappening: `${machine.machine_id} inspection is logged and awaiting final technician recovery clearance.`,
        whyHappening,
        nextStep: 'Step 4: Approve recovery to clear the lockout and return the machine safely to IDLE (manual start required afterward).',
        primaryAction: 'approve_recovery',
        primaryLabel: '4. Approve Recovery (→ IDLE)',
        tone: 'warning',
      };
    }

    if (role === 'MANAGER') {
      if (openRequest && !openRequest.assigned_technician_id) {
        return {
          stage: 'decide',
          stageIndex: 4,
          whatHappening,
          whyHappening,
          nextStep: 'Assign an active Technician to inspect this machine and clear it for recovery.',
          primaryAction: 'assign_tech',
          primaryLabel: 'Assign Technician',
          tone: machine.emergency_lockout ? 'emergency' : 'warning',
        };
      }
      if (!isMaint && machine.current_status === 'STOPPED') {
        return {
          stage: 'maintain',
          stageIndex: 5,
          whatHappening,
          whyHappening,
          nextStep: `Technician ${openRequest?.assigned_technician_name || 'assigned'} can begin maintenance, or you can transition the halted machine to MAINTENANCE mode now.`,
          primaryAction: 'enter_maintenance',
          primaryLabel: 'Enter Maintenance Mode',
          tone: machine.emergency_lockout ? 'emergency' : 'warning',
        };
      }
      return {
        stage,
        stageIndex: LIFECYCLE_STAGES.findIndex((s) => s.id === stage),
        whatHappening,
        whyHappening,
        nextStep: hasInspectionForOpenRequest
          ? 'Inspection is complete. Waiting for the assigned Technician to approve recovery (Managers cannot approve recovery by safety policy).'
          : `Waiting for Technician (${openRequest?.assigned_technician_name || 'assigned'}) to complete inspection and approve recovery.`,
        primaryAction: 'inspect_ai',
        primaryLabel: 'Inspect AI & Telemetry',
        tone: machine.emergency_lockout ? 'emergency' : 'info',
      };
    }
  }

  // 2. Running / Slowed with elevated risk -> Predict & Explain / Decide
  if (machine.current_status === 'SLOWED' || machine.risk_level === 'CRITICAL' || machine.risk_level === 'EMERGENCY') {
    return {
      stage: 'decide',
      stageIndex: 4,
      whatHappening: `${machine.machine_id} is ${machine.current_status} (${Math.round(machine.speed_factor * 100)}% speed) at ${probText} failure probability.`,
      whyHappening: shapPlain || `AI risk level is ${machine.risk_level}. ${machine.ai_recommended_action}`,
      nextStep:
        role === 'MANAGER' && openRequest && !openRequest.assigned_technician_id
          ? 'Review SHAP failure drivers or assign a technician proactively before emergency lockout triggers.'
          : 'Review live AI risk & SHAP factors to diagnose why risk is elevated.',
      primaryAction: role === 'MANAGER' && openRequest && !openRequest.assigned_technician_id ? 'assign_tech' : 'inspect_ai',
      primaryLabel:
        role === 'MANAGER' && openRequest && !openRequest.assigned_technician_id
          ? 'Assign Technician'
          : 'Review AI Explanation',
      tone: 'critical',
    };
  }

  if (machine.current_status === 'RUNNING') {
    if (machine.risk_level === 'WARNING' || machine.maintenance_required) {
      return {
        stage: 'predict',
        stageIndex: 3,
        whatHappening: `${machine.machine_id} is running with a preventive WARNING (${probText} risk).`,
        whyHappening: shapPlain || machine.ai_recommended_action,
        nextStep: 'Inspect the AI explanation drivers to see which sensor metric is rising.',
        primaryAction: 'inspect_ai',
        primaryLabel: 'Inspect Warning Drivers',
        tone: 'warning',
      };
    }
    return {
      stage: 'monitor',
      stageIndex: 2,
      whatHappening: `${machine.machine_id} is running normally (Tick #${machine.tick_count}, ${probText} risk).`,
      whyHappening:
        shapPlain ||
        `Simulated sensors (${formatScenarioLabel(machine.scenario)}) are within normal bounds; XGBoost and SHAP evaluate each tick automatically.`,
      nextStep:
        role === 'MANAGER'
          ? 'Monitor live health or open Simulation Controls below to test a stress scenario (e.g. Tool Wear or Combined Stress).'
          : 'Continue monitoring live sensor readings and prediction stability.',
      primaryAction: 'inspect_ai',
      primaryLabel: 'View Live Telemetry & SHAP',
      tone: 'normal',
    };
  }

  // 3. IDLE or STOPPED (without lockout) -> Ready to start / resume simulation
  if (openRequest && (openRequest.status === 'IN_PROGRESS' || openRequest.status === 'AWAITING_RECOVERY') && isAssignedToUser) {
    return {
      stage: 'recover',
      stageIndex: 6,
      whatHappening: `${machine.machine_id} is ${machine.current_status} with an active maintenance task (${openRequest.status}).`,
      whyHappening: openRequest.issue_description,
      nextStep: 'Complete the open maintenance request now that work is finished.',
      primaryAction: 'complete_task',
      primaryLabel: 'Complete Maintenance Task',
      tone: 'info',
    };
  }

  return {
    stage: machine.tick_count === 0 ? 'initialize' : 'simulate',
    stageIndex: machine.tick_count === 0 ? 0 : 1,
    whatHappening:
      machine.tick_count === 0
        ? `${machine.machine_id} is initialized in ${machine.current_status} state and ready to simulate.`
        : `${machine.machine_id} is paused in ${machine.current_status} state after ${machine.tick_count} ticks.`,
    whyHappening: `Configured for "${formatScenarioLabel(machine.scenario)}". Starting simulation automatically runs sensor generation, XGBoost failure prediction, SHAP explainability, and autonomous AI control.`,
    nextStep:
      role === 'MANAGER' || isAssignedToUser
        ? 'Click Start Simulation to begin live telemetry and AI monitoring.'
        : 'Ask a Plant Manager to assign this machine to you if operation is required.',
    primaryAction: role === 'MANAGER' || isAssignedToUser ? 'start' : 'none',
    primaryLabel: machine.tick_count === 0 ? 'Start Simulation' : 'Resume Simulation',
    tone: 'info',
  };
}

export function formatTimestamp(ts?: string | null): string {
  if (!ts) return '—';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return ts;
  return date.toLocaleString(undefined, {
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

export function formatRelativeTime(ts?: string | null): string {
  if (!ts) return '—';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return ts;
  const diffSec = Math.round((Date.now() - date.getTime()) / 1000);
  if (diffSec < 5) return 'just now';
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.round(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return date.toLocaleDateString();
}

export function formatProbability(prob?: number | null): string {
  if (prob === null || prob === undefined || !Number.isFinite(prob)) return 'Unavailable';
  return `${prob.toFixed(2)}%`;
}

export function formatNumber(val?: number | null, digits = 1): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—';
  return val.toFixed(digits);
}

export function getWorkerInstruction(machine: MachineResponse): {
  headline: string;
  guidance: string;
  tone: 'danger' | 'warning' | 'success' | 'info';
} {
  if (machine.emergency_lockout) {
    const isRelockout = Boolean(
      machine.last_maintenance_notes?.toLowerCase().includes('post-recovery') ||
        (machine.scenario && machine.scenario !== 'normal' && machine.tick_count > 1),
    );
    return {
      headline: 'EMERGENCY LOCKOUT ACTIVE — DO NOT RESTART',
      guidance: isRelockout
        ? 'Machine halted again after restart because high operating stress or an unresolved fault condition remained active. Do not retry—wait for your technician and manager to verify root-cause repair.'
        : 'Machine halted for safety due to high failure risk or manual emergency stop. Wait for an assigned technician to inspect and approve recovery.',
      tone: 'danger',
    };
  }
  if (machine.current_status === 'MAINTENANCE') {
    return {
      headline: 'MAINTENANCE IN PROGRESS',
      guidance:
        'Machine is locked in maintenance mode. Operation is disabled until technician inspection and recovery clearance.',
      tone: 'info',
    };
  }
  if (machine.current_status === 'SLOWED') {
    return {
      headline: machine.ai_slowed
        ? `AI REDUCED SPEED TO ${Math.round(machine.speed_factor * 100)}%`
        : `OPERATING AT REDUCED SPEED (${Math.round(machine.speed_factor * 100)}%)`,
      guidance:
        'Elevated failure risk detected. Keep watching workpiece quality and temperature; report unusual vibration or noise immediately.',
      tone: 'warning',
    };
  }
  if (machine.risk_level === 'WARNING' || machine.maintenance_required) {
    return {
      headline: 'PREVENTIVE ATTENTION ADVISED',
      guidance:
        'Machine may continue operating while monitored. A maintenance review has been flagged—report any abnormal wear or sound.',
      tone: 'warning',
    };
  }
  if (machine.current_status === 'RUNNING') {
    return {
      headline: 'OPERATING NORMALLY',
      guidance:
        'Parameters are within normal operating limits. Use Stop for normal pause or Emergency Stop only if hazard occurs.',
      tone: 'success',
    };
  }
  if (machine.current_status === 'STOPPED') {
    return {
      headline: 'MACHINE STOPPED',
      guidance: 'Machine is halted without lockout. Press Start when ready to resume operation.',
      tone: 'info',
    };
  }
  return {
    headline: 'MACHINE IDLE — READY',
    guidance: 'Machine is idle and cleared for operation. Press Start to begin simulation run.',
    tone: 'info',
  };
}

export function exportRowsToCsv(filename: string, headers: string[], rows: Array<Array<unknown>>): void {
  const escape = (cell: unknown): string => {
    const str = cell === null || cell === undefined ? '' : String(cell);
    if (/[",\n\r]/.test(str)) {
      return `"${str.replace(/"/g, '""')}"`;
    }
    return str;
  };
  const lines = [
    headers.map(escape).join(','),
    ...rows.map((row) => row.map(escape).join(',')),
  ];
  const blob = new Blob([lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}
