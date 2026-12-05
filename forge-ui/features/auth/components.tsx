'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState, type FormEvent } from 'react';

import { Button, Field, FormError } from '@/components/ui';
import { ApiError } from '@/lib/api';
import { hasErrors, safeNextPath, validateEmail, validateName, validateNewPassword, type Errors } from '@/lib/validation';

import { authApi } from './api';
import { useAuth } from './AuthProvider';

function nextFromLocation(): string {
  if (typeof window === 'undefined') return '/dashboard';
  return safeNextPath(new URLSearchParams(window.location.search).get('next'));
}

export function LoginForm() {
  const router = useRouter();
  const { setUser } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<Errors<'email' | 'password'>>({});
  const [formError, setFormError] = useState<string>();
  const [pending, setPending] = useState(false);
  const expired = typeof window !== 'undefined' && new URLSearchParams(window.location.search).has('expired');

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { email: validateEmail(email), password: password ? undefined : 'Password is required' };
    setErrors(next);
    setFormError(undefined);
    if (hasErrors(next)) return;
    setPending(true);
    try {
      setUser(await authApi.login({ email: email.trim(), password }));
      router.replace(nextFromLocation());
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Login failed');
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      {expired && !formError && (
        <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          Your session has expired. Please sign in again.
        </p>
      )}
      <FormError message={formError} />
      <Field id="email" label="Email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} error={errors.email} />
      <Field id="password" label="Password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} error={errors.password} />
      <Button type="submit" pending={pending}>
        Sign in
      </Button>
      <p className="text-center text-sm text-zinc-500">
        New to ForgeOS?{' '}
        <Link href="/register" className="font-medium text-indigo-600 hover:underline">
          Create an account
        </Link>
      </p>
    </form>
  );
}

export function RegisterForm() {
  const router = useRouter();
  const { setUser } = useAuth();
  const [form, setForm] = useState({ display_name: '', email: '', password: '', confirm: '' });
  const [errors, setErrors] = useState<Errors<keyof typeof form>>({});
  const [formError, setFormError] = useState<string>();
  const [pending, setPending] = useState(false);

  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value }));

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next: Errors<keyof typeof form> = {
      display_name: validateName(form.display_name, 'Name'),
      email: validateEmail(form.email),
      password: validateNewPassword(form.password),
      confirm: form.confirm === form.password ? undefined : 'Passwords do not match',
    };
    setErrors(next);
    setFormError(undefined);
    if (hasErrors(next)) return;
    setPending(true);
    try {
      setUser(await authApi.register({ display_name: form.display_name.trim(), email: form.email.trim(), password: form.password }));
      router.replace('/dashboard');
    } catch (err) {
      if (err instanceof ApiError) {
        setFormError(err.message);
        setErrors(err.fieldErrors);
      } else setFormError('Registration failed');
      setPending(false);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      <FormError message={formError} />
      <Field id="display_name" label="Name" autoComplete="name" value={form.display_name} onChange={set('display_name')} error={errors.display_name} />
      <Field id="email" label="Email" type="email" autoComplete="email" value={form.email} onChange={set('email')} error={errors.email} />
      <Field id="password" label="Password" type="password" autoComplete="new-password" value={form.password} onChange={set('password')} error={errors.password} hint="At least 10 characters" />
      <Field id="confirm" label="Confirm password" type="password" autoComplete="new-password" value={form.confirm} onChange={set('confirm')} error={errors.confirm} />
      <Button type="submit" pending={pending}>
        Create account
      </Button>
      <p className="text-center text-sm text-zinc-500">
        Already have an account?{' '}
        <Link href="/login" className="font-medium text-indigo-600 hover:underline">
          Sign in
        </Link>
      </p>
    </form>
  );
}
