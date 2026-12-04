"""Per-recording processing: outputs, final transcripts, reports and resume."""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import platform
import subprocess
import tempfile
import time
from pathlib import Path

import core
import media_input
import model_setup
import recognition
import reconciliation
import recording_monitor
import report_html
import stage_progress
import summarization
import youtube_comments

CACHE_VERSION = "1.0.0"


def output_state_path(cache, log_path):
    identity = hashlib.sha256(str(log_path.resolve()).encode()).hexdigest()[:20]
    return cache / "outputs" / identity / "state.json"


def output_paths(source, output_dir=None):
    directory = output_dir if output_dir is not None else Path.cwd() / "data"
    return directory / (source.stem + ".log.md"), directory / (source.stem + ".summary.html")


def summary_paths(source, output_dir):
    """Recognize legacy Markdown results for skipping, protection, and backups."""
    report = output_paths(source, output_dir)[1]
    return [report.with_suffix(".md"), report]


def archive_summaries(paths, state_path):
    for path in paths:
        if path.is_file():
            core.atomic_write(state_path.parent / f"previous-{time.time_ns()}.summary{path.suffix}",
                         path.read_text(encoding="utf-8"))
            path.unlink()


def judge_report_path(source, output_dir=None):
    return output_paths(source, output_dir)[1].with_name(source.stem + ".judge.html")


def load_judge():
    """Import the judge on demand: only a --judge run needs its two packages."""
    try:
        import judge.cli
    except ModuleNotFoundError as exc:
        if exc.name not in {"jinja2", "jsonschema"}:
            raise
        raise core.AppError("The debate judge needs its own dependencies. Run ./scribe.sh, which installs "
                            "src/judge/requirements.txt on the first --judge run.") from None
    return judge


def judge_model(args):
    """The --judge-model selection, else the judge's own default; a bad setting fails before any processing."""
    if args.judge_model is not None:
        return args.judge_model
    judge = load_judge()
    try:
        return judge.cli.parse_model_spec(judge.cli.default_model_spec())
    except argparse.ArgumentTypeError as exc:
        raise core.AppError(f"{judge.cli.MODEL_ENV}: {exc}") from None


def publish_judgment(source, final, transcript, transcript_hash, cache, state, state_path, args):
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
                                             "--judge-model", f"{model}:{effort}"])
    try:
        judge.cli.execute(request, judge.model.snapshot(log_name, transcript))
    except (ValueError, KeyError) as exc:
        raise core.AppError(f"Debate judge: {exc}") from None
    state["judge"] = {"transcript": transcript_hash, "model": model, "effort": effort, "case": identity}
    core.save_json(state_path, state)
    core.say(f"  Saved: {path}")


def configure_mode(args):
    """Offline has priority over every API-related option."""
    if args.offline:
        if args.summary_only:
            raise core.AppError("--summary-only cannot be combined with --offline: offline mode creates no summary.")
        args.transcription_model = "mlx" if args.transcription_model == "mlx" else "whisperx"
        args.summarize_model = None
    if args.transcribe_only:
        args.summarize_model = None


def completed_pair(source, args):
    if args.force or args.summary_only:
        return False
    log, _ = output_paths(source, args.output_dir)
    pair = log.is_file() and any(path.is_file() for path in summary_paths(source, args.output_dir))
    return pair and (not args.judge or judge_report_path(source, args.output_dir).is_file())


def gpt_transcript_text(source, chunks):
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


def recognition_source_reports(source, *, local=None, gpt_chunks=None,
                               recognizer="whisperx", diarizer="nemotron", mlx_local=None):
    """Freeze actual upstream results before reconciliation changes the final log."""
    reports = []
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


def saved_source_reports(state, transcript):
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
    return reports


def process_file(source, args, key, *, prepare_models=False):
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
        diagnostics = core.RunDiagnostics(source, output_paths(source, args.output_dir)[1], key)
        diagnostics.run["transcription_model"] = args.transcription_model
        model, effort = args.summarize_model or (reconciliation.DEFAULT_MODEL, reconciliation.DEFAULT_EFFORT)
        diagnostics.run["text_model"] = {"model": model, "effort": effort}
        token = core.CURRENT_RUN.set(diagnostics)
        timing_token = stage_progress.CURRENT_TIMING.set(stage_progress.TimingHistory(args.cache_dir / "timings.json"))
        try:
            core.processing_stage("output validation")
            result = _process_file(source, args, "" if args.offline else key, prepare_models=prepare_models)
        except BaseException as exc:
            diagnostics.event(diagnostics.stage, str(exc) or type(exc).__name__, **diagnostics.details)
            diagnostics.finish("interrupted" if isinstance(exc, KeyboardInterrupt) else "failed")
            raise
        else:
            diagnostics.finish("partial" if diagnostics.partial else "complete")
            return result
        finally:
            stage_progress.CURRENT_TIMING.reset(timing_token)
            core.CURRENT_RUN.reset(token)


def recognition_settings(source, args, signature=None):
    settings = {"version": CACHE_VERSION, "source": signature or core.source_signature(source),
                "language": args.language, "vocabulary": args.vocabulary,
                "models": core.portable_model_path(args.models_dir)}
    if args.transcription_model != core.ONLINE_MODE:
        settings["diarization"] = recognition.diarization_spec(args.diarization_model)["identity"]
        settings["recognizer"] = core.model_manifest()["mlx" if args.transcription_model == "mlx" else "whisperx"]["identity"]
        if args.transcription_model == core.ALL_MODE:
            settings["additional_recognizers"] = {"mlx": core.model_manifest()["mlx"]["identity"]}
    return settings


def final_reference(cache, reference, *, required=False):
    saved = None
    if isinstance(reference, dict) and set(reference) == {"file", "payload_sha256"}:
        name = reference["file"]
        if isinstance(name, str) and Path(name).name == name:
            saved = core.load_artifact(cache / name, "reconciliation.final-transcript")
            if saved:
                try:
                    valid = (saved["payload_sha256"] == reference["payload_sha256"]
                             and saved["settings"]["request"]["settings"]["source"] == core.read_json(cache / "manifest.json")["source"]
                             and valid_final(saved["payload"]))
                except (KeyError, TypeError, ValueError):
                    valid = False
                if not valid:
                    saved = None
    if required and saved is None:
        raise core.AppError("Missing, ambiguous or invalid internal final JSON. An exported .log.md is not a cache input; "
                       "run ordinary processing to build a validated internal transcript.")
    return saved


def valid_final(value):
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


def render_final(source, final):
    if final["api_only"]:
        text = gpt_transcript_text(source, final["turns"])
        if final.get("reconciled_by"):
            text = text.replace("Sources: GPT-Transcribe only\n",
                "Sources: GPT-Transcribe only; reconciled by " + final["reconciled_by"] + "\n", 1)
    else:
        text = recognition.transcript_text(source, final["duration"], final["turns"],
                               provenance=final["provenance"], supplements=final["supplements"])
    if final.get("reconciliation_issues"):
        text += "\nRECONCILIATION INCOMPLETE — source text retained in unresolved parts:\n"
        text += "\n".join(f"Part {i['part']}: {core.clock(i['start'])}–{core.clock(i['end'])}" for i in final["reconciliation_issues"]) + "\n"
    elif final["status"] == "fallback":
        text += "\nRECONCILIATION INCOMPLETE — source text retained for the entire recording.\n"
    return text


def materialize_final(cache, reference, final, source):
    settings = {"final": reference, "renderer": 1, "source_name": source.name}
    text = render_final(source, final)
    payload = core.artifact_payload(cache, "materialization.final-transcript", settings)
    if not isinstance(payload, dict) or payload.get("text") != text or payload.get("final") != reference:
        core.save_artifact(cache, "materialization.final-transcript", settings,
                      {"final": reference, "text": text, "source_name": source.name, "status": final["status"]})
    return text


def select_final(cache, reference, log_path, request=None):
    manifest = core.read_json(cache / "manifest.json")
    identity = output_state_path(cache, log_path).parent.name
    manifest["selected_final"] = reference
    manifest["selected_finals"][identity] = reference
    if request is not None:
        manifest.setdefault("requests", {})[core.json_identity(request)] = reference
    core.save_json(cache / "manifest.json", manifest)


def final_sources(source, final):
    # Frozen JSON payloads, not mutable shared stage slots or exported text.
    sources = final["sources"]
    return recognition_source_reports(source, local=sources.get("local"), gpt_chunks=sources.get("gpt_chunks"),
        recognizer=final["recognizer"], diarizer=final["diarizer"], mlx_local=sources.get("mlx_local"))


def persist_final(cache, request, final):
    dependencies = {name: identity for name, identity in (core.CURRENT_ARTIFACTS.get() or {}).items()
                    if name.startswith(("recognition.", "alignment.", "diarization.", "reconciliation.part-"))}
    if final["sources"].get("gpt_chunks") is None:
        dependencies = {name: identity for name, identity in dependencies.items()
                        if not name.startswith("recognition.gpt-transcribe.")}
    # Only selected source payloads determine the final variant; unrelated cached
    # configurations are inventory, never dependencies of this result.
    settings = {"request": request, "sources": core.json_identity(final["sources"]), "dependencies": dependencies, "renderer": 1}
    final["dependencies"] = dependencies
    final["speaker_names"] = {recognition.speaker_label(t["speaker"]): t["speaker_name"] for t in final["turns"]
                              if t.get("speaker") and t.get("speaker_name")}
    if final.get("source_name"):
        final["text"] = render_final(Path(final["source_name"]), final)
    return core.save_artifact(cache, "reconciliation.final-transcript", settings, final,
                         provenance=final.get("legacy_provenance"))


def migrate_legacy_final(source, args, cache, state, request):
    """Rebuild only from verifiable JSON. Exported Markdown is never imported."""
    context = core.CURRENT_LEGACY.get()
    if not state.get("legacy_provenance") or not context:
        raise core.AppError("Legacy JSON cannot reconstruct a final transcript: matching output state is missing. "
                       "An exported .log.md cannot supply this prerequisite.")
    old_args = argparse.Namespace(**vars(args))
    selection = state.get("selection", {})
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
        gpt_settings = {"source": settings["source"], "language": settings["language"],
                        "vocabulary": settings["vocabulary"], "model": "gpt-transcribe", "request_version": 1}
        old, _ = core.legacy_stage(cache, ["gpt-stage.json"], gpt_settings)
        if old and core.valid_rows(old.get("chunks"), text=True):
            gpt_chunks = old["chunks"]
        if mode == core.ONLINE_MODE and not gpt_chunks:
            raise core.AppError("Legacy JSON is missing cloud recognition chunks; cannot reconstruct final JSON.")
    if mode != core.ONLINE_MODE:
        def restore(configuration):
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
            if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
                raise core.AppError("Legacy JSON is missing audio duration; cannot reconstruct final JSON without processing.")
            return {"duration": duration, "words": words["words"], "voices": voices["intervals"],
                    "turns": recognition.assign_speakers(words["words"], voices["intervals"])}
        local = restore(settings)
        if mode == core.ALL_MODE:
            mlx_settings = {k: v for k, v in settings.items() if k != "additional_recognizers"}
            mlx_settings["recognizer"] = settings["additional_recognizers"]["mlx"]
            mlx_local = restore(mlx_settings)
    final = reconcile_final(source, old_args, "", cache, selection, local, gpt_chunks, mlx_local,
                            state.get("gpt_error"), cache_only=True)
    if (final_sources(source, final) != state.get("source_reports", {}).get("reports")
            or hashlib.sha256(render_final(source, final).encode()).hexdigest() != state.get("transcript_sha256")):
        raise core.AppError("Legacy JSON does not reproduce the frozen final transcript; exported logs are not migration inputs.")
    final["legacy_provenance"] = state["legacy_provenance"]
    migrated_request = {"settings": settings, "selection": selection}
    reference = persist_final(cache, migrated_request, final)
    select_final(cache, reference, output_paths(source, args.output_dir)[0], migrated_request)
    return reference


def _process_file(source, args, key, *, prepare_models=False):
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
        context = {"directory": old, "signature": core.legacy_source_signature(source),
                   "output": output_state_path(old, output_paths(source, args.output_dir)[0]).parent} if old.is_dir() else None
        token = core.CURRENT_LEGACY.set(context)
        artifacts_token = core.CURRENT_ARTIFACTS.set({})
        try:
            return _process_cached(source, args, key, cache, signature, snapshot, prepare_models)
        finally:
            core.CURRENT_ARTIFACTS.reset(artifacts_token)
            core.CURRENT_LEGACY.reset(token)


def _process_cached(source, args, key, cache, signature, snapshot, prepare_models):
    log_path, summary_path = output_paths(source, args.output_dir)
    all_summaries = summary_paths(source, args.output_dir)
    judge_path = judge_report_path(source, args.output_dir)
    if any(path.is_symlink() for path in (log_path, *all_summaries)):
        raise core.AppError("Output file is a symlink; refusing to replace it.")
    settings = recognition_settings(source, args, signature)
    selection = {"transcription_model": args.transcription_model}
    fusion_model, fusion_effort = reconciliation.reconciliation_model(args)
    if not args.offline:
        selection["fusion"] = {"model": fusion_model, "effort": fusion_effort,
            "prompt": hashlib.sha256((reconciliation.FUSION_PROMPT + reconciliation.SINGLE_SOURCE_PROMPT + reconciliation.FULL_CONTEXT_PROMPT).encode()).hexdigest(),
            "version": 4, "planning": reconciliation.reconciliation_policy(fusion_model)}
    request = {"settings": settings, "selection": selection}
    state_path = output_state_path(cache, log_path)
    state = core.read_json(state_path, {})
    if not isinstance(state, dict):
        state = {}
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
        state["settings"] = {k: v for k, v in state["settings"].items() if k != "speakers"}
    owned = (isinstance(state.get("settings"), dict) and state["settings"].get("source") == signature
             and (args.summary_only or state["settings"] == settings))
    manifest = core.read_json(cache / "manifest.json")
    identity = state_path.parent.name
    if (args.judge and not args.force and not args.summary_only
            and log_path.is_file() and any(path.is_file() for path in all_summaries)):
        # A completed pair stays as it is: the judge reads the transcript selected for this output.
        reference = manifest["selected_finals"].get(identity, manifest.get("selected_final"))
        final = final_reference(cache, reference, required=True)["payload"]
        transcript = materialize_final(cache, reference, final, source)
        publish_judgment(source, final, transcript, hashlib.sha256(transcript.encode()).hexdigest(),
                         cache, state, state_path, args)
        core.say("  The existing log and summary are unchanged. Add the Judge link to the summary with --summary-only.")
        return
    if args.summary_only:
        reference = manifest["selected_finals"].get(identity, manifest.get("selected_final"))
        if reference is None and context:
            reference = migrate_legacy_final(source, args, cache, state, request)
        saved = final_reference(cache, reference, required=True)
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
            final = compute_final(source, args, key, cache, settings, selection, snapshot, prepare_models)
            reference = persist_final(cache, request, final)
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
    state = {"settings": settings if not args.summary_only else saved["settings"]["request"]["settings"],
             "selection": selection if not args.summary_only else saved["settings"]["request"]["selection"],
             "final": reference, "transcript_sha256": old_export_hash,
             "pipeline_complete": final["pipeline_complete"], "source_mode": final["source_mode"]}
    for field in ("gpt_error", "fusion_error", "reconciliation_issues"):
        if final.get(field):
            state[field] = final[field]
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
    if core.CURRENT_RUN.get() is not None and not final["pipeline_complete"]:
        core.CURRENT_RUN.get().partial = True
    youtube = getattr(args, "youtube_metadata", None)
    discussion = youtube_comments.youtube_comments_snapshot(cache, youtube["id"], args) if youtube is not None else None
    if args.summarize_model is None:
        if args.judge:
            publish_judgment(source, final, transcript, transcript_hash, cache, state, state_path, args)
        return
    top_comments = youtube_comments.youtube_comments_snapshot(cache, youtube["id"], args, top=True) if youtube is not None else None
    model, effort = args.summarize_model
    summaries, summary_models = summarization.recording_summaries(transcript, transcript_hash, reference, cache, args, key)
    comment_digests = {}
    unranked_comment_levels = set()
    best_comments = None
    comment_filter = None
    filter_models, comment_models = set(), set()
    if discussion and discussion["comments"] and summaries:
        language = youtube_comments.discussion_language(final)
        try:
            selected, comment_filter = youtube_comments.filter_youtube_comments(
                cache, discussion, youtube.get("title") or "", key, args.force, models=filter_models)
        except (core.AppError, OSError) as exc:
            core.say("  YouTube comment filter unavailable; keeping the original discussion for the digests.")
            core.diagnostic("YouTube comment filter", exc, fallback="keep original")
            selected = discussion
            filter_models.clear()
            comment_filter = {"kept": len(discussion["comments"]), "unfiltered": len(discussion["comments"])}
        try:
            comment_digests = youtube_comments.youtube_comment_digests(
                cache, selected, language, summaries, key, youtube_comments.COMMENT_SUMMARY_MODEL, youtube_comments.COMMENT_SUMMARY_EFFORT,
                args.force, models=comment_models, unranked_levels=unranked_comment_levels)
        except (core.AppError, OSError) as exc:
            core.say("  Comment summaries unavailable.")
            core.diagnostic("YouTube comment summaries", exc)
        try:
            video_context = (youtube.get("title") or "") + "\n\n" + summaries[min(summaries)]
            best_models = set()
            best_comments = youtube_comments.youtube_best_comments(cache, selected, video_context, language, key,
                                                 youtube_comments.COMMENT_SUMMARY_MODEL, youtube_comments.COMMENT_SUMMARY_EFFORT, args.force,
                                                 models=best_models)
            comment_models.update(best_models)
        except (core.AppError, OSError) as exc:
            core.say("  Smartest comments unavailable.")
            core.diagnostic("YouTube Smartest comments", exc)
    extracted = {}
    if youtube is None:
        core.processing_stage("report header", model=report_html.REPORT_HEADER_MODEL, effort=report_html.REPORT_HEADER_EFFORT)
        extracted = report_html.extract_report_metadata(transcript, key, report_html.REPORT_HEADER_MODEL, report_html.REPORT_HEADER_EFFORT,
                                            cache, args.force)
    judge_failure = None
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


def model_preparation_key(args):
    return (args.transcription_model, args.diarization_model, str(args.models_dir), args.offline, args.verify_models)


def compute_final(source, args, key, cache, settings, selection, snapshot, prepare_models):
    needs_models = False
    if args.transcription_model != core.ONLINE_MODE:
        plans = [settings]
        if args.transcription_model == core.ALL_MODE:
            plans.append({**{k: v for k, v in settings.items() if k != "additional_recognizers"},
                          "recognizer": settings["additional_recognizers"]["mlx"]})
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
            gpt_settings = {"source": settings["source"], "language": args.language,
                            "vocabulary": args.vocabulary, "model": "gpt-transcribe", "request_version": 1}
            try:
                core.processing_stage("cloud recognition")
                gpt_chunks = recognition.transcribe_gpt(wav_path, cache, gpt_settings, key, args.language, args.vocabulary, args.force)
                if not gpt_chunks or not core.valid_rows(gpt_chunks, text=True) or not any(c["text"].strip() for c in gpt_chunks):
                    gpt_chunks = None
                    raise core.AppError("GPT-Transcribe returned no usable text.")
            except (core.AppError, OSError, ValueError) as exc:
                if args.transcription_model == core.ONLINE_MODE:
                    raise
                gpt_error = core.redacted(str(exc), key)
                core.diagnostic("cloud recognition", gpt_error)
                core.say("  WARNING: " + gpt_error + " Using local text for final reconciliation.")
        if args.transcription_model != core.ONLINE_MODE:
            local = recognition.local_recognition(wav_path, cache, settings, args)
            if args.transcription_model == core.ALL_MODE:
                mlx_settings = {k: v for k, v in settings.items() if k != "additional_recognizers"}
                mlx_settings["recognizer"] = settings["additional_recognizers"]["mlx"]
                mlx_local = recognition.local_recognition(wav_path, cache, mlx_settings, args, voice_intervals=local["voices"])
    return reconcile_final(source, args, key, cache, selection, local, gpt_chunks, mlx_local, gpt_error)


def reconcile_final(source, args, key, cache, selection, local, gpt_chunks, mlx_local=None, gpt_error=None, *, cache_only=False):
    anchors = local["turns"] if local is not None else [
        {"start": c["start"], "end": c["end"], "speaker": None, "text": c["text"]} for c in gpt_chunks]
    recognizer = "mlx" if args.transcription_model == "mlx" else "whisperx"
    label = "MLX" if recognizer == "mlx" else "WhisperX"
    single_source = local is None or gpt_chunks is None
    provenance = f"{label} large-v3-turbo + {args.diarization_model} voice/time anchors"
    if mlx_local is not None:
        provenance += "; MLX comparison source included"
    final = {"source_name": source.name, "turns": anchors, "supplements": [], "duration": local["duration"] if local else max(c["end"] for c in gpt_chunks),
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
    issues = []
    try:
        core.processing_stage("legacy JSON migration" if cache_only else "reconciliation", model=model, effort=effort)
        options = {"issues": issues}
        if single_source:
            options["single_source"] = True
        if mlx_local is not None:
            options["additional_turns"] = mlx_local["turns"]
        chunks = gpt_chunks if gpt_chunks is not None else reconciliation.transcript_chunks(anchors)
        restore = reconciliation.restore_legacy_turns if cache_only else reconciliation.fuse_transcripts
        turns, supplements = restore(chunks, anchors, cache, key, model, effort, args.force, **options)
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
        message = core.redacted(str(exc), key)
        core.diagnostic("reconciliation", message, model=model, effort=effort)
        final["fusion_error"] = message
        core.say("  WARNING: " + message + " Final reconciliation failed; retaining source text.")
    return final


def process_youtube(video_id, args):
    try:
        with media_input.youtube_lock(args.output_dir, video_id, core.say) as state:
            source, args.youtube_metadata = media_input.obtain_youtube(
                video_id, args.output_dir, state, args, say=core.say, read_json=core.read_json,
                save_json=core.save_json, digest_file=core.digest_file)
            _, report = output_paths(source, args.output_dir)
            previous = core.source_snapshot(report) if report.is_file() else None
            result = process_files([source], args)
            if result == 0 and report.is_file() and core.source_snapshot(report) != previous:
                try:
                    subprocess.run(["/usr/bin/open", str(report)], check=True, capture_output=True)
                except (OSError, subprocess.CalledProcessError):
                    core.say(f"  Open this report in your browser: {report}")
            return result
    except (media_input.MediaError, OSError) as exc:
        raise core.AppError(str(exc)) from None


def process_files(files, args):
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
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise core.AppError("Scribe requires macOS 14+ on Apple Silicon (M1 or newer).")
        if tuple(map(int, platform.mac_ver()[0].split(".")[:1])) < (14,):
            raise core.AppError("macOS 14 or newer is required.")
    key = "" if args.offline else os.getenv("OPENAI_API_KEY", "").strip()
    if key in ("PASTE_API_KEY_HERE", "your-api-key", "sk-..."):
        key = ""
    if args.summary_only and not key:
        raise core.AppError("OPENAI_API_KEY is required for --summary-only. Set it in .env.")
    errors = 0
    for i, source in enumerate(pending, 1):
        core.say(f"\n[{i}/{len(pending)}] {source}")
        try:
            process_file(source, args, key,
                         prepare_models=getattr(args, "_prepared_models", None) != model_preparation_key(args))
        except (core.AppError, OSError, RuntimeError, ValueError, ImportError) as exc:
            errors += 1
            # Key is never intentionally logged; redact it even from third-party errors.
            message = str(exc).replace(key, "[key redacted]") if key else str(exc)
            core.say(f"ERROR: {message}")
    core.say(f"\nDone: {len(pending) - errors}; skipped: {skipped}; failed: {errors}.")
    return 1 if errors else 0
