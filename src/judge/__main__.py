"""Run with the project's Python and the src/judge directory as the entry point."""
from __future__ import annotations

from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from judge import cli
except ModuleNotFoundError as exc:
    if exc.name not in {"jinja2", "jsonschema"}:
        raise
    requirements = Path(__file__).with_name("requirements.txt")
    raise SystemExit(f"Install judge dependencies with: {sys.executable} -m pip install -r {requirements}") from None

raise SystemExit(cli.main())
