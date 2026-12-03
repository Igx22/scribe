"""Publish a complete case directory or rebuild its derived views from report.json."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile

import core

from . import model, render


@contextmanager
def case_lock(directory):
    # Keeping the lock inode lets another process wait on the same destination across publication.
    directory.parent.mkdir(parents=True, exist_ok=True)
    path = directory.parent / f".{directory.name}.judge.lock"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def load(path):
    path = Path(path)
    canonical = path / "report.json" if path.is_dir() else path
    return canonical, model.Judgment(json.loads(canonical.read_bytes()))


def outputs(judge):
    sections = render.section_data(judge)
    files = {Path("sections", key + ".json"): json.dumps(value, ensure_ascii=False, indent=2) + "\n"
             for key, value in sections.items()}
    files[Path("report.html")] = render.render(judge, sections)
    return files


def publish(judge, directory):
    """All output is ready before a single rename makes a new case visible."""
    directory = Path(directory)
    directory.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(directory):
        raise ValueError(f"Output already exists: {directory}")
    with tempfile.TemporaryDirectory(prefix=".judge-", dir=directory.parent) as scratch:
        stage = Path(scratch) / "case"
        stage.mkdir(mode=0o700)
        core.save_json(stage / "report.json", judge.report)
        for relative, text in outputs(judge).items():
            core.atomic_write(stage / relative, text)
        if os.path.lexists(directory):
            raise ValueError(f"Output already exists: {directory}")
        stage.rename(directory)


def same_case_html(target, judge):
    if target.is_symlink() or not target.is_file():
        return False
    marker = '<meta name="judge-transcript" content="' + judge.report["transcript"]["sha256"] + '">'
    with target.open(encoding="utf-8") as stream:
        return marker in stream.read(1024)


def refresh(judge, directory):
    html = directory / "report.html"
    if os.path.lexists(html) and not same_case_html(html, judge):
        raise ValueError(f"Existing HTML belongs to another report: {html}")
    files = outputs(judge)
    for relative in files:
        target = directory / relative
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"Refusing to replace a symlink: {target}")
    for relative, text in files.items():
        core.atomic_write(directory / relative, text)


def export_html(judge, path):
    target = Path(path)
    if target.suffix.lower() != ".html":
        raise ValueError("The HTML output path must end in .html.")
    text = render.render(judge, render.section_data(judge))
    if os.path.lexists(target):
        if not same_case_html(target, judge):
            raise ValueError(f"Choose a new HTML filename: {target}")
        core.atomic_write(target, text)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # Link a completed private file atomically so concurrent exports cannot overwrite one another.
    with tempfile.TemporaryDirectory(prefix=".judge-", dir=target.parent) as tmp:
        staged = Path(tmp) / "report.html"
        core.atomic_write(staged, text)
        os.link(staged, target)
