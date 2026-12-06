/**
 * Content-Security-Policy and HSTS for page responses (applied per request by `proxy.ts`).
 *
 * Nonce-based, as recommended by the Next.js CSP guide: a fresh random nonce per request, which Next.js
 * attaches to its own scripts and inline styles. `'strict-dynamic'` lets those trusted scripts load the
 * app's chunks. There is no `'unsafe-inline'` for scripts in any mode.
 *
 * Development-only relaxations (never sent by `next start`):
 * - `'unsafe-eval'`: React uses eval in development to rebuild server error stacks.
 * - `style-src 'unsafe-inline'`: the dev error overlay and HMR inject unnonced styles.
 * - `connect-src ws: wss:`: the hot-reload websocket.
 *
 * The browser only talks to this origin (`/api/*` is proxied server-side), so `connect-src 'self'` is
 * all the app needs. HSTS is sent only in production and only on HTTPS requests.
 */

export const HSTS_VALUE = 'max-age=63072000; includeSubDomains';

export interface CspOptions {
  nonce: string;
  /** `next dev` (NODE_ENV=development). */
  dev: boolean;
  /** The request reached us over HTTPS (directly or via a TLS-terminating proxy). */
  https: boolean;
}

export function buildCsp({ nonce, dev, https }: CspOptions): string {
  if (!/^[A-Za-z0-9+/=_-]{16,}$/.test(nonce)) throw new Error('Invalid CSP nonce');
  const directives = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ''}`,
    `style-src 'self' ${dev ? "'unsafe-inline'" : `'nonce-${nonce}'`}`,
    "img-src 'self' blob: data:",
    "font-src 'self'",
    `connect-src 'self'${dev ? ' ws: wss:' : ''}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ];
  if (https) directives.push('upgrade-insecure-requests');
  return directives.join('; ');
}

/** 128-bit random nonce, base64-encoded. */
export function newNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes));
}

/**
 * Whether the request arrived over HTTPS. `X-Forwarded-Proto` is set by a TLS-terminating proxy. A client
 * could forge it on a plain-HTTP connection, but that only changes its own response, and browsers ignore
 * HSTS received over plain HTTP (RFC 6797 §8.1).
 */
export function requestIsHttps(url: URL, forwardedProto: string | null): boolean {
  if (url.protocol === 'https:') return true;
  return forwardedProto?.split(',')[0]?.trim().toLowerCase() === 'https';
}

export interface SecurityHeaderOptions {
  nonce: string;
  nodeEnv: string | undefined;
  url: URL;
  forwardedProto: string | null;
}

/** Headers to add to a page response. */
export function securityHeaders({ nonce, nodeEnv, url, forwardedProto }: SecurityHeaderOptions): Record<string, string> {
  const https = requestIsHttps(url, forwardedProto);
  const dev = nodeEnv === 'development';
  const headers: Record<string, string> = { 'Content-Security-Policy': buildCsp({ nonce, dev, https }) };
  if (nodeEnv === 'production' && https) headers['Strict-Transport-Security'] = HSTS_VALUE;
  return headers;
}
