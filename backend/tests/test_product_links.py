"""No screen, answer or document may point at a web page that does not exist.

The app opened revoluzen.io/flow for "Learn about Enterprise", which the
website does not have. The addresses below were each tested and do not open.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DEAD = re.compile(r"(?<!\w)revoluzen\.io/(?:flow|connectors)\b|docs\.revoluzen\.io")
PLACES = (
    "backend/revoluzen_flow", "frontend/src", "docs", "installer",
    "pyproject.toml", "README.md", "PRIVACY.md", ".github",
)
KINDS = {".py", ".ts", ".tsx", ".json", ".md", ".toml", ".yml", ".yaml", ".iss", ".sh", ".ps1", ""}


def _files():
    for place in PLACES:
        path = ROOT / place
        if path.is_file():
            yield path
        elif path.is_dir():
            for f in path.rglob("*"):
                if f.is_file() and f.suffix in KINDS and not {"node_modules", "__pycache__", "build", "dist"} & set(f.parts):
                    yield f


def test_no_address_that_does_not_open():
    found = [
        f"{f.relative_to(ROOT)}: {m.group(0)}"
        for f in _files()
        for m in DEAD.finditer(f.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert not found, "These pages do not exist:\n" + "\n".join(found)
