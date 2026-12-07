'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { Badge, Button, Card, EmptyState, ErrorState, Field, FormError, LoadingState, RoleBadge, TextArea, formatDate } from '@/components/ui';
import { useApiData, useMutation } from '@/hooks/useApiData';
import type { Member, Workspace } from '@/lib/api';
import { hasErrors, validateEmail, validateMaxLength, validateName, type Errors } from '@/lib/validation';

import { workspacesApi } from './api';

export function WorkspaceList({ workspaces }: { workspaces: Workspace[] }) {
  if (workspaces.length === 0) {
    return <EmptyState title="No workspaces yet">Create one to start organizing projects.</EmptyState>;
  }
  return (
    <ul className="grid gap-3 sm:grid-cols-2">
      {workspaces.map((ws) => (
        <li key={ws.id}>
          <Link
            href={`/workspaces/${ws.id}`}
            className="block rounded-lg border border-line p-4 transition hover:border-accent hover:shadow-sm"
          >
            <div className="flex items-start justify-between gap-2">
              <h3 className="min-w-0 truncate font-medium" title={ws.name}>
                {ws.name}
              </h3>
              <RoleBadge role={ws.role} />
            </div>
            {ws.description && <p className="mt-1 line-clamp-2 text-sm break-words text-fg-subtle">{ws.description}</p>}
            <p className="mt-3 text-xs text-fg-subtle">
              {ws.project_count ?? 0} project{ws.project_count === 1 ? '' : 's'}
            </p>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function CreateWorkspaceForm({ onCreated }: { onCreated: (ws: Workspace) => void }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [errors, setErrors] = useState<Errors<'name' | 'description'>>({});
  const [formError, setFormError] = useState<string>();
  const { pending, run } = useMutation();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { name: validateName(name), description: validateMaxLength(description, 500) };
    setErrors(next);
    setFormError(undefined);
    if (hasErrors(next)) return;
    const result = await run(() => workspacesApi.create({ name: name.trim(), description: description.trim() }));
    if (result.ok) {
      setName('');
      setDescription('');
      onCreated(result.data);
    } else {
      setFormError(result.error.message);
      setErrors(result.error.fieldErrors);
    }
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3">
      <FormError message={formError} />
      <Field id="ws-name" label="Workspace name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
      <TextArea id="ws-desc" label="Description (optional)" value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
      <div>
        <Button type="submit" pending={pending}>
          Create workspace
        </Button>
      </div>
    </form>
  );
}

export function WorkspaceSettingsForm({ workspace, onSaved }: { workspace: Workspace; onSaved: (ws: Workspace) => void }) {
  const [name, setName] = useState(workspace.name);
  const [description, setDescription] = useState(workspace.description);
  const [errors, setErrors] = useState<Errors<'name' | 'description'>>({});
  const [message, setMessage] = useState<{ ok: boolean; text: string }>();
  const { pending, run } = useMutation();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { name: validateName(name), description: validateMaxLength(description, 500) };
    setErrors(next);
    setMessage(undefined);
    if (hasErrors(next)) return;
    const result = await run(() => workspacesApi.update(workspace.id, { name: name.trim(), description: description.trim() }));
    if (result.ok) {
      setMessage({ ok: true, text: 'Saved' });
      onSaved(result.data);
    } else setMessage({ ok: false, text: result.error.message });
  }

  return (
    <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3">
      <Field id="ws-edit-name" label="Name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
      <TextArea id="ws-edit-desc" label="Description" value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
      <div className="flex items-center gap-3">
        <Button type="submit" pending={pending}>
          Save changes
        </Button>
        {message && <span className={`text-sm ${message.ok ? 'text-success' : 'text-danger'}`}>{message.text}</span>}
      </div>
    </form>
  );
}

export function MembersPanel({ workspace, currentUserId }: { workspace: Workspace; currentUserId: string }) {
  const members = useApiData((signal) => workspacesApi.members(workspace.id, signal), [workspace.id]);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<'editor' | 'viewer'>('viewer');
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();
  const isOwner = workspace.role === 'owner';

  async function onAdd(e: FormEvent) {
    e.preventDefault();
    const emailError = validateEmail(email);
    setError(emailError);
    if (emailError) return;
    const result = await run(() => workspacesApi.addMember(workspace.id, { email: email.trim(), role }));
    if (result.ok) {
      setEmail('');
      members.reload();
    } else setError(result.error.message);
  }

  async function onRoleChange(member: Member, next: 'editor' | 'viewer') {
    if (next === member.role) return;
    setError(undefined);
    const result = await run(() => workspacesApi.changeRole(workspace.id, member.user_id, next));
    if (result.ok) members.reload();
    else setError(result.error.message);
  }

  async function onRemove(member: Member) {
    if (!window.confirm(`Remove ${member.display_name} from ${workspace.name}?`)) return;
    const result = await run(() => workspacesApi.removeMember(workspace.id, member.user_id));
    if (result.ok) members.reload();
    else setError(result.error.message);
  }

  return (
    <Card title="Members">
      {members.status === 'loading' && <LoadingState />}
      {members.status === 'error' && <ErrorState message={members.error.message} onRetry={members.reload} />}
      {members.status === 'ready' && (
        <ul className="divide-y divide-line">
          {members.data.map((m) => (
            <li key={m.user_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">
                  {m.display_name} {m.user_id === currentUserId && <span className="text-fg-subtle">(you)</span>}
                </p>
                <p className="truncate text-xs text-fg-subtle">{m.email}</p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {isOwner && m.role !== 'owner' && m.user_id !== currentUserId ? (
                  <select
                    aria-label={`Role for ${m.display_name}`}
                    value={m.role}
                    disabled={pending}
                    onChange={(e) => void onRoleChange(m, e.target.value as 'editor' | 'viewer')}
                    className="rounded-md border border-line-strong bg-surface px-2 py-1 text-xs"
                  >
                    <option value="viewer">Viewer</option>
                    <option value="editor">Editor</option>
                  </select>
                ) : (
                  <RoleBadge role={m.role} />
                )}
                {m.role !== 'owner' && (isOwner || m.user_id === currentUserId) && (
                  <Button variant="ghost" onClick={() => onRemove(m)} disabled={pending}>
                    {m.user_id === currentUserId ? 'Leave' : 'Remove'}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {isOwner && (
        <form onSubmit={onAdd} noValidate className="mt-4 flex flex-col gap-2 border-t border-line pt-4">
          <p className="text-sm font-medium">Add a member</p>
          <p className="text-xs text-fg-subtle">They must already have a ForgeOS account.</p>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input
              aria-label="Member email"
              type="email"
              placeholder="teammate@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="flex-1 rounded-md border border-line-strong bg-surface px-3 py-2 text-sm"
            />
            <select
              aria-label="Role"
              value={role}
              onChange={(e) => setRole(e.target.value as 'editor' | 'viewer')}
              className="rounded-md border border-line-strong bg-surface px-3 py-2 text-sm"
            >
              <option value="viewer">Viewer</option>
              <option value="editor">Editor</option>
            </select>
            <Button type="submit" pending={pending}>
              Add
            </Button>
          </div>
        </form>
      )}
      {error && <p className="mt-2 text-sm text-danger">{error}</p>}
    </Card>
  );
}

export function AuditPanel({ workspaceId }: { workspaceId: string }) {
  const audit = useApiData((signal) => workspacesApi.audit(workspaceId, signal), [workspaceId]);
  return (
    <Card title="Audit log" actions={<Button variant="ghost" onClick={audit.reload}>Refresh</Button>}>
      {audit.status === 'loading' && <LoadingState />}
      {audit.status === 'error' && <ErrorState message={audit.error.message} onRetry={audit.reload} />}
      {audit.status === 'ready' &&
        (audit.data.length === 0 ? (
          <EmptyState title="No audit entries" />
        ) : (
          <ul className="max-h-80 divide-y divide-line overflow-y-auto text-sm">
            {audit.data.map((e) => (
              <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span className="min-w-0 break-all"><Badge>{e.action}</Badge></span>
                <span className="text-xs text-fg-subtle">{formatDate(e.created_at)}</span>
              </li>
            ))}
          </ul>
        ))}
    </Card>
  );
}
