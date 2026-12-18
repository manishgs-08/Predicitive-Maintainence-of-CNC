import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertCircle, CheckCircle2, Cpu, Eye, EyeOff, Lock, LogIn } from 'lucide-react';
import { fetchHealth } from '../api/endpoints';
import { roleToHomePath, useAuth } from '../context/AuthContext';
import type { HealthResponse } from '../types/api';

export function LoginPage() {
  const { user, signIn, error: authError } = useAuth();
  const navigate = useNavigate();

  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  useEffect(() => {
    if (user) {
      navigate(roleToHomePath(user.role), { replace: true });
    }
  }, [user, navigate]);

  useEffect(() => {
    let mounted = true;
    fetchHealth()
      .then((h) => {
        if (mounted) {
          setHealth(h);
          setHealthError(null);
        }
      })
      .catch((err) => {
        if (mounted) {
          setHealthError(err instanceof Error ? err.message : 'Backend unreachable');
        }
      });
    return () => {
      mounted = false;
    };
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const verifiedUser = await signIn(username, password);
      navigate(roleToHomePath(verifiedUser.role), { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-page">
      <div className="login-card">
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div className="brand-icon" style={{ width: 44, height: 44 }}>
            <Cpu size={22} />
          </div>
          <div>
            <h1 style={{ fontSize: '1.2rem', fontWeight: 700 }}>CNC Digital Twin Platform</h1>
            <p className="card-subtitle">
              Predictive Maintenance &amp; Autonomous Control Portal
            </p>
          </div>
        </div>

        <div
          className={`banner ${health ? 'banner-success' : healthError ? 'banner-danger' : 'banner-info'}`}
          style={{ padding: '10px 12px', fontSize: '0.8rem' }}
        >
          {health ? (
            <span>
              <CheckCircle2 size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
              Backend Online (v{health.version}) · {health.registered_machines} machine(s) registered
            </span>
          ) : healthError ? (
            <span>
              <AlertCircle size={14} style={{ verticalAlign: 'middle', marginRight: 6 }} />
              Backend Offline: {healthError}
            </span>
          ) : (
            <span>Checking backend connection...</span>
          )}
        </div>

        <form
          onSubmit={(e) => void handleSubmit(e)}
          style={{ display: 'flex', flexDirection: 'column', gap: '14px' }}
        >
          <div className="form-field">
            <label className="form-label" htmlFor="login-username">
              Username
            </label>
            <input
              id="login-username"
              className="input"
              type="text"
              autoComplete="username"
              placeholder="e.g. manager1, worker1, tech1"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>

          <div className="form-field">
            <label className="form-label" htmlFor="login-password">
              Password
            </label>
            <div className="input-password-wrap">
              <input
                id="login-password"
                className="input"
                style={{ paddingRight: '38px' }}
                type={showPassword ? 'text' : 'password'}
                autoComplete="current-password"
                placeholder="Enter account password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button
                type="button"
                className="input-password-toggle"
                onClick={() => setShowPassword((v) => !v)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
            </div>
          </div>

          {(error || authError) && (
            <div className="banner banner-danger" role="alert">
              <span>{error || authError}</span>
            </div>
          )}

          <button type="submit" className="btn btn-primary" disabled={busy}>
            <LogIn size={16} />
            {busy ? 'Authenticating...' : 'Sign In'}
          </button>
        </form>

        <div
          style={{
            borderTop: '1px solid var(--border-subtle)',
            paddingTop: '12px',
            fontSize: '0.78rem',
            color: 'var(--text-muted)',
            display: 'flex',
            flexDirection: 'column',
            gap: '6px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px', fontWeight: 600 }}>
            <Lock size={13} />
            AI Predictive Maintenance &amp; Closed-Loop Digital Twin
          </div>
          <span>
            Simulates CNC machining, monitors health via XGBoost + TreeSHAP, enforces safety
            lockouts, and guides maintenance recovery by role (<code>WORKER</code>,{' '}
            <code>MANAGER</code>, <code>TECHNICIAN</code>).
          </span>
          <span>
            Demo accounts (when bootstrapped): <code>manager1</code>, <code>worker1</code>,{' '}
            <code>worker2</code>, <code>tech1</code>, <code>tech2</code>.
          </span>
        </div>
      </div>
    </div>
  );
}
