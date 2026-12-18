import React, { useEffect, useState } from 'react';
import {
  Bell,
  Check,
  CheckCheck,
  Cpu,
  LogOut,
  Menu,
  Moon,
  RefreshCw,
  ShieldAlert,
  Sun,
  X,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useFleet } from '../context/FleetContext';
import { formatRelativeTime, formatTimestamp } from '../utils/formatters';
import { WsStatusBadge } from './Badges';

export interface NavSection {
  id: string;
  label: string;
  icon: React.ReactNode;
  badge?: number | string;
}

type ThemePreference = 'system' | 'light' | 'dark';

export function PortalShell({
  portalTitle,
  portalSubtitle,
  sections,
  activeSection,
  onSelectSection,
  children,
}: {
  portalTitle: string;
  portalSubtitle: string;
  sections: NavSection[];
  activeSection: string;
  onSelectSection: (id: string) => void;
  children: React.ReactNode;
}) {
  const { user, signOut } = useAuth();
  const {
    wsState,
    wsDetail,
    lastSyncedAt,
    reconcileError,
    reconcileAll,
    notifications,
    unreadCount,
    markRead,
    acknowledge,
    markAllRead,
    toasts,
    dismissToast,
  } = useFleet();

  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [ackBusyId, setAckBusyId] = useState<string | null>(null);
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const saved = window.localStorage.getItem('cnc_twin_theme');
    return saved === 'light' || saved === 'dark' || saved === 'system' ? saved : 'system';
  });

  useEffect(() => {
    const root = document.documentElement;
    if (theme === 'system') {
      root.removeAttribute('data-theme');
    } else {
      root.setAttribute('data-theme', theme);
    }
    window.localStorage.setItem('cnc_twin_theme', theme);
  }, [theme]);

  const cycleTheme = () => {
    setTheme((prev) => (prev === 'system' ? 'light' : prev === 'light' ? 'dark' : 'system'));
  };

  // Non-auto-dismissing CRITICAL unacknowledged alert modal
  const activeCriticalAlert = notifications.find(
    (n) => n.severity === 'CRITICAL' && !n.is_acknowledged,
  );

  const handleAcknowledge = async (notificationId: string) => {
    setAckBusyId(notificationId);
    try {
      await acknowledge(notificationId);
    } finally {
      setAckBusyId(null);
    }
  };

  return (
    <div className="app-shell">
      <aside className={`app-sidebar ${sidebarOpen ? 'open' : ''}`}>
        <div className="sidebar-brand">
          <div className="brand-icon">
            <Cpu size={20} />
          </div>
          <div>
            <div className="brand-title">CNC Digital Twin</div>
            <div className="brand-subtitle">{portalSubtitle}</div>
          </div>
        </div>

        <nav className="sidebar-nav" aria-label="Portal Navigation">
          {sections.map((section) => (
            <button
              key={section.id}
              type="button"
              className={`nav-item ${activeSection === section.id ? 'active' : ''}`}
              onClick={() => {
                onSelectSection(section.id);
                setSidebarOpen(false);
              }}
            >
              <span className="nav-item-left">
                {section.icon}
                <span>{section.label}</span>
              </span>
              {section.badge !== undefined && Number(section.badge) > 0 && (
                <span className="nav-badge">{section.badge}</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="user-pill">
            <span className="user-pill-name">{user?.full_name}</span>
            <span className="user-pill-meta">
              @{user?.username} · {user?.role}
            </span>
          </div>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void signOut()}>
            <LogOut size={14} />
            Sign Out
          </button>
        </div>
      </aside>

      <div className="app-main">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-ghost btn-sm mobile-menu-btn"
              onClick={() => setSidebarOpen((o) => !o)}
              aria-label="Toggle Menu"
            >
              <Menu size={18} />
            </button>
            <div>
              <div className="topbar-title">{portalTitle}</div>
            </div>
          </div>

          <div className="topbar-right">
            <WsStatusBadge state={wsState} />
            {lastSyncedAt && (
              <span className="card-subtitle" title={formatTimestamp(lastSyncedAt)}>
                Synced {formatRelativeTime(lastSyncedAt)}
              </span>
            )}
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void reconcileAll()}
              title="Re-sync latest state from backend REST API"
            >
              <RefreshCw size={14} />
              Sync
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={cycleTheme}
              title={`Theme: ${theme} (click to switch)`}
            >
              {theme === 'dark' ? <Moon size={14} /> : <Sun size={14} />}
              {theme === 'system' ? 'Auto' : theme === 'dark' ? 'Dark' : 'Light'}
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setDrawerOpen(true)}
            >
              <Bell size={14} />
              Alerts {unreadCount > 0 ? `(${unreadCount})` : ''}
            </button>
          </div>
        </header>

        <main className="page-content">
          {wsState === 'reconnecting' && (
            <div className="banner banner-warning" role="alert">
              <div>
                <strong>Live telemetry connection lost.</strong>{' '}
                {wsDetail || 'Attempting automatic reconnection with exponential backoff...'}
              </div>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => void reconcileAll()}
              >
                Refresh REST
              </button>
            </div>
          )}

          {reconcileError && (
            <div className="banner banner-danger" role="alert">
              <div>
                <strong>Sync Error:</strong> {reconcileError}
              </div>
            </div>
          )}

          {children}
        </main>

        <footer className="prototype-footer">
          <span>
            Software Simulation Prototype Notice: Simulated CNC digital twins (AI4I 2020 + XGBoost +
            TreeSHAP). Not a certified physical industrial safety controller.
          </span>
          <span>Backend Single Source of Truth · Role: {user?.role}</span>
        </footer>
      </div>

      {/* Notification Drawer */}
      {drawerOpen && (
        <div className="drawer-backdrop" onClick={() => setDrawerOpen(false)}>
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div>
                <h3 style={{ fontSize: '1rem' }}>Notifications ({unreadCount} unread)</h3>
                <p className="card-subtitle">
                  Acknowledging an alert logs your review and does not clear machine lockouts.
                </p>
              </div>
              <div className="row-actions">
                {unreadCount > 0 && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => void markAllRead()}
                  >
                    <CheckCheck size={14} />
                    Read All
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setDrawerOpen(false)}
                >
                  <X size={16} />
                </button>
              </div>
            </div>
            <div className="drawer-body">
              {notifications.length === 0 ? (
                <div className="empty-state">No notifications for your account yet.</div>
              ) : (
                notifications.map((n) => (
                  <div
                    key={n.notification_id}
                    className="card"
                    style={{
                      padding: '12px',
                      borderLeft: `4px solid ${
                        n.severity === 'CRITICAL'
                          ? '#dc2626'
                          : n.severity === 'HIGH'
                            ? '#ea580c'
                            : n.severity === 'WARNING'
                              ? '#d97706'
                              : n.severity === 'SUCCESS'
                                ? '#16a34a'
                                : '#0284c7'
                      }`,
                      opacity: n.is_read ? 0.85 : 1,
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: '8px',
                        alignItems: 'center',
                      }}
                    >
                      <strong style={{ fontSize: '0.86rem' }}>{n.title}</strong>
                      <span className="badge badge-neutral">{n.severity}</span>
                    </div>
                    <p style={{ fontSize: '0.82rem', marginTop: '6px', color: 'var(--text-secondary)' }}>
                      {n.message}
                    </p>
                    <div
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        marginTop: '10px',
                        gap: '8px',
                        flexWrap: 'wrap',
                      }}
                    >
                      <span className="card-subtitle">{formatTimestamp(n.created_at)}</span>
                      <div className="row-actions">
                        {!n.is_read && (
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => void markRead(n.notification_id)}
                          >
                            Mark Read
                          </button>
                        )}
                        {!n.is_acknowledged && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            disabled={ackBusyId === n.notification_id}
                            onClick={() => void handleAcknowledge(n.notification_id)}
                          >
                            <Check size={13} />
                            Acknowledge
                          </button>
                        )}
                        {n.is_acknowledged && (
                          <span className="badge badge-normal">Acknowledged</span>
                        )}
                      </div>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {/* Persistent CRITICAL Modal until explicitly acknowledged */}
      {activeCriticalAlert && (
        <div className="modal-backdrop" role="dialog" aria-modal="true">
          <div className="modal-card modal-critical">
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', color: '#dc2626' }}>
              <ShieldAlert size={26} />
              <div>
                <h2 style={{ fontSize: '1.1rem' }}>{activeCriticalAlert.title}</h2>
                <span className="card-subtitle">
                  Machine: {activeCriticalAlert.machine_id || 'System'} ·{' '}
                  {formatTimestamp(activeCriticalAlert.created_at)}
                </span>
              </div>
            </div>
            <p style={{ fontSize: '0.92rem', lineHeight: 1.5 }}>{activeCriticalAlert.message}</p>
            <div className="banner banner-warning">
              <span>
                Safety Notice: Acknowledging this critical alert confirms receipt only. It{' '}
                <strong>never</strong> clears an emergency lockout—only an assigned technician can
                approve recovery after logging an inspection record.
              </span>
            </div>
            <div className="row-actions" style={{ justifyContent: 'flex-end' }}>
              <button
                type="button"
                className="btn btn-danger"
                disabled={ackBusyId === activeCriticalAlert.notification_id}
                onClick={() => void handleAcknowledge(activeCriticalAlert.notification_id)}
              >
                <Check size={15} />
                {ackBusyId === activeCriticalAlert.notification_id
                  ? 'Acknowledging...'
                  : 'Acknowledge Critical Alert'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Toast Notifications */}
      {toasts.length > 0 && (
        <div className="toast-stack">
          {toasts.map((t) => (
            <div
              key={t.id}
              className="toast-item"
              style={{
                borderLeftColor:
                  t.severity === 'HIGH'
                    ? '#ea580c'
                    : t.severity === 'WARNING'
                      ? '#d97706'
                      : t.severity === 'SUCCESS'
                        ? '#16a34a'
                        : '#0284c7',
              }}
            >
              <div>
                <strong style={{ display: 'block', fontSize: '0.84rem' }}>{t.title}</strong>
                <span style={{ color: 'var(--text-secondary)', fontSize: '0.8rem' }}>
                  {t.message}
                </span>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => dismissToast(t.id)}
                aria-label="Dismiss alert"
              >
                <X size={14} />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
