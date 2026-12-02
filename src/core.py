"""Shared foundation: paths, errors, console output, JSON files, run diagnostics and cache artifacts."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import ssl
import sys
import tempfile
import threading
import uuid
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path

SOURCE_DIR = Path(__file__).resolve().parent
APP_DIR = SOURCE_DIR.parent
RESOURCE_DIR = SOURCE_DIR / "resources"
APP_DATA = APP_DIR / "data"

DEFAULT_TRANSCRIPTION_MODEL = "whisperx"
ONLINE_MODE = "gpt-transcribe-online"
COMBINED_MODE = "gpt-transcribe+whisperx"
ALL_MODE = "all"

CURRENT_RUN = ContextVar("scribe_run", default=None)
CURRENT_LEGACY = ContextVar("scribe_legacy", default=None)
CURRENT_ARTIFACTS = ContextVar("scribe_artifacts", default=None)
OUTPUT_LOCK = threading.RLock()
PROGRESS_LINE = False


class AppError(Exception):
    pass


class ContextBudgetError(AppError):
    pass


def console_line(message, refresh=False):
    global PROGRESS_LINE
    with OUTPUT_LOCK:
        tty = sys.stdout.isatty()
        if tty and (refresh or PROGRESS_LINE):
            sys.stdout.write("\r\033[2K")
        sys.stdout.write(str(message) + ("" if tty and refresh else "\n"))
        sys.stdout.flush()
        PROGRESS_LINE = tty and refresh


def say(message):
    console_line(message)


def load_env(path=APP_DIR / ".env"):
    """Read values, never execute .env as a shell script. Environment wins."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, sep, value = line.partition("=")
        if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name.strip()):
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            os.environ.setdefault(name.strip(), value)


def atomic_write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.rstrip() + "\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def save_json(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2))


def redacted(value, key=""):
    text = json.dumps(value, ensure_ascii=False, default=str)
    for secret in (key, os.getenv("OPENAI_API_KEY", ""), os.getenv("HF_TOKEN", "")):
        if secret:
            text = text.replace(json.dumps(secret)[1:-1], "[redacted]")
    text = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", text)
    return json.loads(text)


class RunDiagnostics:
    """Output-scoped, atomic error history. Clean runs create no sidecar."""
    def __init__(self, source, report, key):
        self.path = report.with_suffix(".err")
        self.key = key
        self.stage = "output validation"
        self.details = {}
        self.partial = False
        self.document = {"version": 1, "source": str(source.resolve()), "runs": []}
        if self.path.is_symlink():
            raise AppError(f"Error file is a symlink; refusing to replace it: {self.path}")
        if self.path.exists():
            saved = read_json(self.path)
            if (not isinstance(saved, dict) or saved.get("version") != 1
                    or saved.get("source") != self.document["source"] or not isinstance(saved.get("runs"), list)):
                raise AppError(f"Existing error file has unknown ownership; preserved: {self.path}")
            self.document = saved
        self.run = {"id": uuid.uuid4().hex, "started": datetime.now(timezone.utc).isoformat(),
                    "status": "running", "events": []}
        self.attached = False

    def write(self):
        if self.path.is_symlink():
            raise AppError(f"Error file is a symlink; preserved: {self.path}")
        if not self.attached:
            self.document["runs"].append(self.run)
            self.attached = True
        save_json(self.path, redacted(self.document, self.key))

    def event(self, stage, message, **details):
        self.run["events"].append({"time": datetime.now(timezone.utc).isoformat(),
                                   "stage": stage, "message": str(message), **details})
        self.write()

    def finish(self, status):
        self.run["status"] = status
        self.run["finished"] = datetime.now(timezone.utc).isoformat()
        if self.attached or self.path.exists():
            self.write()


def processing_stage(stage, **details):
    if CURRENT_RUN.get() is not None:
        CURRENT_RUN.get().stage = stage
        CURRENT_RUN.get().details = details


def diagnostic(stage, message, **details):
    if CURRENT_RUN.get() is not None:
        CURRENT_RUN.get().event(stage, message, **{**CURRENT_RUN.get().details, **details})


def portable_model_path(path):
    """Keep the user's home directory out of saved model settings."""
    resolved = Path(path).expanduser().resolve()
    try:
        return "~/" + resolved.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return str(resolved)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def digest_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def source_signature(path):
    before = source_snapshot(path)
    signature = {"size": before[2], "sha256": digest_file(path)}
    after = source_snapshot(path)
    if after != before:
        # File identity/size must stay fixed. Timestamp drift may be metadata only;
        # confirm the same bytes with a stable second read before trusting them.
        if after[:3] != before[:3]:
            raise AppError("Source changed while hashing; retry with a stable recording.")
        confirmed = digest_file(path)
        if source_snapshot(path) != after or confirmed != signature["sha256"]:
            raise AppError("Source changed while hashing; retry with a stable recording.")
    return signature


def source_snapshot(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def source_unchanged(path, snapshot, signature):
    """Accept metadata drift only after revalidating the original full content."""
    try:
        current = source_snapshot(path)
        if current == snapshot:
            return True
        if current[:3] != snapshot[:3]:
            return False
        verified = source_signature(path)
        return verified == signature and source_snapshot(path)[:3] == snapshot[:3]
    except (AppError, OSError):
        return False


def json_identity(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def artifact_path(cache, stage, settings):
    return cache / f"{stage}.{json_identity(settings)}.json"


def load_artifact(path, stage=None, settings=None):
    """Validate the envelope before a stage performs its own payload validation."""
    saved = read_json(path)
    if not isinstance(saved, dict) or saved.get("schema") != 1:
        return None
    try:
        if (saved.get("key") != json_identity(saved["settings"])
                or saved.get("payload_sha256") != json_identity(saved["payload"])
                or Path(path).name != f"{saved['stage']}.{saved['key']}.json"
                or stage is not None and saved["stage"] != stage
                or settings is not None and saved["settings"] != settings):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    if CURRENT_ARTIFACTS.get() is not None:
        CURRENT_ARTIFACTS.get()[Path(path).name] = saved["payload_sha256"]
    return saved


def artifact_payload(cache, stage, settings, force=False):
    saved = None if force else load_artifact(artifact_path(cache, stage, settings), stage, settings)
    return saved["payload"] if saved else None


def save_artifact(cache, stage, settings, payload, *, provenance=None):
    def native_scalar(value):
        # Backend payloads can contain NumPy scalars/arrays. Preserve their JSON
        # values without importing a backend just to read or render its cache.
        if hasattr(value, "tolist"):
            return value.tolist()
        if hasattr(value, "item"):
            return value.item()
        raise TypeError(f"Unsupported backend JSON value: {type(value).__name__}")
    payload = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False, default=native_scalar))
    path = artifact_path(cache, stage, settings)
    saved = {"schema": 1, "stage": stage, "key": json_identity(settings),
             "settings": settings, "payload_sha256": json_identity(payload), "payload": payload,
             "provenance": provenance or {"origin": "current"}}
    save_json(path, saved)
    if CURRENT_ARTIFACTS.get() is not None:
        CURRENT_ARTIFACTS.get()[path.name] = saved["payload_sha256"]
    manifest = read_json(cache / "manifest.json")
    if isinstance(manifest, dict):
        manifest.setdefault("artifacts", {})[path.name] = {
            "stage": stage, "key": saved["key"], "payload_sha256": saved["payload_sha256"],
            "status": payload.get("status", "complete") if isinstance(payload, dict) else "complete"}
        manifest["updated"] = datetime.now(timezone.utc).isoformat()
        save_json(cache / "manifest.json", manifest)
    return {"file": path.name, "payload_sha256": saved["payload_sha256"]}


def open_manifest(cache, signature, source):
    path = cache / "manifest.json"
    manifest = read_json(path)
    if path.exists() and (not isinstance(manifest, dict) or manifest.get("schema") != 1
            or manifest.get("source") != signature or not isinstance(manifest.get("artifacts"), dict)
            or not isinstance(manifest.get("selected_finals"), dict)
            or not isinstance(manifest.get("requests", {}), dict)
            or not isinstance(manifest.get("filenames", []), list)):
        raise AppError("Invalid content-cache manifest; preserve it for recovery before retrying.")
    now = datetime.now(timezone.utc).isoformat()
    if manifest is None:
        manifest = {"schema": 1, "source": signature, "created": now, "artifacts": {}, "selected_finals": {}}
    manifest["updated"] = now
    manifest.setdefault("filenames", [])
    if source.name not in manifest["filenames"]:
        manifest["filenames"].append(source.name)
    manifest["last_invocation"] = {"source_name": source.name, "time": now}
    save_json(path, manifest)
    return manifest


def valid_rows(rows, *, text=False, speaker=False):
    if not isinstance(rows, list):
        return False
    for row in rows:
        if (not isinstance(row, dict) or any(type(row.get(k)) not in (int, float)
                or not math.isfinite(row[k]) for k in ("start", "end"))
                or not 0 <= row["start"] <= row["end"]
                or text and not isinstance(row.get("text"), str)
                or speaker and "speaker" not in row
                or speaker and row.get("speaker") is not None and
                    (type(row["speaker"]) is not int or row["speaker"] < 1)):
            return False
    return True


def legacy_source_signature(path):
    """Only for checking old checkpoints; never call this a full content hash."""
    stat = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as reader:
        h.update(reader.read(1024 * 1024))
        if stat.st_size > 1024 * 1024:
            reader.seek(max(0, stat.st_size - 1024 * 1024))
            h.update(reader.read())
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "edge_sha256": h.hexdigest()}


def legacy_provenance(path):
    return {"origin": "legacy-json", "file": str(path), "raw_payload": "unavailable",
            "historical_source_identity": "edge hash/stat only; not a historical full-file hash"}


def legacy_stage(cache, filenames, settings, *, words=False):
    context = CURRENT_LEGACY.get()
    directory = context["directory"] if context else cache
    for filename in filenames:
        path = directory / filename
        saved = read_json(path)
        if not isinstance(saved, dict) or not isinstance(saved.get("settings"), dict):
            continue
        previous, expected = dict(saved["settings"]), dict(settings)
        if context and previous.get("source") == context["signature"]:
            previous["source"] = expected.get("source")
        if words:
            previous = {k: v for k, v in previous.items() if k not in ("speakers", "diarization", "additional_recognizers")}
            if "recognizer" not in previous and expected.get("recognizer", {}).get("backend") == "mlx":
                previous["recognizer"] = expected["recognizer"]
        if previous == expected:
            return saved, legacy_provenance(path)
    return None, None


def ssl_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def model_manifest():
    manifest = read_json(RESOURCE_DIR / "models-manifest.json")
    if not manifest:
        raise AppError("src/resources/models-manifest.json is missing. Restore it from the repository.")
    return manifest


def clock(seconds):
    n = max(0, int(seconds))
    h, rem = divmod(n, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"
