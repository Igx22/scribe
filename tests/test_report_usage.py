import contextlib
import io
import json
from decimal import Decimal
from pathlib import Path
import tempfile
from typing import cast
import unittest
from unittest.mock import patch

import core
import report_usage
import openai_api
import recording_pipeline
import summarization
from tests import parse_options, seed_final


class ReportUsageTests(unittest.TestCase):
    def test_prices_recorded_responses_with_cache_and_audio(self):
        pricing = json.loads(report_usage.PRICING_FILE.read_text(encoding="utf-8"))
        run = cast(core.DiagnosticRun, {
            "text_usage": [
                {"stage": "summary level 1", "model": "gpt-6.3-astra-2026-11-18",
                 "service_tier": "default", "status": "incomplete",
                 "usage": {"input_tokens": 300_000, "output_tokens": 1_000,
                           "input_tokens_details": {"cached_tokens": 200_000, "cache_write_tokens": 50_000,
                               "cache_write_tokens_details": {"ttl_30m_tokens": 40_000, "ttl_12h_tokens": 10_000}}}},
                {"stage": "YouTube comment filter", "model": "gpt-6-luna", "service_tier": "fast",
                 "usage": {"input_tokens": 1_000, "output_tokens": 1_000}},
            ],
            "audio_usage": [{"usage": {"type": "duration", "seconds": 120}}],
        })
        groups = report_usage.summarize_usage(run, pricing)
        self.assertEqual(groups["Video summaries"].input_cost, Decimal("2.16"))
        self.assertEqual(groups["Video summaries"].output_cost, Decimal("0.06"))
        self.assertEqual(groups["Comment filtering"].cost, Decimal("0.0012"))
        self.assertEqual(groups["Cloud transcription"].cost, Decimal("0.009"))
        footer = report_usage.render_usage(run)
        for text in ("3 requests", "301,000", "2,000", "≈ 2.230", "120 s reported", "Cost breakdown",
                     "Model / reasoning", "gpt-transcribe<small>Reasoning not applicable",
                     "gpt-6.3-astra-2026-11-18<small>Reasoning not recorded"):
            self.assertIn(text, footer)
        self.assertEqual(report_usage.console_line(run),
                         "API usage: 3 requests · 301,000 input · 2,000 output tokens · 120 s of audio · ≈ $2.230 est.")
        only_audio = cast(core.DiagnosticRun, {"audio_usage": run["audio_usage"]})
        self.assertEqual(report_usage.console_line(only_audio), "API usage: 1 request · 120 s of audio · ≈ $0.009 est.")

    def test_web_searches_add_their_fee_to_the_request_that_made_them(self):
        pricing = report_usage.load_pricing()
        usage = {"input_tokens": 100_000, "output_tokens": 10_000}
        cost = report_usage.request_cost("gpt-6.2-astra", "default", usage, 24, pricing)
        assert cost is not None
        self.assertEqual(cost, (Decimal("0.8"), Decimal("0.4"), Decimal("0.24")))
        self.assertEqual(cost.total, Decimal("1.44"))
        # A price list without the fee leaves a request that searched without a price.
        self.assertIsNone(report_usage.request_cost("gpt-6.2-astra", "default", usage, 24,
                                                    {**pricing, "tool_usd_per_call": {}}))
        with tempfile.TemporaryDirectory() as tmp:
            diagnostics = core.RunDiagnostics(Path(tmp) / "talk.mkv", Path(tmp) / "talk.summary.html", "key")
        token = core.CURRENT_RUN.set(diagnostics)
        try:
            core.processing_stage("debate judge")
            response = cast(openai_api.Response, {"usage": usage, "status": "completed"})
            openai_api.record_text_usage(response, "gpt-6.2-astra", "max", "default", 24)
            openai_api.record_text_usage(response, "gpt-6.2-astra", "max", "default")
        finally:
            core.CURRENT_RUN.reset(token)
        run = diagnostics.run
        self.assertEqual([row.get("web_search_calls") for row in run["text_usage"]], [24, None])
        footer = report_usage.render_usage(run)
        self.assertIn("≈ 2.640", footer)
        self.assertIn("<td>$2.6400<small>incl. $0.2400 for 24 web searches</small></td>", footer)
        self.assertIn("A web search has a fee per call", footer)
        self.assertEqual(report_usage.console_line(run),
                         "API usage: 2 requests · 200,000 input · 20,000 output tokens · 24 web searches · ≈ $2.640 est.")

    def test_model_effort_pairs_stay_with_their_stage(self):
        first = {"stage": "summary level 1", "model": "gpt-6.2-sol", "effort": "xhigh"}
        run = cast(core.DiagnosticRun, {"text_usage": [
            first, {**first, "stage": "summary level 3"}, {**first, "effort": "medium"},
            {**first, "model": "custom<model>", "effort": "custom<effort>"},
            {"stage": "YouTube comment filter", "model": "gpt-6-luna", "effort": "none"},
        ]})
        footer = report_usage.render_usage(run)
        summaries = footer.split('Video summaries <small>· 4</small></th>')[1].split('</tr>')[0]
        self.assertEqual(summaries.count("gpt-6.2-sol<small>Reasoning: xhigh"), 1)
        self.assertIn("gpt-6.2-sol<small>Reasoning: medium", summaries)
        self.assertIn("custom&lt;model&gt;<small>Reasoning: custom&lt;effort&gt;", summaries)
        filtering = footer.split('Comment filtering <small>· 1</small></th>')[1].split('</tr>')[0]
        self.assertIn("gpt-6-luna<small>Reasoning: none", filtering)
        self.assertNotIn("gpt-6-luna", summaries)

    def test_missing_prices_and_usage_keep_the_estimate_partial(self):
        run = cast(core.DiagnosticRun, {"text_usage": [
            {"stage": "summary level 1", "model": "gpt-6.3-astra", "service_tier": "default",
             "usage": {"input_tokens": 1_000, "output_tokens": 1_000}},
            {"stage": "report header", "model": "custom-model", "service_tier": "default",
             "usage": {"input_tokens": 4_000, "output_tokens": 500}},
            {"stage": "reconciliation", "model": "gpt-6.3-astra", "usage": None},
        ]})
        footer = report_usage.render_usage(run)
        self.assertIn("5,000", footer)
        self.assertIn("1,500", footer)
        self.assertIn("≈ 0.048", footer)
        self.assertIn("partial est.", footer)
        self.assertIn("Unavailable", footer)
        self.assertIn("No new API usage recorded", report_usage.render_usage(cast(core.DiagnosticRun, {})))
        self.assertEqual(report_usage.console_line(run),
                         "API usage: 3 requests · 5,000 input · 1,500 output tokens · ≈ $0.048 partial est.")
        unpriced = cast(core.DiagnosticRun, {"text_usage": [run["text_usage"][1]]})
        self.assertEqual(report_usage.console_line(unpriced),
                         "API usage: 1 request · 4,000 input · 500 output tokens · cost unavailable")
        self.assertEqual(report_usage.console_line(cast(core.DiagnosticRun, {})), "")

    def test_process_file_renders_run_usage_and_excludes_reused_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "meeting.mkv"
            source.write_bytes(b"recording")
            args = parse_options([
                "--summary-only", "--report-tabs", "1", "--output-dir", str(root),
                "--summarize-model", "gpt-6.3-astra:xhigh"])
            args.cache_dir = root / "cache"
            seed_final(source, args)
            _, summary = recording_pipeline.output_paths(source, args.output_dir)

            def summarize(transcript, key, model, effort, *, levels):
                openai_api.record_text_usage({"model": model + "-2026-11-18", "reasoning": {"effort": "high"},
                                       "service_tier": "default",
                                       "usage": {"input_tokens": 2_000, "output_tokens": 500}}, model, effort)
                return dict.fromkeys(levels, "Recorded summary")

            def header_request(key, model, effort, *args, **kwargs):
                openai_api.record_text_usage({"service_tier": "default",
                                       "usage": {"input_tokens": 1_000, "output_tokens": 100}}, model, effort)
                return json.dumps({"topic": "", "topic_evidence": [], "participant_roles": []})

            with patch.object(summarization, "summarize", side_effect=summarize) as call, \
                    patch.object(openai_api, "api_request", side_effect=header_request) as header_call:
                with contextlib.redirect_stdout(io.StringIO()) as console:
                    recording_pipeline.process_file(source, args, openai_api.key_auth("test-key"))
                # The console ends the recording with the same total as the report footer.
                self.assertEqual(console.getvalue().splitlines()[-1],
                                 "  API usage: 2 requests · 3,000 input · 600 output tokens · ≈ $0.039 est.")
                html = summary.read_text(encoding="utf-8")
                self.assertIn("≈ 0.039", html)
                self.assertIn("<details><summary>Cost breakdown</summary>", html)
                self.assertIn("gpt-6.3-astra-2026-11-18<small>Reasoning: high", html)
                self.assertIn("gpt-6.2-sol<small>Reasoning: medium", html)
                self.assertFalse(summary.with_suffix(".err").exists())
                with contextlib.redirect_stdout(io.StringIO()) as console:
                    recording_pipeline.process_file(source, args, openai_api.key_auth("test-key"))
                self.assertEqual(console.getvalue().splitlines()[-1], "  API usage: no new requests.")
                call.assert_called_once()
                header_call.assert_called_once()
                html = summary.read_text(encoding="utf-8")
                self.assertIn("Recorded summary", html)
                self.assertIn("No new API usage recorded", html)

    def test_a_failed_run_still_prints_what_its_paid_requests_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "meeting.mkv"
            source.write_bytes(b"recording")
            args = parse_options(["--summary-only", "--report-tabs", "1", "--output-dir", str(root),
                                  "--summarize-model", "gpt-6.3-astra:xhigh"])
            args.cache_dir = root / "cache"
            seed_final(source, args)

            def summarize(transcript, key, model, effort, *, levels):
                openai_api.record_text_usage({"service_tier": "default",
                                       "usage": {"input_tokens": 2_000, "output_tokens": 500}}, model, effort)
                raise core.AppError("The summary request failed.")

            with patch.object(summarization, "summarize", side_effect=summarize), \
                    contextlib.redirect_stdout(io.StringIO()) as console, self.assertRaises(core.AppError):
                recording_pipeline.process_file(source, args, openai_api.key_auth("test-key"))
            self.assertEqual(console.getvalue().splitlines()[-1],
                             "  API usage: 1 request · 2,000 input · 500 output tokens · ≈ $0.036 est.")
