#!/usr/bin/env python3
"""Fail if any copy of the app version disagrees with pyproject.toml.

The version used to be typed into five places by hand, and they drifted:
frontend/package.json sat at 1.0.0 while the backend served 1.0.1, the Inno
Setup script and the macOS distribution file were still at 1.0.0, and the
login screen showed users the wrong number. pyproject.toml is now the only
place a person edits it:

  * the backend reads it at import time (revoluzen_flow.app_meta.VERSION,
    which revoluzen_flow.__version__ re-exports);
  * the frontend gets it at build time from package.json via Vite `define`;
  * the installer scripts read pyproject.toml themselves.

A few files cannot read pyproject.toml (package.json, the compose default
image tag, ...). Those keep a literal; this script checks each one and
`--fix` rewrites them. It also checks that the files that now derive the
version have not grown a literal again, and sweeps tracked source files for a
quoted copy of the current version that nobody told it about.

Run:
  python scripts/check_version_sync.py            # check; exit 1 on drift
  python scripts/check_version_sync.py --fix      # rewrite the copies below
  python scripts/check_version_sync.py --release  # also require the generated
                                                  # SBOM + licence files to match
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"


@dataclass(frozen=True)
class Copy:
    """A file that must carry the version as a literal, and where."""

    path: str
    pattern: str  # group 1 is the version
    count: int = 1  # how many matches the file must have
    why: str = ""


# Literals that have to stay, because what reads them cannot read pyproject.toml.
COPIES = (
    Copy("frontend/package.json", r'(?m)^  "version": "([^"]+)"',
         why="Vite injects it as APP_VERSION (the Docker UI build only sees frontend/)"),
    Copy("frontend/package-lock.json",
         r'"name": "revoluzen-flow-ui",\r?\n\s*"version": "([^"]+)"', count=2,
         why="npm keeps the root package's version in the lockfile"),
    Copy("docker-compose.yml", r"revoluzen/flow:\$\{REVOLUZEN_FLOW_IMAGE_TAG:-([^}]+)\}",
         why="the pinned default image tag"),
    Copy("revoluzen.app.yaml", r"(?m)^version: (\S+)\s*$",
         why="product catalogue entry"),
)


# Written by scripts/gen_third_party_licenses.py from installed metadata. A
# version-only patch would misdescribe what ships, so --fix leaves them and
# only --release (tag builds) requires them to match.
GENERATED = (
    ("sbom.cdx.json", "metadata.component.version"),
    ("THIRD_PARTY_LICENSES.md", r"(?m)^`Revoluzen Flow` v(\S+) bundles"),
)


# Files that now derive the version. A literal creeping back in is the bug
# this script exists for.
DERIVED = (
    ("backend/revoluzen_flow/app_meta.py", r'(?m)^VERSION\s*=\s*["\']'),
    ("backend/revoluzen_flow/__init__.py", r'(?m)^__version__\s*=\s*["\']'),
    ("frontend/src/appMeta.ts", r'APP_VERSION\b[^=\n]*=\s*["\'`]'),
    ("installer/windows/revoluzen-flow.iss", r'(?m)^#define\s+MyAppVersion\s+"'),
    ("installer/macos/distribution.xml", r"<pkg-ref\b[^>]*\bversion="),
)


# The sweep: a quoted copy of the current version in a tracked source file.
SWEEP_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".ps1", ".psm1", ".sh",
    ".bat", ".cmd", ".iss", ".spec", ".xml", ".yml", ".yaml", ".toml",
    ".json", ".cfg", ".ini", ".html",
}
# Prose, history, test inputs and third-party data: a version string there is
# not a statement about what is running.
SWEEP_SKIP_DIRS = (
    "docs/", "backend/revoluzen_flow/docs/", "backend/tests/", "frontend/src/__tests__/",
    "frontend/e2e/", "samples/", "backend/revoluzen_flow/static/",
    "backend/revoluzen_flow/connectors/manifests/", "community-connectors/",
)
SWEEP_SKIP_FILES = {
    "pyproject.toml", "sbom.cdx.json", *(c.path for c in COPIES),
}


def project_version() -> str:
    with open(PYPROJECT, "rb") as fh:
        version = tomllib.load(fh).get("project", {}).get("version")
    if not isinstance(version, str) or not version:
        sys.exit(f"no [project] version in {PYPROJECT}")
    return version


def _read(rel: str) -> str:
    # newline="" keeps CRLF files CRLF when --fix writes them back.
    with open(ROOT / rel, encoding="utf-8", newline="") as fh:
        return fh.read()


def check_copies(want: str, fix: bool) -> list[str]:
    bad: list[str] = []
    for copy in COPIES:
        try:
            text = _read(copy.path)
        except OSError as exc:
            bad.append(f"  {copy.path}: cannot read ({exc})")
            continue
        found = re.findall(copy.pattern, text)
        if len(found) != copy.count:
            bad.append(
                f"  {copy.path}: expected {copy.count} version field(s), found {len(found)}; "
                f"update COPIES in {Path(__file__).name} if the file changed shape"
            )
            continue
        if all(v == want for v in found):
            continue
        if fix:
            new = re.sub(copy.pattern, lambda m: m.group(0).replace(m.group(1), want), text)
            with open(ROOT / copy.path, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
            print(f"fixed {copy.path}: {', '.join(sorted(set(found)))} -> {want}")
            continue
        why = f"; {copy.why}" if copy.why else ""
        bad.append(f"  {copy.path}: {', '.join(sorted(set(found)))} (want {want}{why})")
    return bad


def check_generated(want: str) -> list[str]:
    bad: list[str] = []
    for rel, where in GENERATED:
        try:
            text = _read(rel)
        except OSError as exc:
            bad.append(f"  {rel}: cannot read ({exc})")
            continue
        if rel.endswith(".json"):
            node = json.loads(text)
            for key in where.split("."):
                node = node.get(key) if isinstance(node, dict) else None
            got = node
        else:
            m = re.search(where, text)
            got = m.group(1) if m else None
        if got != want:
            bad.append(f"  {rel}: {got} (want {want})")
    return bad


def check_derived() -> list[str]:
    bad: list[str] = []
    for rel, pattern in DERIVED:
        try:
            text = _read(rel)
        except OSError as exc:
            bad.append(f"  {rel}: cannot read ({exc})")
            continue
        for m in re.finditer(pattern, text):
            line = text.count("\n", 0, m.start()) + 1
            bad.append(f"  {rel}:{line}: hard-coded version; this file must derive it")
    return bad


def tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z"],
            capture_output=True, check=True, text=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"could not list tracked files via git: {exc}")
    return [p for p in out.split("\0") if p]


def sweep(want: str) -> list[str]:
    quoted = re.compile(r"""["'`]v?""" + re.escape(want) + r"""["'`]""")
    bad: list[str] = []
    for rel in tracked_files():
        path = ROOT / rel
        if (
            path.suffix.lower() not in SWEEP_SUFFIXES
            or rel in SWEEP_SKIP_FILES
            or rel.startswith(SWEEP_SKIP_DIRS)
            or "lock" in path.name.lower()
            or not path.is_file()
        ):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if quoted.search(line):
                bad.append(f"  {rel}:{lineno}: {line.strip()[:100]}")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fix", action="store_true",
                    help="rewrite the literal copies to match pyproject.toml")
    ap.add_argument("--release", action="store_true",
                    help="also require the generated SBOM and licence files to match")
    args = ap.parse_args(argv)

    want = project_version()
    copies = check_copies(want, fix=args.fix)
    derived = check_derived()
    stray = sweep(want)
    generated = check_generated(want)

    failed = False
    if copies:
        failed = True
        print(f"Version copies disagree with pyproject.toml ({want}):")
        print("\n".join(copies))
        print("Run: python scripts/check_version_sync.py --fix\n")
    if derived:
        failed = True
        print("A file that reads the version has a literal again:")
        print("\n".join(derived))
        print("Read it from revoluzen_flow.app_meta.VERSION (backend) or "
              "APP_VERSION in frontend/src/appMeta.ts.\n")
    if stray:
        failed = True
        print(f"Hard-coded copies of the version {want!r} outside pyproject.toml:")
        print("\n".join(stray))
        print("Use revoluzen_flow.app_meta.VERSION / APP_VERSION instead. If this "
              "copy genuinely cannot read pyproject.toml, add it to COPIES in "
              f"{Path(__file__).name}.\n")
    if generated:
        regen = ("Regenerate them: python scripts/gen_third_party_licenses.py . "
                 f"\"Revoluzen Flow\" {want} <YYYY-MM-DD> backend/requirements.txt")
        if args.release:
            failed = True
            print("Generated files describe a different version:")
            print("\n".join(generated))
            print(regen + "\n")
        else:
            print("WARNING: generated files describe a different version "
                  "(required to match on release tags):")
            print("\n".join(generated))
            print(regen + "\n")

    if failed:
        return 1
    print(f"OK: every copy of the version matches pyproject.toml ({want})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
