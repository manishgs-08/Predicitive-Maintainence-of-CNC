import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { setApiAuthToken, setUnauthorizedHandler } from '../api/client';
import * as api from '../api/endpoints';
import type { UserResponse, UserRole } from '../types/api';

const TOKEN_STORAGE_KEY = 'cnc_twin_access_token';

interface AuthContextValue {
  user: UserResponse | null;
  token: string | null;
  loading: boolean;
  error: string | null;
  signIn: (username: string, password: string) => Promise<UserResponse>;
  signOut: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function roleToHomePath(role: UserRole): string {
  switch (role) {
    case 'WORKER':
      return '/worker';
    case 'MANAGER':
      return '/manager';
    case 'TECHNICIAN':
      return '/technician';
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(() => {
    try {
      return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
    } catch {
      return null;
    }
  });
  const [user, setUser] = useState<UserResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const clearSession = useCallback(() => {
    setApiAuthToken(null);
    setToken(null);
    setUser(null);
    try {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    } catch {
      // Ignore storage errors
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      clearSession();
      setError('Your session expired or was revoked. Please sign in again.');
    });
    return () => setUnauthorizedHandler(null);
  }, [clearSession]);

  const refreshUser = useCallback(async () => {
    if (!token) {
      setUser(null);
      setLoading(false);
      return;
    }
    setApiAuthToken(token);
    try {
      const me = await api.fetchMe();
      setUser(me);
      setError(null);
    } catch {
      clearSession();
    } finally {
      setLoading(false);
    }
  }, [token, clearSession]);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  const signIn = useCallback(async (username: string, password: string): Promise<UserResponse> => {
    setError(null);
    const loginResp = await api.login(username.trim(), password);
    setApiAuthToken(loginResp.access_token);
    try {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, loginResp.access_token);
    } catch {
      // Ignore storage errors
    }
    setToken(loginResp.access_token);
    // Verify identity & role with /auth/me per security rules
    const verifiedUser = await api.fetchMe();
    setUser(verifiedUser);
    return verifiedUser;
  }, []);

  const signOut = useCallback(async () => {
    try {
      if (token) {
        await api.logout();
      }
    } catch {
      // Ignore logout network errors; always clear local session
    } finally {
      clearSession();
    }
  }, [token, clearSession]);

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        error,
        signIn,
        signOut,
        refreshUser,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
