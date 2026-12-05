'use client';

import { usePathname, useRouter } from 'next/navigation';
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';

import { ApiError, type User } from '@/lib/api';

import { authApi } from './api';

type AuthStatus = 'loading' | 'authenticated' | 'anonymous';

interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  setUser: (user: User) => void;
  logout: () => Promise<void>;
  /** Called by data hooks when the API answers 401 (expired or revoked session). */
  handleUnauthorized: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUserState] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>('loading');

  useEffect(() => {
    const controller = new AbortController();
    authApi
      .me(controller.signal)
      .then((u) => {
        setUserState(u);
        setStatus('authenticated');
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status !== 401) console.warn('Auth check failed:', err.message);
        setStatus('anonymous');
      });
    return () => controller.abort();
  }, []);

  const setUser = useCallback((u: User) => {
    setUserState(u);
    setStatus('authenticated');
  }, []);

  const handleUnauthorized = useCallback(() => {
    setUserState(null);
    setStatus('anonymous');
    router.replace(`/login?next=${encodeURIComponent(pathname)}&expired=1`);
  }, [router, pathname]);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) throw err;
    }
    setUserState(null);
    setStatus('anonymous');
    router.replace('/login');
  }, [router]);

  const value = useMemo(
    () => ({ status, user, setUser, logout, handleUnauthorized }),
    [status, user, setUser, logout, handleUnauthorized],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}
