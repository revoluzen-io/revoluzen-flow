"""The app version comes from pyproject.toml, and nowhere else.

It used to be typed into five files that drifted apart (frontend/package.json
said 1.0.0 while the backend served 1.0.1). Now `revoluzen_flow.app_meta`
resolves it at import time: pyproject.toml beside the code (source checkout,
Docker image, PyInstaller bundle), else the installed package metadata (a
wheel), else a sentinel that never passes for a real release.

These tests pin that order and the public names other code relies on
(`app_meta.VERSION`, `revoluzen_flow.__version__`, `/api/app/info`), and run
scripts/check_version_sync.py against the repo.
"""
from __future__ import annotations

import importlib.util
import sys
import tomllib
from pathlib import Path

import pytest

import revoluzen_flow
from revoluzen_flow import app_meta

REPO = Path(__file__).resolve().parents[2]


def _pyproject_version() -> str:
    with open(REPO / "pyproject.toml", "rb") as fh:
        return tomllib.load(fh)["project"]["version"]


def _write_pyproject(path: Path, name: str, version: str) -> Path:
    path.write_text(f'[project]\nname = "{name}"\nversion = "{version}"\n', encoding="utf-8")
    return path


# ── the public names ──────────────────────────────────────────────────────


def test_version_matches_pyproject():
    assert app_meta.VERSION == _pyproject_version()


def test_dunder_version_is_app_meta_version():
    assert revoluzen_flow.__version__ == app_meta.VERSION


async def test_app_info_serves_the_version():
    from revoluzen_flow.api.app_meta import app_info

    assert (await app_info())["version"] == _pyproject_version()


# ── resolution order ──────────────────────────────────────────────────────


def test_version_prefers_pyproject_over_stale_metadata(tmp_path, monkeypatch):
    """An editable install keeps the version it was installed at."""
    pyproject = _write_pyproject(tmp_path / "pyproject.toml", app_meta.DIST_NAME, "2.3.4")
    monkeypatch.setattr(app_meta, "_pyproject_candidates", lambda: (pyproject,))
    monkeypatch.setattr(app_meta._metadata, "version", lambda name: "1.0.0")

    assert app_meta.resolve_version() == "2.3.4"


def test_version_falls_back_to_installed_metadata(tmp_path, monkeypatch):
    """A wheel install has no pyproject.toml beside the package."""
    seen = []

    def fake_version(name):
        seen.append(name)
        return "9.8.7"

    monkeypatch.setattr(app_meta, "_pyproject_candidates", lambda: (tmp_path / "missing.toml",))
    monkeypatch.setattr(app_meta._metadata, "version", fake_version)

    assert app_meta.resolve_version() == "9.8.7"
    assert seen == ["revoluzen-flow"]


def test_version_unknown_when_nothing_is_readable(tmp_path, monkeypatch):
    def not_installed(name):
        raise app_meta._metadata.PackageNotFoundError(name)

    monkeypatch.setattr(app_meta, "_pyproject_candidates", lambda: (tmp_path / "missing.toml",))
    monkeypatch.setattr(app_meta._metadata, "version", not_installed)

    assert app_meta.resolve_version() == app_meta.UNKNOWN_VERSION


def test_version_ignores_someone_elses_pyproject(tmp_path, monkeypatch):
    """site-packages may hold a stray pyproject.toml; it is not ours."""
    other = _write_pyproject(tmp_path / "pyproject.toml", "some-other-project", "7.7.7")
    monkeypatch.setattr(app_meta, "_pyproject_candidates", lambda: (other,))
    monkeypatch.setattr(app_meta._metadata, "version", lambda name: "1.2.3")

    assert app_meta.resolve_version() == "1.2.3"


@pytest.mark.parametrize("body", [
    "this is = = not toml",
    '[project]\nname = "revoluzen-flow"\n',            # no version
    '[project]\nname = "revoluzen-flow"\nversion = ""\n',
    '[project]\nname = "revoluzen-flow"\nversion = 3\n',
])
def test_version_skips_unusable_pyproject(tmp_path, body):
    path = tmp_path / "pyproject.toml"
    path.write_text(body, encoding="utf-8")
    assert app_meta._version_from_pyproject(path) is None


def test_version_candidates_cover_source_tree_and_frozen_bundle():
    pkg = Path(app_meta.__file__).resolve().parent
    candidates = app_meta._pyproject_candidates()
    assert pkg.parent.parent / "pyproject.toml" in candidates  # <root>/backend/revoluzen_flow
    assert pkg.parent / "pyproject.toml" in candidates         # <bundle>/revoluzen_flow


# ── the shipping paths that run from source must carry pyproject.toml ─────


def test_version_source_ships_in_docker_image():
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY pyproject.toml /app/pyproject.toml" in dockerfile


def test_version_source_ships_in_pyinstaller_bundle():
    spec = (REPO / "installer" / "windows" / "revoluzen-flow.spec").read_text(encoding="utf-8")
    assert 'datas += [(os.path.join(REPO, "pyproject.toml"), ".")]' in spec


# ── scripts/check_version_sync.py ─────────────────────────────────────────


def _load_sync_script():
    spec = importlib.util.spec_from_file_location(
        "check_version_sync", REPO / "scripts" / "check_version_sync.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # @dataclass looks its module up here
    spec.loader.exec_module(mod)
    return mod


def test_version_sync_script_passes_on_repo(capsys):
    assert _load_sync_script().main([]) == 0, capsys.readouterr().out


def test_version_sync_script_flags_and_fixes_a_stale_copy(tmp_path, monkeypatch):
    mod = _load_sync_script()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    (tmp_path / "frontend").mkdir()
    pkg = tmp_path / "frontend" / "package.json"
    pkg.write_bytes(b'{\r\n  "name": "x",\r\n  "version": "1.0.0",\r\n  "private": true\r\n}\r\n')
    monkeypatch.setattr(mod, "COPIES", (mod.Copy("frontend/package.json", mod.COPIES[0].pattern),))

    assert mod.check_copies("1.0.1", fix=False) == [
        "  frontend/package.json: 1.0.0 (want 1.0.1)"
    ]
    assert mod.check_copies("1.0.1", fix=True) == []
    # Only the version changed, and CRLF line endings survived.
    assert pkg.read_bytes() == b'{\r\n  "name": "x",\r\n  "version": "1.0.1",\r\n  "private": true\r\n}\r\n'


def test_version_sync_script_finds_a_reintroduced_literal(tmp_path, monkeypatch):
    mod = _load_sync_script()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    src = tmp_path / "backend" / "revoluzen_flow" / "api"
    src.mkdir(parents=True)
    (src / "mcp.py").write_text('_INFO = {"version": "4.5.6"}\n', encoding="utf-8")
    (src / "ok.py").write_text("# shipped in 4.5.6, see CHANGELOG\n", encoding="utf-8")
    monkeypatch.setattr(mod, "tracked_files", lambda: [
        "backend/revoluzen_flow/api/mcp.py", "backend/revoluzen_flow/api/ok.py",
    ])

    assert mod.sweep("4.5.6") == [
        '  backend/revoluzen_flow/api/mcp.py:1: _INFO = {"version": "4.5.6"}'
    ]


def test_version_sync_script_guards_the_derived_files(tmp_path, monkeypatch):
    mod = _load_sync_script()
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    target = tmp_path / "backend" / "revoluzen_flow"
    target.mkdir(parents=True)
    (target / "app_meta.py").write_text('VERSION = "1.0.1"\n', encoding="utf-8")
    monkeypatch.setattr(mod, "DERIVED", (mod.DERIVED[0],))

    out = mod.check_derived()
    assert len(out) == 1 and "app_meta.py:1" in out[0]
