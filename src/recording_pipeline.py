"""Per-recording processing: outputs, final transcripts, reports and resume."""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import platform
import tempfile
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, Protocol, TypedDict, cast, overload

import billing
import core
import launcher
import media_input
import model_setup
import openai_api
import recognition
import reconciliation
import recording_monitor
import report_html
import report_usage
import stage_progress
import summarization
import telegram_video
import youtube_comments

if TYPE_CHECKING:
    # The judge is optional at runtime: load_judge imports it on demand. All three imports here
    # let ty see the submodules that `judge.cli` loads.
    import judge.bundle
    import judge.cli
    import judge.model
    import scribe

    class JudgeCli(Protocol):
        """What the pipeline calls in `judge.cli`."""
        @property
        def MODEL_ENV(self) -> str: ...
        @property
        def Options(self) -> type[judge.cli.Options]: ...
        def parse_model_spec(self, value: str) -> tuple[str, str]: ...
        def default_model_spec(self) -> str: ...
        def current_algorithm(self) -> judge.model.TextSnapshot: ...
        def parser(self) -> argparse.ArgumentParser: ...
        def execute(self, args: judge.cli.Options, transcript: judge.model.TextSnapshot | None = None) -> Path | None: ...

    class JudgeBundle(Protocol):
        """What the pipeline calls in `judge.bundle`."""
        def same_case_html(self, target: Path, transcript_sha256: str) -> bool: ...

    class JudgeModel(Protocol):
        """What the pipeline calls in `judge.model`."""
        def snapshot(self, name: str, text: str) -> judge.model.TextSnapshot: ...

    class JudgePackage(Protocol):
        """The `judge` package as load_judge returns it; ty checks the package against these members."""
        @property
        def cli(self) -> JudgeCli: ...
        @property
        def bundle(self) -> JudgeBundle: ...
        @property
        def model(self) -> JudgeModel: ...


CACHE_VERSION = "1.0.0"


class SourceReport(TypedDict):
    """The frozen text of one Source view: a recognizer's text or the voice intervals before reconciliation."""
    id: Literal["gpt", "whisperx", "mlx", "diarization"]
    label: str
    description: str
    text: str


class ChunkTurn(TypedDict):
    """A GPT-Transcribe chunk as a turn of a GPT-only final transcript: chunk times and no voice."""
    start: float
    end: float
    speaker: None
    text: str
    speaker_name: NotRequired[str]  # the turn shape reconciliation returns


type FinalTurn = recognition.AnyTurn | ChunkTurn
"""A turn of a final transcript: a local recognizer's turn, or a GPT-Transcribe chunk in API-only mode."""


class FinalSources(TypedDict):
    """The source payloads a final transcript was built from, frozen inside it."""
    local: recognition.LocalRecognition | None
    gpt_chunks: list[recognition.GptChunk] | None
    mlx_local: recognition.LocalRecognition | None  # the MLX comparison source of all mode


class FinalTranscript(TypedDict):
    """Payload of a `reconciliation.final-transcript` artifact: the Final transcript of a recording.

    `reconcile_final` builds it; `persist_final` adds `dependencies`, `speaker_names` and the rendered `text`
    before saving, so a saved final has them. Its turns are GPT-Transcribe chunks when `api_only`, otherwise
    local turns.
    """
    source_name: str
    turns: Sequence[FinalTurn]
    supplements: list[reconciliation.Supplement]
    duration: float
    provenance: str
    api_only: bool
    recognizer: recognition.Recognizer
    diarizer: str
    status: Literal["complete", "partial", "fallback", "offline"]
    pipeline_complete: bool
    source_mode: str
    sources: FinalSources
    source_reports: list[SourceReport]
    gpt_error: NotRequired[str]
    reconciled_by: NotRequired[str]  # the reconciliation model
    reconciliation_issues: NotRequired[list[reconciliation.ReconciliationIssue]]
    fusion_error: NotRequired[str]
    dependencies: NotRequired[dict[str, str]]  # artifact file name -> payload SHA-256
    speaker_names: NotRequired[dict[str, str]]  # voice letter -> supported name
    text: NotRequired[str]
    legacy_provenance: NotRequired[core.LegacyProvenance]  # a final migrated from legacy JSON


class ReconciliationSelection(TypedDict):
    """How a run requests text reconciliation: model, effort, a hash of the prompts, version and planning policy."""
    model: str
    effort: str
    prompt: str
    version: int
    planning: NotRequired[reconciliation.ReconciliationPolicy]  # absent in a selection migrated from legacy JSON


class RequestSelection(TypedDict):
    """What a run selects beyond the recognition settings: the transcription mode and, online, reconciliation."""
    transcription_model: str
    fusion: NotRequired[ReconciliationSelection]  # absent offline


class FinalRequest(TypedDict):
    """What selects a final transcript variant; the manifest's `requests` map its JSON identity to the final."""
    settings: recognition.RecognitionSettings
    selection: RequestSelection


class FinalSettings(TypedDict):
    """Cache key settings of a `reconciliation.final-transcript` artifact."""
    request: FinalRequest
    sources: str  # JSON identity of the final's frozen sources
    dependencies: dict[str, str]
    renderer: int


class FinalArtifact(TypedDict):
    """A `reconciliation.final-transcript` artifact that `final_reference` accepted."""
    schema: int
    stage: str
    key: str
    settings: FinalSettings
    payload_sha256: str
    payload: FinalTranscript
    provenance: core.Provenance


class MaterializationSettings(TypedDict):
    """Cache key settings of a `materialization.final-transcript` artifact: the rendered log of a final."""
    final: core.ArtifactRef
    renderer: int
    source_name: str


class GptTranscribeSettings(TypedDict):
    """Settings of GPT-Transcribe recognition; the cache key of each chunk checkpoint extends them."""
    source: core.SourceSignature
    language: str
    vocabulary: str
    model: str
    request_version: int


class ReconciliationOptions(TypedDict):
    """Keyword options of the reconciliation call in `reconcile_final`."""
    issues: list[reconciliation.ReconciliationIssue]
    single_source: NotRequired[bool]
    additional_turns: NotRequired[Sequence[reconciliation.SourceTurn]]


class SummaryRecord(TypedDict):
    """`summary` of an output state: how the Final report on disk was made, and from which transcript."""
    model: str
    effort: str
    tabs: list[int]
    transcript: str  # SHA-256 of the final transcript text
    html_template: str  # SHA-256 of the report template


class JudgmentRecord(TypedDict):
    """`judge` of an output state: the transcript and judge model the judge report on disk belongs to."""
    transcript: str  # SHA-256 of the final transcript text
    model: str
    effort: str
    case: str  # the case directory under the content cache's `judge/`


class OutputState(TypedDict):
    """`outputs/<id>/state.json` in a content cache: the final an output's exports show, and how they were made.

    `summary` and `judge` stay only while the report on disk belongs to the current transcript.
    """
    settings: recognition.RecognitionSettings
    selection: RequestSelection
    final: core.ArtifactRef
    transcript_sha256: str | None  # of the log export; None if --summary-only kept a log no state recorded
    pipeline_complete: bool
    source_mode: str
    gpt_error: NotRequired[str]
    fusion_error: NotRequired[str]
    reconciliation_issues: NotRequired[list[reconciliation.ReconciliationIssue]]
    summary: NotRequired[SummaryRecord]
    judge: NotRequired[JudgmentRecord]


class SourceReportSnapshot(TypedDict):
    """`source_reports` of a legacy output state: the Source views frozen with the log they belong to."""
    version: int
    source: core.LegacySourceSignature
    transcript_sha256: str
    reports: list[SourceReport]


class PreviousOutputState(TypedDict, total=False):
    """An output state as a run reads it back: an `OutputState`, a legacy run's state, or `{}`.

    Any key may be missing. A legacy state, moved to the recording's content signature, adds
    `legacy_provenance` and may keep `source_reports`; `publish_judgment` can save it back as it is.
    """
    settings: recognition.RecognitionSettings
    selection: RequestSelection
    final: core.ArtifactRef
    transcript_sha256: str | None
    pipeline_complete: bool
    source_mode: str
    gpt_error: str
    fusion_error: str
    reconciliation_issues: list[reconciliation.ReconciliationIssue]
    summary: SummaryRecord
    judge: JudgmentRecord
    legacy_provenance: core.LegacyProvenance
    source_reports: SourceReportSnapshot


def output_state_path(cache: Path, log_path: Path) -> Path:
    identity = hashlib.sha256(str(log_path.resolve()).encode()).hexdigest()[:20]
    return cache / "outputs" / identity / "state.json"


def output_paths(source: Path, output_dir: Path | None = None) -> tuple[Path, Path]:
    directory = output_dir if output_dir is not None else Path.cwd() / "data"
    return directory / (source.stem + ".log.md"), directory / (source.stem + ".summary.html")


def summary_paths(source: Path, output_dir: Path | None) -> list[Path]:
    """Recognize legacy Markdown results for skipping, protection, and backups."""
    report = output_paths(source, output_dir)[1]
    return [report.with_suffix(".md"), report]


def archive_summaries(paths: Iterable[Path], state_path: Path) -> None:
    for path in paths:
        if path.is_file():
            core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.summary{path.suffix}",
                         path.read_text(encoding="utf-8"))
            path.unlink()


def judge_report_path(source: Path, output_dir: Path | None = None) -> Path:
    return output_paths(source, output_dir)[1].with_name(source.stem + ".judge.html")


def load_judge() -> JudgePackage:
    """Import the judge on demand: only a --judge run needs its two packages."""
    try:
        import judge.cli
    except ModuleNotFoundError as exc:
        if exc.name not in {"jinja2", "jsonschema"}:
            raise
        raise core.AppError("The debate judge needs its own dependencies. Run ./scribe.sh, which installs "
                            "src/judge/requirements.txt on the first --judge run.") from None
    return judge


def judge_model(args: scribe.Options) -> tuple[str, str]:
    """The --judge-model selection, else the judge's own default; a bad setting fails before any processing."""
    if args.judge_model is not None:
        return args.judge_model
    judge = load_judge()
    try:
        return judge.cli.parse_model_spec(judge.cli.default_model_spec())
    except argparse.ArgumentTypeError as exc:
        raise core.AppError(f"{judge.cli.MODEL_ENV}: {exc}") from None


def publish_judgment(source: Path, final: FinalTranscript, transcript: str, transcript_hash: str, cache: Path,
                     state: OutputState | PreviousOutputState, state_path: Path, args: scribe.Options) -> None:
    """Research the debate once per transcript and judge model, then write the standalone report."""
    if final["api_only"]:
        raise core.AppError("The debate judge needs speaker-labelled turns; this transcript has none.")
    judge = load_judge()
    model, effort = judge_model(args)
    path = judge_report_path(source, args.output_dir)
    if path.is_symlink():
        raise core.AppError("The judge report is a symlink; refusing to replace it.")
    if path.exists() and not judge.bundle.same_case_html(path, transcript_hash):
        if not args.force and not state.get("judge"):
            raise core.AppError(f"{path.name} exists and is not this recording's judge report. "
                                "Use --force to replace it; a backup is kept.")
        core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.judge.html", path.read_text(encoding="utf-8"))
        path.unlink()
    # Everything that selects a research request is in the key, so each variant keeps its own judgment.
    identity = core.json_identity({"transcript": transcript_hash, "model": model, "effort": effort,
                                   "algorithm": judge.cli.current_algorithm()["sha256"]})[:16]
    case = cache / "judge" / identity
    log_name = output_paths(source, args.output_dir)[0].name
    core.processing_stage("debate judge", model=model, effort=effort)
    core.say(f"  Judging the debate with {model}:{effort}. Case: {case}")
    request = judge.cli.parser().parse_args(["research", "--log", log_name, "--cache", str(case), "--html", str(path),
                                             "--judge-model", f"{model}:{effort}"], namespace=judge.cli.Options())
    try:
        judge.cli.execute(request, judge.model.snapshot(log_name, transcript))
    except (ValueError, KeyError) as exc:
        raise core.AppError(f"Debate judge: {exc}") from None
    state["judge"] = {"transcript": transcript_hash, "model": model, "effort": effort, "case": identity}
    core.save_json(state_path, state)
    core.say(f"  Saved: {path}")


def check_platform_mode(mode: str) -> None:
    """MLX runs only on Apple Silicon: refuse its modes elsewhere before any model download."""
    if mode in ("mlx", core.ALL_MODE) and core.platform_id() != "macos-arm64":
        raise core.AppError(f"--transcription-model {mode} needs MLX, which runs only on macOS with Apple Silicon. "
                            f"Available here: whisperx, {core.ONLINE_MODE}, {core.COMBINED_MODE}.")


def configure_mode(args: scribe.Options) -> None:
    """Offline has priority over every API-related option; MLX modes exist only on Apple Silicon.

    --summary-only runs no recognizer, so it may name a mode this platform cannot run.
    """
    if not args.summary_only:
        check_platform_mode(args.transcription_model)
    if args.offline:
        if args.summary_only:
            raise core.AppError("--summary-only cannot be combined with --offline: offline mode creates no summary.")
        args.transcription_model = "mlx" if args.transcription_model == "mlx" else "whisperx"
        args.summarize_model = None
    if args.transcribe_only:
        args.summarize_model = None


def completed_pair(source: Path, args: scribe.Options) -> bool:
    if args.force or args.summary_only:
        return False
    log, _ = output_paths(source, args.output_dir)
    pair = log.is_file() and any(path.is_file() for path in summary_paths(source, args.output_dir))
    return pair and (not args.judge or judge_report_path(source, args.output_dir).is_file())


def gpt_transcript_text(source: Path, chunks: Sequence[reconciliation.SourceAChunk]) -> str:
    """API-only logs have chunk timing but no invented speaker assignments."""
    lines = ["DETAILED TRANSCRIPT", f"Source file: {source.name}",
             f"Duration: {core.clock(max((chunk['end'] for chunk in chunks), default=0))}",
             "Sources: GPT-Transcribe only", "",
             "Speaker labels and word-level timing are unavailable in this mode.",
             "Time ranges below identify audio chunks, not individual utterances.", ""]
    for chunk in chunks:
        lines.extend([f"[{core.clock(chunk['start'])}–{core.clock(math.ceil(chunk['end']))}]",
                      chunk["text"].strip(), ""])
    return "\n".join(lines).rstrip() + "\n"


def recognition_source_reports(source: Path, *, local: recognition.LocalRecognition | None = None,
                               gpt_chunks: Sequence[reconciliation.SourceAChunk] | None = None,
                               recognizer: recognition.Recognizer = "whisperx", diarizer: str = "nemotron",
                               mlx_local: recognition.LocalRecognition | None = None) -> list[SourceReport]:
    """Freeze actual upstream results before reconciliation changes the final log."""
    reports: list[SourceReport] = []
    if gpt_chunks is not None:
        reports.append({"id": "gpt", "label": "GPT-Transcribe",
            "description": "Original API text", "text": gpt_transcript_text(source, gpt_chunks)})
    if local is not None:
        label = "MLX Turbo" if recognizer == "mlx" else "WhisperX Turbo"
        voice_label = "Community-1" if diarizer == "community-1" else "Nemotron 3"
        reports.append({"id": recognizer, "label": label, "description": "Before reconciliation",
            "text": recognition.transcript_text(source, local["duration"], local["turns"],
                provenance=f"{label} + {voice_label} voice/time anchors; before reconciliation")})
        voices = local["voices"]
        count = len({v["speaker"] for v in voices})
        lines = ["SPEAKER DIARIZATION", f"Source file: {source.name}",
                 f"Model: {voice_label}", f"Duration: {local['duration']:.3f} seconds",
                 f"Detected voices: {count}", f"Speech intervals: {len(voices)}", "",
                 "Automatic voice labels, not participant identities.",
                 "Intervals may overlap; silence is not assigned to a voice.",
                 "Times below are seconds from the start of the recording.", ""]
        lines.extend(f"[{v['start']:.3f}–{v['end']:.3f}] {recognition.speaker_label(v['speaker'])}" for v in voices)
        reports.append({"id": "diarization", "label": voice_label,
            "description": "Voice intervals", "text": "\n".join(lines) + "\n"})
    if mlx_local is not None:
        # The all-mode recognizers share the exact same voice intervals.
        mlx_report = recognition_source_reports(source, local=mlx_local, recognizer="mlx", diarizer=diarizer)[0]
        reports.insert(len(reports) - 1, mlx_report)
    return reports


def saved_source_reports(state: PreviousOutputState, transcript: str) -> list[SourceReport]:
    """Only show snapshots belonging to this output's unchanged final log."""
    snapshot = state.get("source_reports", {})
    if (not isinstance(snapshot, dict) or snapshot.get("version") != 1
            or snapshot.get("source") != state.get("settings", {}).get("source")
            or snapshot.get("transcript_sha256") != hashlib.sha256(transcript.encode()).hexdigest()):
        return []
    reports = snapshot.get("reports")
    if not isinstance(reports, list):
        return []
    seen = set()
    for report in reports:
        if (not isinstance(report, dict) or report.get("id") not in ("gpt", "whisperx", "mlx", "diarization")
                or report["id"] in seen
                or not all(isinstance(report.get(key), str) for key in ("label", "description", "text"))):
            return []
        seen.add(report["id"])
    return cast(list[SourceReport], reports)  # validated above


def process_file(source: Path, args: scribe.Options, auth: openai_api.Auth | None, *,
                 prepare_models: bool = False) -> None:
    """Process one recording; `auth` pays for its text requests, None when nothing can."""
    configure_mode(args)
    if completed_pair(source, args):
        core.say(f"  Skipping {source.name}: the log and a summary (.md or .html) already exist.")
        return
    import fcntl
    log_path, _ = output_paths(source, args.output_dir)
    lock_id = hashlib.sha256(str(log_path.resolve()).encode()).hexdigest()[:20]
    lock_dir = args.cache_dir / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / (lock_id + ".lock")).open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.AppError("Another application instance is already processing this output file.") from None
        if completed_pair(source, args):
            core.say(f"  Skipping {source.name}: both output files already exist.")
            return
        diagnostics = core.RunDiagnostics(source, output_paths(source, args.output_dir)[1], openai_api.redaction_key(auth))
        diagnostics.run["transcription_model"] = args.transcription_model
        model, effort = args.summarize_model or (reconciliation.DEFAULT_MODEL, reconciliation.DEFAULT_EFFORT)
        diagnostics.run["text_model"] = {"model": model, "effort": effort}
        token = core.CURRENT_RUN.set(diagnostics)
        timing_token = stage_progress.CURRENT_TIMING.set(stage_progress.TimingHistory(args.cache_dir / "timings.json"))
        try:
            core.processing_stage("output validation")
            result = _process_file(source, args, None if args.offline else auth, prepare_models=prepare_models)
        except BaseException as exc:
            diagnostics.event(diagnostics.stage, str(exc) or type(exc).__name__, **diagnostics.details)
            diagnostics.finish("interrupted" if isinstance(exc, KeyboardInterrupt) else "failed")
            # A run that failed after paid requests still says what they cost.
            if spent := report_usage.console_line(diagnostics.run):
                core.say("  " + spent)
            raise
        else:
            diagnostics.finish("partial" if diagnostics.partial else "complete")
            if spent := report_usage.console_line(diagnostics.run) or ("" if args.offline else "API usage: no new requests."):
                core.say("  " + spent)
            return result
        finally:
            stage_progress.CURRENT_TIMING.reset(timing_token)
            core.CURRENT_RUN.reset(token)


def recognition_settings(source: Path, args: scribe.Options,
                         signature: core.SourceSignature | None = None) -> recognition.RecognitionSettings:
    settings: recognition.RecognitionSettings = {"version": CACHE_VERSION, "source": signature or core.source_signature(source),
                "language": args.language, "vocabulary": args.vocabulary,
                "models": core.portable_model_path(args.models_dir)}
    if args.transcription_model != core.ONLINE_MODE:
        settings["diarization"] = recognition.diarization_spec(args.diarization_model)["identity"]
        settings["recognizer"] = core.model_manifest()["mlx" if args.transcription_model == "mlx" else "whisperx"]["identity"]
        if args.transcription_model == core.ALL_MODE:
            settings["additional_recognizers"] = {"mlx": core.model_manifest()["mlx"]["identity"]}
    return settings


@overload
def final_reference(cache: Path, reference: object, *, required: Literal[True]) -> FinalArtifact: ...
@overload
def final_reference(cache: Path, reference: object, *, required: bool = False) -> FinalArtifact | None: ...
def final_reference(cache: Path, reference: object, *, required: bool = False) -> FinalArtifact | None:
    saved = None
    if isinstance(reference, dict) and set(reference) == {"file", "payload_sha256"}:
        name = reference["file"]
        if isinstance(name, str) and Path(name).name == name:
            saved = core.load_artifact(cache / name, "reconciliation.final-transcript")
            if saved:
                try:
                    # A final's own settings, else the except below rejects it; core.open_manifest validated the manifest.
                    valid = (saved["payload_sha256"] == reference["payload_sha256"]
                             and cast(FinalSettings, saved["settings"])["request"]["settings"]["source"]
                             == cast(core.Manifest, core.read_json(cache / "manifest.json"))["source"]
                             and valid_final(saved["payload"]))
                except (KeyError, TypeError, ValueError):
                    valid = False
                if not valid:
                    saved = None
    if required and saved is None:
        raise core.AppError("Missing, ambiguous or invalid internal final JSON. An exported .log.md is not a cache input; "
                       "run ordinary processing to build a validated internal transcript.")
    return cast("FinalArtifact | None", saved)  # validated above


def valid_final(value: object) -> bool:
    valid = (isinstance(value, dict) and value.get("status") in ("complete", "partial", "fallback", "offline")
            and core.valid_rows(value.get("turns"), text=True, speaker=True)
            and core.valid_rows(value.get("supplements"), text=True)
            and type(value.get("duration")) in (int, float) and math.isfinite(value["duration"])
            and value["duration"] >= 0 and isinstance(value.get("provenance"), str)
            and isinstance(value.get("sources"), dict) and isinstance(value.get("source_reports"), list)
            and type(value.get("pipeline_complete")) is bool and type(value.get("api_only")) is bool
            and value.get("recognizer") in ("whisperx", "mlx")
            and value.get("diarizer") in ("nemotron", "community-1")
            and isinstance(value.get("source_name"), str) and isinstance(value.get("source_mode"), str))
    if not valid:
        return False
    value = cast(FinalTranscript, value)  # checked above; its turns' names and its sources are checked below
    for turn in value["turns"]:
        if "speaker_name" in turn and (not isinstance(turn["speaker_name"], str) or not turn["speaker_name"].strip()):
            return False
    sources = value["sources"]
    for key in ("local", "mlx_local"):
        local = sources.get(key)
        if local is not None and (not isinstance(local, dict)
                or not core.valid_rows(local.get("turns"), text=True, speaker=True)
                or not core.valid_rows(local.get("voices"), speaker=True)
                or not core.valid_rows(local.get("words"), text=True)
                or type(local.get("duration")) not in (int, float) or not math.isfinite(local["duration"])):
            return False
    if sources.get("gpt_chunks") is not None and not core.valid_rows(sources["gpt_chunks"], text=True):
        return False
    try:
        return (value.get("text") == render_final(Path(value["source_name"]), value)
                and value["source_reports"] == final_sources(Path(value["source_name"]), value))
    except (KeyError, TypeError, ValueError):
        return False


def render_final(source: Path, final: FinalTranscript) -> str:
    if final["api_only"]:
        text = gpt_transcript_text(source, final["turns"])
        if final.get("reconciled_by"):
            text = text.replace("Sources: GPT-Transcribe only\n",
                "Sources: GPT-Transcribe only; reconciled by " + final["reconciled_by"] + "\n", 1)
    else:
        # Only an API-only final has GPT-Transcribe chunks as turns.
        text = recognition.transcript_text(source, final["duration"], cast("Sequence[recognition.AnyTurn]", final["turns"]),
                               provenance=final["provenance"], supplements=final["supplements"])
    if final.get("reconciliation_issues"):
        text += "\nRECONCILIATION INCOMPLETE — source text retained in unresolved parts:\n"
        text += "\n".join(f"Part {i['part']}: {core.clock(i['start'])}–{core.clock(i['end'])}" for i in final["reconciliation_issues"]) + "\n"
    elif final["status"] == "fallback":
        text += "\nRECONCILIATION INCOMPLETE — source text retained for the entire recording.\n"
    return text


def materialize_final(cache: Path, reference: core.ArtifactRef, final: FinalTranscript, source: Path) -> str:
    settings: MaterializationSettings = {"final": reference, "renderer": 1, "source_name": source.name}
    text = render_final(source, final)
    payload = core.artifact_payload(cache, "materialization.final-transcript", settings)
    if not isinstance(payload, dict) or payload.get("text") != text or payload.get("final") != reference:
        core.save_artifact(cache, "materialization.final-transcript", settings,
                      {"final": reference, "text": text, "source_name": source.name, "status": final["status"]})
    return text


def select_final(cache: Path, reference: core.ArtifactRef, log_path: Path, request: FinalRequest | None = None) -> None:
    manifest = cast(core.Manifest, core.read_json(cache / "manifest.json"))  # core.open_manifest validated it in this run
    identity = output_state_path(cache, log_path).parent.name
    manifest["selected_final"] = reference
    manifest["selected_finals"][identity] = reference
    if request is not None:
        manifest.setdefault("requests", {})[core.json_identity(request)] = reference
    core.save_json(cache / "manifest.json", manifest)


def final_sources(source: Path, final: FinalTranscript) -> list[SourceReport]:
    # Frozen JSON payloads, not mutable shared stage slots or exported text.
    sources = final["sources"]
    return recognition_source_reports(source, local=sources.get("local"), gpt_chunks=sources.get("gpt_chunks"),
        recognizer=final["recognizer"], diarizer=final["diarizer"], mlx_local=sources.get("mlx_local"))


def persist_final(cache: Path, request: FinalRequest, final: FinalTranscript) -> core.ArtifactRef:
    dependencies = {name: identity for name, identity in (core.CURRENT_ARTIFACTS.get() or {}).items()
                    if name.startswith(("recognition.", "alignment.", "diarization.", "reconciliation.part-"))}
    if final["sources"].get("gpt_chunks") is None:
        dependencies = {name: identity for name, identity in dependencies.items()
                        if not name.startswith("recognition.gpt-transcribe.")}
    # Only selected source payloads determine the final variant; unrelated cached
    # configurations are inventory, never dependencies of this result.
    settings: FinalSettings = {"request": request, "sources": core.json_identity(final["sources"]), "dependencies": dependencies, "renderer": 1}
    final["dependencies"] = dependencies
    final["speaker_names"] = {recognition.speaker_label(speaker): t["speaker_name"] for t in final["turns"]
                              if (speaker := t.get("speaker")) and t.get("speaker_name")}
    if final.get("source_name"):
        final["text"] = render_final(Path(final["source_name"]), final)
    return core.save_artifact(cache, "reconciliation.final-transcript", settings, final,
                         provenance=final.get("legacy_provenance"))


def migrate_legacy_final(source: Path, args: scribe.Options, cache: Path, state: PreviousOutputState,
                         request: FinalRequest) -> core.ArtifactRef:
    """Rebuild only from verifiable JSON. Exported Markdown is never imported."""
    context = core.CURRENT_LEGACY.get()
    if not state.get("legacy_provenance") or not context:
        raise core.AppError("Legacy JSON cannot reconstruct a final transcript: matching output state is missing. "
                       "An exported .log.md cannot supply this prerequisite.")
    old_args = cast("scribe.Options", argparse.Namespace(**vars(args)))  # a copy of the options, changed below
    selection = cast(RequestSelection, state.get("selection", {}))  # an empty selection fails the mode check below
    mode = selection.get("transcription_model")
    if mode not in (core.ONLINE_MODE, core.COMBINED_MODE, core.ALL_MODE, "whisperx", "mlx"):
        raise core.AppError("Legacy JSON has no compatible final selection; ordinary processing is required.")
    old_args.transcription_model = mode
    old_args.force = False
    old_args.offline = "fusion" not in selection
    settings = state["settings"]
    voice_identity = settings.get("diarization")
    if mode != core.ONLINE_MODE:
        choices = [backend for backend in ("nemotron", "community-1")
                   if recognition.diarization_spec(backend)["identity"] == voice_identity]
        if len(choices) != 1:
            raise core.AppError("Legacy JSON diarization identity cannot reconstruct the final transcript.")
        old_args.diarization_model = choices[0]
    local = mlx_local = gpt_chunks = None
    if mode in (core.ONLINE_MODE, core.COMBINED_MODE, core.ALL_MODE):
        gpt_settings: GptTranscribeSettings = {"source": settings["source"], "language": settings["language"],
                        "vocabulary": settings["vocabulary"], "model": "gpt-transcribe", "request_version": 1}
        old, _ = core.legacy_stage(cache, ["gpt-stage.json"], gpt_settings)
        if old and core.valid_rows(old.get("chunks"), text=True):
            # Rows checked above; recognition.transcribe_gpt reuses legacy chunks on the same check.
            gpt_chunks = cast("list[recognition.GptChunk]", old["chunks"])
        if mode == core.ONLINE_MODE and not gpt_chunks:
            raise core.AppError("Legacy JSON is missing cloud recognition chunks; cannot reconstruct final JSON.")
    if mode != core.ONLINE_MODE:
        def restore(configuration: recognition.RecognitionSettings) -> recognition.LocalRecognition:
            backend, _, voices, words, _, _, voices_ready, words_ready = recognition.local_checkpoints(cache, configuration, old_args)
            if not voices_ready or not words_ready:
                raise core.AppError("Legacy JSON is missing compatible words/voice checkpoints; cannot reconstruct final JSON.")
            duration = words.get("duration")
            if type(duration) not in (int, float):
                turns = recognition.assign_speakers(words["words"], voices["intervals"])
                for name in (f"recognition-{backend}.json", "recognition.json"):
                    old = core.read_json(context["directory"] / name)
                    if (isinstance(old, dict) and old.get("words") == words["words"]
                            and old.get("voices") == voices["intervals"] and old.get("turns") == turns):
                        duration = old.get("duration")
                        break
            # The isinstance check only narrows the type: type() already admits exactly int and float, never bool.
            if (type(duration) not in (int, float) or not isinstance(duration, (int, float))
                    or not math.isfinite(duration) or duration < 0):
                raise core.AppError("Legacy JSON is missing audio duration; cannot reconstruct final JSON without processing.")
            return {"duration": duration, "words": words["words"], "voices": voices["intervals"],
                    "turns": recognition.assign_speakers(words["words"], voices["intervals"])}
        local = restore(settings)
        if mode == core.ALL_MODE:
            mlx_settings = cast(recognition.RecognitionSettings,  # the plan's other keys
                                {k: v for k, v in settings.items() if k != "additional_recognizers"})
            mlx_settings["recognizer"] = settings["additional_recognizers"]["mlx"]
            mlx_local = restore(mlx_settings)
    final = reconcile_final(source, old_args, None, cache, selection, local, gpt_chunks, mlx_local,
                            state.get("gpt_error"), cache_only=True)
    if (final_sources(source, final) != state.get("source_reports", {}).get("reports")
            or hashlib.sha256(render_final(source, final).encode()).hexdigest() != state.get("transcript_sha256")):
        raise core.AppError("Legacy JSON does not reproduce the frozen final transcript; exported logs are not migration inputs.")
    final["legacy_provenance"] = state["legacy_provenance"]
    migrated_request: FinalRequest = {"settings": settings, "selection": selection}
    reference = persist_final(cache, migrated_request, final)
    select_final(cache, reference, output_paths(source, args.output_dir)[0], migrated_request)
    return reference


def _process_file(source: Path, args: scribe.Options, auth: openai_api.Auth | None, *,
                  prepare_models: bool = False) -> None:
    if args.monitor_dir is not None and recording_monitor.monitor_snapshot(source) != args.monitor_expected_snapshot:
        raise core.AppError("Source changed after the monitor readiness check; waiting for a new stable version.")
    snapshot = core.source_snapshot(source)
    signature = core.source_signature(source)
    cache = args.cache_dir / signature["sha256"]
    import fcntl
    lock_dir = args.cache_dir / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / ("source-" + signature["sha256"] + ".lock")).open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise core.AppError("Another application instance is already processing this recording content; retry later.") from None
        if not core.source_unchanged(source, snapshot, signature):
            raise core.AppError("Source changed before cache access; retry with a stable recording.")
        cache.mkdir(parents=True, exist_ok=True)
        core.open_manifest(cache, signature, source)
        old = args.cache_dir / hashlib.sha256(str(source).encode()).hexdigest()[:16]
        context: core.LegacyContext | None = {"directory": old, "signature": core.legacy_source_signature(source),
                   "output": output_state_path(old, output_paths(source, args.output_dir)[0]).parent} if old.is_dir() else None
        token = core.CURRENT_LEGACY.set(context)
        artifacts_token = core.CURRENT_ARTIFACTS.set({})
        try:
            return _process_cached(source, args, auth, cache, signature, snapshot, prepare_models)
        finally:
            core.CURRENT_ARTIFACTS.reset(artifacts_token)
            core.CURRENT_LEGACY.reset(token)


def _process_cached(source: Path, args: scribe.Options, auth: openai_api.Auth | None, cache: Path,
                    signature: core.SourceSignature,
                    snapshot: core.SourceSnapshot, prepare_models: bool) -> None:
    log_path, summary_path = output_paths(source, args.output_dir)
    all_summaries = summary_paths(source, args.output_dir)
    judge_path = judge_report_path(source, args.output_dir)
    if any(path.is_symlink() for path in (log_path, *all_summaries)):
        raise core.AppError("Output file is a symlink; refusing to replace it.")
    settings = recognition_settings(source, args, signature)
    selection: RequestSelection = {"transcription_model": args.transcription_model}
    fusion_model, fusion_effort = reconciliation.reconciliation_model(args)
    if not args.offline:
        selection["fusion"] = {"model": fusion_model, "effort": fusion_effort,
            "prompt": hashlib.sha256((reconciliation.FUSION_PROMPT + reconciliation.SINGLE_SOURCE_PROMPT + reconciliation.FULL_CONTEXT_PROMPT).encode()).hexdigest(),
            "version": 4, "planning": reconciliation.reconciliation_policy(fusion_model)}
    request: FinalRequest = {"settings": settings, "selection": selection}
    state_path = output_state_path(cache, log_path)
    state = core.read_json(state_path, {})
    if not isinstance(state, dict):
        state = {}
    state: PreviousOutputState = cast(PreviousOutputState, state)  # a JSON object; its keys are read with fallbacks
    context = core.CURRENT_LEGACY.get()
    if not state and context:
        legacy_path = output_state_path(context["directory"], log_path)
        legacy = core.read_json(legacy_path, {})
        if not legacy and log_path.resolve() == source.with_suffix(".log.md").resolve():
            legacy_path = context["directory"] / "state.json"
            legacy = core.read_json(legacy_path, {})
        if isinstance(legacy, dict) and legacy.get("settings", {}).get("source") == context["signature"]:
            state = {**legacy, "settings": {**legacy["settings"], "source": signature},
                     "legacy_provenance": core.legacy_provenance(legacy_path)}
    if (args.transcription_model == core.ONLINE_MODE and isinstance(state.get("settings"), dict)
            and state.get("selection", {}).get("transcription_model") in (core.ONLINE_MODE, "gpt-transcribe")):
        # The saved settings without the legacy speaker count.
        state["settings"] = cast(recognition.RecognitionSettings, {k: v for k, v in state["settings"].items() if k != "speakers"})
    owned = (isinstance(state.get("settings"), dict) and state["settings"].get("source") == signature
             and (args.summary_only or state["settings"] == settings))
    manifest = cast(core.Manifest, core.read_json(cache / "manifest.json"))  # core.open_manifest validated it in _process_file
    identity = state_path.parent.name
    if (args.judge and not args.force and not args.summary_only
            and log_path.is_file() and any(path.is_file() for path in all_summaries)):
        # A completed pair stays as it is: the judge reads the transcript selected for this output.
        reference = manifest["selected_finals"].get(identity, manifest.get("selected_final"))
        final = final_reference(cache, reference, required=True)["payload"]
        transcript = materialize_final(cache, cast(core.ArtifactRef, reference), final, source)  # final_reference accepted it
        publish_judgment(source, final, transcript, hashlib.sha256(transcript.encode()).hexdigest(),
                         cache, state, state_path, args)
        core.say("  The existing log and summary are unchanged. Add the Judge link to the summary with --summary-only.")
        return
    if args.summary_only:
        reference = manifest["selected_finals"].get(identity, manifest.get("selected_final"))
        if reference is None and context:
            reference = migrate_legacy_final(source, args, cache, state, request)
        saved = final_reference(cache, reference, required=True)
        reference = cast(core.ArtifactRef, reference)  # final_reference accepted it
        final = saved["payload"]
        if summary_path.exists() and not owned and not args.force:
            raise core.AppError("Output report has unknown ownership; use --force to replace it from internal JSON.")
    else:
        if (log_path.exists() or any(path.exists() for path in all_summaries)) and not args.force:
            if not owned:
                raise core.AppError("Output files already exist, but the source/settings changed or ownership state is missing. "
                               "Use --force to replace them from the recording.")
            if log_path.exists() and (not state.get("transcript_sha256")
                    or core.digest_file(log_path) != state["transcript_sha256"]):
                raise core.AppError("The log was edited after generation; it is an export, not a pipeline input. "
                               "Use --summary-only to preserve it, or --force to replace it.")
        reference = manifest.get("requests", {}).get(core.json_identity(request))
        saved = None if args.force else final_reference(cache, reference)
        if saved and saved["settings"].get("request") != request:
            saved = None
        if saved and saved["payload"]["pipeline_complete"]:
            final = saved["payload"]
            core.say("  Reusing the internal final transcript JSON.")
        else:
            final = compute_final(source, args, auth, cache, settings, selection, snapshot, prepare_models)
            reference = persist_final(cache, request, final)
        reference = cast(core.ArtifactRef, reference)  # final_reference accepted it, or persist_final returned it
        select_final(cache, reference, log_path, request)
    transcript = materialize_final(cache, reference, final, source)
    if not core.source_unchanged(source, snapshot, signature):
        raise core.AppError("Source changed during processing; cached results retained, exports are not published as current.")
    transcript_hash = hashlib.sha256(transcript.encode()).hexdigest()
    old_summary = state.get("summary")
    old_judge = state.get("judge")
    old_export_hash = state.get("transcript_sha256")
    # The only reads of the user log are ownership hashing and explicit backups.
    # Never substitute those bytes for the internal transcript.
    if not args.summary_only or not log_path.exists():
        if log_path.exists() and (args.force or core.digest_file(log_path) != transcript_hash):
            core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.log.md", log_path.read_text(encoding="utf-8"))
        if not log_path.exists() or core.digest_file(log_path) != transcript_hash:
            core.atomic_write(log_path, transcript)
        old_export_hash = transcript_hash
        core.say(f"  Saved: {log_path}")
    source_reports = final_sources(source, final)
    # With --summary-only, `saved` is the final that final_reference(required=True) returned above.
    state: OutputState = {"settings": settings if not args.summary_only else cast(FinalArtifact, saved)["settings"]["request"]["settings"],
             "selection": selection if not args.summary_only else cast(FinalArtifact, saved)["settings"]["request"]["selection"],
             "final": reference, "transcript_sha256": old_export_hash,
             "pipeline_complete": final["pipeline_complete"], "source_mode": final["source_mode"]}
    for field in ("gpt_error", "fusion_error", "reconciliation_issues"):
        if final.get(field):
            state[field] = final[field]  # ty: ignore[invalid-assignment]  # the same key has the same type in both
    if old_summary:
        state["summary"] = old_summary
    if not args.summary_only and any(path.is_file() for path in all_summaries) and (
            args.force or (old_summary or {}).get("transcript") != transcript_hash):
        archive_summaries(all_summaries, state_path)
        state.pop("summary", None)
    if old_judge:
        state["judge"] = old_judge
        # A report on a replaced transcript would sit beside the new log as if it judged it.
        if (not args.summary_only and old_judge.get("transcript") != transcript_hash
                and judge_path.is_file() and not judge_path.is_symlink()):
            core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.judge.html", judge_path.read_text(encoding="utf-8"))
            judge_path.unlink()
            del state["judge"]
    core.save_json(state_path, state)
    select_final(cache, reference, log_path)
    if (run := core.CURRENT_RUN.get()) is not None and not final["pipeline_complete"]:
        run.partial = True
    youtube = getattr(args, "youtube_metadata", None)
    discussion = youtube_comments.youtube_comments_snapshot(cache, youtube["id"], args) if youtube is not None else None
    if args.summarize_model is None:
        if args.judge:
            publish_judgment(source, final, transcript, transcript_hash, cache, state, state_path, args)
        return
    top_comments = youtube_comments.youtube_comments_snapshot(cache, youtube["id"], args, top=True) if youtube is not None else None
    model, effort = args.summarize_model
    summaries, summary_models = summarization.recording_summaries(transcript, transcript_hash, reference, cache, args, auth)
    comment_digests: dict[int, list[youtube_comments.CommentTheme]] = {}
    unranked_comment_levels: set[int] = set()
    best_comments: list[youtube_comments.SmartestComment] | None = None
    comment_filter: youtube_comments.CommentFilterCounts | None = None
    filter_models, comment_models = set(), set()
    if discussion and discussion["comments"] and summaries:
        # Only a YouTube video has a discussion.
        video = cast(media_input.YouTubeMetadata, youtube)
        language = youtube_comments.discussion_language(final)
        try:
            selected, comment_filter = youtube_comments.filter_youtube_comments(
                cache, discussion, video.get("title") or "", auth, args.force, models=filter_models)
        except (core.AppError, OSError) as exc:
            core.say("  YouTube comment filter unavailable; keeping the original discussion for the digests.")
            core.diagnostic("YouTube comment filter", exc, fallback="keep original")
            selected = discussion
            filter_models.clear()
            comment_filter = {"kept": len(discussion["comments"]), "unfiltered": len(discussion["comments"])}
        try:
            comment_digests = youtube_comments.youtube_comment_digests(
                cache, selected, language, summaries, auth, youtube_comments.COMMENT_SUMMARY_MODEL, youtube_comments.COMMENT_SUMMARY_EFFORT,
                args.force, models=comment_models, unranked_levels=unranked_comment_levels)
        except (core.AppError, OSError) as exc:
            core.say("  Comment summaries unavailable.")
            core.diagnostic("YouTube comment summaries", exc)
        try:
            video_context = (video.get("title") or "") + "\n\n" + summaries[min(summaries)]
            best_models = set()
            best_comments = youtube_comments.youtube_best_comments(cache, selected, video_context, language, auth,
                                                 youtube_comments.COMMENT_SUMMARY_MODEL, youtube_comments.COMMENT_SUMMARY_EFFORT, args.force,
                                                 models=best_models)
            comment_models.update(best_models)
        except (core.AppError, OSError) as exc:
            core.say("  Smartest comments unavailable.")
            core.diagnostic("YouTube Smartest comments", exc)
    extracted: report_html.ReportHeaderInput = {}
    if youtube is None:
        core.processing_stage("report header", model=report_html.REPORT_HEADER_MODEL, effort=report_html.REPORT_HEADER_EFFORT)
        extracted = report_html.extract_report_metadata(transcript, auth, report_html.REPORT_HEADER_MODEL, report_html.REPORT_HEADER_EFFORT,
                                            cache, args.force)
    judge_failure: core.AppError | OSError | None = None
    if args.judge:
        # After the paid summary stages, so an interrupted judgment costs none of them; its failure
        # must not cancel the summary either.
        try:
            publish_judgment(source, final, transcript, transcript_hash, cache, state, state_path, args)
        except (core.AppError, OSError) as exc:
            judge_failure = exc
            core.say(f"  WARNING: {exc} Publishing the summary without the judge report.")
        core.processing_stage("report rendering")
    judged = (state.get("judge") or {}).get("transcript") == transcript_hash and judge_path.is_file()
    run = core.CURRENT_RUN.get()
    content = report_html.summary_html(source, summaries, report_html.report_header(source, transcript, extracted, youtube=youtube),
                           transcript=transcript, tabs=args.report_tabs, source_reports=source_reports,
                           summary_models=summary_models, youtube=youtube, discussion=discussion,
                           top_comments=top_comments, comment_digests=comment_digests, best_comments=best_comments,
                           comment_filter=comment_filter, comment_filter_models=filter_models,
                           comment_summary_models=comment_models, unranked_comment_levels=unranked_comment_levels,
                           run_usage=run.run if run is not None else None,
                           judge_report=judge_path.name if judged else None)
    if not core.source_unchanged(source, snapshot, signature):
        raise core.AppError("Source changed during processing; cached results retained, exports are not published as current.")
    if summary_path.exists():
        core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.summary.html", summary_path.read_text(encoding="utf-8"))
    if args.summary_only and old_summary and old_summary.get("transcript") != transcript_hash:
        archive_summaries([path for path in all_summaries if path != summary_path], state_path)
    core.processing_stage("report publication")
    core.atomic_write(summary_path, content)
    state["summary"] = {"model": model, "effort": effort, "tabs": summarization.summary_levels(args.report_tabs), "transcript": transcript_hash,
                        "html_template": core.digest_file(core.RESOURCE_DIR / "summary.html")}
    core.save_json(state_path, state)
    core.say(f"  Saved: {summary_path}")
    if judge_failure is not None:
        raise core.AppError(f"{judge_failure} The log and summary are saved. Repeat the command to retry only the judge, "
                            "or run ./judge.sh on the log for more options.")


def model_preparation_key(args: scribe.Options) -> tuple[str, str, str, bool, bool]:
    return (args.transcription_model, args.diarization_model, str(args.models_dir), args.offline, args.verify_models)


def compute_final(source: Path, args: scribe.Options, auth: openai_api.Auth | None, cache: Path,
                  settings: recognition.RecognitionSettings,
                  selection: RequestSelection, snapshot: core.SourceSnapshot, prepare_models: bool) -> FinalTranscript:
    needs_models = False
    if args.transcription_model != core.ONLINE_MODE:
        plans = [settings]
        if args.transcription_model == core.ALL_MODE:
            plans.append(cast(recognition.RecognitionSettings,  # the plan's other keys
                              {**{k: v for k, v in settings.items() if k != "additional_recognizers"},
                               "recognizer": settings["additional_recognizers"]["mlx"]}))
        needs_models = any(not all(recognition.local_checkpoints(cache, plan, args)[-2:]) for plan in plans)
    if prepare_models and needs_models:
        core.processing_stage("model preparation")
        model_setup.ensure_models(args.models_dir, args.offline, args.verify_models,
                      transcription_model=args.transcription_model, diarization_model=args.diarization_model)
        args._prepared_models = model_preparation_key(args)
    if args.transcription_model == core.ALL_MODE:
        core.say("  Comparing GPT-Transcribe, WhisperX and MLX independently with one shared diarization.")
    gpt_chunks, gpt_error, local, mlx_local = None, None, None, None
    with tempfile.TemporaryDirectory(prefix="scribe-audio-", dir=cache.parent) as tmp:
        wav_path = Path(tmp) / "audio.wav"
        core.say("  Extracting audio (first audio track)...")
        core.processing_stage("audio extraction")
        recognition.extract_audio(source, wav_path)
        if not core.source_unchanged(source, snapshot, settings["source"]):
            raise core.AppError("Source changed during audio extraction; no recognition request was started.")
        recognition.forecast_local(wav_path, cache, settings, args)
        if args.transcription_model in (core.ONLINE_MODE, core.COMBINED_MODE, core.ALL_MODE):
            gpt_settings: GptTranscribeSettings = {"source": settings["source"], "language": args.language,
                            "vocabulary": args.vocabulary, "model": "gpt-transcribe", "request_version": 1}
            # GPT-Transcribe takes audio only with an API key, whichever billing source pays for text;
            # with the choice "none" nothing pays, so no audio is sent even if .env still holds a key.
            key = "" if billing.choice() == "none" else billing.api_key()
            try:
                core.processing_stage("cloud recognition")
                gpt_chunks = recognition.transcribe_gpt(wav_path, cache, gpt_settings, key, args.language, args.vocabulary, args.force)
                if not gpt_chunks or not core.valid_rows(gpt_chunks, text=True) or not any(c["text"].strip() for c in gpt_chunks):
                    gpt_chunks = None
                    raise core.AppError("GPT-Transcribe returned no usable text.")
            except (core.AppError, OSError, ValueError) as exc:
                error: Exception = exc
                if isinstance(exc, recognition.MissingKey) and billing.choice() == "none":
                    # .env may hold a key: name the saved choice, not a missing key, as what kept the audio here.
                    error = core.AppError("SCRIBE_BILLING is none, so no audio is sent to GPT-Transcribe. "
                                          "Choose how to pay in ./scribe.sh --setup.")
                if args.transcription_model == core.ONLINE_MODE:
                    raise error from None
                gpt_error = core.redacted(str(error), key)
                core.diagnostic("cloud recognition", gpt_error)
                core.say("  WARNING: " + gpt_error + " Using local text for final reconciliation.")
        if args.transcription_model != core.ONLINE_MODE:
            local = recognition.local_recognition(wav_path, cache, settings, args)
            if args.transcription_model == core.ALL_MODE:
                mlx_settings = cast(recognition.RecognitionSettings,  # the plan's other keys
                                    {k: v for k, v in settings.items() if k != "additional_recognizers"})
                mlx_settings["recognizer"] = settings["additional_recognizers"]["mlx"]
                mlx_local = recognition.local_recognition(wav_path, cache, mlx_settings, args, voice_intervals=local["voices"])
    return reconcile_final(source, args, auth, cache, selection, local, gpt_chunks, mlx_local, gpt_error)


def reconcile_final(source: Path, args: scribe.Options, auth: openai_api.Auth | None, cache: Path,
                    selection: RequestSelection,
                    local: recognition.LocalRecognition | None, gpt_chunks: list[recognition.GptChunk] | None,
                    mlx_local: recognition.LocalRecognition | None = None, gpt_error: str | None = None, *,
                    cache_only: bool = False) -> FinalTranscript:
    # Without local recognition the caller passes GPT-Transcribe chunks; they are the anchors.
    anchors: Sequence[FinalTurn] = local["turns"] if local is not None else [
        {"start": c["start"], "end": c["end"], "speaker": None, "text": c["text"]}
        for c in cast("list[recognition.GptChunk]", gpt_chunks)]
    recognizer = "mlx" if args.transcription_model == "mlx" else "whisperx"
    label = "MLX" if recognizer == "mlx" else "WhisperX"
    single_source = local is None or gpt_chunks is None
    provenance = f"{label} large-v3-turbo + {args.diarization_model} voice/time anchors"
    if mlx_local is not None:
        provenance += "; MLX comparison source included"
    final: FinalTranscript = {"source_name": source.name, "turns": anchors, "supplements": [], "duration": local["duration"] if local else max(c["end"] for c in cast("list[recognition.GptChunk]", gpt_chunks)),
             "provenance": provenance, "api_only": local is None, "recognizer": recognizer, "diarizer": args.diarization_model,
             "status": "offline" if args.offline else "fallback", "pipeline_complete": args.offline,
             "source_mode": args.transcription_model if args.offline else "unreconciled-fallback",
             "sources": {"local": local, "gpt_chunks": gpt_chunks, "mlx_local": mlx_local}, "source_reports": []}
    final["source_reports"] = final_sources(source, final)
    if gpt_error:
        final["gpt_error"] = gpt_error
    if args.offline:
        return final
    model, effort = selection["fusion"]["model"], selection["fusion"]["effort"]
    issues: list[reconciliation.ReconciliationIssue] = []
    try:
        core.processing_stage("legacy JSON migration" if cache_only else "reconciliation", model=model, effort=effort)
        options: ReconciliationOptions = {"issues": issues}
        if single_source:
            options["single_source"] = True
        if mlx_local is not None:
            options["additional_turns"] = mlx_local["turns"]
        chunks = gpt_chunks if gpt_chunks is not None else reconciliation.transcript_chunks(anchors)
        restore = reconciliation.restore_legacy_turns if cache_only else reconciliation.fuse_transcripts
        turns, supplements = restore(chunks, anchors, cache, auth, model, effort, args.force, **options)
        all_failed = bool(issues) and len(issues) == issues[0].get("total_parts", len(chunks))
        if not all_failed:
            provenance = (provenance if single_source else
                          f"GPT-Transcribe text + WhisperX / {args.diarization_model} voice/time anchors"
                          + ("; MLX comparison source included" if mlx_local is not None else ""))
            final.update(turns=turns, supplements=supplements, reconciled_by=model,
                         provenance=provenance + f"; reconciled by {model}")
        final.update(status="fallback" if all_failed else ("partial" if issues or gpt_error else "complete"),
                     pipeline_complete=not issues and (args.transcription_model != core.ALL_MODE or gpt_chunks is not None),
                     source_mode="unreconciled-fallback" if all_failed else ("partially-reconciled" if issues else "gpt-reconciled"))
        if issues:
            final.update(reconciliation_issues=issues, fusion_error="Some reconciliation parts remain unresolved.")
    except (core.AppError, OSError, ValueError) as exc:
        if cache_only:
            raise
        message = core.redacted(str(exc), openai_api.redaction_key(auth))
        core.diagnostic("reconciliation", message, model=model, effort=effort)
        final["fusion_error"] = message
        core.say("  WARNING: " + message + " Final reconciliation failed; retaining source text.")
    return final


def process_youtube(video_id: str, args: scribe.Options) -> int:
    def obtain(state: Path) -> Path:
        source, args.youtube_metadata = media_input.obtain_youtube(video_id, args.output_dir, state, args, say=core.say)
        return source

    return process_download(media_input.YOUTUBE, video_id, args, obtain)


def process_telegram(post: telegram_video.TelegramPost, args: scribe.Options) -> int:
    return process_download(telegram_video.TELEGRAM, post.id, args, lambda state: telegram_video.obtain(
        post, args.output_dir, state, saved_only=args.summary_only))


def process_download(site: media_input.VideoSource, video_id: str, args: scribe.Options,
                     obtain: Callable[[Path], Path]) -> int:
    """Hold the lock of one video while `obtain` gets it into the output folder and the pipeline processes it.

    The run ends with the path of the video, kept also after a failure, and then those of its reports.
    """
    try:
        with media_input.video_lock(site, args.output_dir, video_id, core.say) as state:
            source = obtain(state)
            result = process_files([source], args)
            core.say(f"Video: {source}")
            if result == 0:
                for report in existing_reports([source], args):
                    core.say(f"Report: {report}")
                open_reports([source], args)
            return result
    except (media_input.MediaError, OSError) as exc:
        raise core.AppError(str(exc)) from None


def existing_reports(sources: Sequence[Path], args: scribe.Options) -> list[Path]:
    """The summary of each recording and, with --judge, its judge report, as far as they exist."""
    return [report for source in sources
            for report in (output_paths(source, args.output_dir)[1],
                           *([judge_report_path(source, args.output_dir)] if args.judge else []))
            if report.is_file()]


def open_reports(sources: Sequence[Path], args: scribe.Options) -> None:
    """After a successful -f, --youtube or --tg-video run, open each summary and, with --judge, each judge report.

    Reports of a recording that was already complete open as well. A missing report is no error:
    --offline and --transcribe-only write none. --monitor-dir never calls this.
    """
    reports = existing_reports(sources, args)
    if reports and not launcher.native_open_reports(reports):
        for report in reports:
            core.say(f"  Open this report in your browser: {report}")


def say_billing(args: scribe.Options) -> None:
    """Print once per run what pays for its OpenAI requests and, on the ChatGPT plan, the models the
    account offers; nothing with --offline, which sends none."""
    if not args.offline:
        audio = not args.summary_only and args.transcription_model in (core.ONLINE_MODE, core.COMBINED_MODE, core.ALL_MODE)
        core.say(billing.console_line(audio_api=audio))
        if models := billing.models_line():
            core.say(models)


def process_files(files: Sequence[Path], args: scribe.Options) -> int:
    """Run the ordinary batch pipeline for explicitly selected source paths."""
    pending = []
    for source in files:
        if completed_pair(source, args):
            core.say(f"Skipping {source.name}: the log and a summary (.md or .html) already exist.")
        else:
            pending.append(source)
    skipped = len(files) - len(pending)
    if not pending:
        core.say(f"Done: 0; skipped: {skipped}; failed: 0.")
        return 0
    destinations = [p for f in pending for p in (*output_paths(f, args.output_dir), output_paths(f, args.output_dir)[1].with_suffix(".err"),
                                                 *([judge_report_path(f, args.output_dir)] if args.judge else []))]
    if len(set(destinations)) != len(destinations):
        raise core.AppError("Input files have colliding output names. Use separate --output-dir locations or rename the inputs.")
    # Libraries must not silently download models during local inference.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HOME"] = str(args.cache_dir / "huggingface")
    os.environ["XDG_CACHE_HOME"] = str(args.cache_dir / "libraries")
    os.environ["NUMBA_CACHE_DIR"] = str(args.cache_dir / "numba")
    os.environ["TIKTOKEN_CACHE_DIR"] = str(args.cache_dir / "tiktoken")
    os.environ["MPLCONFIGDIR"] = str(args.cache_dir / "matplotlib")
    if not args.summary_only and args.transcription_model != core.ONLINE_MODE:
        system = core.require_platform()
        check_platform_mode(args.transcription_model)
        if system == "macos-arm64" and tuple(map(int, platform.mac_ver()[0].split(".")[:1])) < (14,):
            raise core.AppError("macOS 14 or newer is required.")
    if args.monitor_dir is None:
        # The monitor printed the line once when it started.
        say_billing(args)
    # Checked once, before the long work: an expired ChatGPT sign-in stops the run here.
    auth = None if args.offline else billing.resolve()
    key = "" if args.offline else billing.api_key()
    if args.summary_only and auth is None:
        raise core.AppError(openai_api.NO_BILLING)
    errors = 0
    for i, source in enumerate(pending, 1):
        core.say(f"\n[{i}/{len(pending)}] {source}")
        try:
            process_file(source, args, auth,
                         prepare_models=getattr(args, "_prepared_models", None) != model_preparation_key(args))
        except (core.AppError, OSError, RuntimeError, ValueError, ImportError) as exc:
            errors += 1
            # Credentials are never intentionally logged; redact them even from third-party errors.
            message = core.without_secrets(str(exc), key)
            core.say(f"ERROR: {message}")
    core.say(f"\nDone: {len(pending) - errors}; skipped: {skipped}; failed: {errors}.")
    return 1 if errors else 0
