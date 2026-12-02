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
import wave
from contextvars import ContextVar
from numbers import Real
from pathlib import Path

import core
import media_input
import stage_progress

AUDIO_API_URL = "https://api.openai.com/v1/audio/transcriptions"

AUDIO_CHUNK_SECONDS = 600

CURRENT_LOCAL = ContextVar("scribe_local", default=None)


def word_stage_settings(cache, settings):
    words = {k: v for k, v in settings.items() if k not in ("diarization", "additional_recognizers")}
    backend = settings["recognizer"]["backend"]
    if backend == "whisperx":
        words = asr_stage_settings(words)
        raw = core.load_artifact(core.artifact_path(cache, "recognition.whisperx-turbo", words))
        return {"recognition": words, "asr": raw["payload_sha256"] if raw else None,
                "aligners": {"paths": core.model_manifest()["whisperx"]["alignment"],
                             "revisions": core.model_manifest()["whisperx"]["identity"].get("alignment_revisions")}, "normalizer": 1}
    return words


def asr_stage_settings(settings):
    return {**settings, "recognizer": {k: v for k, v in settings["recognizer"].items()
                                      if k != "alignment_revisions"}}


def backend_stage(backend):
    return "alignment.whisperx-turbo" if backend == "whisperx" else "recognition.mlx-turbo"


def extract_audio(source, wav_path):
    command = [media_input.ffmpeg_executable(), "-nostdin", "-hide_banner", "-loglevel", "error",
               "-abort_on", "empty_output_stream", "-y", "-i", str(source), "-map", "0:a:0", "-vn",
               "-ac", "1", "-ar", "16000",
               "-c:a", "pcm_s16le", str(wav_path)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise core.AppError("FFmpeg could not read the first audio track:\n" + result.stderr[-2500:])


def diarize(wav_path, models_dir, backend="nemotron"):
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
        if CURRENT_LOCAL.get() is not None:
            CURRENT_LOCAL.get()["raw_diarization"] = payload
        intervals = []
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
        mapping = {}
        for interval in intervals:
            mapping.setdefault(interval["speaker"], len(mapping) + 1)
        for interval in intervals:
            interval["speaker"] = mapping[interval["speaker"]]
        core.say(f"  Nemotron 3 detected {len(mapping)} voice(s), {len(intervals)} speech interval(s) "
            f"in {time.monotonic() - started:.2f}s.")
        progress.complete()
        return intervals


def diarization_spec(backend):
    return core.model_manifest()["diarization" if backend == "nemotron" else "community_diarization"]


def diarize_community(wav_path, models_dir):
    import numpy as np
    import torch
    from whisperx.diarize import DiarizationPipeline
    spec = diarization_spec("community-1")
    torch.set_num_threads(4)
    with wave.open(str(wav_path)) as reader:
        audio = np.frombuffer(reader.readframes(reader.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    core.say("  Speaker diarization: Community-1, automatic count, CPU...")
    started = time.monotonic()
    pipeline = DiarizationPipeline(model_name=str(models_dir / spec["model"]), device="cpu")
    frame = pipeline(audio)  # No exact, minimum, or maximum count hint.
    if CURRENT_LOCAL.get() is not None:
        CURRENT_LOCAL.get()["raw_diarization"] = frame.to_dict(orient="records")
    rows = sorted(({"start": float(r.start), "end": float(r.end), "speaker": str(r.speaker)}
                   for r in frame.itertuples()), key=lambda r: (r["start"], r["end"], r["speaker"]))
    mapping = {}
    for row in rows:
        if not (math.isfinite(row["start"]) and math.isfinite(row["end"])
                and 0 <= row["start"] < row["end"] <= len(audio) / 16000 + .05):
            raise core.AppError("Community-1 returned an invalid speaker interval.")
        mapping.setdefault(row["speaker"], len(mapping) + 1)
        row["speaker"] = mapping[row["speaker"]]
    core.say(f"  Community-1 detected {len(mapping)} voice(s), {len(rows)} speech interval(s) "
        f"in {time.monotonic() - started:.2f}s.")
    return rows


def speech_probes(audio, intervals):
    """Up to three disjoint 30-second speech probes, with original span provenance."""
    import numpy as np
    spans = []
    for row in sorted(intervals, key=lambda row: row["start"]):
        start, end = max(0, int(row["start"] * 16000)), min(len(audio), int(row["end"] * 16000))
        if end <= start:
            continue
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    samples, provenance, size, probes = [], [], 0, []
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
                samples, provenance, size = [], [], 0
        if len(probes) == 3:
            break
    if samples and len(probes) < 3:
        probes.append((np.concatenate(samples), provenance))
    return probes


def detect_speech_language(pipeline, probes):
    from whisperx.audio import log_mel_spectrogram
    evidence = []
    for audio, spans in probes:
        features = log_mel_spectrogram(audio, n_mels=pipeline.model.feat_kwargs.get("feature_size", 80),
                                      padding=480000 - len(audio))
        probabilities = pipeline.model.model.detect_language(pipeline.model.encode(features))[0]
        top = [(token[2:-2], float(probability)) for token, probability in probabilities[:5]]
        evidence.append({"spans": spans, "seconds": len(audio) / 16000, "top_languages": top})
        # Operational thresholds, not calibrated correctness probabilities.
        if len(evidence) == 1 and len(audio) >= 160000 and top[0][1] >= .8 and top[0][1] - top[1][1] >= .2:
            break
    totals = {}
    for row in evidence:
        for language, probability in row["top_languages"]:
            totals[language] = totals.get(language, 0) + probability * row["seconds"]
    language = max(totals, key=totals.get)
    disagreement = len({row["top_languages"][0][0] for row in evidence}) > 1
    weak = disagreement or max(row["top_languages"][0][1] for row in evidence) < .8
    result = {"language": language, "weak_or_mixed": weak, "probes": evidence}
    core.say("  WhisperX speech language: " + json.dumps(result, ensure_ascii=False))
    if weak:
        core.diagnostic("language detection", "Weak or conflicting speech-language evidence; using weighted language vote.",
                   evidence=result)
    return result


def recognize(audio, models_dir, language, vocabulary, backend="whisperx", *, voice_intervals=None, evidence=None):
    started = time.monotonic()
    if backend == "mlx":
        with stage_progress.StageProgress("MLX", len(audio) / 16000,
                           stage_progress.recognition_timing_key("mlx.total", backend, language, vocabulary)) as progress:
            progress.phase("Loading / transcribing")
            words = recognize_mlx(audio, models_dir, language, vocabulary)
            progress.complete(record=bool(words))
        return words
    words = recognize_whisperx(audio, models_dir, language, vocabulary, voice_intervals=voice_intervals, evidence=evidence)
    if words and stage_progress.CURRENT_TIMING.get() and (CURRENT_LOCAL.get() is None or CURRENT_LOCAL.get().get("inference")):
        stage_progress.CURRENT_TIMING.get().record(stage_progress.recognition_timing_key("whisperx.total", backend, language, vocabulary),
                                    len(audio) / 16000, time.monotonic() - started)
    return words


def recognize_whisperx(audio, models_dir, language, vocabulary, *, voice_intervals=None, evidence=None):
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
            result = saved["result"]
            if evidence is not None:
                evidence.update(saved.get("language_evidence", {}))
        elif language == "auto":
            progress.phase("Detecting speech language")
            core.processing_stage("language detection", model="WhisperX Turbo")
            detection = detect_speech_language(model, probes)
            language = detection["language"]
            if evidence is not None:
                evidence.update(detection)
        progress.phase("Detecting speech / transcribing")
        core.processing_stage("local recognition", model="WhisperX Turbo", language=language)
        if not saved:
            if context:
                context["inference"] = True
            result = model.transcribe(audio, batch_size=4, language=language, task="transcribe", progress_callback=progress.callback)
            if context:
                core.save_artifact(context["cache"], "recognition.whisperx-turbo", asr_settings,
                              {"result": result, "language_evidence": evidence or {}})
        progress.phase("Finalizing recognition")
        del model
        gc.collect()
        progress.complete(record=bool(result["segments"]) and not saved)
    if not result["segments"]:
        return []
    detected = result["language"]
    if detected not in spec["alignment"]:
        raise core.AppError(f"WhisperX word alignment is prepared for English and Russian, not '{detected}'. "
                       "Use --transcription-model mlx or gpt-transcribe-online.")
    with stage_progress.StageProgress("WhisperX alignment", duration,
                       stage_progress.recognition_timing_key("whisperx.align", "whisperx", detected, vocabulary)) as progress:
        try:
            nltk.data.find("tokenizers/punkt_tab/" + ("english" if detected == "en" else "russian") + "/")
        except LookupError:
            raise core.AppError("WhisperX tokenizer data is unavailable. Run --setup online first.") from None
        core.processing_stage("word alignment", language=detected, model="WhisperX Turbo")
        core.say(f"  Aligning WhisperX words: {detected}...")
        progress.phase("Loading alignment model")
        alignment_settings = word_stage_settings(context["cache"], asr_settings) if context else None
        raw_alignment = core.artifact_payload(context["cache"], "alignment.whisperx-turbo.raw", alignment_settings,
                                         context["force"]) if context else None
        model = None
        if isinstance(raw_alignment, dict) and isinstance(raw_alignment.get("result", {}).get("segments"), list):
            aligned = raw_alignment["result"]
            core.say("  Reusing raw WhisperX alignment.")
        else:
            if context:
                context["inference"] = True
            model, metadata = load_align_model(detected, "cpu",
                model_name=str(models_dir / spec["alignment"][detected]), model_cache_only=True)
            progress.phase("Aligning words")
            aligned = align(result["segments"], model, metadata, audio, "cpu", return_char_alignments=False, progress_callback=progress.callback)
            if context:
                core.save_artifact(context["cache"], "alignment.whisperx-turbo.raw", alignment_settings, {"result": aligned})
        if context:
            context["raw_alignment"] = aligned
        progress.phase("Finalizing word timestamps")
        words = []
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
                source = next((s for s in result["segments"] if s["start"] <= midpoint <= s["end"]), {})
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


def recognize_mlx(audio, models_dir, language, vocabulary):
    import mlx_whisper
    words = []
    duration = len(audio) / 16000
    step = 26
    # Two seconds on each side protect words at chunk boundaries. Midpoint selection
    # removes the duplicate overlap; no fixed dstack-specific vocabulary is injected.
    for central in range(0, max(1, int(duration + 0.999)), step):
        lo, hi = max(0, central - 2), min(duration, central + step + 2)
        core.say(f"  Transcription: {core.clock(central)} / {core.clock(duration)}")
        result = mlx_whisper.transcribe(
            audio[int(lo * 16000):int(hi * 16000)],
            path_or_hf_repo=str(models_dir / "whisper"),
            language=None if language == "auto" else language,
            verbose=None, word_timestamps=True, condition_on_previous_text=False,
            initial_prompt=vocabulary or None, temperature=(0.0, 0.2, 0.4),
            hallucination_silence_threshold=2.0)
        if CURRENT_LOCAL.get() is not None:
            CURRENT_LOCAL.get().setdefault("raw_recognition", []).append({"start": lo, "end": hi, "result": result})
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


def assign_speakers(words, intervals):
    """Use actual voice intervals; never infer a speaker from the meaning of a reply."""
    labels = sorted({i["speaker"] for i in intervals})
    turns, previous = [], None
    # Ordered intervals avoid a quadratic scan on long meetings.
    position = 0
    for word in sorted(words, key=lambda w: w["start"]):
        start, end = word["start"], max(word["end"], word["start"] + .02)
        while position < len(intervals) and intervals[position]["end"] < start - 1:
            position += 1
        candidates = []
        for interval in intervals[position:]:
            if interval["start"] > end + 1:
                break
            if interval["end"] >= start - 1:
                candidates.append(interval)
        scores = {label: 0.0 for label in labels}
        for interval in candidates:
            scores[interval["speaker"]] += max(0, min(end, interval["end"]) - max(start, interval["start"]))
        ordered = sorted(scores, key=scores.get, reverse=True)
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
        fragment = {"start": start, "end": end, "text": text,
                    "uncertain": uncertain, "unclear": bool(word.get("unclear"))}
        if (turns and turns[-1]["speaker"] == label
                and start - turns[-1]["end"] < 2.5 and end - turns[-1]["start"] < 35):
            turns[-1]["text"] += text
            turns[-1]["end"] = end
            # A mixed-confidence turn must not inherit a whole-turn warning.
            turns[-1]["uncertain"] = turns[-1]["uncertain"] and uncertain
            fragments = turns[-1]["fragments"]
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
            pieces = []
            for fragment in turn["fragments"]:
                warnings = []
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


def speaker_label(number):
    """Convert a one-based internal voice ID to A..Z, AA..AZ, and so on."""
    label = ""
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        label = chr(65 + remainder) + label
    return label


def transcript_text(source, duration, turns, provenance=None, supplements=None):
    names = {speaker_label(t["speaker"]): t["speaker_name"] for t in turns
             if t["speaker"] and t.get("speaker_name")}
    name_counts = {}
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


def gpt_audio_request(wav_path, key, language, vocabulary):
    """Transcribe one WAV under the upload limit. Never echo credentials."""
    if not key:
        raise core.AppError("OPENAI_API_KEY is not configured for GPT-Transcribe.")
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
    parts = []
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
            if core.CURRENT_RUN.get() is not None:
                core.CURRENT_RUN.get().run.setdefault("audio_usage", []).append({
                    **core.CURRENT_RUN.get().details, "usage": result.get("usage")})
            if not isinstance(result.get("text"), str):
                raise core.AppError("GPT-Transcribe returned an invalid transcription response.")
            usage = result.get("usage") or {}
            core.say(f"  GPT-Transcribe duration usage: {usage.get('seconds', '?')} seconds.")
            return result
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


def transcribe_gpt(wav_path, cache, settings, key, language, vocabulary, force=False,
                   request_fn=None):
    request_fn = request_fn or gpt_audio_request
    legacy, provenance = core.legacy_stage(cache, ["gpt-stage.json"], settings)
    cached = {c["index"]: c for c in (legacy or {}).get("chunks", [])
              if isinstance(c, dict) and type(c.get("index")) is int}
    with wave.open(str(wav_path)) as reader:
        rate, total = reader.getframerate(), reader.getnframes()
        if reader.getnchannels() != 1 or reader.getsampwidth() != 2 or rate != 16000:
            raise core.AppError("GPT input must be mono 16 kHz PCM16 WAV.")
        chunk_frames = rate * AUDIO_CHUNK_SECONDS  # <= 19.2 MB per WAV at the production default.
        count = (total + chunk_frames - 1) // chunk_frames
        complete = []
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
            complete.append(chunk)
    return complete


def local_checkpoints(cache, settings, args):
    """Independent, deterministic stage variants shared by forecasts and execution."""
    backend = settings["recognizer"]["backend"]
    voice_settings = {k: settings[k] for k in ("source", "models", "diarization")}
    word_settings = {k: v for k, v in settings.items() if k not in ("diarization", "additional_recognizers")}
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
    return (backend, core.artifact_path(cache, backend_stage(backend), word_stage_settings(cache, settings)),
            voices or {}, words or {}, voice_settings, word_settings, voices_ready, words_ready)


def forecast_local(wav_path, cache, settings, args):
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
        mlx = {k: v for k, v in settings.items() if k != "additional_recognizers"}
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
    estimates = []
    for name, key in jobs:
        estimate = stage_progress.CURRENT_TIMING.get().estimate(key, duration) if stage_progress.CURRENT_TIMING.get() else None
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


def local_recognition(wav_path, cache, settings, args, *, voice_intervals=None):
    """Save successful backend payloads before proceeding to dependent stages."""
    backend, _, voices, words, voice_settings, word_settings, voices_ready, words_ready = local_checkpoints(cache, settings, args)
    context = {"cache": cache, "word_settings": word_settings, "force": args.force}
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
            evidence = {}
            recognized = recognize(audio, args.models_dir, args.language, args.vocabulary,
                                   backend, voice_intervals=intervals, evidence=evidence) if intervals else []
            if not core.valid_rows(recognized, text=True):
                raise core.AppError("Invalid recognized words.")
            core.save_artifact(cache, backend_stage(backend), word_stage_settings(cache, settings),
                          {"duration": duration, "words": recognized, "language_evidence": evidence,
                           "raw": context.get("raw_alignment" if backend == "whisperx" else "raw_recognition")})
        turns = assign_speakers(recognized, intervals)
        result = {"duration": duration, "words": recognized, "voices": intervals, "turns": turns}
        core.save_artifact(cache, "materialization." + backend + "-anchors",
                      {"words": core.json_identity(recognized), "voices": core.json_identity(intervals), "renderer": 1}, result)
        return result
    finally:
        CURRENT_LOCAL.reset(token)
