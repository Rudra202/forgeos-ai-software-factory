'use client';

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

import { Icon } from '@/features/appbuilder/icons';

export type ToastTone = 'success' | 'error' | 'info';

interface Toast {
  id: number;
  tone: ToastTone;
  title: string;
  body?: string;
}

interface ToastApi {
  push: (tone: ToastTone, title: string, body?: string) => void;
}

const ToastContext = createContext<ToastApi>({ push: () => undefined });

/** Notifications for the builder: announced politely (errors assertively), dismissible, auto-hide after 6 s. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const push = useCallback((tone: ToastTone, title: string, body?: string) => {
    const id = nextId.current++;
    setToasts((t) => [...t.slice(-3), { id, tone, title, body }]);
  }, []);
  const api = useMemo(() => ({ push }), [push]);
  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="fb-motion pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col items-end gap-2 sm:left-auto sm:w-96">
        <div aria-live="polite" className="contents">
          {toasts.filter((t) => t.tone !== 'error').map((t) => (
            <ToastCard key={t.id} toast={t} onDismiss={dismiss} />
          ))}
        </div>
        <div aria-live="assertive" className="contents">
          {toasts.filter((t) => t.tone === 'error').map((t) => (
            <ToastCard key={t.id} toast={t} onDismiss={dismiss} />
          ))}
        </div>
      </div>
    </ToastContext.Provider>
  );
}

function ToastCard({ toast, onDismiss }: { toast: Toast; onDismiss: (id: number) => void }) {
  useEffect(() => {
    const id = window.setTimeout(() => onDismiss(toast.id), toast.tone === 'error' ? 9000 : 6000);
    return () => window.clearTimeout(id);
  }, [toast.id, toast.tone, onDismiss]);
  const tone =
    toast.tone === 'success'
      ? 'text-success'
      : toast.tone === 'error'
        ? 'text-danger'
        : 'text-accent';
  const Glyph = toast.tone === 'success' ? Icon.Check : toast.tone === 'error' ? Icon.XCircle : Icon.Info;
  return (
    <div
      role={toast.tone === 'error' ? 'alert' : 'status'}
      className="pointer-events-auto flex w-full items-start gap-3 rounded-card border border-line bg-surface p-3 text-sm shadow-overlay motion-safe:animate-fb-slide-in-right"
    >
      <span className={`mt-0.5 ${tone}`}>
        <Glyph className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-medium text-fg">{toast.title}</p>
        {toast.body && <p className="mt-0.5 break-words text-fg-muted">{toast.body}</p>}
      </div>
      <button
        type="button"
        onClick={() => onDismiss(toast.id)}
        className="rounded-md p-1 text-fg-subtle transition-colors hover:bg-surface-muted hover:text-fg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        aria-label="Dismiss notification"
      >
        <Icon.X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

export function useToast(): ToastApi {
  return useContext(ToastContext);
}
