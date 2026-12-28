"""Product identity + where to reach the project — single source of truth.

Every in-app link (report an issue, request a connector, check for updates,
docs, discussions) is derived from the constants below. Moving GitHub orgs or
renaming the repo later is a ONE-LINE change here — nothing else needs editing.
"""
from __future__ import annotations

import importlib.metadata as _metadata
from pathlib import Path as _Path

# The distribution name in pyproject.toml's [project] table. The version is
# NOT written here: pyproject.toml is the only place it is edited, and
# scripts/check_version_sync.py fails CI if a copy reappears anywhere else.
DIST_NAME = "revoluzen-flow"

# Reported when neither source can be read. Any real version compares as
# newer, so the in-app update check prompts rather than going quiet.
UNKNOWN_VERSION = "0+unknown"


def _version_from_pyproject(path: _Path) -> str | None:
    """`[project] version` from *path*, if it is OUR pyproject.toml.

    The name check matters: in a wheel install the candidate directories are
    site-packages and its parent, and a stray pyproject.toml there belongs
    to somebody else.
    """
    try:
        import tomllib

        with open(path, "rb") as fh:
            project = tomllib.load(fh).get("project") or {}
    except (OSError, ValueError):  # missing, unreadable, or malformed TOML
        return None
    if project.get("name") != DIST_NAME:
        return None
    version = project.get("version")
    return version if isinstance(version, str) and version else None


def _pyproject_candidates() -> tuple[_Path, ...]:
    pkg = _Path(__file__).resolve().parent
    return (
        # Source checkout and Docker image: <root>/backend/revoluzen_flow.
        pkg.parent.parent / "pyproject.toml",
        # PyInstaller bundle: <bundle>/revoluzen_flow, and the spec ships
        # pyproject.toml at the bundle root.
        pkg.parent / "pyproject.toml",
    )


def resolve_version() -> str:
    """The running version, from pyproject.toml or the installed metadata.

    pyproject.toml next to the code wins over the installed metadata on
    purpose. `pip install -e .` (the documented dev setup) records the
    version at install time, so after a bump the metadata keeps reporting
    the old number until somebody reinstalls; the file is what is actually
    being run. A wheel install has no pyproject.toml beside it and reads the
    metadata, which the wheel build stamped from the same file.
    """
    for candidate in _pyproject_candidates():
        version = _version_from_pyproject(candidate)
        if version:
            return version
    try:
        return _metadata.version(DIST_NAME)
    except _metadata.PackageNotFoundError:
        return UNKNOWN_VERSION


VERSION = resolve_version()

# GitHub coordinates. Change REPO_OWNER (and REPO_NAME if the repo is renamed)
# to re-point every in-app link at once.
REPO_OWNER = "revoluzen-io"
REPO_NAME = "revoluzen-flow"

HOMEPAGE = "https://revoluzen.io"
DOCS_URL = "https://github.com/revoluzen-io/revoluzen-flow/tree/main/docs"


def repo_url() -> str:
    return f"https://github.com/{REPO_OWNER}/{REPO_NAME}"


def issues_url() -> str:
    return f"{repo_url()}/issues"


def new_issue_url() -> str:
    """Issue-template chooser (bug / connector-request / node-request, …)."""
    return f"{repo_url()}/issues/new/choose"


def releases_url() -> str:
    return f"{repo_url()}/releases"


def discussions_url() -> str:
    return f"{repo_url()}/discussions"


def releases_api_url() -> str:
    """GitHub REST endpoint for the latest published release."""
    return f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/latest"


__all__ = [
    "VERSION", "DIST_NAME", "UNKNOWN_VERSION", "resolve_version", "REPO_OWNER", "REPO_NAME", "HOMEPAGE", "DOCS_URL",
    "repo_url", "issues_url", "new_issue_url", "releases_url",
    "discussions_url", "releases_api_url",
]
