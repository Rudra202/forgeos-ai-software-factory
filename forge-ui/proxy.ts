import { NextResponse, type NextRequest } from 'next/server';

import { newNonce, securityHeaders } from './lib/csp';

/**
 * Per-request Content-Security-Policy (nonce-based) and, in production over HTTPS, HSTS.
 * Next.js reads the nonce from the request's CSP header and applies it to its scripts and styles; that
 * requires dynamic rendering, which the root layout opts into. Policy details: lib/csp.ts.
 */
export function proxy(request: NextRequest) {
  const nonce = newNonce();
  const headers = securityHeaders({
    nonce,
    nodeEnv: process.env.NODE_ENV,
    url: request.nextUrl,
    forwardedProto: request.headers.get('x-forwarded-proto'),
  });
  const csp = headers['Content-Security-Policy'] as string;

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set('x-nonce', nonce);
  requestHeaders.set('Content-Security-Policy', csp);
  const response = NextResponse.next({ request: { headers: requestHeaders } });
  for (const [name, value] of Object.entries(headers)) response.headers.set(name, value);
  return response;
}

export const config = {
  matcher: [
    {
      // Pages only: not the proxied JSON API, static assets or prefetches.
      source: '/((?!api|_next/static|_next/image|favicon.ico).*)',
      missing: [
        { type: 'header', key: 'next-router-prefetch' },
        { type: 'header', key: 'purpose', value: 'prefetch' },
      ],
    },
  ],
};
