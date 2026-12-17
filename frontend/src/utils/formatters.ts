import type { MachineResponse, SensorReadings } from '../types/api';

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
    return {
      headline: 'EMERGENCY LOCKOUT ACTIVE — DO NOT RESTART',
      guidance:
        'Machine halted for safety due to high failure risk or manual emergency stop. Wait for an assigned technician to inspect and approve recovery.',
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
