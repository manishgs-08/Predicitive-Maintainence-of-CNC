import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import * as api from '../api/endpoints';
import { FleetWebSocketClient, type WsConnectionState } from '../api/websocket';
import { useAuth } from './AuthContext';
import type {
  AssignmentResponse,
  FleetSummaryResponse,
  InitialSnapshotPayload,
  MachineResponse,
  MaintenanceRequest,
  NotificationResponse,
  ScenariosResponse,
  WsEnvelope,
} from '../types/api';

export interface ToastMessage {
  id: string;
  severity: 'INFO' | 'SUCCESS' | 'WARNING' | 'HIGH' | 'CRITICAL';
  title: string;
  message: string;
}

interface FleetContextValue {
  machines: MachineResponse[];
  summary: FleetSummaryResponse | null;
  assignments: AssignmentResponse[];
  maintenanceRequests: MaintenanceRequest[];
  notifications: NotificationResponse[];
  unreadCount: number;
  scenariosMeta: ScenariosResponse | null;
  wsState: WsConnectionState;
  wsDetail: string | null;
  lastSyncedAt: string | null;
  initialLoading: boolean;
  reconcileError: string | null;
  toasts: ToastMessage[];
  dismissToast: (id: string) => void;
  pushToast: (toast: Omit<ToastMessage, 'id'>) => void;
  reconcileAll: () => Promise<void>;
  markRead: (notificationId: string) => Promise<void>;
  acknowledge: (notificationId: string) => Promise<void>;
  markAllRead: () => Promise<void>;
  updateMachineLocal: (machine: MachineResponse) => void;
}

const FleetContext = createContext<FleetContextValue | undefined>(undefined);

function isNewerMachineUpdate(existing: MachineResponse | undefined, incoming: MachineResponse): boolean {
  if (!existing) return true;
  if (incoming.tick_count < existing.tick_count) {
    return false;
  }
  if (incoming.tick_count === existing.tick_count) {
    const incTime = Date.parse(incoming.timestamp);
    const curTime = Date.parse(existing.timestamp);
    if (!Number.isNaN(incTime) && !Number.isNaN(curTime) && incTime < curTime) {
      return false;
    }
  }
  return true;
}

function sortRequestsByPriority(items: MaintenanceRequest[]): MaintenanceRequest[] {
  const rank: Record<string, number> = { CRITICAL: 1, HIGH: 2, MEDIUM: 3, LOW: 4 };
  return [...items].sort((a, b) => {
    const ra = rank[a.priority] ?? 9;
    const rb = rank[b.priority] ?? 9;
    if (ra !== rb) return ra - rb;
    return b.created_at.localeCompare(a.created_at);
  });
}

function sortNotifications(items: NotificationResponse[]): NotificationResponse[] {
  return [...items].sort((a, b) => b.created_at.localeCompare(a.created_at));
}

export function FleetProvider({ children }: { children: React.ReactNode }) {
  const { user, token, signOut } = useAuth();

  const [machines, setMachines] = useState<MachineResponse[]>([]);
  const [summary, setSummary] = useState<FleetSummaryResponse | null>(null);
  const [assignments, setAssignments] = useState<AssignmentResponse[]>([]);
  const [maintenanceRequests, setMaintenanceRequests] = useState<MaintenanceRequest[]>([]);
  const [notifications, setNotifications] = useState<NotificationResponse[]>([]);
  const [unreadCount, setUnreadCount] = useState<number>(0);
  const [scenariosMeta, setScenariosMeta] = useState<ScenariosResponse | null>(null);
  const [wsState, setWsState] = useState<WsConnectionState>('disconnected');
  const [wsDetail, setWsDetail] = useState<string | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<string | null>(null);
  const [initialLoading, setInitialLoading] = useState<boolean>(false);
  const [reconcileError, setReconcileError] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const seenEventIdsRef = useRef<Set<string>>(new Set());
  const stateVersionByMachineRef = useRef<Map<string, number>>(new Map());
  const wsClientRef = useRef<FleetWebSocketClient | null>(null);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    (toast: Omit<ToastMessage, 'id'>) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setToasts((prev) => [...prev.slice(-1), { ...toast, id }]);
      if (toast.severity === 'INFO' || toast.severity === 'SUCCESS' || toast.severity === 'WARNING') {
        window.setTimeout(() => {
          dismissToast(id);
        }, 4200);
      }
    },
    [dismissToast],
  );

  const updateMachineLocal = useCallback((machine: MachineResponse) => {
    setMachines((prev) => {
      const idx = prev.findIndex((m) => m.machine_id === machine.machine_id);
      if (idx === -1) {
        return [...prev, machine].sort((a, b) => a.machine_id.localeCompare(b.machine_id));
      }
      const next = [...prev];
      next[idx] = machine;
      return next;
    });
  }, []);

  const reconcileAll = useCallback(async () => {
    if (!user || !token) return;
    try {
      const [
        machinesRes,
        summaryRes,
        assignmentsRes,
        requestsRes,
        notifsRes,
        unreadRes,
        scenariosRes,
      ] = await Promise.all([
        api.fetchMachines(),
        api.fetchFleetSummary(),
        api.fetchAssignments(),
        api.fetchMaintenanceRequests(),
        api.fetchNotifications({ limit: 100 }),
        api.fetchUnreadCount(),
        api.fetchScenarios(),
      ]);
      setMachines(machinesRes);
      setSummary(summaryRes);
      setAssignments(assignmentsRes);
      setMaintenanceRequests(sortRequestsByPriority(requestsRes));
      setNotifications(sortNotifications(notifsRes));
      setUnreadCount(unreadRes.unread_count);
      setScenariosMeta(scenariosRes);
      setLastSyncedAt(new Date().toISOString());
      setReconcileError(null);
    } catch (err) {
      setReconcileError(err instanceof Error ? err.message : 'Failed to synchronize fleet data');
    }
  }, [user, token]);

  const handleWsEvent = useCallback(
    (envelope: WsEnvelope) => {
      if (envelope.event_id) {
        if (seenEventIdsRef.current.has(envelope.event_id)) {
          return;
        }
        seenEventIdsRef.current.add(envelope.event_id);
        if (seenEventIdsRef.current.size > 1000) {
          const oldest = seenEventIdsRef.current.values().next().value;
          if (oldest) seenEventIdsRef.current.delete(oldest);
        }
      }

      if (envelope.machine_id && typeof envelope.state_version === 'number') {
        const prevVersion = stateVersionByMachineRef.current.get(envelope.machine_id) ?? -1;
        if (envelope.state_version < prevVersion) {
          return;
        }
        stateVersionByMachineRef.current.set(envelope.machine_id, envelope.state_version);
      }

      if (envelope.event) {
        setLastSyncedAt(new Date().toISOString());
      }
      switch (envelope.event) {
        case 'initial_snapshot': {
          const snap = envelope.data as InitialSnapshotPayload;
          if (snap && Array.isArray(snap.machines)) {
            setMachines(snap.machines);
          }
          if (snap?.summary) {
            setSummary(snap.summary);
          }
          if (typeof snap?.unread_notifications === 'number') {
            setUnreadCount(snap.unread_notifications);
          }
          if (Array.isArray(snap?.unacknowledged_notifications)) {
            setNotifications((prev) => {
              const map = new Map<string, NotificationResponse>();
              for (const n of prev) map.set(n.notification_id, n);
              for (const n of snap.unacknowledged_notifications) map.set(n.notification_id, n);
              return sortNotifications(Array.from(map.values()));
            });
          }
          break;
        }

        case 'machine_registered':
        case 'machine_update':
        case 'telemetry_update':
        case 'prediction_update':
        case 'shap_explanation_update':
        case 'machine_state_change':
        case 'maintenance_warning':
        case 'emergency_shutdown':
        case 'recovery_approval':
        case 'simulation_error': {
          const machine = envelope.data as MachineResponse | undefined;
          if (machine && machine.machine_id) {
            setMachines((prev) => {
              const existing = prev.find((m) => m.machine_id === machine.machine_id);
              if (!isNewerMachineUpdate(existing, machine)) {
                return prev;
              }
              const idx = prev.findIndex((m) => m.machine_id === machine.machine_id);
              if (idx === -1) {
                return [...prev, machine].sort((a, b) =>
                  a.machine_id.localeCompare(b.machine_id),
                );
              }
              const next = [...prev];
              next[idx] = machine;
              return next;
            });
          }
          if (
            envelope.event === 'emergency_shutdown' ||
            envelope.event === 'recovery_approval' ||
            envelope.event === 'machine_state_change' ||
            envelope.event === 'maintenance_warning' ||
            envelope.event === 'machine_registered'
          ) {
            void api.fetchFleetSummary().then(setSummary).catch(() => undefined);
            void api
              .fetchMaintenanceRequests()
              .then((reqs) => setMaintenanceRequests(sortRequestsByPriority(reqs)))
              .catch(() => undefined);
          }
          break;
        }

        case 'machine_removed': {
          const payload = envelope.data as { machine_id?: string } | undefined;
          const mid = payload?.machine_id ?? envelope.machine_id;
          if (mid) {
            setMachines((prev) => prev.filter((m) => m.machine_id !== mid));
            void api.fetchFleetSummary().then(setSummary).catch(() => undefined);
          }
          break;
        }

        case 'assignment_updated': {
          void api.fetchAssignments().then(setAssignments).catch(() => undefined);
          void api.fetchMachines().then(setMachines).catch(() => undefined);
          void api.fetchFleetSummary().then(setSummary).catch(() => undefined);
          break;
        }

        case 'maintenance_request_created':
        case 'maintenance_assigned':
        case 'maintenance_accepted': {
          const req = envelope.data as MaintenanceRequest | undefined;
          if (req && req.request_id) {
            setMaintenanceRequests((prev) => {
              const filtered = prev.filter((r) => r.request_id !== req.request_id);
              return sortRequestsByPriority([req, ...filtered]);
            });
          }
          break;
        }

        case 'maintenance_progress': {
          const payload = envelope.data as { request?: MaintenanceRequest } | undefined;
          if (payload?.request?.request_id) {
            const req = payload.request;
            setMaintenanceRequests((prev) => {
              const filtered = prev.filter((r) => r.request_id !== req.request_id);
              return sortRequestsByPriority([req, ...filtered]);
            });
          }
          break;
        }

        case 'notification_created': {
          const notif = envelope.data as NotificationResponse | undefined;
          if (notif && notif.notification_id) {
            let inserted = false;
            setNotifications((prev) => {
              if (prev.some((n) => n.notification_id === notif.notification_id)) {
                return prev.map((n) => (n.notification_id === notif.notification_id ? notif : n));
              }
              inserted = true;
              return sortNotifications([notif, ...prev]);
            });
            if (inserted && !notif.is_read) {
              setUnreadCount((c) => c + 1);
            }
            if (notif.severity !== 'CRITICAL') {
              pushToast({
                severity: notif.severity,
                title: notif.title,
                message: notif.message,
              });
            }
          }
          break;
        }

        default:
          break;
      }
    },
    [pushToast],
  );

  useEffect(() => {
    if (!user || !token) {
      wsClientRef.current?.stop();
      wsClientRef.current = null;
      seenEventIdsRef.current.clear();
      stateVersionByMachineRef.current.clear();
      setMachines([]);
      setSummary(null);
      setAssignments([]);
      setMaintenanceRequests([]);
      setNotifications([]);
      setUnreadCount(0);
      setToasts([]);
      setLastSyncedAt(null);
      setWsState('disconnected');
      setWsDetail(null);
      return;
    }

    let cancelled = false;
    setInitialLoading(true);
    void reconcileAll().finally(() => {
      if (!cancelled) {
        setInitialLoading(false);
      }
    });

    const client = new FleetWebSocketClient({
      onEvent: handleWsEvent,
      onStatusChange: (state, detail) => {
        setWsState(state);
        setWsDetail(detail ?? null);
      },
      onReconnectSuccess: () => {
        void reconcileAll();
      },
      onAuthFailure: () => {
        void signOut();
      },
    });
    wsClientRef.current = client;
    client.start();

    return () => {
      cancelled = true;
      client.stop();
      wsClientRef.current = null;
    };
  }, [user, token, reconcileAll, handleWsEvent, signOut]);

  const markRead = useCallback(async (notificationId: string) => {
    const updated = await api.markNotificationRead(notificationId);
    setNotifications((prev) => {
      const hadUnread = prev.find((n) => n.notification_id === notificationId && !n.is_read);
      if (hadUnread) {
        setUnreadCount((c) => Math.max(0, c - 1));
      }
      return prev.map((n) => (n.notification_id === notificationId ? updated : n));
    });
  }, []);

  const acknowledge = useCallback(async (notificationId: string) => {
    const updated = await api.acknowledgeNotification(notificationId);
    setNotifications((prev) => {
      const hadUnread = prev.find((n) => n.notification_id === notificationId && !n.is_read);
      if (hadUnread) {
        setUnreadCount((c) => Math.max(0, c - 1));
      }
      return prev.map((n) => (n.notification_id === notificationId ? updated : n));
    });
  }, []);

  const markAllRead = useCallback(async () => {
    await api.markAllNotificationsRead();
    setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
    setUnreadCount(0);
  }, []);

  const value = useMemo<FleetContextValue>(
    () => ({
      machines,
      summary,
      assignments,
      maintenanceRequests,
      notifications,
      unreadCount,
      scenariosMeta,
      wsState,
      wsDetail,
      lastSyncedAt,
      initialLoading,
      reconcileError,
      toasts,
      dismissToast,
      pushToast,
      reconcileAll,
      markRead,
      acknowledge,
      markAllRead,
      updateMachineLocal,
    }),
    [
      machines,
      summary,
      assignments,
      maintenanceRequests,
      notifications,
      unreadCount,
      scenariosMeta,
      wsState,
      wsDetail,
      lastSyncedAt,
      initialLoading,
      reconcileError,
      toasts,
      dismissToast,
      pushToast,
      reconcileAll,
      markRead,
      acknowledge,
      markAllRead,
      updateMachineLocal,
    ],
  );

  return <FleetContext.Provider value={value}>{children}</FleetContext.Provider>;
}

export function useFleet(): FleetContextValue {
  const ctx = useContext(FleetContext);
  if (!ctx) {
    throw new Error('useFleet must be used inside FleetProvider');
  }
  return ctx;
}
