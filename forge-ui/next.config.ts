import type { NextConfig } from 'next';

/**
 * The browser only ever talks to this Next.js origin. `/api/*` is proxied server-side to
 * forge-api so session cookies stay same-origin (no CORS, no tokens in the browser).
 * FORGE_API_URL is read on the server only; it is never exposed to client bundles.
 */
const apiUrl = process.env.FORGE_API_URL ?? 'http://127.0.0.1:8000';

const securityHeaders = [
  { key: 'X-Content-Type-Options', value: 'nosniff' },
  { key: 'X-Frame-Options', value: 'DENY' },
  { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
  { key: 'Permissions-Policy', value: 'camera=(), microphone=(), geolocation=()' },
];

const config: NextConfig = {
  poweredByHeader: false,
  reactStrictMode: true,
  async rewrites() {
    return [{ source: '/api/:path*', destination: `${apiUrl}/api/:path*` }];
  },
  async headers() {
    return [{ source: '/:path*', headers: securityHeaders }];
  },
};

export default config;
