import { describe, expect, it, vi } from 'vitest';

import { ApiError, apiRequest, getHealth } from '../lib/api';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('apiRequest', () => {
  it('calls the same-origin API prefix with cookies, no custom header on GET', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ status: 'ok', api_version: '0.1.0', control_version: '0.1.0' }));
    const data = await getHealth({ fetchImpl });
    expect(data.status).toBe('ok');
    const [url, init] = fetchImpl.mock.calls[0]!;
    expect(url).toBe('/api/v1/health');
    expect(init.credentials).toBe('same-origin');
    expect(init.headers['X-Forge-Request']).toBeUndefined();
  });

  it('adds the CSRF header and JSON body on mutations', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    await apiRequest('/things', { method: 'POST', body: { a: 1 }, fetchImpl });
    const [, init] = fetchImpl.mock.calls[0]!;
    expect(init.headers['X-Forge-Request']).toBe('1');
    expect(init.body).toBe('{"a":1}');
  });

  it('surfaces API error detail', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ detail: 'Not found' }, 404));
    await expect(apiRequest('/x', { fetchImpl })).rejects.toMatchObject({ status: 404, message: 'Not found' });
  });

  it('rejects absolute or malformed paths', async () => {
    const fetchImpl = vi.fn();
    await expect(apiRequest('https://evil.example/x', { fetchImpl })).rejects.toBeInstanceOf(ApiError);
    await expect(apiRequest('health', { fetchImpl })).rejects.toBeInstanceOf(ApiError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});
