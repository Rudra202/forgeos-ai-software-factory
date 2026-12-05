import { describe, expect, it } from 'vitest';

import { hasErrors, safeNextPath, validateEmail, validateMaxLength, validateName, validateNewPassword } from '../lib/validation';

describe('validation', () => {
  it('validates email', () => {
    expect(validateEmail('')).toBe('Email is required');
    expect(validateEmail('nope')).toBeDefined();
    expect(validateEmail('a@b')).toBeDefined();
    expect(validateEmail(' dev@example.com ')).toBeUndefined();
  });

  it('validates new passwords with server-matching bounds', () => {
    expect(validateNewPassword('short')).toBeDefined();
    expect(validateNewPassword('x'.repeat(10))).toBeUndefined();
    expect(validateNewPassword('x'.repeat(129))).toBeDefined();
  });

  it('validates names and lengths', () => {
    expect(validateName('   ')).toBe('Name is required');
    expect(validateName('x'.repeat(101))).toBeDefined();
    expect(validateName('Platform')).toBeUndefined();
    expect(validateMaxLength('x'.repeat(501), 500)).toBeDefined();
  });

  it('detects errors', () => {
    expect(hasErrors({ a: undefined })).toBe(false);
    expect(hasErrors({ a: undefined, b: 'bad' })).toBe(true);
  });

  it('only allows same-site relative redirect targets', () => {
    expect(safeNextPath('/workspaces/1')).toBe('/workspaces/1');
    expect(safeNextPath('https://evil.example')).toBe('/dashboard');
    expect(safeNextPath('//evil.example')).toBe('/dashboard');
    expect(safeNextPath('/\\evil.example')).toBe('/dashboard');
    expect(safeNextPath(null)).toBe('/dashboard');
  });
});
