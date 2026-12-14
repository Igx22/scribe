"""Grounded report topics, fixed participant labels, role evidence, dates, and resume."""
import json
from pathlib import Path
import tempfile
from typing import cast
import unittest
from unittest.mock import patch

import core
import openai_api
import media_input
import recording_pipeline
import report_html
import summarization
from tests import parse_options, seed_final, summary_answers


class ReportHeaderTests(unittest.TestCase):
    def log(self):
        return ("DETAILED TRANSCRIPT\nSource file: 2026-09-25 16-55-39.mkv\nDuration: 01:24:05\n\n"
                "[00:00–00:04] Alice\nI'm the product manager. We should plan the deployment.\n\n"
                "[00:04–00:09] Bob\nI'm a platform engineer. Let's check rollback procedures.\n\n"
                "[00:09–00:10] UNKNOWN SPEAKER\nOverlapping speech.\n")

    def response(self):
        return {"topic": "Plan the deployment and rollback procedures.",
                "topic_evidence": [{"turn_id": 0, "quote": "We should plan the deployment."},
                                   {"turn_id": 1, "quote": "Let's check rollback procedures."}],
                "participant_roles": [
                    {"speaker": "Alice", "role": "product manager", "evidence": [
                        {"turn_id": 0, "quote": "I'm the product manager."}]},
                    {"speaker": "Bob", "role": "platform engineer", "evidence": [
                        {"turn_id": 1, "quote": "I'm a platform engineer."}]}]}

    def test_turn_labels_and_unassigned_speech_are_kept_separate(self):
        transcript = self.log() + "\nADDITIONAL SPEECH — EXACT TIME AND SPEAKER UNRESOLVED\nAudio chunk: 00:00–01:00\nExtra words.\n"
        turns = report_html.report_turns(transcript)
        self.assertEqual(report_html.report_roster(turns), ["Alice", "Bob"])
        self.assertEqual(turns[-1]["speaker"], "UNKNOWN SPEAKER")
        self.assertEqual(turns[-1]["text"], "Extra words.")
        self.assertNotIn("Extra words", turns[-2]["text"])

    def test_role_citations_keep_supplied_names_without_identifying_people_anew(self):
        turns = report_html.report_turns(self.log())
        result = report_html.validate_report_metadata(self.response(), turns, report_html.report_roster(turns))
        self.assertEqual(result["roles"], [{"speaker": "Alice", "role": "product manager"},
                                          {"speaker": "Bob", "role": "platform engineer"}])
        header = report_html.report_header(Path("different-name.mkv"), self.log(), {
            "topic": result["topic"], "roles": {row["speaker"]: row["role"] for row in result["roles"]}})
        self.assertEqual(header["participants"], [{"name": "Alice", "role": "product manager"},
                                                 {"name": "Bob", "role": "platform engineer"}])
        self.assertEqual(header["duration"], "1 hr 24 min 5 sec")
        self.assertEqual(header["date"], "25 September 2026 · 16:55")
        self.assertIn("filename", header["date_note"])

    def test_unknown_wrong_voice_uncertain_and_invented_role_evidence_is_ignored(self):
        transcript = self.log() + "\n[00:10–00:13] Alice\n[speaker uncertain: I'm a director.]\n"
        turns = report_html.report_turns(transcript)
        response = self.response()
        base = response["participant_roles"][0]
        wrong = []
        for speaker in ("Carol", "UNKNOWN SPEAKER", "Bob"):
            wrong.append({**base, "speaker": speaker})
        wrong.extend([
            {**base, "role": "director", "evidence": [{"turn_id": 3, "quote": "I'm a director."}]},
            {**base, "role": "director"},
            {**base, "evidence": [{"turn_id": 0, "quote": "I'm the chief executive."}]},
            {**base, "evidence": [{"turn_id": 999, "quote": "I'm the product manager."}]},
            {**base, "evidence": [{"turn_id": True, "quote": "I'm a platform engineer."}]}])
        response["participant_roles"] = wrong
        self.assertEqual(report_html.validate_report_metadata(response, turns, report_html.report_roster(turns))["roles"], [])

    def test_unsupported_topic_or_malformed_metadata_fails_instead_of_publishing(self):
        for result in (None, {}, {**self.response(), "topic": "An invented topic.", "topic_evidence": []},
                       {**self.response(), "topic": "Two\nlines."},
                       {**self.response(), "topic_evidence": [{"turn_id": 0, "quote": "Not in this log."}]}):
            with self.subTest(result=result), self.assertRaises(core.AppError):
                report_html.validate_report_metadata(result, report_html.report_turns(self.log()), ["Alice", "Bob"])

    def test_dates_are_never_taken_from_spoken_text_or_filesystem_timestamps(self):
        transcript = "DETAILED TRANSCRIPT\nDuration: 07:05\n\n[00:00–00:01] A\nDate: 2026-09-25\n"
        header = report_html.report_header(Path("meeting.mkv"), transcript, {})
        self.assertEqual(header["duration"], "7 min 5 sec")
        self.assertEqual(header["date"], "Not recorded")
        self.assertEqual(header["participants"], [{"name": "A", "role": ""}])
        self.assertEqual(header["topic"], "Not established")
        transcript = transcript.replace("Duration: 07:05", "Duration: 07:05\nDate: 2026-11-06 10:30")
        header = report_html.report_header(Path("2026-09-25 16-55-39.mkv"), transcript, {})
        self.assertEqual(header["date"], "6 November 2026 · 10:30")
        self.assertIn("transcript", header["date_note"])
        for name in ("2026-02-30.mkv", "2026-09-25 24-01-00.mkv", "meeting.mkv"):
            self.assertEqual(report_html.report_header(Path(name), "", {})["date"], "Not recorded")

    def test_api_only_log_has_duration_but_does_not_invent_participants(self):
        transcript = recording_pipeline.gpt_transcript_text(Path("meeting.mkv"), [
            {"start": 0, "end": 425, "text": "Alice was mentioned; she may not be present."}])
        header = report_html.report_header(Path("meeting.mkv"), transcript, {})
        self.assertEqual(header["duration"], "7 min 5 sec")
        self.assertEqual(header["participants"], [])
        self.assertEqual(report_html.report_turns(transcript)[0]["speaker"], "UNKNOWN SPEAKER")

    def test_youtube_date_uses_only_the_publication_day(self):
        source = Path("Video from 2020-12-31.webm")
        log = "DETAILED TRANSCRIPT\nDate: 2026-01-01 10:30\n\n[00:00–00:01] A\nDate: 2026-01-02"
        header = report_html.report_header(source, log, {}, youtube=cast(media_input.YouTubeMetadata, {"publication_date": "2026-11-20"}))
        self.assertEqual(header["date"], "20 November 2026")
        self.assertEqual(header["date_note"], "Published on YouTube")
        for invalid in (None, "2026-02-29", "2026-11-20T23:59:59-08:00", 20261120):
            with self.subTest(invalid=invalid):
                # malformed on purpose: only the publication date, and an invalid one
                youtube = cast(media_input.YouTubeMetadata, {"publication_date": invalid})
                header = report_html.report_header(source, log, {}, youtube=youtube)
                self.assertEqual(header["date"], "Not recorded")
                self.assertEqual(header["date_note"], "")

    def test_filename_dates_allow_descriptive_prefixes_and_suffixes(self):
        for filename, expected in [
            ('2026-11-07 14-37-07 (1speaker).mkv', '7 November 2026 · 14:37'),
            ('meeting_2026-11-07_14-37-07_review.mkv', '7 November 2026 · 14:37'),
            ('OBS 2026-11-07T14:37:07 demo.mkv', '7 November 2026 · 14:37'),
            ('meeting-2026-11-07-review.mkv', '7 November 2026'),
            ('2026-11-07 2 speakers.mkv', '7 November 2026'),
            ('meeting 2024-02-29 (reviewed).mkv', '29 February 2024')]:
            with self.subTest(filename=filename):
                # The original Source file metadata takes precedence over a renamed input.
                log = f'DETAILED TRANSCRIPT\nSource file: {filename}\nDuration: 01:34\n\n'
                header = report_html.report_header(Path('renamed.mkv'), log, {})
                self.assertEqual(header['date'], expected)
                self.assertEqual(header['date_note'], 'Date from recording filename')
                self.assertEqual(report_html.report_header(Path(filename), '', {})['date'], expected)

    def test_filename_dates_reject_invalid_partial_and_ambiguous_timestamps(self):
        for name in ['meeting 2026-02-30 review.mkv', '2026-11-07 24-01-00 (demo).mkv',
                     '2026-11-07 14-37-99 (demo).mkv', '2026-11-07 14-3 demo.mkv',
                     '12026-11-07 demo.mkv', 'meeting 2026-11-07 to 2026-11-08.mkv']:
            with self.subTest(name=name):
                self.assertEqual(report_html.report_header(Path(name), '', {})['date'], 'Not recorded')

    def test_cached_metadata_is_revalidated_and_force_bypasses_it(self):
        calls = []
        def call(*args, **kwargs):
            calls.append(json.loads(args[4]))
            return json.dumps(self.response())
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            for _ in range(2):
                result = report_html.extract_report_metadata(self.log(), openai_api.key_auth("key"), "model", "medium", cache, call=call)
                self.assertEqual(result["roles"], {"Alice": "product manager", "Bob": "platform engineer"})
            self.assertEqual(len(calls), 1)
            report_html.extract_report_metadata(self.log(), openai_api.key_auth("key"), "model", "medium", cache, force=True, call=call)
            self.assertEqual(len(calls), 2)
            path = next(cache.glob("summary.header.*.json"))
            saved = json.loads(path.read_text()); saved["payload"]["result"]["topic_evidence"] = []
            saved["payload_sha256"] = core.json_identity(saved["payload"])
            core.save_json(path, saved)
            with self.assertRaisesRegex(core.AppError, "unsupported evidence"):
                report_html.extract_report_metadata(self.log(), openai_api.key_auth("key"), "model", "medium", cache, call=call)

    def test_long_log_covers_final_turns_and_conflicting_roles_remain_absent(self):
        transcript = ("[00:00–00:01] Alice\nI'm a product manager. We discussed deployment. " + "word " * 14000 +
                      "\n\n[00:01–00:02] Alice\nI'm a platform engineer. Security was discussed at the end.\n")
        payloads = []
        def call(key, model, effort, prompt, text, **kwargs):
            payload = json.loads(text); payloads.append(payload)
            if prompt == report_html.REPORT_TOPIC_PROMPT:
                self.assertTrue(any("Security" in topic for topic in payload["topics"]))
                return json.dumps({"topic": "Deployment and security planning."})
            roles = []
            topic = "Deployment discussion."
            evidence = [{"turn_id": payload["turns"][0]["id"], "quote": "word"}]
            for turn in payload["turns"]:
                for role in ("product manager", "platform engineer"):
                    if "I'm a " + role in turn["text"]:
                        quote = "I'm a " + role + "."
                        roles.append({"speaker": "Alice", "role": role, "evidence": [{"turn_id": turn["id"], "quote": quote}]})
                        evidence = [{"turn_id": turn["id"], "quote": quote}]
                if "Security" in turn["text"]:
                    topic = "Security was discussed at the end."
                    evidence = [{"turn_id": turn["id"], "quote": topic}]
            return json.dumps({"topic": topic, "topic_evidence": evidence, "participant_roles": roles})
        with tempfile.TemporaryDirectory() as tmp:
            result = report_html.extract_report_metadata(transcript, openai_api.key_auth("key"), "model", "medium", Path(tmp), call=call)
        self.assertEqual(result["topic"], "Deployment and security planning.")
        self.assertEqual(result["roles"], {})
        self.assertGreater(sum("turns" in payload for payload in payloads), 1)

    def test_header_values_are_escaped_and_fields_keep_the_approved_order(self):
        metadata: report_html.ReportHeader = {"topic": '<script>alert("topic")</script>',
                    "participants": [{"name": "Alice & Bob", "role": "<img src=x>"}],
                    "duration": "1 hr 24 min", "date": "25 September 2026", "date_note": "Date from recording filename"}
        result = report_html.summary_html(Path("meeting.mkv"), {1: "Brief.", 5: "Expanded."}, metadata, transcript=self.log())
        self.assertIn("&lt;script&gt;", result)
        self.assertIn("Alice &amp; Bob", result)
        self.assertIn("&lt;img src=x&gt;", result)
        self.assertNotIn("<img", result)
        offsets = [result.index(f"<dt>{field}:</dt>") for field in ("Topic", "Participants", "Duration", "Date")]
        self.assertEqual(offsets, sorted(offsets))

    def test_confirmed_introduction_can_use_neighboring_turns_across_parts(self):
        transcript = ("[00:00–00:01] Alice\nWe discussed deployment. " + "word " * 12000 +
                      "Bob is our platform engineer.\n\n[00:01–00:02] Bob\nYes, that's my role.\n")
        parts = []
        def call(key, model, effort, prompt, text, **kwargs):
            payload = json.loads(text)
            if "topics" in payload:
                return json.dumps({"topic": "Deployment planning."})
            parts.append(payload)
            primary = payload["turns"][0]
            return json.dumps({"topic": "Deployment planning.",
                "topic_evidence": [{"turn_id": primary["id"], "quote": primary["text"][:30].strip()}],
                "participant_roles": [{"speaker": "Bob", "role": "platform engineer", "evidence": [
                    {"turn_id": 0, "quote": "Bob is our platform engineer."},
                    {"turn_id": 1, "quote": "Yes, that's my role."}]}]})
        with tempfile.TemporaryDirectory() as tmp:
            result = report_html.extract_report_metadata(transcript, openai_api.key_auth("key"), "model", "medium", Path(tmp), call=call)
        self.assertGreater(len(parts), 1)
        self.assertTrue(parts[0]["context_turns"])
        self.assertEqual(result["roles"], {"Bob": "platform engineer"})

    def test_metadata_failure_preserves_report_and_reuses_completed_summaries_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "meeting.mkv"; source.write_bytes(b"fixture")
            args = parse_options(["--summary-only", "--report-tabs", "1,5",
                "--output-dir", str(root / "output")])
            args.cache_dir = root / "cache"
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            seed_final(source, args, self.log()); core.atomic_write(report, "Reviewed report")
            before = (report.read_bytes(), report.stat().st_mtime_ns)
            with patch.object(summarization, "summarize", side_effect=summary_answers("New summary.")) as summaries, \
                    patch.object(report_html, "extract_report_metadata", side_effect=core.AppError("Invalid topic")):
                with self.assertRaises(core.AppError):
                    recording_pipeline.process_file(source, args, openai_api.key_auth("key"))
            summaries.assert_called_once()
            self.assertEqual(before, (report.read_bytes(), report.stat().st_mtime_ns))
            with patch.object(summarization, "summarize") as summaries, patch.object(report_html, "extract_report_metadata",
                    return_value={"topic": "Deployment planning.", "roles": {"Bob": "platform engineer"}}):
                recording_pipeline.process_file(source, args, openai_api.key_auth("key"))
            summaries.assert_not_called()
            self.assertIn("Deployment planning.", report.read_text())
            self.assertIn("platform engineer", report.read_text())

    def test_single_level_html_includes_grounded_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "meeting.mkv"; source.write_bytes(b"fixture")
            args = parse_options(["--summary-only", "--report-tabs", "1",
                "--summarize-model", "gpt-6.3-astra:xhigh",
                "--output-dir", str(root / "output")])
            args.cache_dir = root / "cache"
            log, summary = recording_pipeline.output_paths(source, args.output_dir)
            seed_final(source, args, self.log())
            with patch.object(summarization, "summarize", side_effect=summary_answers("Plain summary.")) as summarize, \
                    patch.object(report_html, "extract_report_metadata", return_value={
                        "topic": "Deployment planning.", "roles": {"Bob": "platform engineer"}}) as metadata:
                recording_pipeline.process_file(source, args, openai_api.key_auth("key"))
            metadata.assert_called_once()
            self.assertEqual(metadata.call_args.args[2:4], ("gpt-6.2-sol", "medium"))
            self.assertEqual(summarize.call_args.args[2:4], ("gpt-6.3-astra", "xhigh"))
            self.assertEqual(summary.suffix, ".html")
            self.assertIn("Deployment planning.", summary.read_text())
            self.assertIn('(platform engineer)', summary.read_text())
            self.assertIn("Plain summary.", summary.read_text())

    def test_single_summary_survives_header_failure_and_is_reused_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / "meeting.mkv"; source.write_bytes(b"fixture")
            args = parse_options(["--summary-only", "--report-tabs", "5",
                "--output-dir", str(root / "output")])
            args.cache_dir = root / "cache"
            log, report = recording_pipeline.output_paths(source, args.output_dir)
            seed_final(source, args, self.log()); core.atomic_write(report, "Previous report")
            before = (report.read_bytes(), report.stat().st_mtime_ns)
            with patch.object(summarization, "summarize", side_effect=summary_answers("Completed summary.")) as summary, \
                    patch.object(report_html, "extract_report_metadata", side_effect=core.AppError("header failed")):
                with self.assertRaisesRegex(core.AppError, "header failed"):
                    recording_pipeline.process_file(source, args, openai_api.key_auth("key"))
            summary.assert_called_once()
            self.assertEqual(before, (report.read_bytes(), report.stat().st_mtime_ns))
            with patch.object(summarization, "summarize") as summary, patch.object(report_html, "extract_report_metadata",
                    return_value={"topic": "Deployment planning.", "roles": {}}):
                recording_pipeline.process_file(source, args, openai_api.key_auth("key"))
            summary.assert_not_called()
            self.assertIn("Completed summary.", report.read_text())
            self.assertFalse(report.with_suffix(".md").exists())


if __name__ == "__main__":
    unittest.main()
