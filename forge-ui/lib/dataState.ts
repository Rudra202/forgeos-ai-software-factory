/** Pure state rules for `useApiData` (no React, unit-tested). */

import type { ApiError } from './api';

export type DataState<T> =
  | { status: 'loading'; data?: undefined; error?: undefined; refreshError?: undefined }
  /** `refreshError`: a background reload failed transiently; `data` is the last good value. */
  | { status: 'ready'; data: T; error?: undefined; refreshError?: ApiError }
  | { status: 'error'; data?: undefined; error: ApiError; refreshError?: undefined };

/** Network failures (status 0) and server errors are worth retrying; 4xx answers are definitive. */
export function isTransientError(err: ApiError): boolean {
  return err.status === 0 || err.status >= 500;
}

/**
 * State after a load fails. A transient failure while reloading data already on screen keeps that data
 * (polling continues and the next success clears `refreshError`). Anything else, notably 401 (session
 * expired), 403 and 404, replaces the data with the error: the page leaves its ready state, so every
 * poll that depends on the data stops.
 */
export function stateAfterError<T>(prev: DataState<T>, err: ApiError): DataState<T> {
  if (prev.status === 'ready' && isTransientError(err)) return { status: 'ready', data: prev.data, refreshError: err };
  return { status: 'error', error: err };
}
