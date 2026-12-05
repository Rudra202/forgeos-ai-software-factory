'use client';

import { useEffect, useRef } from 'react';

/** Call `fn` every `ms` while `active`; pauses when the browser tab is hidden. */
export function useInterval(fn: () => void, ms: number, active: boolean): void {
  const fnRef = useRef(fn);
  fnRef.current = fn;

  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible') fnRef.current();
    }, ms);
    return () => window.clearInterval(id);
  }, [ms, active]);
}
