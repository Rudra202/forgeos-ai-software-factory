"""Demo mode: a deterministic Next.js template used when NO AI provider is configured.

This is NOT AI generation and is labelled as such everywhere: in the files themselves (a visible banner and the
README), in the summary, and by ``simulated=True`` on the result. The template is a small but complete
Next.js + React + TypeScript project, so the rest of the journey (files, history, modification, ZIP export) can be
demonstrated without an API key. A "modification" in demo mode only records the request in ``app/changes.json``,
which the page lists. It does not interpret the request.
"""

from __future__ import annotations

import json

from forge_control.appbuilder.files import AppFile

LABEL = "DEMO MODE: template output, not AI-generated"
CHANGES_PATH = "app/changes.json"


def _package(name: str) -> str:
    slug = "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")[:50] or "forgeos-app"
    return json.dumps({
        "name": slug, "version": "0.1.0", "private": True,
        "scripts": {"dev": "next dev", "build": "next build", "start": "next start"},
        "dependencies": {"next": "^15.0.0", "react": "^19.0.0", "react-dom": "^19.0.0"},
        "devDependencies": {"typescript": "^5.6.0", "@types/node": "^22.0.0", "@types/react": "^19.0.0",
                            "@types/react-dom": "^19.0.0"},
    }, indent=2) + "\n"


TSCONFIG = json.dumps({
    "compilerOptions": {
        "target": "ES2022", "lib": ["dom", "dom.iterable", "esnext"], "allowJs": False, "skipLibCheck": True,
        "strict": True, "noEmit": True, "esModuleInterop": True, "module": "esnext", "moduleResolution": "bundler",
        "resolveJsonModule": True, "isolatedModules": True, "jsx": "preserve", "incremental": True,
        "plugins": [{"name": "next"}],
    },
    "include": ["next-env.d.ts", "**/*.ts", "**/*.tsx"], "exclude": ["node_modules"],
}, indent=2) + "\n"

LAYOUT = """import type { ReactNode } from 'react';
import './globals.css';

export const metadata = { title: %(title)s };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
"""

PAGE = """import changes from './changes.json';
import { TaskList } from '../components/TaskList';

const TITLE = %(title)s;
const DESCRIPTION = %(description)s;

export default function Home() {
  return (
    <main className="container">
      <p className="banner">%(label)s</p>
      <h1>{TITLE}</h1>
      <p className="muted">{DESCRIPTION}</p>
      <TaskList />
      <section>
        <h2>Requested changes</h2>
        {changes.length === 0 ? (
          <p className="muted">No changes requested yet.</p>
        ) : (
          <ol>
            {changes.map((c: string, i: number) => (
              <li key={i}>{c}</li>
            ))}
          </ol>
        )}
      </section>
    </main>
  );
}
"""

TASKLIST = """'use client';

import { useState } from 'react';

/** A small interactive component so the template is a working React app. */
export function TaskList() {
  const [items, setItems] = useState<string[]>([]);
  const [text, setText] = useState('');
  return (
    <section>
      <h2>Notes</h2>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) setItems([...items, text.trim()]);
          setText('');
        }}
      >
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Add a note" />
        <button type="submit">Add</button>
      </form>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </section>
  );
}
"""

CSS = """body { font-family: system-ui, sans-serif; margin: 0; background: #f8fafc; color: #0f172a; }
.container { max-width: 720px; margin: 0 auto; padding: 2rem 1rem; }
.banner { background: #fef3c7; border: 1px solid #f59e0b; padding: 0.5rem 0.75rem; border-radius: 6px; }
.muted { color: #475569; }
input { padding: 0.4rem; margin-right: 0.5rem; }
button { padding: 0.4rem 0.8rem; }
"""

README = """# %(name)s

> **%(label)s.** ForgeOS App Builder had no AI provider configured, so it produced this fixed template.
> It does not implement the description below. Configure an AI provider to generate real code.

## Description

%(description)s

## Run

```bash
npm install
npm run dev
```
"""


def build(name: str, request: str) -> tuple[list[AppFile], str]:
    files = [
        AppFile("package.json", _package(name)),
        AppFile("tsconfig.json", TSCONFIG),
        AppFile("next.config.mjs", "/** @type {import('next').NextConfig} */\nexport default {};\n"),
        AppFile("next-env.d.ts", '/// <reference types="next" />\n/// <reference types="next/image-types/global" />\n'),
        AppFile("app/layout.tsx", LAYOUT % {"title": json.dumps(name)}),
        AppFile("app/page.tsx", PAGE % {"description": json.dumps(request), "label": LABEL,
                                        "title": json.dumps(name)}),
        AppFile("app/globals.css", CSS),
        AppFile(CHANGES_PATH, "[]\n"),
        AppFile("components/TaskList.tsx", TASKLIST),
        AppFile("README.md", README % {"name": name, "label": LABEL, "description": request}),
        AppFile(".gitignore", "node_modules/\n.next/\n"),
    ]
    return files, f"[DEMO] Created the fixed Next.js template for '{name}'. No AI was used; the description is shown " \
                  "on the page but not implemented."


def modify(base: list[AppFile], request: str) -> tuple[list[AppFile], str]:
    current = next((f for f in base if f.path == CHANGES_PATH), None)
    try:
        log = json.loads(current.content) if current else []
        if not isinstance(log, list):
            log = []
    except ValueError:
        log = []
    log.append(" ".join(request.split())[:500])
    return [AppFile(CHANGES_PATH, json.dumps(log, indent=2) + "\n")], \
        "[DEMO] Recorded the request in app/changes.json (listed on the page). No AI was used; the request was not " \
        "implemented."
