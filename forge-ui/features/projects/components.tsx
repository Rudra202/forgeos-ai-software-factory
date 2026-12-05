'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';

import { Badge, Button, Card, EmptyState, Field, FormError, TextArea, formatDate } from '@/components/ui';
import { workspacesApi } from '@/features/workspaces/api';
import { useMutation } from '@/hooks/useApiData';
import type { Project } from '@/lib/api';
import { hasErrors, validateMaxLength, validateName, type Errors } from '@/lib/validation';

import { projectsApi } from './api';

export function StatusBadge({ status }: { status: Project['status'] }) {
  return <Badge tone={status === 'active' ? 'green' : 'neutral'}>{status}</Badge>;
}

export function ProjectList({ projects }: { projects: Project[] }) {
  if (projects.length === 0) {
    return <EmptyState title="No projects yet">Projects hold repositories, agents and workflow runs.</EmptyState>;
  }
  return (
    <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
      {projects.map((p) => (
        <li key={p.id}>
          <Link href={`/projects/${p.id}`} className="flex flex-wrap items-center justify-between gap-2 px-1 py-3 hover:bg-zinc-50 dark:hover:bg-zinc-800/50">
            <div className="min-w-0">
              <p className="truncate font-medium">{p.name}</p>
              {p.description && <p className="truncate text-sm text-zinc-500">{p.description}</p>}
            </div>
            <div className="flex items-center gap-3">
              <StatusBadge status={p.status} />
              <span className="text-xs text-zinc-500">Updated {formatDate(p.updated_at)}</span>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function CreateProjectForm({ workspaceId, onCreated }: { workspaceId: string; onCreated: (p: Project) => void }) {
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [errors, setErrors] = useState<Errors<'name' | 'description'>>({});
  const [formError, setFormError] = useState<string>();
  const { pending, run } = useMutation();

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { name: validateName(name, 'Project name'), description: validateMaxLength(description, 2000) };
    setErrors(next);
    setFormError(undefined);
    if (hasErrors(next)) return;
    const result = await run(() => workspacesApi.createProject(workspaceId, { name: name.trim(), description: description.trim() }));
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
      <Field id="project-name" label="Project name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
      <TextArea id="project-desc" label="Description (optional)" value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
      <div>
        <Button type="submit" pending={pending}>
          Create project
        </Button>
      </div>
    </form>
  );
}

export function ProjectSettingsForm({ project, onSaved }: { project: Project; onSaved: (p: Project) => void }) {
  const [name, setName] = useState(project.name);
  const [description, setDescription] = useState(project.description);
  const [errors, setErrors] = useState<Errors<'name' | 'description'>>({});
  const [message, setMessage] = useState<{ ok: boolean; text: string }>();
  const { pending, run } = useMutation();

  async function save(body: Parameters<typeof projectsApi.update>[1]) {
    setMessage(undefined);
    const result = await run(() => projectsApi.update(project.id, body));
    if (result.ok) {
      setMessage({ ok: true, text: 'Saved' });
      onSaved(result.data);
    } else setMessage({ ok: false, text: result.error.message });
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    const next = { name: validateName(name, 'Project name'), description: validateMaxLength(description, 2000) };
    setErrors(next);
    if (!hasErrors(next)) await save({ name: name.trim(), description: description.trim() });
  }

  return (
    <Card title="Settings">
      <form onSubmit={onSubmit} noValidate className="flex flex-col gap-3">
        <Field id="p-edit-name" label="Name" value={name} onChange={(e) => setName(e.target.value)} error={errors.name} />
        <TextArea id="p-edit-desc" label="Description" value={description} onChange={(e) => setDescription(e.target.value)} error={errors.description} />
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" pending={pending}>
            Save changes
          </Button>
          <Button
            type="button"
            variant="secondary"
            disabled={pending}
            onClick={() => save({ status: project.status === 'active' ? 'archived' : 'active' })}
          >
            {project.status === 'active' ? 'Archive project' : 'Restore project'}
          </Button>
          {message && <span className={`text-sm ${message.ok ? 'text-emerald-600' : 'text-red-600'}`}>{message.text}</span>}
        </div>
      </form>
    </Card>
  );
}

export function DeleteProjectPanel({ project, onDeleted }: { project: Project; onDeleted: () => void }) {
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string>();
  const { pending, run } = useMutation();

  async function onDelete(e: FormEvent) {
    e.preventDefault();
    const result = await run(() => projectsApi.remove(project.id, confirm));
    if (result.ok) onDeleted();
    else setError(result.error.message);
  }

  return (
    <Card title={<span className="text-red-600">Danger zone</span>} className="border-red-200 dark:border-red-900">
      <form onSubmit={onDelete} className="flex flex-col gap-3">
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          Deleting a project is permanent. Type <strong>{project.name}</strong> to confirm.
        </p>
        <Field id="confirm-delete" label="Project name" value={confirm} onChange={(e) => setConfirm(e.target.value)} error={error} autoComplete="off" />
        <div>
          <Button type="submit" variant="danger" pending={pending} disabled={confirm !== project.name}>
            Delete project
          </Button>
        </div>
      </form>
    </Card>
  );
}
