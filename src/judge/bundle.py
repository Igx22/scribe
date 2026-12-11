"""Keep one case in its cache directory: the master, its derived views and the masters it superseded."""
from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile

import core

from . import model, render

MASTER, CHECKPOINT, LOCK = "report.json", ".response.json", ".judge.lock"


def claim(cache: Path) -> None:
    """Research may start a new directory or resume its own; anything else in the way belongs to the user."""
    if not os.path.lexists(cache):
        return
    own = {CHECKPOINT, LOCK, ".DS_Store"}
    if cache.is_symlink() or not cache.is_dir() or not (
            (cache / MASTER).is_file() or {entry.name for entry in cache.iterdir()} <= own):
        raise ValueError(f"Choose a new cache directory: {cache}")


@contextmanager
def cache_lock(cache: Path) -> Generator[None]:
    cache.mkdir(parents=True, exist_ok=True)
    fd = os.open(cache / LOCK, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def has_master(cache: Path) -> bool:
    return not cache.is_symlink() and (cache / MASTER).is_file()


def load(cache: Path) -> model.Judgment:
    if not has_master(cache):
        raise ValueError(f"No judgment in {cache}. Run research first.")
    return model.Judgment(json.loads((cache / MASTER).read_bytes()), from_cache=True)


def serialized(judge: model.Judgment) -> str:
    return json.dumps(judge.report, ensure_ascii=False, indent=2) + "\n"


def fingerprint(judge: model.Judgment) -> str:
    return model.digest(serialized(judge))


def superseded_path(cache: Path, judge_runs: int, sha256: str) -> Path:
    # The digest keeps a branch started from a restored master apart from the one it abandons.
    return cache / "revisions" / f"{judge_runs:04d}-{sha256[:12]}.json"


def superseded(cache: Path, judge_runs: int, sha256: str) -> model.Judgment | None:
    """The master a revision replaced, or None when it is absent or no longer the recorded one."""
    path = superseded_path(cache, judge_runs, sha256)
    if path.is_symlink() or not path.is_file():
        return None
    judge = model.Judgment(json.loads(path.read_bytes()), from_cache=True)
    return judge if fingerprint(judge) == sha256 else None


def outputs(judge: model.Judgment) -> dict[Path, str]:
    sections = render.section_data(judge)
    files = {Path("sections", key + ".json"): json.dumps(value, ensure_ascii=False, indent=2) + "\n"
             for key, value in sections.items()}
    files[Path("report.html")] = render.render(judge, sections)
    return files


def same_case_html(target: Path, transcript_sha256: str) -> bool:
    if target.is_symlink() or not target.is_file():
        return False
    marker = '<meta name="judge-transcript" content="' + transcript_sha256 + '">'
    with target.open(encoding="utf-8") as stream:
        return marker in stream.read(1024)


def checked_outputs(judge: model.Judgment, cache: Path) -> dict[Path, str]:
    html = cache / "report.html"
    if os.path.lexists(html) and not same_case_html(html, judge.report["transcript"]["sha256"]):
        raise ValueError(f"Existing HTML belongs to another report: {html}")
    files = outputs(judge)
    for relative in files:
        target = cache / relative
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"Refusing to replace a symlink: {target}")
    return files


def refresh(judge: model.Judgment, cache: Path) -> None:
    for relative, text in checked_outputs(judge, cache).items():
        core.atomic_write(cache / relative, text)


def commit(judge: model.Judgment, cache: Path, parent: model.Judgment | None = None) -> None:
    """Everything is rendered before the master changes; the master is the commit point.

    An interruption after it leaves stale views that a repeat of the command or render rebuilds.
    """
    files = checked_outputs(judge, cache)
    if parent is not None:
        kept = superseded_path(cache, len(parent.report["runs"]), fingerprint(parent))
        if kept.parent.is_symlink() or kept.is_symlink():
            raise ValueError(f"Refusing to replace a symlink: {kept}")
        if not kept.exists():
            core.atomic_write(kept, serialized(parent))
    core.save_json(cache / MASTER, judge.report)
    for relative, text in files.items():
        core.atomic_write(cache / relative, text)
    (cache / CHECKPOINT).unlink(missing_ok=True)


def check_html_target(path: Path, transcript_sha256: str) -> None:
    """An export may replace only an earlier report on the same transcript."""
    if path.suffix.lower() != ".html":
        raise ValueError("The HTML output path must end in .html.")
    if os.path.lexists(path) and not same_case_html(path, transcript_sha256):
        raise ValueError(f"Choose a new HTML filename: {path}")


def export_html(judge: model.Judgment, path: str | Path) -> None:
    target = Path(path)
    check_html_target(target, judge.report["transcript"]["sha256"])
    text = render.render(judge, render.section_data(judge))
    if os.path.lexists(target):
        core.atomic_write(target, text)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # Link a completed private file atomically so concurrent exports cannot overwrite one another.
    with tempfile.TemporaryDirectory(prefix=".judge-", dir=target.parent) as tmp:
        staged = Path(tmp) / "report.html"
        core.atomic_write(staged, text)
        os.link(staged, target)
