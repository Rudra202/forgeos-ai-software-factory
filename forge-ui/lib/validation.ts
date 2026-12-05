/**
 * Client-side form validation for fast feedback. forge-api re-validates everything; these rules
 * mirror the server's constraints so users see errors before submitting.
 */

const EMAIL_RE = /^[^@\s]{1,64}@[^@\s]+\.[^@\s.]{2,}$/;

export type Errors<T extends string> = Partial<Record<T, string>>;

export function validateEmail(value: string): string | undefined {
  const v = value.trim();
  if (!v) return 'Email is required';
  if (v.length > 254 || !EMAIL_RE.test(v)) return 'Enter a valid email address';
  return undefined;
}

export function validateNewPassword(value: string): string | undefined {
  if (value.length < 10) return 'Use at least 10 characters';
  if (value.length > 128) return 'Use at most 128 characters';
  return undefined;
}

export function validateName(value: string, label = 'Name', max = 100): string | undefined {
  const v = value.trim();
  if (!v) return `${label} is required`;
  if (v.length > max) return `${label} must be at most ${max} characters`;
  return undefined;
}

export function validateMaxLength(value: string, max: number, label = 'Description'): string | undefined {
  return value.length > max ? `${label} must be at most ${max} characters` : undefined;
}

export function hasErrors(errors: Record<string, string | undefined>): boolean {
  return Object.values(errors).some(Boolean);
}

/** Only allow same-site relative redirects after login (prevents open redirects). */
export function safeNextPath(next: string | null | undefined, fallback = '/dashboard'): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return fallback;
  return next;
}
