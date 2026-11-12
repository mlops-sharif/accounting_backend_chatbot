"""Project root and the shared .env file."""

from __future__ import annotations

import os
from pathlib import Path


def find_root() -> Path:
    env = os.environ.get("AUDIT_PREP_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for candidate in (here.parent, *here.parents):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src" / "shared").is_dir():
            return candidate
    return Path.cwd().resolve()


def load_project_env(path: Path | None = None) -> None:
    """Load the project ``.env`` without overriding variables already set in the shell."""
    env_file = path or (find_root() / ".env")
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)
