import { describe, expect, it, vi } from 'vitest';

import { ApiError, apiRequest, getHealth, parseErrorDetail } from '../lib/api';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

describe('apiRequest', () => {
  it('calls the same-origin API prefix with cookies, no CSRF header on GET', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      jsonResponse({ status: 'ok', api_version: '0.1.0', control_version: '0.1.0', database: 'ok' }),
    );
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

  it('encodes query parameters', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    const result = await apiRequest('/projects/1', { method: 'DELETE', query: { confirm: 'My Proj&x' }, fetchImpl });
    expect(result).toBeUndefined();
    expect(fetchImpl.mock.calls[0]![0]).toBe('/api/v1/projects/1?confirm=My+Proj%26x');
  });

  it('surfaces API error detail and status', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ detail: 'Not found' }, 404));
    await expect(apiRequest('/x', { fetchImpl })).rejects.toMatchObject({ status: 404, message: 'Not found' });
  });

  it('maps validation errors to field messages', async () => {
    const detail = [{ loc: ['body', 'email'], msg: 'Value error, Enter a valid email address' }];
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse({ detail }, 422));
    await expect(apiRequest('/x', { method: 'POST', body: {}, fetchImpl })).rejects.toMatchObject({
      status: 422,
      fieldErrors: { email: 'Enter a valid email address' },
    });
  });

  it('reports network failures as ApiError status 0', async () => {
    const fetchImpl = vi.fn().mockRejectedValue(new TypeError('fetch failed'));
    await expect(apiRequest('/x', { fetchImpl })).rejects.toMatchObject({ status: 0 });
  });

  it('rejects absolute or protocol-relative paths', async () => {
    const fetchImpl = vi.fn();
    await expect(apiRequest('https://evil.example/x', { fetchImpl })).rejects.toBeInstanceOf(ApiError);
    await expect(apiRequest('//evil.example/x', { fetchImpl })).rejects.toBeInstanceOf(ApiError);
    await expect(apiRequest('health', { fetchImpl })).rejects.toBeInstanceOf(ApiError);
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});

describe('parseErrorDetail', () => {
  it('falls back for unknown shapes', () => {
    expect(parseErrorDetail({ weird: true }, 'HTTP 500').message).toBe('HTTP 500');
  });
});
