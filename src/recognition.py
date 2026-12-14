"""Audio extraction, diarization, local and cloud recognition, and speaker-labelled turns."""
from __future__ import annotations

import gc
import json
import math
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
import warnings
import wave
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar
from numbers import Real
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict, cast

import core
import media_input
import stage_progress

if TYPE_CHECKING:
    import numpy as np
    import numpy.typing as npt
    import pandas
    from whisperx.asr import FasterWhisperPipeline

    import reconciliation
    import scribe

AUDIO_API_URL = "https://api.openai.com/v1/audio/transcriptions"

AUDIO_CHUNK_SECONDS = 600


type Recognizer = Literal["whisperx", "mlx"]
"""A local speech recognizer backend."""

type Audio = npt.NDArray[np.floating]
"""16 kHz mono samples scaled to [-1, 1): float32 at runtime; NumPy's stubs widen the scaling to float64."""

type SpeechProbe = tuple[npt.NDArray[np.float32], list[list[float]]]
"""Up to 30 seconds of speech for language detection, and the [start, end] seconds it was cut from."""


class RecognitionSettings(TypedDict):
    """Settings of one recognition plan (recording_pipeline.recognition_settings); stage cache keys derive from them.

    The local stages need `recognizer`; word stages drop `diarization` and `additional_recognizers`.
    """
    version: str
    source: core.SourceSignature
    language: str
    vocabulary: str
    models: str
    diarization: NotRequired[dict[str, object]]
    recognizer: NotRequired[dict[str, object]]
    additional_recognizers: NotRequired[dict[str, dict[str, object]]]


class AlignerIdentity(TypedDict):
    """The pinned WhisperX alignment models: per-language paths and revisions."""
    paths: dict[str, str]
    revisions: object


class WhisperxWordSettings(TypedDict):
    """Cache key of the WhisperX alignment stages: ASR settings, the raw ASR checkpoint and the aligners."""
    recognition: RecognitionSettings
    asr: str | None  # payload SHA-256 of the raw ASR checkpoint, None while it is not saved
    aligners: AlignerIdentity
    normalizer: int


type WordStageSettings = WhisperxWordSettings | RecognitionSettings
"""Cache key of a word checkpoint: WhisperX alignment settings, or the MLX word settings themselves."""


class VoiceInterval(TypedDict):
    """A stretch of time one diarized voice speaks; voices are numbered from 1 by first appearance."""
    start: float
    end: float
    speaker: int


class CommunityInterval(TypedDict):
    """A Community-1 interval while `speaker` changes from the pipeline's label to the voice number."""
    start: float
    end: float
    speaker: str | int


class VoicePayload(TypedDict):
    """Payload of a `diarization.<backend>` checkpoint."""
    intervals: list[VoiceInterval]
    raw: object  # the diarizer's own output; None in a checkpoint migrated from legacy JSON


class WhisperxWord(TypedDict):
    """A word recognized and timed by WhisperX, as the `alignment.whisperx-turbo` checkpoint saves it."""
    start: float
    end: float
    text: str
    unclear: bool
    timing_uncertain: bool
    alignment_score: float | None
    repetition_suspected: bool


class MlxWord(TypedDict):
    """A word recognized by MLX Whisper, as the `recognition.mlx-turbo` checkpoint saves it."""
    start: float
    end: float
    text: str
    probability: float
    unclear: bool
    repetition_suspected: bool


type Word = WhisperxWord | MlxWord
"""A recognized word and its time in the recording, from either local recognizer."""

type RecognizedWords = list[WhisperxWord] | list[MlxWord]
"""The words of one local recognizer, all from the same backend."""


class LanguageProbe(TypedDict):
    """A speech probe WhisperX language detection heard, with its five likeliest languages."""
    spans: list[list[float]]  # [start, end] seconds of the speech the probe was cut from
    seconds: float
    top_languages: list[tuple[str, float]]  # (language code, probability)


class SavedLanguageProbe(TypedDict):
    """A LanguageProbe read back from JSON, where each (language, probability) pair is a list."""
    spans: list[list[float]]
    seconds: float
    top_languages: list[list[str | float]]


class LanguageEvidence(TypedDict):
    """How WhisperX chose the speech language: a duration-weighted vote over the probes."""
    language: str
    weak_or_mixed: bool
    probes: list[LanguageProbe]


class LanguageEvidenceRecord(TypedDict, total=False):
    """`language_evidence` of a raw ASR or word checkpoint: LanguageEvidence, or empty when no detection ran."""
    language: str
    weak_or_mixed: bool
    probes: list[LanguageProbe] | list[SavedLanguageProbe]  # saved probes when the raw ASR was reused


class WordPayload(TypedDict):
    """Payload of an `alignment.whisperx-turbo` or `recognition.mlx-turbo` word checkpoint."""
    duration: float | None  # None when legacy JSON recorded no duration
    words: RecognizedWords
    language_evidence: LanguageEvidenceRecord
    raw: object  # the backend's raw alignment or recognition windows; None when migrated from legacy JSON


class WhisperxSegment(TypedDict):
    """A segment of WhisperX's raw recognition."""
    start: float
    end: float
    text: str
    avg_logprob: NotRequired[float]


class WhisperxTranscription(TypedDict):
    """WhisperX's raw recognition: `result` of the `recognition.whisperx-turbo` checkpoint."""
    segments: list[WhisperxSegment]
    language: str


class WhisperxRecognitionPayload(TypedDict):
    """Payload of the `recognition.whisperx-turbo` checkpoint: raw ASR before word alignment."""
    result: WhisperxTranscription
    language_evidence: LanguageEvidenceRecord


class WhisperxAlignedWord(TypedDict):
    """A word of WhisperX's raw alignment; a word it could not time lacks `start`, `end` and `score`."""
    word: str
    start: NotRequired[float]
    end: NotRequired[float]
    score: NotRequired[float]


class WhisperxAlignedSegment(TypedDict):
    """A segment of WhisperX's raw alignment, with its words."""
    start: float
    end: float
    text: str
    words: list[WhisperxAlignedWord]


class WhisperxAlignment(TypedDict):
    """WhisperX's raw word alignment: `result` of the `alignment.whisperx-turbo.raw` checkpoint."""
    segments: list[WhisperxAlignedSegment]


class MlxWhisperWord(TypedDict):
    """A word of MLX Whisper's raw result, timed from the start of its window."""
    word: str
    start: float
    end: float
    probability: float


class MlxSegment(TypedDict):
    """A segment of MLX Whisper's raw result, with the signals Scribe uses to drop hallucinations."""
    compression_ratio: float
    no_speech_prob: float
    avg_logprob: float
    words: list[MlxWhisperWord]


class MlxTranscription(TypedDict):
    """MLX Whisper's raw result for one recognition window."""
    segments: list[MlxSegment]


class MlxWindow(TypedDict):
    """One overlapping MLX recognition window, in seconds, and its raw result; `raw` of the MLX word checkpoint."""
    start: float
    end: float
    result: MlxTranscription


class LocalContext(TypedDict):
    """What one `local_recognition` call shares with its recognizers through CURRENT_LOCAL."""
    cache: Path
    word_settings: RecognitionSettings
    force: bool
    inference: NotRequired[bool]  # set once a backend model actually ran
    raw_diarization: NotRequired[object]
    raw_alignment: NotRequired[WhisperxAlignment]
    raw_recognition: NotRequired[list[MlxWindow]]


class TurnFragment(TypedDict):
    """A run of a turn's words that share speaker certainty and speech confidence."""
    start: float
    end: float
    text: str
    uncertain: bool  # the voice attribution is uncertain
    unclear: bool  # the recognizer had low confidence in the speech


class Turn(TypedDict):
    """A stretch of recognized words by one voice; `speaker` is None when no voice interval overlaps them."""
    start: float
    end: float
    speaker: int | None
    uncertain: bool
    text: str
    fragments: list[TurnFragment]
    speaker_name: NotRequired[str]  # added by text reconciliation


class UnintelligibleTurn(TypedDict):
    """A voice interval without recognized words, kept as `[unintelligible]` speech."""
    start: float
    end: float
    speaker: int
    uncertain: bool
    text: str
    speaker_name: NotRequired[str]  # added by text reconciliation


type AnyTurn = Turn | UnintelligibleTurn
"""A speaker-labelled turn of a local transcript."""


class LocalRecognition(TypedDict):
    """One local recognizer's result; the payload of a `materialization.<backend>-anchors` checkpoint."""
    duration: float
    words: RecognizedWords
    voices: list[VoiceInterval]
    turns: list[AnyTurn]


class GptTranscription(TypedDict):
    """GPT-Transcribe's JSON response, limited to the fields Scribe reads."""
    text: str
    languages: NotRequired[list[object]]
    usage: NotRequired[dict[str, object] | None]


class GptChunk(TypedDict):
    """GPT-Transcribe text for one fixed audio chunk, in seconds of the recording."""
    index: int
    start: float
    end: float
    text: str
    languages: list[object]
    usage: dict[str, object] | None


class GptChunkPayload(TypedDict):
    """Payload of a `recognition.gpt-transcribe.part-NNNN` checkpoint."""
    chunk: GptChunk
    raw: GptTranscription | None  # None when migrated from legacy JSON


CURRENT_LOCAL: ContextVar[LocalContext | None] = ContextVar("scribe_local", default=None)


def word_stage_settings(cache: Path, settings: RecognitionSettings) -> WordStageSettings:
    # The plan's own keys without the two optional ones.
    words = cast(RecognitionSettings, {k: v for k, v in settings.items() if k not in ("diarization", "additional_recognizers")})
    backend = settings["recognizer"]["backend"]
    if backend == "whisperx":
        words = asr_stage_settings(words)
        raw = core.load_artifact(core.artifact_path(cache, "recognition.whisperx-turbo", words))
        return {"recognition": words, "asr": raw["payload_sha256"] if raw else None,
                "aligners": {"paths": core.model_manifest()["whisperx"]["alignment"],
                             "revisions": core.model_manifest()["whisperx"]["identity"].get("alignment_revisions")}, "normalizer": 1}
    return words


def asr_stage_settings(settings: RecognitionSettings) -> RecognitionSettings:
    return {**settings, "recognizer": {k: v for k, v in settings["recognizer"].items()
                                      if k != "alignment_revisions"}}


def backend_stage(backend: Recognizer) -> str:
    return "alignment.whisperx-turbo" if backend == "whisperx" else "recognition.mlx-turbo"


def extract_audio(source: Path, wav_path: Path) -> None:
    command = [media_input.ffmpeg_executable(), "-nostdin", "-hide_banner", "-loglevel", "error",
               "-abort_on", "empty_output_stream", "-y", "-i", str(source), "-map", "0:a:0", "-vn",
               "-ac", "1", "-ar", "16000",
               "-c:a", "pcm_s16le", str(wav_path)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise core.AppError("FFmpeg could not read the first audio track:\n" + result.stderr[-2500:])


def diarize(wav_path: Path, models_dir: Path, backend: str = "nemotron") -> list[VoiceInterval]:
    if backend == "community-1":
        return diarize_community(wav_path, models_dir)
    """Run pinned native Nemotron 3 locally, with automatic count and bounded memory."""
    spec = core.model_manifest()["diarization"]
    binary = models_dir / spec["runtime"]["directory"] / spec["runtime"]["executable"]
    model = models_dir / spec["model"]
    if not binary.is_file() or not os.access(binary, os.X_OK) or not model.is_file():
        raise core.AppError("Nemotron 3 model/runtime is not ready. Run ./scribe.sh --setup first.")
    with wave.open(str(wav_path)) as reader:
        duration = reader.getnframes() / reader.getframerate()
    core.say("  Speaker diarization: Nemotron 3, automatic count (up to 8 voices), CPU...")
    with stage_progress.StageProgress("Nemotron 3", duration, stage_progress.timing_key("nemotron", spec["identity"])) as progress:
        progress.phase("Loading / detecting speakers (stateful)")
        started = time.monotonic()
        env = dict(os.environ, NEMO_SPEECH_MODEL_DIR=str(models_dir),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        for name in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "OPENAI_API_KEY"):
            env.pop(name, None)
        with tempfile.TemporaryDirectory(prefix="scribe-diarization-", dir=wav_path.parent) as tmp:
            result_path = Path(tmp) / "intervals.json"
            command = [str(binary.resolve()), "diarize", str(wav_path.resolve()),
                       "--model", str(model.resolve()), "--device", "cpu", "--preset", "v3-offline",
                       "--format", "json", "--output", str(result_path)]
            try:
                result = stage_progress.run_native(command, env=env, progress=progress)
            except OSError as exc:
                raise core.AppError(f"Could not run Nemotron 3: {exc}. Run --setup --verify-models.") from None
            if result.returncode:
                raise core.AppError("Nemotron 3 diarization failed:\n" + (result.stderr or result.stdout)[-2500:])
            payload = core.read_json(result_path)
        if not isinstance(payload, dict) or not isinstance(payload.get("segments"), list):
            raise core.AppError("Nemotron 3 returned invalid diarization JSON.")
        if (context := CURRENT_LOCAL.get()) is not None:
            context["raw_diarization"] = payload
        intervals: list[VoiceInterval] = []
        for row in payload["segments"]:
            if not isinstance(row, dict):
                raise core.AppError("Nemotron 3 returned an invalid speaker interval.")
            start, end, speaker = (row.get(k) for k in ("start", "end", "speaker"))
            if (type(start) not in (int, float) or type(end) not in (int, float)
                    or not math.isfinite(start) or not math.isfinite(end)
                    or not 0 <= start < end <= duration + .05
                    or type(speaker) is not int or not 1 <= speaker <= 8):
                raise core.AppError("Nemotron 3 returned an invalid speaker interval.")
            intervals.append({"start": float(start), "end": float(end), "speaker": speaker})
        intervals.sort(key=lambda s: (s["start"], s["end"], s["speaker"]))
        # Stable numbers are ordered by first appearance, not the cluster's arbitrary ID.
        mapping: dict[int, int] = {}
        for interval in intervals:
            mapping.setdefault(interval["speaker"], len(mapping) + 1)
        for interval in intervals:
            interval["speaker"] = mapping[interval["speaker"]]
        core.say(f"  Nemotron 3 detected {len(mapping)} voice(s), {len(intervals)} speech interval(s) "
            f"in {time.monotonic() - started:.2f}s.")
        progress.complete()
        return intervals


def diarization_spec(backend: str) -> core.DiarizationModels:
    return core.model_manifest()["diarization" if backend == "nemotron" else "community_diarization"]


def quiet_torchcodec_warning() -> None:
    """Hide the warning pyannote.audio prints on import when torchcodec finds no FFmpeg libraries.

    That happens on Linux, where Scribe brings an FFmpeg executable but no FFmpeg shared libraries.
    Scribe passes decoded audio to WhisperX and pyannote in memory and never asks pyannote to decode
    a file, so torchcodec is never used. Only this one warning is hidden.
    """
    warnings.filterwarnings("ignore", message=r"\s*torchcodec is not installed correctly", category=UserWarning,
                            module=r"pyannote\.audio\.core\.io")


def diarize_community(wav_path: Path, models_dir: Path) -> list[VoiceInterval]:
    import numpy as np
    import torch
    quiet_torchcodec_warning()
    from whisperx.diarize import DiarizationPipeline
    spec = diarization_spec("community-1")
    torch.set_num_threads(4)
    with wave.open(str(wav_path)) as reader:
        audio = np.frombuffer(reader.readframes(reader.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    core.say("  Speaker diarization: Community-1, automatic count, CPU...")
    started = time.monotonic()
    pipeline = DiarizationPipeline(model_name=str(models_dir / spec["model"]), device="cpu")
    # Without return_embeddings the pipeline returns the frame alone.
    frame = cast("pandas.DataFrame", pipeline(audio))  # No exact, minimum, or maximum count hint.
    if (context := CURRENT_LOCAL.get()) is not None:
        context["raw_diarization"] = frame.to_dict(orient="records")
    rows: list[CommunityInterval] = sorted(({"start": float(r.start), "end": float(r.end), "speaker": str(r.speaker)}  # ty: ignore[missing-attribute]  # pandas types itertuples rows as plain tuples
                   for r in frame.itertuples()), key=lambda r: (r["start"], r["end"], r["speaker"]))
    mapping: dict[str | int, int] = {}
    for row in rows:
        if not (math.isfinite(row["start"]) and math.isfinite(row["end"])
                and 0 <= row["start"] < row["end"] <= len(audio) / 16000 + .05):
            raise core.AppError("Community-1 returned an invalid speaker interval.")
        mapping.setdefault(row["speaker"], len(mapping) + 1)
        row["speaker"] = mapping[row["speaker"]]
    core.say(f"  Community-1 detected {len(mapping)} voice(s), {len(rows)} speech interval(s) "
        f"in {time.monotonic() - started:.2f}s.")
    return cast(list[VoiceInterval], rows)  # every speaker label was renumbered above


def speech_probes(audio: Audio, intervals: Iterable[VoiceInterval]) -> list[SpeechProbe]:
    """Up to three disjoint 30-second speech probes, with original span provenance."""
    import numpy as np
    spans: list[list[int]] = []
    for row in sorted(intervals, key=lambda row: row["start"]):
        start, end = max(0, int(row["start"] * 16000)), min(len(audio), int(row["end"] * 16000))
        if end <= start:
            continue
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    samples: list[npt.NDArray[np.float32]] = []
    provenance: list[list[float]] = []
    size = 0
    probes: list[SpeechProbe] = []
    for start, end in spans:
        while start < end and len(probes) < 3:
            stop = min(end, start + 480000 - size)
            sample = np.asarray(audio[start:stop], dtype=np.float32)
            if np.any(sample):
                samples.append(sample)
                provenance.append([start / 16000, stop / 16000])
                size += len(sample)
            start = stop
            if size == 480000:
                probes.append((np.concatenate(samples), provenance))
                samples = []
                provenance = []
                size = 0
        if len(probes) == 3:
            break
    if samples and len(probes) < 3:
        probes.append((np.concatenate(samples), provenance))
    return probes


def detect_speech_language(pipeline: FasterWhisperPipeline, probes: Sequence[SpeechProbe]) -> LanguageEvidence:
    from whisperx.audio import log_mel_spectrogram
    evidence: list[LanguageProbe] = []
    for audio, spans in probes:
        # WhisperX's pipeline inherits transformers' `model` annotation; its model is faster-whisper's WhisperModel.
        features = log_mel_spectrogram(audio, n_mels=pipeline.model.feat_kwargs.get("feature_size", 80),  # ty: ignore[missing-union-attribute, not-callable]  # see above
                                      padding=480000 - len(audio))
        probabilities = pipeline.model.model.detect_language(pipeline.model.encode(features))[0]  # ty: ignore[missing-union-attribute, not-callable]  # see above
        top: list[tuple[str, float]] = [(token[2:-2], float(probability)) for token, probability in probabilities[:5]]
        evidence.append({"spans": spans, "seconds": len(audio) / 16000, "top_languages": top})
        # Operational thresholds, not calibrated correctness probabilities.
        if len(evidence) == 1 and len(audio) >= 160000 and top[0][1] >= .8 and top[0][1] - top[1][1] >= .2:
            break
    totals: dict[str, float] = {}
    for row in evidence:
        for language, probability in row["top_languages"]:
            totals[language] = totals.get(language, 0) + probability * row["seconds"]
    language = max(totals, key=cast("Callable[[str], float]", totals.get))  # every key is present
    disagreement = len({row["top_languages"][0][0] for row in evidence}) > 1
    weak = disagreement or max(row["top_languages"][0][1] for row in evidence) < .8
    result: LanguageEvidence = {"language": language, "weak_or_mixed": weak, "probes": evidence}
    core.say("  WhisperX speech language: " + json.dumps(result, ensure_ascii=False))
    if weak:
        core.diagnostic("language detection", "Weak or conflicting speech-language evidence; using weighted language vote.",
                   evidence=result)
    return result


def recognize(audio: Audio, models_dir: Path, language: str, vocabulary: str, backend: Recognizer = "whisperx", *,
              voice_intervals: Sequence[VoiceInterval] | None = None,
              evidence: LanguageEvidenceRecord | None = None) -> RecognizedWords:
    started = time.monotonic()
    if backend == "mlx":
        with stage_progress.StageProgress("MLX", len(audio) / 16000,
                           stage_progress.recognition_timing_key("mlx.total", backend, language, vocabulary)) as progress:
            progress.phase("Loading / transcribing")
            words = recognize_mlx(audio, models_dir, language, vocabulary)
            progress.complete(record=bool(words))
        return words
    words = recognize_whisperx(audio, models_dir, language, vocabulary, voice_intervals=voice_intervals, evidence=evidence)
    if words and (timing := stage_progress.CURRENT_TIMING.get()) and ((context := CURRENT_LOCAL.get()) is None or context.get("inference")):
        timing.record(stage_progress.recognition_timing_key("whisperx.total", backend, language, vocabulary),
                      len(audio) / 16000, time.monotonic() - started)
    return words


def recognize_whisperx(audio: Audio, models_dir: Path, language: str, vocabulary: str, *,
                       voice_intervals: Sequence[VoiceInterval] | None = None,
                       evidence: LanguageEvidenceRecord | None = None) -> list[WhisperxWord]:
    spec = core.model_manifest()["whisperx"]
    context = CURRENT_LOCAL.get()
    asr_settings = asr_stage_settings(context["word_settings"]) if context else None
    saved = core.artifact_payload(context["cache"], "recognition.whisperx-turbo", asr_settings,
                             context["force"]) if context else None
    if not isinstance(saved, dict) or not isinstance(saved.get("result"), dict) or not isinstance(saved["result"].get("segments"), list):
        saved = None
    probes = speech_probes(audio, voice_intervals or []) if language == "auto" else []
    if language == "auto" and not probes and not saved:
        core.say("  No non-silent speech available for WhisperX language detection.")
        return []
    duration = len(audio) / 16000
    with stage_progress.StageProgress("WhisperX recognition", duration,
                       stage_progress.recognition_timing_key("whisperx.asr", "whisperx", language, vocabulary)) as progress:
        progress.phase("Loading libraries")
        import nltk
        import torch
        quiet_torchcodec_warning()
        from whisperx.asr import load_model
        from whisperx.alignment import load_align_model, align
        torch.set_num_threads(4)
        nltk_dir = str(models_dir / spec["nltk"]["directory"])
        if nltk_dir not in nltk.data.path:
            nltk.data.path.insert(0, nltk_dir)
        core.say("  Transcription: WhisperX large-v3-turbo, CPU int8...")
        progress.phase("Loading model / VAD")
        model = None if saved else load_model(str(models_dir / spec["asr"]), "cpu", compute_type="int8",
            language=None if language == "auto" else language, local_files_only=True,
            threads=4, vad_method="pyannote", asr_options={"initial_prompt": vocabulary or None})
        if saved:
            core.say("  Reusing raw WhisperX recognition before alignment.")
            result = cast(WhisperxTranscription, saved["result"])  # checked above: a dict with a segments list
            if evidence is not None:
                evidence.update(saved.get("language_evidence", {}))
        elif language == "auto":
            progress.phase("Detecting speech language")
            core.processing_stage("language detection", model="WhisperX Turbo")
            detection = detect_speech_language(model, probes)  # ty: ignore[invalid-argument-type]  # model is None only when saved
            language = detection["language"]
            if evidence is not None:
                evidence.update(detection)
        progress.phase("Detecting speech / transcribing")
        core.processing_stage("local recognition", model="WhisperX Turbo", language=language)
        if not saved:
            if context:
                context["inference"] = True
            result = model.transcribe(audio, batch_size=4, language=language, task="transcribe", progress_callback=progress.callback)  # ty: ignore[missing-union-attribute]  # model is None only when saved
            if context:
                core.save_artifact(context["cache"], "recognition.whisperx-turbo", asr_settings,
                              {"result": result, "language_evidence": evidence or {}})
        progress.phase("Finalizing recognition")
        del model
        gc.collect()
        progress.complete(record=bool(result["segments"]) and not saved)  # ty: ignore[possibly-unresolved-reference]  # bound in either saved branch
    if not result["segments"]:  # ty: ignore[possibly-unresolved-reference]  # bound in either saved branch
        return []
    detected = result["language"]  # ty: ignore[possibly-unresolved-reference]  # bound in either saved branch
    if detected not in spec["alignment"]:
        alternatives = "mlx or gpt-transcribe-online" if core.platform_id() == "macos-arm64" else core.ONLINE_MODE
        raise core.AppError(f"WhisperX word alignment is prepared for English and Russian, not '{detected}'. "
                       f"Use --transcription-model {alternatives}.")
    with stage_progress.StageProgress("WhisperX alignment", duration,
                       stage_progress.recognition_timing_key("whisperx.align", "whisperx", detected, vocabulary)) as progress:
        try:
            nltk.data.find("tokenizers/punkt_tab/" + ("english" if detected == "en" else "russian") + "/")
        except LookupError:
            raise core.AppError("WhisperX tokenizer data is unavailable. Run --setup online first.") from None
        core.processing_stage("word alignment", language=detected, model="WhisperX Turbo")
        core.say(f"  Aligning WhisperX words: {detected}...")
        progress.phase("Loading alignment model")
        alignment_settings = word_stage_settings(context["cache"], asr_settings) if context and asr_settings is not None else None
        raw_alignment = core.artifact_payload(context["cache"], "alignment.whisperx-turbo.raw", alignment_settings,
                                         context["force"]) if context else None
        model = None
        if isinstance(raw_alignment, dict) and isinstance(raw_alignment.get("result", {}).get("segments"), list):
            aligned = cast(WhisperxAlignment, raw_alignment["result"])  # checked above: a dict with a segments list
            core.say("  Reusing raw WhisperX alignment.")
        else:
            if context:
                context["inference"] = True
            model, metadata = load_align_model(detected, "cpu",
                model_name=str(models_dir / spec["alignment"][detected]), model_cache_only=True)
            progress.phase("Aligning words")
            # WhisperX's schema claims every word is timed; a word it could not time lacks start, end and score.
            aligned = cast(WhisperxAlignment, align(
                result["segments"], model, metadata, audio, "cpu",  # ty: ignore[possibly-unresolved-reference]  # bound in either saved branch
                return_char_alignments=False, progress_callback=progress.callback))
            if context:
                core.save_artifact(context["cache"], "alignment.whisperx-turbo.raw", alignment_settings, {"result": aligned})
        if context:
            context["raw_alignment"] = aligned
        progress.phase("Finalizing word timestamps")
        words: list[WhisperxWord] = []
        duration = len(audio) / 16000
        for segment in aligned["segments"]:
            segment_words = segment.get("words", [])
            previous_end = segment["start"]
            for index, word in enumerate(segment_words):
                text = word.get("word", "")
                if not text.strip():
                    continue
                uncertain = word.get("start") is None or word.get("end") is None
                next_start = next((w["start"] for w in segment_words[index + 1:]
                                   if isinstance(w.get("start"), Real) and not isinstance(w["start"], bool)), segment["end"])
                start = word["start"] if word.get("start") is not None else previous_end
                if not isinstance(start, Real) or isinstance(start, bool):
                    raise core.AppError("WhisperX returned invalid word timing.")
                end = word["end"] if word.get("end") is not None else max(start, next_start)
                if not isinstance(end, Real) or isinstance(end, bool):
                    raise core.AppError("WhisperX returned invalid word timing.")
                start, end = float(start), float(end)
                if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end <= duration + .05):
                    raise core.AppError("WhisperX returned invalid word timing.")
                if words and start < words[-1]["start"]:
                    raise core.AppError("WhisperX returned non-monotonic word timing.")
                previous_end = end
                uncertain = uncertain or start == end
                midpoint = (start + end) / 2
                source = next((s for s in result["segments"] if s["start"] <= midpoint <= s["end"]), {})  # ty: ignore[possibly-unresolved-reference]  # bound in either saved branch
                # Alignment score is not ASR confidence. Only the source segment's
                # recognition log probability can flag low-confidence speech here.
                words.append({"start": start, "end": end, "text": " " + text,
                    "unclear": bool(source.get("avg_logprob", 0) < -1.0),
                    "timing_uncertain": uncertain,
                    "alignment_score": float(word["score"]) if word.get("score") is not None else None,
                    "repetition_suspected": False})
        del model
        gc.collect()
        progress.complete(record=bool(words) and not raw_alignment)
        return words


def recognize_mlx(audio: Audio, models_dir: Path, language: str, vocabulary: str) -> list[MlxWord]:
    import mlx_whisper
    words: list[MlxWord] = []
    duration = len(audio) / 16000
    step = 26
    # Two seconds on each side protect words at chunk boundaries. Midpoint selection
    # removes the duplicate overlap; no fixed dstack-specific vocabulary is injected.
    for central in range(0, max(1, int(duration + 0.999)), step):
        lo, hi = max(0, central - 2), min(duration, central + step + 2)
        core.say(f"  Transcription: {core.clock(central)} / {core.clock(duration)}")
        # mlx_whisper does not annotate its result.
        result = cast(MlxTranscription, mlx_whisper.transcribe(
            audio[int(lo * 16000):int(hi * 16000)],
            path_or_hf_repo=str(models_dir / "whisper"),
            language=None if language == "auto" else language,
            verbose=None, word_timestamps=True, condition_on_previous_text=False,
            initial_prompt=vocabulary or None, temperature=(0.0, 0.2, 0.4),
            hallucination_silence_threshold=2.0))
        if (context := CURRENT_LOCAL.get()) is not None:
            context.setdefault("raw_recognition", []).append({"start": lo, "end": hi, "result": result})
        for segment in result["segments"]:
            suspicious = segment.get("compression_ratio", 0) > 2.8
            if segment.get("no_speech_prob", 0) > 0.8 and segment.get("avg_logprob", 0) < -0.7:
                continue
            for word in segment.get("words", []):
                start, end = float(word["start"]) + lo, float(word["end"]) + lo
                midpoint = (start + end) / 2
                if not central <= midpoint < min(duration + .001, central + step):
                    continue
                text = word["word"]
                if not text.strip():
                    continue
                probability = float(word.get("probability", 1))
                words.append({"start": start, "end": end, "text": text,
                              "probability": probability,
                              "unclear": probability < 0.20,
                              "repetition_suspected": bool(suspicious)})
    # Release the cached Whisper weights before the next recording.
    from mlx_whisper.transcribe import ModelHolder
    ModelHolder.model = None
    gc.collect()
    import mlx.core as mx
    mx.clear_cache()
    return words


def assign_speakers(words: Sequence[Word], intervals: Sequence[VoiceInterval]) -> list[AnyTurn]:
    """Use actual voice intervals; never infer a speaker from the meaning of a reply."""
    labels = sorted({i["speaker"] for i in intervals})
    turns: list[AnyTurn] = []
    previous: int | None = None
    # Ordered intervals avoid a quadratic scan on long meetings.
    position = 0
    for word in sorted(words, key=lambda w: w["start"]):
        start, end = word["start"], max(word["end"], word["start"] + .02)
        while position < len(intervals) and intervals[position]["end"] < start - 1:
            position += 1
        candidates: list[VoiceInterval] = []
        for interval in intervals[position:]:
            if interval["start"] > end + 1:
                break
            if interval["end"] >= start - 1:
                candidates.append(interval)
        scores = {label: 0.0 for label in labels}
        for interval in candidates:
            scores[interval["speaker"]] += max(0, min(end, interval["end"]) - max(start, interval["start"]))
        ordered = sorted(scores, key=cast("Callable[[int], float]", scores.get), reverse=True)  # every key is present
        if not ordered or scores[ordered[0]] <= 0:
            label, uncertain = None, True
        else:
            label = ordered[0]
            overlap = len(ordered) > 1 and scores[ordered[1]] >= .30 * (end - start)
            if overlap and previous in ordered[:2] and scores[previous] >= .30 * (end - start):
                label = previous
            uncertain = bool(overlap or scores[label] < .45 * (end - start) or word.get("timing_uncertain"))
        previous = label
        text = word["text"]
        fragment: TurnFragment = {"start": start, "end": end, "text": text,
                                  "uncertain": uncertain, "unclear": bool(word.get("unclear"))}
        if (turns and turns[-1]["speaker"] == label
                and start - turns[-1]["end"] < 2.5 and end - turns[-1]["start"] < 35):
            turns[-1]["text"] += text
            turns[-1]["end"] = end
            # A mixed-confidence turn must not inherit a whole-turn warning.
            turns[-1]["uncertain"] = turns[-1]["uncertain"] and uncertain
            fragments = cast(Turn, turns[-1])["fragments"]  # unintelligible turns join only after this loop
            previous_fragment = fragments[-1]
            if (previous_fragment["uncertain"] == uncertain
                    and previous_fragment["unclear"] == fragment["unclear"]
                    and start - previous_fragment["end"] < .6):
                previous_fragment["text"] += text
                previous_fragment["end"] = end
            else:
                fragments.append(fragment)
        else:
            turns.append({"start": start, "end": end, "speaker": label,
                          "uncertain": uncertain, "text": text, "fragments": [fragment]})
    # Keep speech that Whisper could not decipher visible rather than silently dropping it.
    for interval in intervals:
        if interval["end"] - interval["start"] < .45:
            continue
        if not any(t["end"] > interval["start"] and t["start"] < interval["end"] for t in turns):
            turns.append({**interval, "uncertain": False, "text": "[unintelligible]"})
    turns.sort(key=lambda t: (t["start"], t["end"]))
    for turn in turns:
        if turn.get("fragments"):
            pieces: list[str] = []
            for fragment in cast(Turn, turn)["fragments"]:  # only word turns have fragments
                warnings: list[str] = []
                if fragment["uncertain"] and turn["speaker"] is not None:
                    warnings.append("speaker uncertain")
                if fragment["unclear"]:
                    warnings.append("low-confidence speech")
                raw = fragment["text"]
                if warnings:
                    prefix = " " if raw[:1].isspace() else ""
                    pieces.append(prefix + "[" + "; ".join(warnings) + ": " + raw.strip() + "]")
                else:
                    pieces.append(raw)
            turn["text"] = "".join(pieces).strip()
        else:
            turn["text"] = turn["text"].strip()
    return turns


def speaker_label(number: int) -> str:
    """Convert a one-based internal voice ID to A..Z, AA..AZ, and so on."""
    label = ""
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        label = chr(65 + remainder) + label
    return label


def transcript_text(source: Path, duration: float, turns: Sequence[AnyTurn], provenance: str | None = None,
                    supplements: Sequence[reconciliation.Supplement] | None = None) -> str:
    names = {speaker_label(t["speaker"]): t["speaker_name"] for t in turns
             if t["speaker"] and t.get("speaker_name")}
    name_counts: dict[str, int] = {}
    for name in names.values():
        normalized = " ".join(name.casefold().split())
        name_counts[normalized] = name_counts.get(normalized, 0) + 1
    display = {label: (f"{name} ({label})" if name_counts[" ".join(name.casefold().split())] > 1 else name)
               for label, name in names.items()}
    speaker_description = ("Internal voice IDs follow first voice appearance; supported names are display labels."
                           if names else "Speakers are labeled A, B, C, D, etc. by first voice appearance.")
    lines = ["DETAILED TRANSCRIPT", f"Source file: {source.name}",
             f"Duration: {core.clock(duration)}", "",
             ("Local voice/time anchors. " if provenance else "Automatic Whisper transcription. ")
             + speaker_description,
             "Timestamps are approximate. Speaker attribution may be inaccurate during overlapping speech.",
             "[speaker uncertain: ...] marks only the words with uncertain voice attribution.",
             "[low-confidence speech: ...] retains tentative recognized words for review.",
             "[unintelligible] marks speech with no recognized text. This log has not been manually edited.", ""]
    if provenance:
        lines[4:4] = ["Sources: " + provenance, ""]
    if names:
        lines.extend(["Speaker names (from conversation): "
                      + "; ".join(f"{label} = {name}" for label, name in names.items()), ""])
    for turn in turns:
        who = speaker_label(turn["speaker"]) if turn["speaker"] else "UNKNOWN SPEAKER"
        who = display.get(who, who)
        lines.extend([f"[{core.clock(turn['start'])}–{core.clock(math.ceil(turn['end']))}] {who}", turn["text"], ""])
    if not turns and not supplements:
        lines.append("No intelligible speech detected.")
    for supplement in supplements or []:
        lines.extend(["", "ADDITIONAL SPEECH — EXACT TIME AND SPEAKER UNRESOLVED",
                      f"Audio chunk: {core.clock(supplement['start'])}–{core.clock(supplement['end'])}",
                      supplement["text"], ""])
    return "\n".join(lines).rstrip() + "\n"


class MissingKey(core.AppError):
    """GPT-Transcribe was asked to send audio without an API key."""


def gpt_audio_request(wav_path: Path, key: str, language: str,
                      vocabulary: str) -> GptTranscription:  # ty: ignore[invalid-implicit-return]  # the third attempt returns or raises
    """Transcribe one WAV under the upload limit. Never echo credentials."""
    if not key:
        raise MissingKey("OPENAI_API_KEY is not configured for GPT-Transcribe.")
    if wav_path.stat().st_size > 24_000_000:
        raise core.AppError("Audio chunk exceeds the conservative 24 MB upload limit.")
    languages = ["en", "ru"] if language == "auto" else [language]
    fields = [("model", "gpt-transcribe"), ("response_format", "json")]
    fields.extend(("languages[]", code) for code in languages)
    fields.append(("prompt", "Transcribe the conversation verbatim in its original languages. "
                   "Preserve technical terms. Do not translate or invent speaker identities."))
    for term in re.split(r"[,\r\n]+", vocabulary):
        term = term.strip()
        if term:
            if "<" in term or ">" in term:
                raise core.AppError("Vocabulary keywords must not contain < or >.")
            fields.append(("keywords[]", term))
    boundary = "scribe" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields:
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                      f'\r\n\r\n{value}\r\n').encode("utf-8"))
    parts.extend([(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                   'filename="recording.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode(),
                  wav_path.read_bytes(), f"\r\n--{boundary}--\r\n".encode()])
    request = urllib.request.Request(AUDIO_API_URL, data=b"".join(parts), method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "multipart/form-data; boundary=" + boundary})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=600, context=core.ssl_context()) as response:
                result = json.load(response)
            if not isinstance(result, dict):
                raise core.AppError("GPT-Transcribe returned an invalid transcription response.")
            if (diagnostics := core.CURRENT_RUN.get()) is not None:
                diagnostics.run.setdefault("audio_usage", []).append({
                    **diagnostics.details, "usage": result.get("usage")})
            if not isinstance(result.get("text"), str):
                raise core.AppError("GPT-Transcribe returned an invalid transcription response.")
            usage = result.get("usage") or {}
            core.say(f"  GPT-Transcribe duration usage: {usage.get('seconds', '?')} seconds.")
            return cast(GptTranscription, result)  # checked above: a dict whose text is a string
        except urllib.error.HTTPError as exc:
            core.diagnostic("cloud recognition", f"HTTP {exc.code}", model="gpt-transcribe", attempt=attempt + 1)
            try:
                error = json.loads(exc.read()).get("error", {})
            except (ValueError, OSError):
                error = {}
            finally:
                exc.close()
            code = error.get("code") or "not provided"
            if code in ("insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached"):
                raise core.AppError("GPT-Transcribe API credits or spending limit exhausted.") from None
            if exc.code in (401, 403, 404):
                raise core.AppError(f"GPT-Transcribe access failed (HTTP {exc.code}, code {code}).") from None
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise core.AppError(f"GPT-Transcribe HTTP {exc.code}, code {code}.") from None
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            raise core.AppError("GPT-Transcribe network, timeout, or response error.") from None


def transcribe_gpt(wav_path: Path, cache: Path, settings: Mapping[str, object], key: str, language: str,
                   vocabulary: str, force: bool = False,
                   request_fn: Callable[[Path, str, str, str], GptTranscription] | None = None) -> list[GptChunk]:
    request_fn = request_fn or gpt_audio_request
    legacy, provenance = core.legacy_stage(cache, ["gpt-stage.json"], settings)
    # A legacy gpt-stage.json lists its chunks; each row is checked below.
    cached = {c["index"]: c for c in cast(list[object], (legacy or {}).get("chunks", []))
              if isinstance(c, dict) and type(c.get("index")) is int}
    with wave.open(str(wav_path)) as reader:
        rate, total = reader.getframerate(), reader.getnframes()
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2 or rate != 16000:
            raise core.AppError("GPT input must be mono 16 kHz PCM16 WAV.")
        chunk_frames = rate * AUDIO_CHUNK_SECONDS  # <= 19.2 MB per WAV at the production default.
        count = (total + chunk_frames - 1) // chunk_frames
        complete: list[GptChunk] = []
        for index in range(count):
            start_frame = index * chunk_frames
            end_frame = min(total, start_frame + chunk_frames)
            part_settings = {**settings, "chunk_seconds": AUDIO_CHUNK_SECONDS, "index": index,
                             "start": start_frame / rate, "end": end_frame / rate}
            stage = f"recognition.gpt-transcribe.part-{index + 1:04d}"
            stored = core.artifact_payload(cache, stage, part_settings, force)
            chunk = stored.get("chunk") if isinstance(stored, dict) else None
            if chunk is None and not force:
                chunk = cached.get(index)
                if chunk and core.valid_rows([chunk], text=True):
                    core.save_artifact(cache, stage, part_settings, {"chunk": chunk, "raw": None}, provenance=provenance)
            if (isinstance(chunk, dict) and chunk.get("index") == index and chunk.get("start") == start_frame / rate
                    and chunk.get("end") == end_frame / rate and isinstance(chunk.get("text"), str)):
                core.say(f"  Reusing GPT-Transcribe chunk {index + 1}/{count}.")
            else:
                reader.setpos(start_frame)
                temporary = cache / "tmp"
                temporary.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(prefix="scribe-gpt-", dir=temporary) as tmp:
                    part = Path(tmp) / "audio.wav"
                    with wave.open(str(part), "wb") as writer:
                        writer.setnchannels(1); writer.setsampwidth(2); writer.setframerate(rate)
                        writer.writeframes(reader.readframes(end_frame - start_frame))
                    core.say(f"  GPT-Transcribe: chunk {index + 1}/{count}...")
                    core.processing_stage("cloud recognition", model="gpt-transcribe", part=index + 1,
                                     start=start_frame / rate, end=end_frame / rate)
                    result = request_fn(part, key, language, vocabulary)
                chunk = {"index": index, "start": start_frame / rate, "end": end_frame / rate,
                         "text": result["text"], "languages": result.get("languages", []),
                         "usage": result.get("usage", {})}
                core.save_artifact(cache, stage, part_settings, {"chunk": chunk, "raw": result})
            complete.append(cast(GptChunk, chunk))  # a reused chunk is checked above; a new one is built here
    return complete


def local_checkpoints(cache: Path, settings: RecognitionSettings, args: scribe.Options
                      ) -> tuple[Recognizer, Path, VoicePayload, WordPayload, dict[str, object], RecognitionSettings,
                                 bool, bool]:
    """Independent, deterministic stage variants shared by forecasts and execution."""
    backend = cast(Recognizer, settings["recognizer"]["backend"])  # the pinned manifest identity of whisperx or mlx
    voice_settings: dict[str, object] = {k: settings[k] for k in ("source", "models", "diarization")}
    # The plan's own keys without the two optional ones.
    word_settings = cast(RecognitionSettings, {k: v for k, v in settings.items() if k not in ("diarization", "additional_recognizers")})
    voice_stage = "diarization." + ("nemotron-3" if args.diarization_model == "nemotron" else "community-1")
    voices = core.artifact_payload(cache, voice_stage, voice_settings, args.force)
    words = core.artifact_payload(cache, backend_stage(backend), word_stage_settings(cache, settings), args.force)
    if not args.force and not isinstance(voices, dict):
        old, provenance = core.legacy_stage(cache, ["voices-stage.json"], voice_settings)
        if old and core.valid_rows(old.get("intervals"), speaker=True):
            voices = {"intervals": old["intervals"], "raw": None}
            core.save_artifact(cache, voice_stage, voice_settings, voices, provenance=provenance)
    if not args.force and not isinstance(words, dict):
        old, provenance = core.legacy_stage(cache, [f"words-stage-{backend}.json", "words-stage.json"], word_settings, words=True)
        if old and core.valid_rows(old.get("words"), text=True):
            words = {"words": old["words"], "duration": old.get("duration"),
                     "language_evidence": old.get("language_evidence", {}), "raw": None}
            core.save_artifact(cache, backend_stage(backend), word_stage_settings(cache, settings), words, provenance=provenance)
    voices_ready = not args.force and isinstance(voices, dict) and core.valid_rows(voices.get("intervals"), speaker=True)
    words_ready = not args.force and isinstance(words, dict) and core.valid_rows(words.get("words"), text=True)
    # voices and words are valid payloads only when voices_ready and words_ready say so; callers read them only then.
    return (backend, core.artifact_path(cache, backend_stage(backend), word_stage_settings(cache, settings)),
            cast(VoicePayload, voices or {}), cast(WordPayload, words or {}), voice_settings, word_settings,
            voices_ready, words_ready)


def forecast_local(wav_path: Path, cache: Path, settings: RecognitionSettings, args: scribe.Options) -> None:
    try:
        with wave.open(str(wav_path)) as reader:
            duration = reader.getnframes() / reader.getframerate()
    except (OSError, EOFError, wave.Error):
        core.say("  Initial local estimate unavailable: audio duration could not be read.")
        return
    core.say(f"  Recording duration: {core.clock(duration)}")
    if args.transcription_model == core.ONLINE_MODE:
        core.say("  No local model stages; API recognition/reconciliation/report time is not estimated.")
        return
    plans = [(settings, args.transcription_model)]
    if args.transcription_model == core.ALL_MODE:
        mlx = cast(RecognitionSettings, {k: v for k, v in settings.items() if k != "additional_recognizers"})  # the plan's other keys
        mlx["recognizer"] = settings["additional_recognizers"]["mlx"]
        plans.append((mlx, "mlx"))
    jobs, reused, unestimated = [], [], []
    for i, (configuration, _) in enumerate(plans):
        backend, _, _, _, _, _, voices_ready, words_ready = local_checkpoints(cache, configuration, args)
        if i == 0:
            name = "Nemotron 3" if args.diarization_model == "nemotron" else "Community-1"
            if voices_ready:
                reused.append(name)
            elif args.diarization_model == "nemotron":
                jobs.append((name, stage_progress.timing_key("nemotron", diarization_spec("nemotron")["identity"])))
            else:
                unestimated.append(name)
        name = "WhisperX recognition + alignment" if backend == "whisperx" else "MLX recognition"
        if words_ready:
            reused.append(name)
        else:
            jobs.append((name, stage_progress.recognition_timing_key(backend + ".total", backend, args.language, args.vocabulary)))
    core.say("  Local stages to execute: " + (", ".join(name for name, _ in jobs) + (", " if jobs and unestimated else "") + ", ".join(unestimated) or "none"))
    core.say("  Reusing local checkpoints: " + (", ".join(reused) or "none"))
    estimates: list[stage_progress.TimingEstimate] = []
    for name, key in jobs:
        estimate = timing.estimate(key, duration) if (timing := stage_progress.CURRENT_TIMING.get()) else None
        if estimate:
            estimates.append(estimate)
        else:
            unestimated.append(name)
    if estimates:
        low, high = sum(e["low"] for e in estimates), sum(e["high"] for e in estimates)
        label = "Estimated local processing time" if not unestimated else "Estimated known local stages only"
        core.say(f"  {label}: ~{stage_progress.approximate_time(low)}–{stage_progress.approximate_time(high)} (comparable successful runs on this machine).")
    if unestimated:
        core.say("  No comparable timing history for: " + ", ".join(unestimated) + ". Live ETA will use observed progress when available.")
    elif not jobs:
        core.say("  No local model computation needed; reused stages add no forecast time.")
    core.say("  API/reconciliation/report time and audio extraction are not included in the local estimate.")


def local_recognition(wav_path: Path, cache: Path, settings: RecognitionSettings, args: scribe.Options, *,
                      voice_intervals: list[VoiceInterval] | None = None) -> LocalRecognition:
    """Save successful backend payloads before proceeding to dependent stages."""
    backend, _, voices, words, voice_settings, word_settings, voices_ready, words_ready = local_checkpoints(cache, settings, args)
    context: LocalContext = {"cache": cache, "word_settings": word_settings, "force": args.force}
    token = CURRENT_LOCAL.set(context)
    try:
        with wave.open(str(wav_path)) as reader:
            duration = reader.getnframes() / reader.getframerate()
            if not reader.getnframes():
                raise core.AppError("The audio track is empty.")
            if not words_ready:
                import numpy as np
                audio = np.frombuffer(reader.readframes(reader.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        if voice_intervals is not None:
            intervals = voice_intervals
            core.say("  Reusing voice intervals from the current comparison run.")
        elif voices_ready:
            intervals = voices["intervals"]
            core.say(f"  Reusing {args.diarization_model} automatic diarization: {len({v['speaker'] for v in intervals})} voice(s).")
        else:
            core.processing_stage("diarization")
            intervals = diarize(wav_path, args.models_dir, args.diarization_model)
            if not core.valid_rows(intervals, speaker=True):
                raise core.AppError("Invalid diarization intervals.")
            voice_stage = "diarization." + ("nemotron-3" if args.diarization_model == "nemotron" else "community-1")
            core.save_artifact(cache, voice_stage, voice_settings,
                          {"intervals": intervals, "raw": context.get("raw_diarization")})
        if words_ready:
            recognized = words["words"]
            core.say(f"  Reusing saved {backend} words.")
        else:
            core.processing_stage("local recognition", model=backend)
            evidence: LanguageEvidenceRecord = {}
            recognized = recognize(audio, args.models_dir, args.language, args.vocabulary,  # ty: ignore[possibly-unresolved-reference]  # read above when not words_ready
                                   backend, voice_intervals=intervals, evidence=evidence) if intervals else []
            if not core.valid_rows(recognized, text=True):
                raise core.AppError("Invalid recognized words.")
            core.save_artifact(cache, backend_stage(backend), word_stage_settings(cache, settings),
                          {"duration": duration, "words": recognized, "language_evidence": evidence,
                           "raw": context.get("raw_alignment" if backend == "whisperx" else "raw_recognition")})
        turns = assign_speakers(recognized, intervals)
        result: LocalRecognition = {"duration": duration, "words": recognized, "voices": intervals, "turns": turns}
        core.save_artifact(cache, "materialization." + backend + "-anchors",
                      {"words": core.json_identity(recognized), "voices": core.json_identity(intervals), "renderer": 1}, result)
        return result
    finally:
        CURRENT_LOCAL.reset(token)
