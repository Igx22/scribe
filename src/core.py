"""Shared foundation: paths, errors, console output, JSON files, run diagnostics and cache artifacts."""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import ssl
import sys
import tempfile
import threading
import uuid
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast

SOURCE_DIR = Path(__file__).resolve().parent
APP_DIR = SOURCE_DIR.parent
RESOURCE_DIR = SOURCE_DIR / "resources"
APP_DATA = APP_DIR / "data"

DEFAULT_TRANSCRIPTION_MODEL = "whisperx"
ONLINE_MODE = "gpt-transcribe-online"
COMBINED_MODE = "gpt-transcribe+whisperx"
ALL_MODE = "all"



class SourceSignature(TypedDict):
    """Full-content identity of a recording; the content cache is keyed by it."""
    size: int
    sha256: str


type SourceSnapshot = tuple[int, int, int, int, int]
"""Device, inode, size, mtime_ns and ctime_ns of a source file."""


class LegacySourceSignature(TypedDict):
    """Edge hash and stat of a source; only for matching pre-content-cache checkpoints."""
    size: int
    mtime_ns: int
    edge_sha256: str


class LegacyContext(TypedDict):
    """Where a pre-content-cache run kept the checkpoints of this source."""
    directory: Path
    signature: LegacySourceSignature
    output: Path


class CurrentProvenance(TypedDict):
    origin: Literal["current"]


class LegacyProvenance(TypedDict):
    origin: Literal["legacy-json"]
    file: str
    raw_payload: str
    historical_source_identity: str


type Provenance = CurrentProvenance | LegacyProvenance


class ArtifactRef(TypedDict):
    """How manifests, state files and finals point at a saved artifact."""
    file: str
    payload_sha256: str


class Artifact(TypedDict):
    """Envelope of `<stage>.<key>.json`; stages validate the payload themselves."""
    schema: int
    stage: str
    key: str
    settings: object
    payload_sha256: str
    payload: object
    provenance: Provenance


class ManifestEntry(TypedDict):
    stage: str
    key: str
    payload_sha256: str
    status: object


class Invocation(TypedDict):
    source_name: str
    time: str


class Manifest(TypedDict):
    """`manifest.json` of one source's content cache."""
    schema: int
    source: SourceSignature
    created: str
    updated: NotRequired[str]
    artifacts: dict[str, ManifestEntry]
    selected_finals: dict[str, ArtifactRef]
    selected_final: NotRequired[ArtifactRef]
    requests: NotRequired[dict[str, ArtifactRef]]
    filenames: NotRequired[list[str]]
    last_invocation: NotRequired[Invocation]


class TextModel(TypedDict):
    model: str
    effort: str


class TextUsage(TypedDict):
    """One Responses API call as recorded in the run diagnostics."""
    stage: str
    model: str
    effort: str | None
    response_id: str | None
    usage: object
    status: str | None
    service_tier: str | None
    web_search_calls: NotRequired[int]  # set when the request searched the web: each call has a fee
    billing: NotRequired[Literal["chatgpt-plan"]]  # set when a ChatGPT plan paid: the request has no price


class DiagnosticRun(TypedDict):
    id: str
    started: str
    status: str
    events: list[dict[str, object]]
    finished: NotRequired[str]
    transcription_model: NotRequired[str]
    text_model: NotRequired[TextModel]
    text_usage: NotRequired[list[TextUsage]]
    audio_usage: NotRequired[list[dict[str, object]]]


class DiagnosticsDocument(TypedDict):
    """The `.summary.err` sidecar: every run's events and API usage for one output."""
    version: int
    source: str
    runs: list[DiagnosticRun]


type PlatformId = Literal["macos-arm64", "linux-x86_64"]
"""A supported system and processor; WSL2 is linux-x86_64."""


class ModelFile(TypedDict):
    path: str
    size: int
    sha256: str
    url: str
    group: str
    platform: NotRequired[PlatformId]  # only this platform downloads the file
    hf_auth: NotRequired[bool]
    license: NotRequired[str]
    license_url: NotRequired[str]
    # A file packed in a downloaded archive names its member and the archive's own size and hash.
    archive_member: NotRequired[str]
    download_size: NotRequired[int]
    download_sha256: NotRequired[str]


class ArchiveMember(TypedDict):
    path: str
    size: NotRequired[int]
    sha256: NotRequired[str]
    executable: NotRequired[bool]
    symlink: NotRequired[str]
    archive_member: NotRequired[str]


class Archive(TypedDict):
    archive: str
    directory: str
    members: list[ArchiveMember]
    archive_root: NotRequired[str]
    executable: NotRequired[str]


class RecognizerModels(TypedDict):
    identity: dict[str, object]


class WhisperxModels(RecognizerModels):
    asr: str
    alignment: dict[str, str]
    nltk: Archive


class PlatformRuntime(TypedDict):
    """The native runtime of one platform other than macOS, and the identity values that name it."""
    runtime_version: str
    runtime_sha256: str
    runtime: Archive


class DiarizationModels(RecognizerModels):
    model: str
    runtime: NotRequired[Archive]
    # Read by model_manifest only, which replaces the macOS runtime with this platform's one.
    platforms: NotRequired[dict[PlatformId, PlatformRuntime]]


class ModelManifest(TypedDict):
    """`src/resources/models-manifest.json`: pinned model files and backend identities."""
    files: list[ModelFile]
    whisperx: WhisperxModels
    mlx: RecognizerModels
    diarization: DiarizationModels
    community_diarization: DiarizationModels


CURRENT_RUN: ContextVar[RunDiagnostics | None] = ContextVar("scribe_run", default=None)
CURRENT_LEGACY: ContextVar[LegacyContext | None] = ContextVar("scribe_legacy", default=None)
# Artifact file name -> payload SHA-256 for every artifact the current final depends on.
CURRENT_ARTIFACTS: ContextVar[dict[str, str] | None] = ContextVar("scribe_artifacts", default=None)
OUTPUT_LOCK = threading.RLock()
# Seconds between progress lines of a long step; quieter steps look hung, louder ones flood the log.
PROGRESS_INTERVAL = 15


class AppError(Exception):
    pass


class ContextBudgetError(AppError):
    pass


def say(message: object) -> None:
    with OUTPUT_LOCK:
        sys.stdout.write(str(message) + "\n")
        sys.stdout.flush()


def load_env(path: Path = APP_DIR / ".env") -> None:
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


def atomic_write(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.rstrip() + "\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def save_json(path: str | Path, value: object) -> None:
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2))


# Credentials that arrive while the process runs, such as the access tokens of a ChatGPT sign-in;
# redacted wherever the API key is.
SECRETS: set[str] = set()


def add_secret(value: str) -> None:
    if value:
        SECRETS.add(value)


def without_secrets(text: str, key: str = "") -> str:
    """A console message with the known key and SECRETS replaced: no pattern, so a file name stays as it is."""
    if key:
        text = text.replace(key, "[key redacted]")
    for secret in tuple(SECRETS):
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def redacted[T](value: T, key: str = "") -> T:
    text = json.dumps(value, ensure_ascii=False, default=str)
    # tuple() copies the set in one step, so a token added by another thread cannot break the loop.
    for secret in (key, os.getenv("OPENAI_API_KEY", ""), os.getenv("HF_TOKEN", ""), *tuple(SECRETS)):
        if secret:
            text = text.replace(json.dumps(secret)[1:-1], "[redacted]")
    text = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", text)
    # Same structure; only secret-bearing strings changed (non-JSON values became strings).
    return cast(T, json.loads(text))


class RunDiagnostics:
    """Output-scoped, atomic error history. Clean runs create no sidecar."""
    def __init__(self, source: Path, report: Path, key: str) -> None:
        self.path = report.with_suffix(".err")
        self.key = key
        self.stage = "output validation"
        self.details: dict[str, object] = {}
        self.partial = False
        self.document: DiagnosticsDocument = {"version": 1, "source": str(source.resolve()), "runs": []}
        if self.path.is_symlink():
            raise AppError(f"Error file is a symlink; refusing to replace it: {self.path}")
        if self.path.exists():
            saved = read_json(self.path)
            if (not isinstance(saved, dict) or saved.get("version") != 1
                    or saved.get("source") != self.document["source"] or not isinstance(saved.get("runs"), list)):
                raise AppError(f"Existing error file has unknown ownership; preserved: {self.path}")
            self.document = cast(DiagnosticsDocument, saved)
        self.run: DiagnosticRun = {"id": uuid.uuid4().hex, "started": datetime.now(timezone.utc).isoformat(),
                    "status": "running", "events": []}
        self.attached = False

    def write(self) -> None:
        if self.path.is_symlink():
            raise AppError(f"Error file is a symlink; preserved: {self.path}")
        if not self.attached:
            self.document["runs"].append(self.run)
            self.attached = True
        save_json(self.path, redacted(self.document, self.key))

    def event(self, stage: str, message: object, **details: object) -> None:
        self.run["events"].append({"time": datetime.now(timezone.utc).isoformat(),
                                   "stage": stage, "message": str(message), **details})
        self.write()

    def finish(self, status: str) -> None:
        self.run["status"] = status
        self.run["finished"] = datetime.now(timezone.utc).isoformat()
        if self.attached or self.path.exists():
            self.write()


def processing_stage(stage: str, **details: object) -> None:
    if (run := CURRENT_RUN.get()) is not None:
        run.stage = stage
        run.details = details


def diagnostic(stage: str, message: object, **details: object) -> None:
    if (run := CURRENT_RUN.get()) is not None:
        run.event(stage, message, **{**run.details, **details})


def portable_model_path(path: str | Path) -> str:
    """Keep the user's home directory out of saved model settings."""
    resolved = Path(path).expanduser().resolve()
    try:
        return "~/" + resolved.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return str(resolved)


def read_json(path: str | Path, default: object = None) -> object:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def digest_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def source_signature(path: Path) -> SourceSignature:
    before = source_snapshot(path)
    signature: SourceSignature = {"size": before[2], "sha256": digest_file(path)}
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


def source_snapshot(path: Path) -> SourceSnapshot:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def source_unchanged(path: Path, snapshot: SourceSnapshot, signature: SourceSignature) -> bool:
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


def json_identity(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def artifact_path(cache: Path, stage: str, settings: object) -> Path:
    return cache / f"{stage}.{json_identity(settings)}.json"


def load_artifact(path: str | Path, stage: str | None = None, settings: object = None) -> Artifact | None:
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
    if (artifacts := CURRENT_ARTIFACTS.get()) is not None:
        artifacts[Path(path).name] = saved["payload_sha256"]
    # The envelope is checked above; its payload is the stage's to validate.
    return cast(Artifact, saved)


def artifact_payload(cache: Path, stage: str, settings: object, force: bool = False) -> object:
    saved = None if force else load_artifact(artifact_path(cache, stage, settings), stage, settings)
    return saved["payload"] if saved else None


def save_artifact(cache: Path, stage: str, settings: object, payload: object, *,
                  provenance: Provenance | None = None) -> ArtifactRef:
    def native_scalar(value: object) -> object:
        # Backend payloads can contain NumPy scalars/arrays. Preserve their JSON
        # values without importing a backend just to read or render its cache.
        if callable(tolist := getattr(value, "tolist", None)):
            return tolist()
        if callable(item := getattr(value, "item", None)):
            return item()
        raise TypeError(f"Unsupported backend JSON value: {type(value).__name__}")
    payload = json.loads(json.dumps(payload, ensure_ascii=False, allow_nan=False, default=native_scalar))
    path = artifact_path(cache, stage, settings)
    saved: Artifact = {"schema": 1, "stage": stage, "key": json_identity(settings),
             "settings": settings, "payload_sha256": json_identity(payload), "payload": payload,
             "provenance": provenance or {"origin": "current"}}
    save_json(path, saved)
    if (artifacts := CURRENT_ARTIFACTS.get()) is not None:
        artifacts[path.name] = saved["payload_sha256"]
    manifest = read_json(cache / "manifest.json")
    if isinstance(manifest, dict):
        manifest.setdefault("artifacts", {})[path.name] = {
            "stage": stage, "key": saved["key"], "payload_sha256": saved["payload_sha256"],
            "status": payload.get("status", "complete") if isinstance(payload, dict) else "complete"}
        manifest["updated"] = datetime.now(timezone.utc).isoformat()
        save_json(cache / "manifest.json", manifest)
    return {"file": path.name, "payload_sha256": saved["payload_sha256"]}


def open_manifest(cache: Path, signature: SourceSignature, source: Path) -> Manifest:
    path = cache / "manifest.json"
    saved = read_json(path)
    if path.exists() and (not isinstance(saved, dict) or saved.get("schema") != 1
            or saved.get("source") != signature or not isinstance(saved.get("artifacts"), dict)
            or not isinstance(saved.get("selected_finals"), dict)
            or not isinstance(saved.get("requests", {}), dict)
            or not isinstance(saved.get("filenames", []), list)):
        raise AppError("Invalid content-cache manifest; preserve it for recovery before retrying.")
    now = datetime.now(timezone.utc).isoformat()
    manifest: Manifest
    if saved is None:
        manifest = {"schema": 1, "source": signature, "created": now, "artifacts": {}, "selected_finals": {}}
    else:
        manifest = cast(Manifest, saved)  # validated above
    manifest["updated"] = now
    filenames = manifest.setdefault("filenames", [])
    if source.name not in filenames:
        filenames.append(source.name)
    manifest["last_invocation"] = {"source_name": source.name, "time": now}
    save_json(path, manifest)
    return manifest


def valid_rows(rows: object, *, text: bool = False, speaker: bool = False) -> bool:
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


def legacy_source_signature(path: Path) -> LegacySourceSignature:
    """Only for checking old checkpoints; never call this a full content hash."""
    stat = path.stat()
    h = hashlib.sha256()
    with path.open("rb") as reader:
        h.update(reader.read(1024 * 1024))
        if stat.st_size > 1024 * 1024:
            reader.seek(max(0, stat.st_size - 1024 * 1024))
            h.update(reader.read())
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "edge_sha256": h.hexdigest()}


def legacy_provenance(path: Path) -> LegacyProvenance:
    return {"origin": "legacy-json", "file": str(path), "raw_payload": "unavailable",
            "historical_source_identity": "edge hash/stat only; not a historical full-file hash"}


def legacy_stage(cache: Path, filenames: Sequence[str], settings: Mapping[str, object], *,
                 words: bool = False) -> tuple[dict[str, object], LegacyProvenance] | tuple[None, None]:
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
            recognizer = expected.get("recognizer", {})
            if "recognizer" not in previous and isinstance(recognizer, dict) and recognizer.get("backend") == "mlx":
                previous["recognizer"] = recognizer
        if previous == expected:
            return cast(dict[str, object], saved), legacy_provenance(path)
    return None, None


def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def platform_id() -> PlatformId | None:
    """The supported platform this process runs on, or None. WSL2 is ordinary linux-x86_64."""
    system, machine = platform.system(), platform.machine()
    if system == "Darwin" and machine == "arm64":
        return "macos-arm64"
    if system == "Linux" and machine == "x86_64":
        return "linux-x86_64"
    return None


def require_platform() -> PlatformId:
    """The platform for local recognition and its models; an AppError on any other system."""
    current = platform_id()
    if current is None:
        raise AppError("Local recognition requires macOS 14+ on Apple Silicon (M1 or newer) or Linux x86_64.")
    return current


def model_manifest() -> ModelManifest:
    """The pinned models with the Nemotron runtime of this platform.

    The file describes the macOS runtime in `diarization`; another platform's entry under
    `diarization.platforms` replaces the runtime and the two runtime fields of the identity,
    in place, so the macOS identity and every checkpoint key built from it stay as they were.
    """
    manifest = read_json(RESOURCE_DIR / "models-manifest.json")
    if not manifest:
        raise AppError("src/resources/models-manifest.json is missing. Restore it from the repository.")
    resolved = cast(ModelManifest, manifest)  # a committed, reviewed resource
    diarization = resolved.get("diarization")
    if diarization is not None:  # test manifests omit diarization
        platforms = diarization.pop("platforms", {})
        current = platform_id()
        if current is not None and current in platforms:
            variant = platforms[current]
            diarization["identity"]["runtime_version"] = variant["runtime_version"]
            diarization["identity"]["runtime_sha256"] = variant["runtime_sha256"]
            diarization["runtime"] = variant["runtime"]
    return resolved


def clock(seconds: float) -> str:
    n = max(0, int(seconds))
    h, rem = divmod(n, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"
