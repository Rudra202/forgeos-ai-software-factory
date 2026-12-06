"""Dependency manifest parsing: static only. Nothing is installed, resolved or executed.

Supported: package.json, pyproject.toml (PEP 621, dependency groups, Poetry), requirements*.txt, go.mod,
Cargo.toml, Gemfile, composer.json, pom.xml, build.gradle(.kts). Each dependency records the manifest line it
was found on (searched in the actual text; omitted when it cannot be located). Version risk notes are
heuristics about *how* versions are specified; no vulnerability database is consulted.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass

MANIFEST_NAMES = {
    "package.json": "npm", "pyproject.toml": "python", "go.mod": "go", "Cargo.toml": "cargo", "Gemfile": "rubygems",
    "composer.json": "composer", "pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle",
}
LOCKFILES = {
    "npm": ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lockb", "npm-shrinkwrap.json"),
    "python": ("uv.lock", "poetry.lock", "Pipfile.lock", "pdm.lock", "requirements.lock"),
    "go": ("go.sum",), "cargo": ("Cargo.lock",), "rubygems": ("Gemfile.lock",), "composer": ("composer.lock",),
}
_REQ_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*?)\s*(?:;.*)?$")
_PEP508 = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*?)\s*(?:;.*)?$")


def manifest_ecosystem(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if re.fullmatch(r"requirements[\w.-]*\.(txt|in)", name):
        return "python"
    return MANIFEST_NAMES.get(name)


@dataclass(frozen=True)
class Dependency:
    name: str
    spec: str
    scope: str  # runtime | dev | optional | peer | build
    line: int | None


@dataclass
class Manifest:
    path: str
    ecosystem: str
    dependencies: list[Dependency]
    scripts: list[str]
    error: str | None = None


def _line_of(text: str, name: str) -> int | None:
    pattern = re.compile(rf"(^|[\"'\s=:/(]){re.escape(name)}([\"'\s=:<>~!^\[,@)]|$)", re.IGNORECASE)
    for number, line in enumerate(text.splitlines(), start=1):
        if pattern.search(line):
            return number
    return None


def _pep508(entries, scope: str, text: str) -> list[Dependency]:
    out = []
    for entry in entries or []:
        if not isinstance(entry, str):
            continue
        m = _PEP508.match(entry)
        if m:
            out.append(Dependency(m.group(1), m.group(3).strip(), scope, _line_of(text, m.group(1))))
    return out


def parse_manifest(path: str, text: str) -> Manifest:
    eco = manifest_ecosystem(path) or "unknown"
    name = path.rsplit("/", 1)[-1]
    deps: list[Dependency] = []
    scripts: list[str] = []
    try:
        if name == "package.json" or name == "composer.json":
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            sections = ({"dependencies": "runtime", "devDependencies": "dev", "peerDependencies": "peer",
                         "optionalDependencies": "optional"} if name == "package.json"
                        else {"require": "runtime", "require-dev": "dev"})
            for key, scope in sections.items():
                for dep, spec in (data.get(key) or {}).items():
                    deps.append(Dependency(str(dep), str(spec), scope, _line_of(text, str(dep))))
            if isinstance(data.get("scripts"), dict):
                scripts = sorted(str(k) for k in data["scripts"])[:50]
        elif name == "pyproject.toml":
            data = tomllib.loads(text)
            project = data.get("project") or {}
            deps += _pep508(project.get("dependencies"), "runtime", text)
            for group in (project.get("optional-dependencies") or {}).values():
                deps += _pep508(group, "optional", text)
            for group in (data.get("dependency-groups") or {}).values():
                deps += _pep508([g for g in group if isinstance(g, str)], "dev", text)
            poetry = (data.get("tool") or {}).get("poetry") or {}
            for key, scope in (("dependencies", "runtime"), ("dev-dependencies", "dev")):
                for dep, spec in (poetry.get(key) or {}).items():
                    if dep.lower() != "python":
                        deps.append(Dependency(dep, spec if isinstance(spec, str) else json.dumps(spec), scope,
                                               _line_of(text, dep)))
            build = (data.get("build-system") or {}).get("requires")
            deps += _pep508(build, "build", text)
        elif eco == "python":  # requirements*.txt
            for number, line in enumerate(text.splitlines(), start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith(("#", "-r", "--", "-c")):
                    continue
                if stripped.startswith(("-e", "git+", "http://", "https://", "file:")):
                    deps.append(Dependency(stripped.split("#egg=")[-1][:100], stripped[:200], "runtime", number))
                    continue
                m = _REQ_LINE.match(stripped)
                if m:
                    deps.append(Dependency(m.group(1), m.group(3).strip(), "runtime", number))
        elif name == "go.mod":
            in_block = False
            for number, line in enumerate(text.splitlines(), start=1):
                s = line.split("//")[0].strip()
                if s.startswith("require ("):
                    in_block = True
                    continue
                if in_block and s == ")":
                    in_block = False
                    continue
                parts = (s[len("require "):] if s.startswith("require ") else s if in_block else "").split()
                if len(parts) >= 2:
                    deps.append(Dependency(parts[0], parts[1], "runtime", number))
        elif name == "Cargo.toml":
            data = tomllib.loads(text)
            for key, scope in (("dependencies", "runtime"), ("dev-dependencies", "dev"), ("build-dependencies", "build")):
                for dep, spec in (data.get(key) or {}).items():
                    version = spec if isinstance(spec, str) else (spec.get("version") or json.dumps(spec)) if isinstance(spec, dict) else ""
                    deps.append(Dependency(dep, str(version), scope, _line_of(text, dep)))
        elif name == "Gemfile":
            for number, line in enumerate(text.splitlines(), start=1):
                m = re.match(r"""\s*gem\s+["']([^"']+)["']\s*(?:,\s*["']([^"']+)["'])?""", line)
                if m:
                    deps.append(Dependency(m.group(1), m.group(2) or "", "runtime", number))
        elif name == "pom.xml":
            for m in re.finditer(r"<dependency>(.*?)</dependency>", text, re.S):
                artifact = re.search(r"<artifactId>([^<]+)</artifactId>", m.group(1))
                group = re.search(r"<groupId>([^<]+)</groupId>", m.group(1))
                version = re.search(r"<version>([^<]+)</version>", m.group(1))
                if artifact:
                    dep = f"{group.group(1)}:{artifact.group(1)}" if group else artifact.group(1)
                    deps.append(Dependency(dep, version.group(1) if version else "", "runtime",
                                           text.count("\n", 0, m.start()) + 1))
        elif name.startswith("build.gradle"):
            for number, line in enumerate(text.splitlines(), start=1):
                m = re.search(r"""\b(implementation|api|compileOnly|runtimeOnly|testImplementation)\s*\(?\s*["']([^:"']+:[^:"']+)(?::([^"']+))?["']""", line)
                if m:
                    deps.append(Dependency(m.group(2), m.group(3) or "", "dev" if m.group(1).startswith("test") else "runtime", number))
    except (ValueError, tomllib.TOMLDecodeError, TypeError, AttributeError) as exc:
        return Manifest(path, eco, [], [], error=f"could not parse ({type(exc).__name__})")
    return Manifest(path, eco, deps[:2000], scripts)


def version_risk(dep: Dependency, ecosystem: str) -> str | None:
    """A note about how the version is specified, or None. Not a vulnerability assessment."""
    spec = dep.spec.strip().strip('"')
    low = spec.lower()
    if any(s in low for s in ("git+", "git:", "github:", "http://", "https://", "file:", "link:", "path =")):
        return "installed from a VCS/URL/local source (not a registry release)"
    if spec in ("*", "latest", "x", "") and ecosystem in ("npm", "composer", "rubygems", "cargo"):
        return "no version constraint"
    if spec in ("", "*") and ecosystem == "python" and dep.scope in ("runtime", "optional"):
        return "no version constraint"
    if re.search(r"(?<![a-z])(alpha|beta|rc|dev|canary|next|pre)\d*(?![a-z])", low):
        return "pre-release version"
    return None
