import { NextRequest } from 'next/server';
import { describe, expect, it } from 'vitest';

import { buildCsp, HSTS_VALUE, newNonce, requestIsHttps, securityHeaders } from '../lib/csp';
import { config, proxy } from '../proxy';

const NONCE = 'AAAAAAAAAAAAAAAAAAAAAA==';
const http = new URL('http://localhost:3000/dashboard');
const https = new URL('https://forge.example.com/dashboard');

function directives(csp: string): Map<string, string> {
  return new Map(csp.split('; ').map((d) => [d.split(' ')[0] as string, d]));
}

describe('content security policy', () => {
  it('production policy has no unsafe sources', () => {
    const csp = buildCsp({ nonce: NONCE, dev: false, https: true });
    expect(csp).not.toContain('unsafe-inline');
    expect(csp).not.toContain('unsafe-eval');
    const d = directives(csp);
    expect(d.get('script-src')).toBe(`script-src 'self' 'nonce-${NONCE}' 'strict-dynamic'`);
    expect(d.get('style-src')).toBe(`style-src 'self' 'nonce-${NONCE}'`);
    expect(d.get('connect-src')).toBe("connect-src 'self'");
    expect(d.get('object-src')).toBe("object-src 'none'");
    expect(d.get('frame-ancestors')).toBe("frame-ancestors 'none'");
    expect(d.get('base-uri')).toBe("base-uri 'self'");
    expect(d.get('form-action')).toBe("form-action 'self'");
    expect(d.has('upgrade-insecure-requests')).toBe(true);
  });

  it('development adds only the documented relaxations and never unsafe-inline scripts', () => {
    const d = directives(buildCsp({ nonce: NONCE, dev: true, https: false }));
    expect(d.get('script-src')).toBe(`script-src 'self' 'nonce-${NONCE}' 'strict-dynamic' 'unsafe-eval'`);
    expect(d.get('style-src')).toBe("style-src 'self' 'unsafe-inline'");
    expect(d.get('connect-src')).toBe("connect-src 'self' ws: wss:");
  });

  it('does not upgrade requests on plain HTTP (local next start)', () => {
    expect(buildCsp({ nonce: NONCE, dev: false, https: false })).not.toContain('upgrade-insecure-requests');
  });

  it('rejects nonces that could inject directives', () => {
    expect(() => buildCsp({ nonce: "x'; script-src *", dev: false, https: true })).toThrow();
    expect(() => buildCsp({ nonce: 'short', dev: false, https: true })).toThrow();
  });

  it('generates fresh 128-bit nonces', () => {
    const a = newNonce();
    const b = newNonce();
    expect(a).not.toBe(b);
    expect(atob(a)).toHaveLength(16);
    expect(() => buildCsp({ nonce: a, dev: false, https: true })).not.toThrow();
  });
});

describe('HSTS', () => {
  it('is sent only in production over HTTPS', () => {
    expect(securityHeaders({ nonce: NONCE, nodeEnv: 'production', url: https, forwardedProto: null })['Strict-Transport-Security'])
      .toBe(HSTS_VALUE);
    expect(securityHeaders({ nonce: NONCE, nodeEnv: 'production', url: http, forwardedProto: 'https' })['Strict-Transport-Security'])
      .toBe(HSTS_VALUE); // TLS terminated by a proxy in front
    expect(securityHeaders({ nonce: NONCE, nodeEnv: 'production', url: http, forwardedProto: null })).not.toHaveProperty(
      'Strict-Transport-Security');
    expect(securityHeaders({ nonce: NONCE, nodeEnv: 'development', url: https, forwardedProto: null })).not.toHaveProperty(
      'Strict-Transport-Security');
  });

  it('reads only the first forwarded protocol', () => {
    expect(requestIsHttps(http, 'https, http')).toBe(true);
    expect(requestIsHttps(http, 'http, https')).toBe(false);
    expect(requestIsHttps(http, null)).toBe(false);
  });
});

describe('proxy', () => {
  it('sets a per-request CSP on the response and forwards the nonce to rendering', () => {
    const first = proxy(new NextRequest('http://localhost:3000/dashboard'));
    const second = proxy(new NextRequest('http://localhost:3000/dashboard'));
    const csp = first.headers.get('Content-Security-Policy') ?? '';
    expect(csp).toMatch(/script-src 'self' 'nonce-[A-Za-z0-9+/=]+' 'strict-dynamic'/);
    expect(csp).not.toBe(second.headers.get('Content-Security-Policy'));
    const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
    // NextResponse.next({ request: { headers } }) forwards overridden request headers via x-middleware-request-*.
    expect(first.headers.get('x-middleware-request-x-nonce')).toBe(nonce);
    expect(first.headers.get('x-middleware-request-content-security-policy')).toBe(csp);
  });

  it('skips the API proxy, static assets and prefetches', () => {
    const [matcher] = config.matcher;
    const pattern = new RegExp(`^${matcher!.source}$`);
    expect(pattern.test('/dashboard')).toBe(true);
    expect(pattern.test('/runs/123')).toBe(true);
    expect(pattern.test('/api/v1/auth/me')).toBe(false);
    expect(pattern.test('/_next/static/chunk.js')).toBe(false);
    expect(matcher!.missing.map((m) => m.key)).toEqual(['next-router-prefetch', 'purpose']);
  });
});
