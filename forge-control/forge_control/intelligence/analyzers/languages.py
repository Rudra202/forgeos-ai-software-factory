"""Language detection (by file extension / well-known names), layout and configuration discovery."""

from __future__ import annotations

import fnmatch
from collections import Counter

LANGUAGES: dict[str, str] = {
    ".py": "Python", ".pyi": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".jsx": "JavaScript", ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java",
    ".kt": "Kotlin", ".kts": "Kotlin", ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".c": "C", ".h": "C/C++ header",
    ".cc": "C++", ".cpp": "C++", ".hpp": "C++", ".swift": "Swift", ".scala": "Scala", ".sh": "Shell",
    ".ps1": "PowerShell", ".sql": "SQL", ".html": "HTML", ".css": "CSS", ".scss": "SCSS", ".vue": "Vue",
    ".svelte": "Svelte", ".dart": "Dart", ".ex": "Elixir", ".exs": "Elixir", ".lua": "Lua", ".r": "R",
}
#: Languages counted for "primary language" (markup, styles and shell glue are reported but not primary).
CODE_LANGUAGES = frozenset({"Python", "JavaScript", "TypeScript", "Go", "Rust", "Java", "Kotlin", "Ruby", "PHP", "C#",
                            "C", "C++", "Swift", "Scala", "Vue", "Svelte", "Dart", "Elixir", "Lua", "R"})

CONFIG_PATTERNS: tuple[tuple[str, str, str], ...] = (
    # (glob on the path, category, description)
    ("Dockerfile", "container", "Container image definition"),
    ("*/Dockerfile", "container", "Container image definition"),
    ("*.dockerfile", "container", "Container image definition"),
    ("docker-compose*.y*ml", "container", "Docker Compose services"),
    ("compose*.y*ml", "container", "Docker Compose services"),
    (".github/workflows/*.y*ml", "ci", "GitHub Actions workflow"),
    (".gitlab-ci.yml", "ci", "GitLab CI pipeline"),
    ("Jenkinsfile", "ci", "Jenkins pipeline"),
    ("Makefile", "build", "Make targets"),
    ("tsconfig*.json", "build", "TypeScript compiler configuration"),
    ("next.config.*", "framework", "Next.js configuration"),
    ("vite.config.*", "build", "Vite configuration"),
    ("webpack.config.*", "build", "Webpack configuration"),
    ("alembic.ini", "database", "Alembic migration configuration"),
    ("*/alembic.ini", "database", "Alembic migration configuration"),
    (".env.example", "environment", "Environment variable template"),
    ("*/.env.example", "environment", "Environment variable template"),
    (".env.sample", "environment", "Environment variable template"),
    (".pre-commit-config.yaml", "quality", "pre-commit hooks"),
    (".eslintrc*", "quality", "ESLint configuration"),
    ("eslint.config.*", "quality", "ESLint configuration"),
    ("ruff.toml", "quality", "Ruff configuration"),
    (".editorconfig", "quality", "Editor configuration"),
    ("pytest.ini", "test", "pytest configuration"),
    ("jest.config.*", "test", "Jest configuration"),
    ("vitest.config.*", "test", "Vitest configuration"),
    ("playwright.config.*", "test", "Playwright configuration"),
    ("*.tf", "infrastructure", "Terraform"),
    ("k8s/*.y*ml", "infrastructure", "Kubernetes manifest"),
    ("*/k8s/*.y*ml", "infrastructure", "Kubernetes manifest"),
    ("Procfile", "deployment", "Process declaration"),
    ("vercel.json", "deployment", "Vercel configuration"),
    ("netlify.toml", "deployment", "Netlify configuration"),
)


def language_of(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if name == "Dockerfile" or name.endswith(".dockerfile"):
        return "Dockerfile"
    dot = name.rfind(".")
    return LANGUAGES.get(name[dot:].lower()) if dot > 0 else None


def language_stats(files) -> tuple[Counter, Counter, dict[str, list[str]]]:
    """(files per language, bytes per language, up to 3 example paths per language)."""
    counts: Counter = Counter()
    sizes: Counter = Counter()
    examples: dict[str, list[str]] = {}
    for f in files:
        lang = language_of(f.path)
        if lang:
            counts[lang] += 1
            sizes[lang] += f.size
            ex = examples.setdefault(lang, [])
            if len(ex) < 3:
                ex.append(f.path)
    return counts, sizes, examples


def config_files(paths) -> list[tuple[str, str, str]]:
    """(path, category, description) for recognized configuration files."""
    out = []
    for path in paths:
        for pattern, category, description in CONFIG_PATTERNS:
            if fnmatch.fnmatchcase(path, pattern):
                out.append((path, category, description))
                break
    return out


def top_level_layout(paths) -> Counter:
    """File counts per top-level directory ("(root)" for files at the root)."""
    layout: Counter = Counter()
    for p in paths:
        head, sep, _ = p.partition("/")
        layout[head if sep else "(root)"] += 1
    return layout
