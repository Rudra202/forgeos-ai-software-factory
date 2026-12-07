'use client';

import { useParams } from 'next/navigation';

import { BuilderWorkspace } from '@/features/appbuilder/workspace';

export default function AppBuilderProjectPage() {
  const { id } = useParams<{ id: string }>();
  return <BuilderWorkspace projectId={id} />;
}
