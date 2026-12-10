"""Run: data/.venv/bin/python3 -I -B -m unittest discover -s tests -t . -v

No API key, network, ML models or billable requests are needed for these checks.
"""
import email.message
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import threading
from typing import cast
import unittest
from unittest.mock import patch
import urllib.error
import wave

import core
import model_setup
import openai_api
import recognition
import reconciliation
import recording_pipeline
import report_html
import scribe as app
import summarization
import time
import urllib.request
from tests import parse_options, runtime_paths, seed_final, summary_answers


class AppTests(unittest.TestCase):
    def setUp(self):
        final = patch.object(reconciliation, "fuse_transcripts", side_effect=lambda chunks, turns, *a, **k: (turns, []))
        final.start()
        self.addCleanup(final.stop)
        metadata = patch.object(report_html, "extract_report_metadata", return_value={"topic": "Test conversation.", "roles": {}})
        metadata.start()
        self.addCleanup(metadata.stop)

    def test_saved_model_path_uses_home_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "home"
            with patch.object(Path, "home", return_value=home):
                self.assertEqual(core.portable_model_path(home / "project/models"),
                                 "~/project/models")
                self.assertEqual(core.portable_model_path(root / "shared/models"),
                                 str(root / "shared/models"))

    def test_file_selection_and_output_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            with self.assertRaisesRegex(core.AppError, "data"):
                app.collect_files([], root)
            data = root / "data"
            data.mkdir()
            with self.assertRaisesRegex(core.AppError, "No MKV"):
                app.collect_files([], root)
            a, b = data / "recording 1.mkv", data / "recording 2.MKV"
            outside = root / "explicit input.mkv"
            a.touch(); b.touch(); outside.touch(); (data / "ignore.mp4").touch()
            (data / "nested").mkdir(); (data / "nested/ignore.mkv").touch()
            self.assertEqual(set(app.collect_files([], root)), {a, b})
            self.assertEqual(app.collect_files([str(b), str(a), str(b)], root), [b, a])
            self.assertEqual(app.collect_files([str(outside)], root), [outside])
            with patch.object(Path, "cwd", return_value=root):
                self.assertEqual(recording_pipeline.output_paths(a), (data / "recording 1.log.md", data / "recording 1.summary.html"))

    def test_bare_names_search_data_and_movies_and_explicit_paths_use_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cwd, home = root / "launch directory", root / "home"
            data, movies = cwd / "data", home / "Movies"
            data.mkdir(parents=True); movies.mkdir(parents=True)
            local, movie, explicit = data / "local.mkv", movies / "movie.mkv", cwd / "current.mkv"
            for path in (local, movie, explicit):
                path.touch()
            with patch.object(Path, "home", return_value=home):
                self.assertEqual(app.collect_files(["local.mkv", "movie.mkv", "local.mkv"], cwd), [local, movie])
                self.assertEqual(app.collect_files(["./current.mkv", "data/local.mkv"], cwd), [explicit, local])
                with self.assertRaisesRegex(core.AppError, "Searched:.*data.*Movies"):
                    app.collect_files(["current.mkv"], cwd)
                (movies / "local.mkv").touch()
                with self.assertRaisesRegex(core.AppError, "Ambiguous filename"):
                    app.collect_files(["local.mkv"], cwd)
                (movies / "local.mkv").unlink()
                (movies / "local.mkv").symlink_to(local)
                self.assertEqual(app.collect_files(["local.mkv"], cwd), [local])
            with patch.object(Path, "cwd", return_value=cwd):
                self.assertEqual(recording_pipeline.output_paths(movie), (data / "movie.log.md", data / "movie.summary.html"))
                custom = root / "custom outputs"
                self.assertEqual(recording_pipeline.output_paths(movie, custom), (custom / "movie.log.md", custom / "movie.summary.html"))

    def test_input_directory_scans_only_mkv_files_and_deduplicates_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            recordings = root / "meeting recordings"
            recordings.mkdir()
            first, second = recordings / "a.mkv", recordings / "b.MKV"
            first.touch(); second.touch()
            (recordings / "alias.mkv").symlink_to(first)
            (recordings / "ignore.mp4").touch()
            (recordings / "nested.mkv").mkdir()
            (recordings / "nested.mkv/ignore.mkv").touch()
            (root / "data").mkdir(); (root / "data/other.mkv").touch()
            home_relative = Path("~") / os.path.relpath(recordings, Path.home())
            for selected in (recordings, Path("meeting recordings"), home_relative):
                with self.subTest(selected=selected):
                    self.assertEqual(app.collect_files([], root, selected), [first, second])

    def test_input_directory_errors_precede_processing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty, regular = root / "empty", root / "recording.mkv"
            empty.mkdir(); regular.touch()
            (empty / "nested").mkdir(); (empty / "nested/hidden.mkv").touch()
            for directory, message in ((root / "missing", "Input directory"),
                                       (regular, "not a directory"), (empty, "No MKV")):
                with self.subTest(directory=directory), patch.object(core, "load_env"), \
                        patch.object(model_setup, "ensure_models") as models, \
                        patch.object(recording_pipeline, "process_file") as process, \
                        patch.object(urllib.request, "urlopen", side_effect=AssertionError("Network forbidden")):
                    with self.assertRaisesRegex(core.AppError, message):
                        app.main(["--input-dir", str(directory)])
                    models.assert_not_called(); process.assert_not_called()

    def test_input_directory_and_explicit_file_selection_are_mutually_exclusive(self):
        for options in (["--input-dir", "recordings", "-f", "meeting.mkv"],
                        ["-f", "meeting.mkv", "--input-dir", "recordings"]):
            with self.subTest(options=options), patch("sys.stderr", new=io.StringIO()), \
                    self.assertRaises(SystemExit):
                app.build_parser().parse_args(options)

    def test_input_directory_does_not_change_default_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            recordings = root / "recordings"
            recordings.mkdir(); (recordings / "meeting.mkv").touch()
            with patch.object(core, "load_env"), patch.object(Path, "cwd", return_value=root), \
                    patch.object(recording_pipeline, "process_file") as process:
                self.assertEqual(app.main(["--input-dir", "recordings",
                                          "--transcription-model", "gpt-transcribe-online",
                                          "--summarize-model", "none"]), 0)
            source, args, _ = process.call_args.args
            self.assertEqual(source, recordings / "meeting.mkv")
            self.assertEqual(args.output_dir, root / "data")

    def test_input_directory_can_share_outputs_and_skip_completed_recordings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            recordings = root / "Movies"
            recordings.mkdir()
            sources = [recordings / "first.mkv", recordings / "second.MKV"]
            for source in sources:
                source.write_bytes(b"original recording")
            options = ["--input-dir", str(recordings), "--output-dir", str(recordings),
                       "--transcription-model", "gpt-transcribe-online",
                       "--report-tabs", "1", "transcript"]
            chunks = [{"index": 0, "start": 0, "end": 2, "text": "Meeting words."}]
            with runtime_paths(cache_dir=root / "cache"), \
                    patch.object(core, "load_env"), patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-key"}), \
                    patch.object(recognition, "extract_audio"), patch.object(recognition, "transcribe_gpt", return_value=chunks) as gpt, \
                    patch.object(summarization, "summarize", side_effect=summary_answers("Meeting summary.")) as summary, \
                    patch.object(model_setup, "ensure_models") as models:
                self.assertEqual(app.main(options), 0)
            self.assertEqual(gpt.call_count, 1); self.assertEqual(summary.call_count, 2)
            models.assert_not_called()
            outputs = [path for source in sources for path in recording_pipeline.output_paths(source, recordings)]
            for source in sources:
                self.assertEqual(source.read_bytes(), b"original recording")
                log, report = recording_pipeline.output_paths(source, recordings)
                self.assertIn("Meeting words.", log.read_text())
                self.assertIn("Meeting summary.", report.read_text())
                self.assertIn('id="tab-transcript"', report.read_text())
            before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in outputs]
            with patch.object(core, "load_env"), patch.dict(os.environ, {"OPENAI_API_KEY": ""}), \
                    patch.object(recording_pipeline, "process_file") as process, patch.object(model_setup, "ensure_models") as models, \
                    patch.object(urllib.request, "urlopen", side_effect=AssertionError("Network forbidden")):
                self.assertEqual(app.main(options), 0)
            process.assert_not_called(); models.assert_not_called()
            self.assertEqual(before, [(path.read_bytes(), path.stat().st_mtime_ns) for path in outputs])

    def test_env_is_data_and_environment_wins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"OPENAI_MODEL": "existing"}, clear=True):
            p = Path(tmp) / ".env"
            p.write_text('OPENAI_MODEL=ignored\nOPENAI_API_KEY="local-example"\nBAD=$(touch /tmp/no)\n')
            core.load_env(p)
            self.assertEqual(os.environ["OPENAI_MODEL"], "existing")
            self.assertEqual(os.environ["OPENAI_API_KEY"], "local-example")
            self.assertEqual(os.environ["BAD"], "$(touch /tmp/no)")

    def test_main_routes_movies_input_to_launch_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cwd, home = root / "launch", root / "home"
            cwd.mkdir(); (home / "Movies").mkdir(parents=True)
            movie = home / "Movies/recording.mkv"
            movie.touch()
            with patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-key"}), \
                    patch.object(core, "load_env"), \
                    patch.object(Path, "cwd", return_value=cwd), \
                    patch.object(Path, "home", return_value=home), \
                    patch.object(recording_pipeline, "process_file") as process:
                self.assertEqual(app.main(["-f", "recording.mkv", "--summary-only"]), 0)
                process.assert_called_once()
                source, args, _ = process.call_args.args
                self.assertEqual(source, movie)
                self.assertEqual(args.output_dir, cwd / "data")

    def test_voice_numbers_are_used_without_semantic_reassignment(self):
        intervals: list[recognition.VoiceInterval] = [{"start": 0, "end": 2, "speaker": 1}, {"start": 2, "end": 4, "speaker": 2}]
        words = cast(list[recognition.Word], [{"start": .2, "end": 1, "text": " Answer.", "unclear": False},
                 {"start": 2.2, "end": 3, "text": " Question?", "unclear": False}])
        turns = recognition.assign_speakers(words, intervals)
        self.assertEqual([t["speaker"] for t in turns], [1, 2])
        text = recognition.transcript_text(Path("example.mkv"), 4, turns)
        self.assertIn("] A\n", text)
        self.assertIn("] B\n", text)
        self.assertNotIn("SPEAKER 1", text)
        self.assertEqual([recognition.speaker_label(n) for n in (1, 2, 3, 4, 26, 27)],
                         ["A", "B", "C", "D", "Z", "AA"])
        self.assertNotIn("#", text)

    def test_overlap_is_marked_and_unrecognized_turn_not_dropped(self):
        intervals: list[recognition.VoiceInterval] = [{"start": 0, "end": 2, "speaker": 1}, {"start": .2, "end": 1, "speaker": 2},
                     {"start": 5, "end": 6, "speaker": 2}]
        turns = recognition.assign_speakers(cast(list[recognition.Word], [{"start": .3, "end": .7, "text": "Yes", "unclear": False}]), intervals)
        self.assertTrue(turns[0]["uncertain"])
        self.assertTrue(any(t["start"] == 5 and t["text"] == "[unintelligible]" for t in turns))

    def test_one_uncertain_word_does_not_mark_a_whole_turn(self):
        intervals: list[recognition.VoiceInterval] = [{"start": 0, "end": 3, "speaker": 1},
                     {"start": 1, "end": 1.5, "speaker": 2}]
        words = cast(list[recognition.Word], [{"start": .1, "end": .6, "text": "Clear beginning", "unclear": False},
                 {"start": 1.1, "end": 1.3, "text": " maybe", "unclear": True},
                 {"start": 2, "end": 2.5, "text": " clear ending.", "unclear": False}])
        turns = recognition.assign_speakers(words, intervals)
        self.assertEqual(len(turns), 1)
        self.assertFalse(turns[0]["uncertain"])
        self.assertEqual(turns[0]["text"],
            "Clear beginning [speaker uncertain; low-confidence speech: maybe] clear ending.")
        text = recognition.transcript_text(Path("example.mkv"), 3, turns)
        self.assertIn("] A\nClear beginning", text)
        self.assertNotIn("possible overlap / uncertain", text)
        self.assertNotIn("[unintelligible]\n", text)

    def test_tentative_recognized_words_are_retained(self):
        words = cast(list[recognition.Word], [{"start": 0, "end": .5, "text": "name", "unclear": True},
                 {"start": .5, "end": 1, "text": " afterwards", "unclear": False}])
        turns = recognition.assign_speakers(words, [{"start": 0, "end": 2, "speaker": 1}])
        self.assertEqual(turns[0]["text"], "[low-confidence speech: name] afterwards")

    def response(self, value):
        return io.BytesIO(json.dumps(value).encode())

    def stream(self, value, deltas=()):
        events = [{"type": "response.created"}] + [
            {"type": "response.output_text.delta", "delta": delta} for delta in deltas]
        kind = "response.completed" if value.get("status") == "completed" else "response.incomplete"
        events.append({"type": kind, "response": value})
        return io.BytesIO("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())

    def test_api_request_contract_and_output_extraction(self):
        seen = []
        def fake(request, **kwargs):
            seen.append(request)
            return self.stream({"status": "completed", "output": [
                {"type": "reasoning", "summary": []},
                {"type": "message", "content": [{"type": "output_text", "text": "Conversation outcome."}]}],
                "usage": {"input_tokens": 100, "output_tokens": 200}})
        with patch.object(urllib.request, "urlopen", fake):
            self.assertEqual(openai_api.api_request("unit-test-key", "gpt-6.1-sol", "high", "Prompt", "Text"), "Conversation outcome.")
        payload = json.loads(seen[0].data)
        self.assertEqual(seen[0].full_url, "https://api.openai.com/v1/responses")
        self.assertEqual(payload["reasoning"], {"effort": "high"})
        self.assertFalse(payload["store"])
        self.assertTrue(payload["stream"])
        self.assertEqual(payload["input"], "Text")
        self.assertNotIn("temperature", payload)

    def test_incomplete_or_empty_api_response_not_saved_as_success(self):
        for value in [{"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
                      {"status": "completed", "output": []}]:
            with self.subTest(value=value), patch.object(urllib.request, "urlopen", return_value=self.stream(value)):
                with self.assertRaises(core.AppError):
                    openai_api.api_request("unit-test-key", "gpt-6.1-sol", "medium", "Prompt", "Text")

    def test_stream_without_final_event_or_with_error_event_fails(self):
        cut = io.BytesIO(b'data: {"type": "response.output_text.delta", "delta": "Part"}\n\n')
        quota = io.BytesIO(b'event: error\ndata: {"type": "error", "code": "insufficient_quota"}\n\n')
        for body, pattern in ((cut, "invalid response"), (quota, "credits")):
            with self.subTest(pattern=pattern), patch.object(urllib.request, "urlopen", return_value=body):
                with self.assertRaisesRegex(core.AppError, pattern):
                    openai_api.api_request("unit-test-key", "gpt-6.1-sol", "medium", "Prompt", "Text")

    def test_stream_progress_estimates_visible_bytes_and_reports_silence(self):
        progress = openai_api.StreamProgress(interval=15, request_bytes=401)
        progress.started = progress.last_event = 100.0
        waiting = progress.line(now=105.0)
        self.assertIn("input tokens pending (~101 submitted)", waiting)
        self.assertIn("output tokens pending · reasoning tokens pending · web calls 0", waiting)
        with patch.object(time, "monotonic", return_value=110.0):
            progress.event({"type": "response.output_text.delta", "delta": "é" * 400})
            progress.event({"type": "response.in_progress", "response": {"usage": None}})
        self.assertIn("output tokens pending (~200 visible)", progress.line(now=112.0))
        self.assertIn("~100 visible tok/s", progress.line(now=112.0))
        self.assertIn("elapsed 00:45", progress.line(now=145.0))
        self.assertIn("no data for 00:35", progress.line(now=145.0))

    def test_web_call_lifecycle_and_usage_snapshots(self):
        progress = openai_api.StreamProgress()
        # The search action carries a query the type does not describe: it must stay out of the progress line.
        search = cast(openai_api.OutputItem, {"id": "ws_1", "type": "web_search_call", "action": {"type": "search", "query": "private text"}})
        opened: openai_api.OutputItem = {"id": "ws_2", "type": "web_search_call", "action": {"type": "open_page"}}
        progress.event({"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning"}})
        self.assertIn("reasoning tokens pending (activity observed)", progress.line())
        progress.event({"type": "response.output_item.added", "output_index": 1, "item": {"type": "web_search_call"}})
        for phase in ("in_progress", "searching", "completed"):
            progress.event({"type": "response.web_search_call." + phase, "output_index": 1, "item_id": "ws_1"})
        progress.event({"type": "response.output_item.done", "output_index": 1, "item": search})
        progress.event({"type": "response.output_item.done", "output_index": 2, "item": opened})
        progress.event({"type": "response.in_progress", "response": {"usage": {"input_tokens": 1234}}})
        self.assertIn("web calls 2 (open_page 1, search 1)", progress.line())
        self.assertIn("input tokens 1,234", progress.line())
        self.assertNotIn("private text", progress.line())
        final = {"status": "completed", "output": [{"type": "reasoning"}, search, opened],
                 "usage": {"input_tokens": 1300, "output_tokens": 400, "total_tokens": 1700,
                           "output_tokens_details": {"reasoning_tokens": 0},
                           "input_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 0}}}
        event = json.dumps({"type": "response.completed", "response": final})
        self.assertEqual(openai_api.read_stream(io.BytesIO(f"data: {event}\n\n".encode()), progress), final)
        line = progress.line(final=True)
        for field in ("OpenAI completed", "input tokens 1,300", "output tokens 400", "reasoning tokens 0",
                      "web calls 2", "total 1,700", "cache read 300", "cache write 0"):
            self.assertIn(field, line)

    def test_incomplete_stream_labels_intermediate_counts(self):
        progress = openai_api.StreamProgress()
        progress.event({"type": "response.in_progress", "response": {
            "output": [{"type": "reasoning"}], "usage": {"output_tokens": 100, "total_tokens": 150}}})
        self.assertIn("reasoning tokens pending (activity observed)", progress.line())
        progress.event({"type": "response.incomplete", "response": {"usage": {"input_tokens": 50}}})
        line = progress.line(final=True)
        self.assertIn("input tokens 50 · output tokens 100 (last reported)", line)
        self.assertIn("reasoning tokens not reported", line)
        self.assertIn("total 150 (last reported)", line)

    def test_progress_while_waiting_for_http_headers_and_on_incomplete_response(self):
        tick = threading.Event()
        lines = []
        def record(line):
            lines.append(line)
            if "OpenAI progress" in line:
                tick.set()
        def connect(*args, **kwargs):
            self.assertTrue(tick.wait(2), "No progress before HTTP headers")
            return self.stream({"status": "incomplete", "usage": {"output_tokens": 90,
                               "output_tokens_details": {"reasoning_tokens": 70}}})
        with patch.object(urllib.request, "urlopen", side_effect=connect), patch.object(core, "say", record), \
                patch.object(openai_api, "PROGRESS_INTERVAL", .02):
            with self.assertRaisesRegex(core.AppError, "incomplete"):
                openai_api.api_request("test-key", "test", "low", "Prompt", "Text")
        self.assertIn("input tokens pending", lines[0])
        self.assertIn("OpenAI incomplete", lines[-1])
        self.assertIn("input tokens not reported", lines[-1])
        self.assertIn("output tokens 90 · reasoning tokens 70", lines[-1])

    def test_stream_progress_prints_at_most_once_per_interval(self):
        lines = []
        body = self.stream({"status": "completed", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "Done."}]}]}, deltas=["Do", "ne."])
        with patch.object(urllib.request, "urlopen", return_value=body), \
                patch.object(openai_api, "PROGRESS_INTERVAL", 3600), \
                patch.object(core, "say", side_effect=lines.append):
            self.assertEqual(openai_api.api_request("unit-test-key", "gpt-6.1-sol", "medium", "Prompt", "Text"), "Done.")
        self.assertFalse([line for line in lines if "OpenAI progress" in line])
        self.assertEqual(len([line for line in lines if "OpenAI completed" in line]), 1)

    def test_credit_error_is_not_retried(self):
        error = urllib.error.HTTPError(openai_api.API_URL, 429, "quota", cast(email.message.Message, {}),
            self.response({"error": {"code": "credit_balance_exhausted"}}))
        with patch.object(urllib.request, "urlopen", side_effect=error) as request, patch.object(time, "sleep") as sleep:
            with self.assertRaisesRegex(core.AppError, "credits"):
                openai_api.api_request("unit-test-key", "gpt-6.1-sol", "medium", "Prompt", "Text")
            request.assert_called_once()
            sleep.assert_not_called()

    def test_malformed_http_error_body_reports_status_without_code(self):
        bodies = {"list": b"[]", "string": b'"quota"', "error string": b'{"error": "quota"}',
                  "error list": b'{"error": ["quota"]}', "numeric code": b'{"error": {"code": 5}}',
                  "not JSON": b"<html>"}
        for name, body in bodies.items():
            with self.subTest(name):
                error = urllib.error.HTTPError(openai_api.API_URL, 400, "bad", cast(email.message.Message, {}),
                                               io.BytesIO(body))
                with patch.object(urllib.request, "urlopen", side_effect=error) as request:
                    with self.assertRaisesRegex(core.AppError, r"^OpenAI HTTP 400, code not provided\. "):
                        openai_api.api_request("unit-test-key", "gpt-6.1-sol", "medium", "Prompt", "Text")
                    request.assert_called_once()

    def test_long_recording_sends_entire_transcript_in_one_request(self):
        text = "BEGIN\n\n" + "word " * 40000 + "\n\nEND_OF_RECORDING"
        calls = []
        def fake(key, model, effort, instructions, data, **kwargs):
            calls.append((instructions, data))
            return '{"summary_1":"Outcome.","summary_10":"Detailed outcome."}'
        result = summarization.summarize(text, "test", "gpt-6.2-sol", "xhigh", call=fake, levels=[1, 10])
        self.assertEqual(result, {1: "Outcome.", 10: "Detailed outcome."})
        self.assertEqual(calls, [(summarization.summary_batch_prompt([1, 10]), text)])

    def test_resume_api_failure_uses_internal_final(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "meeting.mkv"; source.write_bytes(b"input")
            args = parse_options(["-f", str(source),
                                  "--output-dir", str(root / "data"),
                                  "--transcription-model", "mlx", "--report-tabs", "1"])
            args.cache_dir = root / "cache"
            log, summary = recording_pipeline.output_paths(source, args.output_dir)
            seed_final(source, args)
            with patch.object(summarization, "summarize", side_effect=core.AppError("network")), patch.object(recognition, "extract_audio") as extract:
                with self.assertRaises(core.AppError):
                    recording_pipeline.process_file(source, args, "test-key")
                extract.assert_not_called()
            self.assertTrue(log.is_file()); self.assertFalse(summary.exists())
            with patch.object(summarization, "summarize", side_effect=summary_answers("Completed summary")) as summarize:
                recording_pipeline.process_file(source, args, "test-key")
                recording_pipeline.process_file(source, args, "test-key")
                summarize.assert_called_once()
            self.assertIn("Completed summary", summary.read_text())

    def test_checked_archive_download_without_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); data = b"small fake model"
            archive_path = root / "fixture.tar.bz2"
            with tarfile.open(archive_path, "w:bz2") as archive:
                member = tarfile.TarInfo("directory/model.onnx"); member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
            item = {"path": "diarization/segmentation.onnx", "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(), "url": archive_path.as_uri(),
                    "archive_member": "directory/model.onnx", "download_size": archive_path.stat().st_size,
                    "download_sha256": core.digest_file(archive_path)}
            resources = root / "resources"
            core.save_json(resources / "models-manifest.json", {"files": [item]})
            with patch.object(core, "RESOURCE_DIR", resources):
                model_setup.ensure_models(root / "models")
                self.assertEqual((root / "models" / item["path"]).read_bytes(), data)
                model_setup.ensure_models(root / "models", offline=True, verify=True)
                (root / "models" / item["path"]).write_bytes(b"corrupt")
                with self.assertRaises(core.AppError):
                    model_setup.ensure_models(root / "models", offline=True, verify=True)


if __name__ == "__main__":
    unittest.main()
