import React from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { AuthProvider, roleToHomePath, useAuth } from './context/AuthContext';
import { FleetProvider } from './context/FleetContext';
import { LoginPage } from './pages/LoginPage';
import { ManagerDashboard } from './pages/ManagerDashboard';
import { TechnicianDashboard } from './pages/TechnicianDashboard';
import { WorkerDashboard } from './pages/WorkerDashboard';
import type { UserRole } from './types/api';

function ProtectedPortal({
  requiredRole,
  children,
}: {
  requiredRole: UserRole;
  children: React.ReactNode;
}) {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="login-page">
        <div className="card loading-box">Verifying authenticated session...</div>
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" replace />;
  }

  if (user.role !== requiredRole) {
    return <Navigate to={roleToHomePath(user.role)} replace />;
  }

  return <>{children}</>;
}

function RootRedirect() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="login-page">
        <div className="card loading-box">Loading...</div>
      </div>
    );
  }
  return <Navigate to={user ? roleToHomePath(user.role) : '/login'} replace />;
}

export function App() {
  return (
    <AuthProvider>
      <FleetProvider>
        <BrowserRouter>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/worker"
              element={
                <ProtectedPortal requiredRole="WORKER">
                  <WorkerDashboard />
                </ProtectedPortal>
              }
            />
            <Route
              path="/manager"
              element={
                <ProtectedPortal requiredRole="MANAGER">
                  <ManagerDashboard />
                </ProtectedPortal>
              }
            />
            <Route
              path="/technician"
              element={
                <ProtectedPortal requiredRole="TECHNICIAN">
                  <TechnicianDashboard />
                </ProtectedPortal>
              }
            />
            <Route path="*" element={<RootRedirect />} />
          </Routes>
        </BrowserRouter>
      </FleetProvider>
    </AuthProvider>
  );
}

export default App;
