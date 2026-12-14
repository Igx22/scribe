"""Text requests paid by a ChatGPT plan sign-in: the sent body, error mapping, usage and the billing line."""
import contextlib
from decimal import Decimal
import email.message
import io
import json
import os
from pathlib import Path
import tempfile
import time
import sys
from typing import cast
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import billing
import core
import openai_api
import recognition
import recording_monitor
import recording_pipeline
import report_usage
import youtube_comments
from judge import api, cli, model, render
from tests import judge_options, parse_options

TOKEN = "plan-access-token-for-unit-tests"


def plan_auth(calls=None):
    def token():
        if calls is not None:
            calls.append(TOKEN)
        return TOKEN
    return openai_api.Auth("chatgpt-plan", token)


def stream(response, items=()):
    events = [{"type": "response.output_item.done", "item": item} for item in items]
    kind = {"completed": "response.completed", "failed": "response.failed"}.get(response.get("status"), "response.incomplete")
    events.append({"type": kind, "response": response})
    return io.BytesIO("".join(f"data: {json.dumps(event)}\n\n" for event in events).encode())


def answer(text="Done."):
    return stream({"status": "completed", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": text}]}]})


def http_error(status, body):
    return urllib.error.HTTPError(openai_api.API_URL, status, "error", email.message.Message(),
                                  io.BytesIO(json.dumps(body).encode()))


def error_body(code, param=None):
    return {"error": {"code": code, "param": param, "message": "server text that must not be shown"}}


class PlanRequestTests(unittest.TestCase):
    def setUp(self):
        secrets = patch.object(core, "SECRETS", set())
        secrets.start()
        self.addCleanup(secrets.stop)
        quiet = patch.object(core, "say")
        quiet.start()
        self.addCleanup(quiet.stop)

    def request(self, auth, **kwargs):
        return openai_api.api_request(auth, "gpt-6-luna", "none", "Prompt", "Text", **kwargs)

    def test_plan_body_wraps_string_input_and_drops_service_tier(self):
        seen = []
        with patch.object(urllib.request, "urlopen", side_effect=lambda request, **kw: seen.append(request) or answer()):
            self.assertEqual(self.request(plan_auth(), service_tier="priority", max_output_tokens=500), "Done.")
        body = json.loads(seen[0].data)
        self.assertEqual(body, {"model": "gpt-6-luna", "reasoning": {"effort": "none"}, "instructions": "Prompt",
                                "input": [{"role": "user", "content": "Text"}], "max_output_tokens": 500,
                                "store": False, "stream": True})
        self.assertEqual(seen[0].get_header("Authorization"), "Bearer " + TOKEN)
        self.assertEqual(seen[0].get_header("Accept"), "text/event-stream")
        # The API-key route keeps the string input and the tier.
        with patch.object(urllib.request, "urlopen", side_effect=lambda request, **kw: seen.append(request) or answer()):
            self.request(openai_api.key_auth("unit-test-key"), service_tier="priority")
        body = json.loads(seen[1].data)
        self.assertEqual((body["input"], body["service_tier"]), ("Text", "priority"))
        self.assertIsNone(seen[1].get_header("Accept"))

    def test_plan_body_leaves_the_request_itself_unchanged(self):
        params = cast(openai_api.Request, {"model": "m", "input": "Text", "service_tier": "priority",
                                           "max_output_tokens": 10})
        before = json.dumps(params)
        self.assertEqual(openai_api.plan_body(params, output_limit=False),
                         {"model": "m", "input": [{"role": "user", "content": "Text"}]})
        self.assertEqual(json.dumps(params), before)

    def test_token_is_read_once_per_attempt_and_redacted(self):
        calls = []
        error = http_error(503, error_body("subscription_sharing_usage_unavailable"))
        with patch.object(urllib.request, "urlopen", side_effect=[error, answer()]) as post, \
                patch.object(time, "sleep") as sleep:
            self.assertEqual(self.request(plan_auth(calls)), "Done.")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(len(calls), 2)
        sleep.assert_called_once()
        self.assertEqual(core.redacted(f"failed with {TOKEN}"), "failed with [redacted]")

    def test_unsupported_output_limit_is_resent_once_without_it(self):
        refused = error_body("subscription_sharing_unsupported_capability", "max_output_tokens")
        seen = []

        def post(request, **kwargs):
            seen.append(json.loads(request.data))
            if len(seen) == 1:
                raise http_error(400, refused)
            return answer()

        with patch.object(urllib.request, "urlopen", side_effect=post):
            self.assertEqual(self.request(plan_auth()), "Done.")
        self.assertEqual([("max_output_tokens" in body) for body in seen], [True, False])
        # A second refusal is not resent again, and the API-key route never resends.
        for auth in (plan_auth(), openai_api.key_auth("unit-test-key")):
            with self.subTest(source=cast(openai_api.Auth, auth).source), \
                    patch.object(urllib.request, "urlopen", side_effect=lambda *a, **k: (_ for _ in ()).throw(
                        http_error(400, refused))) as request:
                with self.assertRaisesRegex(core.AppError, r"^OpenAI HTTP 400, code subscription_sharing_unsupported"):
                    self.request(auth)
                self.assertEqual(request.call_count, 2 if cast(openai_api.Auth, auth).source == "chatgpt-plan" else 1)

    def test_plan_limit_is_neither_retried_nor_paid_with_the_api_key(self):
        limit = "subscription_sharing_usage_limit_exceeded"
        message = (r"^ChatGPT plan limit reached\. Manage usage: https://chatgpt\.com/settings/usage\. "
                   r"Completed stages are saved; run the same command again later\. "
                   r"To pay per request instead, choose the API key in \./scribe\.sh --setup\.$")
        failures = {
            "HTTP 429": lambda: (_ for _ in ()).throw(http_error(429, error_body(limit))),
            "error event": lambda: io.BytesIO(f'data: {{"type": "error", "code": "{limit}"}}\n\n'.encode()),
            "failed response": lambda: stream({"status": "failed", "error": {"code": limit}}),
        }
        for name, failure in failures.items():
            seen = []
            with self.subTest(name), patch.dict(os.environ, {"OPENAI_API_KEY": "sk-unit-test-key-0000"}), \
                    patch.object(urllib.request, "urlopen", side_effect=lambda request, **kw: seen.append(request) or failure()), \
                    patch.object(time, "sleep") as sleep:
                with self.assertRaisesRegex(core.AppError, message):
                    self.request(plan_auth())
                self.assertEqual([request.get_header("Authorization") for request in seen], ["Bearer " + TOKEN])
                sleep.assert_not_called()

    def test_plan_errors_have_their_own_messages(self):
        cases = {
            "HTTP 401": (http_error(401, {}), r"^ChatGPT sign-in was not accepted\. Run \./scribe\.sh --setup to sign in again\.$"),
            "invalid user": (http_error(403, error_body("subscription_sharing_invalid_user")), r"^ChatGPT sign-in was not accepted\."),
            "not eligible": (http_error(403, error_body("subscription_sharing_user_not_eligible")),
                             r"^This ChatGPT account cannot use its plan in apps\. Choose the API key in \./scribe\.sh --setup\.$"),
            "model": (http_error(404, {}), "unavailable to this ChatGPT account"),
        }
        for name, (error, pattern) in cases.items():
            with self.subTest(name), patch.object(urllib.request, "urlopen", side_effect=error) as post:
                with self.assertRaisesRegex(core.AppError, pattern) as raised:
                    self.request(plan_auth())
                post.assert_called_once()
                self.assertNotIn("server text", str(raised.exception))
        with patch.object(urllib.request, "urlopen", side_effect=http_error(401, {})):
            with self.assertRaisesRegex(core.AppError, r"^OpenAI: invalid API key\. Check OPENAI_API_KEY in \.env\.$"):
                self.request(openai_api.key_auth("unit-test-key"))

    def test_unavailable_plan_is_retried_mid_stream_too(self):
        busy = stream({"status": "failed", "error": {"code": "subscription_sharing_user_unavailable"}})
        with patch.object(urllib.request, "urlopen", side_effect=[busy, answer()]) as post, \
                patch.object(time, "sleep") as sleep:
            self.assertEqual(self.request(plan_auth()), "Done.")
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once()

    def test_no_payment_method_stops_before_any_request(self):
        with patch.object(urllib.request, "urlopen", side_effect=AssertionError("network")):
            with self.assertRaisesRegex(core.AppError, r"^No payment method is set up for OpenAI requests\. "
                                        r"Run \./scribe\.sh --setup to choose one, or use --offline for a local "
                                        r"transcript\. The local log is saved\.$"):
                self.request(None)
            with self.assertRaisesRegex(ValueError, r"^No payment method is set up for OpenAI requests\. "
                                        r"Run \./scribe\.sh --setup to choose one, or use --offline for a local transcript\.$"):
                api.call_once(cast(openai_api.Request, {"model": "test"}), None)


class PlanJudgeTests(unittest.TestCase):
    def setUp(self):
        secrets = patch.object(core, "SECRETS", set())
        secrets.start()
        self.addCleanup(secrets.stop)

    def test_judge_sends_the_adapted_compact_body_and_maps_plan_errors(self):
        params = cast(openai_api.Request, {"model": "test", "input": '{"mode":"research"}', "max_output_tokens": 9})
        completed = {"status": "completed", "model": "test", "id": "rsp", "reasoning": {"effort": "low"}, "output": []}
        message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "{}"}]}
        seen = []
        with patch.object(urllib.request, "urlopen",
                          side_effect=lambda request, **kw: seen.append(request) or stream(completed, [message])), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(api.call_once(params, plan_auth())[0], {})
        self.assertEqual(seen[0].data, openai_api.compact_json(
            {"model": "test", "input": [{"role": "user", "content": '{"mode":"research"}'}], "max_output_tokens": 9}).encode())
        cases = {
            "limit": (http_error(429, error_body("subscription_sharing_usage_limit_exceeded")), "ChatGPT plan limit reached"),
            "sign-in": (http_error(401, {}), "ChatGPT sign-in was not accepted"),
            "failed response": (None, "This ChatGPT account cannot use its plan in apps"),
        }
        for name, (error, pattern) in cases.items():
            failed = stream({"status": "failed", "error": {"code": "subscription_sharing_user_not_eligible"}})
            with self.subTest(name), patch.object(urllib.request, "urlopen", side_effect=error, return_value=failed) as post, \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(core.AppError, pattern):
                    api.call_once(params, plan_auth())
                post.assert_called_once()
        refused = http_error(400, error_body("subscription_sharing_unsupported_capability", "max_output_tokens"))
        with patch.object(urllib.request, "urlopen", side_effect=[refused, stream(completed, [message])]) as post, \
                contextlib.redirect_stdout(io.StringIO()):
            api.call_once(params, plan_auth())
        self.assertNotIn("max_output_tokens", json.loads(post.call_args.args[0].data))

    def test_request_hash_does_not_depend_on_the_billing_source(self):
        receipt = {"model": "test", "response_id": "rsp", "effort": "low", "usage": None, "service_tier": None,
                   "web_search_calls": 0, "web_urls": []}
        from tests.test_judge import TRANSCRIPT, example
        hashes, used = [], []
        for auth in (openai_api.key_auth("unit-test-key"), plan_auth()):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                log = root / "talk.log.md"
                log.write_text(TRANSCRIPT)
                args = judge_options(["research", "--log", str(log), "--cache", str(root / "case"), "--language", "en",
                                      "--no-search", "--assessed-on", "2026-12-01"])

                def call(params, paid, auth=auth):
                    used.append(paid)
                    return example(), {**receipt}

                with patch.object(billing, "resolve", return_value=auth), patch.object(api, "call_once", side_effect=call), \
                        contextlib.redirect_stdout(io.StringIO()):
                    cli.execute(args)
                hashes.append(json.loads((root / "case/report.json").read_text())["runs"][0]["request_sha256"])
        self.assertEqual(hashes[0], hashes[1])
        self.assertEqual([auth.source for auth in used], ["api-key", "chatgpt-plan"])


class PlanUsageTests(unittest.TestCase):
    def setUp(self):
        secrets = patch.object(core, "SECRETS", set())
        secrets.start()
        self.addCleanup(secrets.stop)

    def recorded(self, *auths):
        with tempfile.TemporaryDirectory() as tmp:
            diagnostics = core.RunDiagnostics(Path(tmp) / "talk.mkv", Path(tmp) / "talk.summary.html", "")
        token = core.CURRENT_RUN.set(diagnostics)
        usage = {"input_tokens": 1500, "output_tokens": 300}
        try:
            core.processing_stage("summary levels")
            for auth in auths:
                done = stream({"status": "completed", "model": "gpt-6.2-sol", "service_tier": "default", "usage": usage, "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "Done."}]}]})
                with patch.object(urllib.request, "urlopen", return_value=done), patch.object(core, "say"):
                    openai_api.api_request(auth, "gpt-6.2-sol", "low", "Prompt", "Text")
        finally:
            core.CURRENT_RUN.reset(token)
        return diagnostics.run

    def test_only_a_plan_row_names_its_billing_source_last(self):
        rows = self.recorded(openai_api.key_auth("unit-test-key"), plan_auth())["text_usage"]
        self.assertEqual(list(rows[0]), ["stage", "model", "effort", "response_id", "usage", "status", "service_tier"])
        self.assertEqual(list(rows[1])[-1], "billing")
        self.assertEqual(rows[1]["billing"], "chatgpt-plan")

    def one_request_cost(self):
        """What one recorded request costs through the API key, as every report prices it."""
        return report_usage.request_cost("gpt-6.2-sol", "default", {"input_tokens": 1500, "output_tokens": 300}, 0,
                                         report_usage.load_pricing())

    def test_console_line_and_footer_price_plan_requests_at_api_rates_not_charged(self):
        run = self.recorded(plan_auth(), plan_auth())
        cost = self.one_request_cost()
        assert cost is not None
        both = cost.plus(cost)
        self.assertEqual(report_usage.console_line(run), "API usage: 2 requests · 3,000 input · 600 output tokens · "
                         f"ChatGPT plan · ≈ ${both.total:.3f} at API rates, not charged")
        footer = report_usage.render_usage(run)
        self.assertIn('<span class="api-usage-total"><strong>ChatGPT plan</strong> <span class="api-usage-tag">not charged'
                      f'</span> · <em>≈ ${both.total:.3f} at API rates</em></span>', footer)
        self.assertIn(f"<strong>3,000</strong> input <small>· <em>${both.input:.3f}</em></small>", footer)
        self.assertIn('<th scope="col">At API rates</th>', footer)
        self.assertIn(f"<td><em>${both.total:.4f}</em><small>not charged</small></td>", footer)
        self.assertIn(f"<td>3,000<small><em>${both.input:.4f}</em></small></td>", footer)
        # No "$" icon and no estimate: nothing was charged.
        self.assertNotIn("api-usage-amount", footer)
        self.assertNotIn(" est.", footer)
        self.assertNotIn("Usage or pricing is unavailable", footer)
        self.assertIn(report_usage.PLAN_NOTE, footer)

    def test_a_mixed_run_keeps_the_plan_amount_out_of_the_estimate(self):
        mixed = self.recorded(openai_api.key_auth("unit-test-key"), plan_auth())
        alone = self.recorded(openai_api.key_auth("unit-test-key"))
        cost = self.one_request_cost()
        assert cost is not None
        price = report_usage.console_line(alone).rsplit(" · ", 1)[1]
        self.assertEqual(price, f"≈ ${cost.total:.3f} est.")
        self.assertEqual(report_usage.console_line(mixed), "API usage: 2 requests · 3,000 input · 600 output tokens · "
                         f"{price} · 1 request on ChatGPT plan: ≈ ${cost.total:.3f} at API rates, not charged")
        footer = report_usage.render_usage(mixed)
        self.assertIn(f'aria-label="Approximately {cost.total:.3f} US dollars"', footer)
        self.assertIn(f" est. · 1 request on ChatGPT plan: <em>≈ ${cost.total:.3f} at API rates</em> "
                      '<span class="api-usage-tag">not charged</span></span>', footer)
        # The amounts beside the token counts would mix two payers, so the line has none.
        self.assertIn("<strong>3,000</strong> input</span>", footer)
        self.assertIn(f"<small>1 request on ChatGPT plan: <em>${cost.total:.4f}</em>, not charged</small>", footer)
        self.assertIn('<th scope="col">Estimated cost</th>', footer)
        self.assertEqual(report_usage.priced_usage(mixed)[1]["Video summaries"].cost,
                         report_usage.priced_usage(alone)[1]["Video summaries"].cost)

    def test_a_plan_amount_is_the_price_of_the_same_usage_through_the_api_key(self):
        usage = {"input_tokens": 480_346, "output_tokens": 91_843, "output_tokens_details": {"reasoning_tokens": 33_093},
                 "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 21_327,
                                          "cache_write_tokens_details": {"ttl_30m_tokens": 21_327, "ttl_12h_tokens": 0}}}
        row = {"stage": "debate judge", "model": "gpt-6.3-astra", "effort": "max", "usage": usage,
               "service_tier": "default", "web_search_calls": 93}
        pricing = report_usage.load_pricing()
        expected = report_usage.request_cost("gpt-6.3-astra", "default", usage, 93, pricing)
        assert expected is not None
        self.assertEqual(expected.total, Decimal("14.211424"))
        plan = report_usage.summarize_usage(cast(core.DiagnosticRun, {"text_usage": [{**row, "billing": "chatgpt-plan"}]}),
                                            pricing)["Debate judge"]
        key = report_usage.summarize_usage(cast(core.DiagnosticRun, {"text_usage": [row]}), pricing)["Debate judge"]
        self.assertEqual((plan.plan_cost, plan.plan_priced, plan.priced, plan.cost), (expected, 1, 0, 0))
        self.assertEqual(report_usage.RequestCost(key.input_cost, key.output_cost, key.tool_cost), expected)
        from tests.test_judge import report, research_run
        saved = report()
        saved["runs"] = [cast(model.JudgeRun, {**research_run(), "model": "gpt-6.3-astra", "effort": "max",
                                               "usage": usage, "service_tier": "default", "web_search_calls": 93,
                                               "billing": "chatgpt-plan"})]
        section = render.usage(saved)
        self.assertEqual(section["runs"][0]["cost"], str(expected.total))
        self.assertEqual(section.get("plan"), {"runs": 1, "priced": 1, "input_cost": str(expected.input),
                                               "output_cost": str(expected.output),
                                               "web_search_cost": str(expected.tools), "cost": str(expected.total)})
        self.assertEqual((section["priced"], section["cost"]), (0, "0"))

    def test_a_plan_request_without_an_api_price_shows_the_plan_and_marks_the_amount_partial(self):
        usage = {"input_tokens": 1500, "output_tokens": 300}
        row = {"stage": "summary levels", "model": "gpt-6.2-sol", "effort": "low", "usage": usage,
               "service_tier": "default", "billing": "chatgpt-plan"}
        unpriced = cast(core.DiagnosticRun, {"text_usage": [{**row, "model": "plan-only-model"}]})
        self.assertTrue(report_usage.console_line(unpriced).endswith(" · ChatGPT plan, not charged"))
        footer = report_usage.render_usage(unpriced)
        self.assertIn('<strong>ChatGPT plan</strong> <span class="api-usage-tag">not charged</span></span>', footer)
        self.assertIn("<td>ChatGPT plan<small>not charged</small></td>", footer)
        self.assertNotIn("<em>", footer)
        self.assertIn("Usage or pricing is unavailable for some requests.", footer)
        partial = cast(core.DiagnosticRun, {"text_usage": [row, {**row, "model": "plan-only-model"}]})
        cost = self.one_request_cost()
        assert cost is not None
        self.assertTrue(report_usage.console_line(partial).endswith(
            f" · ChatGPT plan · ≈ ${cost.total:.3f} partial est. at API rates, not charged"))
        footer = report_usage.render_usage(partial)
        self.assertIn(f"<em>≈ ${cost.total:.3f} partial est. at API rates</em>", footer)
        self.assertIn(f"<em>${cost.total:.4f}</em> (partial)<small>not charged</small>", footer)

    def test_api_key_usage_renders_as_before_plan_pricing(self):
        """The footer, console line and judge usage blocks of API-key requests, byte for byte as rendered before
        plan requests were priced (tests/golden/api-key-usage.txt)."""
        from judge import render as judge_render
        from tests.test_judge import report, research_run
        usage = {"input_tokens": 6430, "input_tokens_details": {"cached_tokens": 1024, "cache_write_tokens": 300,
                 "cache_write_tokens_details": {"ttl_30m_tokens": 300, "ttl_12h_tokens": 0}},
                 "output_tokens": 4117, "output_tokens_details": {"reasoning_tokens": 1906}}
        row = {"stage": "reconciliation", "model": "gpt-6.2-sol", "effort": "xhigh", "usage": usage, "service_tier": "default"}
        run = cast(core.DiagnosticRun, {
            "audio_usage": [{"model": "gpt-transcribe", "usage": {"seconds": 384.5}}],
            "text_usage": [row, {**row, "stage": "summary level 1"}, {**row, "stage": "report header", "model": "unknown-model"},
                           {**row, "stage": "debate judge", "model": "gpt-6.3-astra", "effort": "max",
                            "web_search_calls": 93}]})
        rendered = [report_usage.console_line(run), report_usage.render_usage(run)]
        for language in ("en", "ru"):
            saved = report()
            saved["analysis"]["header"]["language"] = language
            saved["runs"] = [cast(model.JudgeRun, {**research_run(), "model": "gpt-6.3-astra", "effort": "max",
                                                   "usage": usage, "service_tier": "default", "web_search_calls": 93}),
                             cast(model.JudgeRun, {**research_run(), "mode": "revise", "model": "gpt-6.2-astra",
                                                   "usage": usage, "service_tier": None})]
            judge = model.Judgment(saved)
            html = judge_render.render(judge, judge_render.section_data(judge))
            start = html.index('<aside class="usage"')
            rendered.append(html[start:html.index("</aside>", start) + len("</aside>")])
            self.assertNotIn("plan", judge_render.usage(saved))
        golden = Path(__file__).with_name("golden") / "api-key-usage.txt"
        self.assertEqual("\n".join(rendered) + "\n", golden.read_text(encoding="utf-8"))

    def test_receipt_names_the_plan_only_when_it_paid(self):
        message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "{}"}]}
        params = cast(openai_api.Request, {"model": "test", "input": "x", "reasoning": {"effort": "low"}})
        receipts = []
        for auth in (openai_api.key_auth("unit-test-key"), plan_auth()):
            done = stream({"status": "completed", "model": "test", "output": [message]})
            with patch.object(urllib.request, "urlopen", return_value=done), contextlib.redirect_stdout(io.StringIO()):
                receipts.append(api.call_once(params, auth)[1])
        self.assertNotIn("billing", receipts[0])
        self.assertEqual(list(receipts[1])[-1], "billing")
        self.assertEqual({**receipts[1]}, {**receipts[0], "billing": "chatgpt-plan"})

    def test_judge_usage_block_prices_plan_runs_at_api_rates_beside_the_estimate(self):
        from tests.test_judge import report, research_run
        saved = report()
        usage = {"input_tokens": 100_000, "output_tokens": 10_000}
        saved["runs"] = [cast(model.JudgeRun, {**research_run(), "model": "gpt-6.2-astra", "usage": usage,
                                               "service_tier": "default"}),
                         cast(model.JudgeRun, {**research_run(), "mode": "revise", "model": "gpt-6.2-astra",
                                               "usage": usage, "service_tier": "default", "billing": "chatgpt-plan"})]
        cost = report_usage.request_cost("gpt-6.2-astra", "default", usage, 0, report_usage.load_pricing())
        assert cost is not None
        section = render.usage(saved)
        self.assertEqual([run["cost"] for run in section["runs"]], [str(cost.total)] * 2)
        self.assertEqual(section["runs"][1].get("billing"), "chatgpt-plan")
        self.assertEqual((section["cost"], section["priced"]), (str(cost.total), 1))
        self.assertEqual(section.get("plan", {}).get("cost"), str(cost.total))
        self.assertEqual(section["input_tokens"], 200_000)

        def block(language="en"):
            saved["analysis"]["header"]["language"] = language
            html = render.render(model.Judgment(saved), render.section_data(model.Judgment(saved)))
            return html[html.index('<aside class="usage"'):html.index("</aside>", html.index('<aside class="usage"'))]

        mixed = block()
        self.assertIn(f"<strong>≈ ${cost.total:.3f}</strong> est. · 1 on ChatGPT plan: <em>≈ ${cost.total:.3f} at API "
                      'rates</em> <span class="usage-tag">not charged</span></span>', mixed)
        self.assertIn("<strong>200,000</strong> input</span>", mixed)
        self.assertIn(f"<td><em>${cost.total:.4f}</em><small>not charged</small></td>", mixed)
        self.assertIn(f"<td>${cost.total:.4f}<small>1 on ChatGPT plan: <em>${cost.total:.4f}</em>, not charged</small></td>",
                      mixed)
        self.assertIn('<th scope="col">Estimated cost</th>', mixed)
        self.assertNotIn("partial", mixed)
        saved["runs"] = [{**saved["runs"][1], "mode": "research"}]
        alone = block()
        self.assertIn('<span class="usage-total"><strong>ChatGPT plan</strong> <span class="usage-tag">not charged</span>'
                      f" · <em>≈ ${cost.total:.3f} at API rates</em></span>", alone)
        self.assertIn(f"<strong>100,000</strong> input · <em>${cost.input:.3f}</em></span>", alone)
        self.assertIn('<th scope="col">At API rates</th>', alone)
        self.assertIn("Amounts in italics are what these requests would cost at API rates", alone)
        russian = block("ru")
        self.assertIn('<strong>подписка ChatGPT</strong> <span class="usage-tag">не списано</span>'
                      f" · <em>≈ ${cost.total:.3f} по тарифам API</em>", russian)
        self.assertIn('<th scope="col">По тарифам API</th>', russian)
        # A judgment the API key paid keeps its section as before: no plan keys.
        saved["runs"] = [{**saved["runs"][0]}]
        del saved["runs"][0]["billing"]
        self.assertNotIn("plan", render.usage(saved))
        self.assertNotIn("billing", render.usage(saved)["runs"][0])

    def test_saved_plan_judgment_gets_its_amounts_on_render_without_a_rewrite(self):
        from tests.test_judge import report, research_run
        saved = report()
        saved["runs"] = [cast(model.JudgeRun, {**research_run(), "model": "gpt-6.2-astra", "service_tier": "default",
                                               "usage": {"input_tokens": 1000, "output_tokens": 100},
                                               "billing": "chatgpt-plan"})]
        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "case"
            case.mkdir()
            (case / "report.json").write_text(json.dumps(saved), encoding="utf-8")
            before = (case / "report.json").read_bytes()
            with patch.object(api, "call_once", side_effect=AssertionError("network during render")):
                cli.execute(judge_options(["render", "--cache", str(case)]))
            html = (case / "report.html").read_text(encoding="utf-8")
            self.assertEqual((case / "report.json").read_bytes(), before)
        self.assertIn('<span class="usage-tag">not charged</span> · <em>≈ $', html)

    def test_judge_run_in_a_recording_joins_its_usage_with_the_billing_source(self):
        from judge import show
        from tests.test_judge import TRANSCRIPT, example
        receipt = {"model": "test", "response_id": "rsp", "effort": "low", "usage": {"input_tokens": 5, "output_tokens": 1},
                   "service_tier": None, "web_search_calls": 0, "web_urls": [], "billing": "chatgpt-plan"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            diagnostics = core.RunDiagnostics(root / "talk.mkv", root / "talk.summary.html", "")
            args = judge_options(["research", "--log", "talk.log.md", "--cache", str(root / "case"), "--language", "en",
                                  "--no-search"])
            token = core.CURRENT_RUN.set(diagnostics)
            try:
                with patch.object(billing, "resolve", return_value=plan_auth()), \
                        patch.object(api, "call_once", return_value=(example(), receipt)), \
                        contextlib.redirect_stdout(io.StringIO()) as printed:
                    cli.execute(args, model.snapshot("talk.log.md", TRANSCRIPT))
            finally:
                core.CURRENT_RUN.reset(token)
            judge = model.Judgment(json.loads((root / "case/report.json").read_text()))
        self.assertEqual(diagnostics.run["text_usage"][0].get("billing"), "chatgpt-plan")
        self.assertIn("paid by the ChatGPT plan", printed.getvalue())
        self.assertEqual(judge.report["runs"][0].get("billing"), "chatgpt-plan")
        self.assertTrue(show.usage_text(judge)[0].endswith(", ChatGPT plan"))



class PipelineBillingTests(unittest.TestCase):
    def run_files(self, *options, auth=None, key=""):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "talk.mkv"
            source.write_bytes(b"fixture")
            args = parse_options(["-f", str(source), "--output-dir", tmp, "--transcription-model", core.ONLINE_MODE,
                                  *options])
            args.cache_dir = Path(tmp) / ".cache"
            lines = []
            with patch.dict(os.environ), patch.object(billing, "resolve", return_value=auth) as resolve, \
                    patch.object(billing, "api_key", return_value=key), \
                    patch.object(recording_pipeline, "process_file") as process, \
                    patch.object(core, "say", side_effect=lines.append):
                result = recording_pipeline.process_files([source], args)
            return result, resolve, process, lines

    def test_text_stages_receive_the_resolved_payment_once(self):
        auth = plan_auth()
        result, resolve, process, _ = self.run_files(auth=auth)
        self.assertEqual(result, 0)
        resolve.assert_called_once()
        self.assertIs(process.call_args.args[2], auth)

    def test_offline_resolves_nothing(self):
        with patch.object(recording_pipeline, "check_platform_mode"), patch.object(core, "require_platform"):
            result, resolve, process, _ = self.run_files("--offline")
        resolve.assert_not_called()
        self.assertIsNone(process.call_args.args[2])

    def test_summary_only_needs_a_payment_method(self):
        with self.assertRaisesRegex(core.AppError, r"^No payment method is set up for OpenAI requests\."):
            self.run_files("--summary-only")

    def test_errors_redact_the_key_and_the_plan_token(self):
        failure = core.AppError(f"Upstream echoed sk-unit-test-key-0000 and {TOKEN}.")
        with patch.object(core, "SECRETS", {TOKEN}):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "talk.mkv"
                source.write_bytes(b"fixture")
                args = parse_options(["-f", str(source), "--output-dir", tmp, "--transcription-model", core.ONLINE_MODE])
                args.cache_dir = Path(tmp) / ".cache"
                lines = []
                with patch.dict(os.environ), patch.object(billing, "resolve", return_value=plan_auth()), \
                        patch.object(billing, "api_key", return_value="sk-unit-test-key-0000"), \
                        patch.object(recording_pipeline, "process_file", side_effect=failure), \
                        patch.object(core, "say", side_effect=lines.append):
                    self.assertEqual(recording_pipeline.process_files([source], args), 1)
        error = next(line for line in lines if line.startswith("ERROR:"))
        self.assertEqual(error, "ERROR: Upstream echoed [key redacted] and [redacted].")



def renewing(answers):
    """A plan Auth whose renew returns the next of `answers` (or raises it) and then hands out a new token."""
    current, asked = [TOKEN], []

    def renew(refused):
        asked.append(refused)
        result = answers.pop(0)
        if isinstance(result, Exception):
            raise result
        if result:
            current[0] = TOKEN + "-renewed"
        return result

    return openai_api.Auth("chatgpt-plan", lambda: current[0], renew), {"asked": asked}


class RenewalTests(unittest.TestCase):
    """An HTTP 401 asks the billing source once for another bearer, then sends the request once more."""

    def setUp(self):
        for target in (patch.object(core, "SECRETS", set()), patch.object(core, "say")):
            target.start()
            self.addCleanup(target.stop)

    def calls(self):
        """Both senders: the pipeline's api_request and the judge's call_once, with what each returns."""
        message = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "{}"}]}
        done = {"status": "completed", "model": "test", "output": [message]}
        params = cast(openai_api.Request, {"model": "test", "input": "x", "reasoning": {"effort": "low"}})
        return {"pipeline": (lambda auth: openai_api.api_request(auth, "test", "low", "Prompt", "Text"), lambda: stream(done)),
                "judge": (lambda auth: json.dumps(api.call_once(params, auth)[0]), lambda: stream(done))}

    def test_renewed_bearer_is_sent_once_more_and_succeeds(self):
        for name, (send, ok) in self.calls().items():
            auth, state = renewing([True])
            seen = []

            def post(request, **kwargs):
                seen.append(request.get_header("Authorization"))
                if len(seen) == 1:
                    raise http_error(401, {})
                return ok()

            with self.subTest(name), patch.object(urllib.request, "urlopen", side_effect=post), \
                    patch.object(time, "sleep") as sleep, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(send(auth), "{}")
                self.assertEqual(seen, ["Bearer " + TOKEN, "Bearer " + TOKEN + "-renewed"])
                self.assertEqual(state["asked"], [TOKEN])
                sleep.assert_not_called()

    def test_refused_again_or_not_renewed_ends_with_the_sign_in_message(self):
        for name, (send, _) in self.calls().items():
            for answers, posts in (([True], 2), ([False], 1)):
                auth, state = renewing(list(answers))
                with self.subTest(name, renewed=answers[0]), \
                        patch.object(urllib.request, "urlopen", side_effect=lambda *a, **k: (_ for _ in ()).throw(
                            http_error(401, {}))) as post, contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(core.AppError, r"^ChatGPT sign-in was not accepted\."):
                        send(auth)
                    self.assertEqual(post.call_count, posts)
                    self.assertEqual(len(state["asked"]), 1)

    def test_a_renewal_error_propagates_as_it_is(self):
        for name, (send, _) in self.calls().items():
            failure = core.AppError("ChatGPT sign-in expired. Run ./scribe.sh --setup to sign in again.")
            auth, _ = renewing([failure])
            with self.subTest(name), patch.object(urllib.request, "urlopen", side_effect=http_error(401, {})) as post, \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(core.AppError) as raised:
                    send(auth)
                self.assertIs(raised.exception, failure)
                post.assert_called_once()

    def test_api_key_401_is_not_renewed(self):
        with patch.object(urllib.request, "urlopen", side_effect=http_error(401, {})) as post:
            with self.assertRaisesRegex(core.AppError, r"^OpenAI: invalid API key\."):
                openai_api.api_request(openai_api.key_auth("unit-test-key"), "test", "low", "Prompt", "Text")
            post.assert_called_once()
        with patch.object(urllib.request, "urlopen", side_effect=http_error(401, {})) as post, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, r"^OpenAI HTTP 401 \(no code\)\.$"):
                api.call_once(cast(openai_api.Request, {"model": "test"}), openai_api.key_auth("unit-test-key"))
            post.assert_called_once()


class ReviewFixTests(unittest.TestCase):
    def test_no_billing_choice_sends_no_audio_even_with_a_saved_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "talk.mkv"
            source.write_bytes(b"fixture")
            args = parse_options(["-f", str(source), "--output-dir", tmp, "--transcription-model", core.COMBINED_MODE])
            args.cache_dir = Path(tmp) / ".cache"
            settings = cast(recognition.RecognitionSettings, {"source": core.source_signature(source)})
            local = {"duration": 1, "words": [], "voices": [], "turns": []}
            missing = recognition.MissingKey("OPENAI_API_KEY is not configured for GPT-Transcribe.")
            for choice, sent, warning in (("none", "", "SCRIBE_BILLING is none, so no audio is sent to GPT-Transcribe."),
                                          ("api-key", "sk-saved-key", "OPENAI_API_KEY is not configured")):
                with self.subTest(choice), patch.object(billing, "choice", return_value=choice), \
                        patch.object(billing, "api_key", return_value="sk-saved-key"), \
                        patch.object(recognition, "local_checkpoints", return_value=(None, None)), \
                        patch.object(recognition, "extract_audio"), patch.object(recognition, "forecast_local"), \
                        patch.object(core, "source_unchanged", return_value=True), \
                        patch.object(recognition, "transcribe_gpt", side_effect=missing) as gpt, \
                        patch.object(recognition, "local_recognition", return_value=local), \
                        patch.object(recording_pipeline, "reconcile_final", return_value="final"), \
                        patch.object(core, "say") as say:
                    recording_pipeline.compute_final(source, args, None, Path(tmp), settings,
                                                     {"transcription_model": core.COMBINED_MODE},
                                                     core.source_snapshot(source), False)
                    self.assertEqual(gpt.call_args.args[3], sent)
                    # The warning names the saved choice, not a missing key, when .env still holds one.
                    self.assertIn(warning, say.call_args.args[0])

    def test_comment_filter_paid_by_the_plan_is_recorded_as_plan_usage(self):
        from tests.test_youtube_comments import VIDEO, row
        snapshot = cast(youtube_comments.CommentSnapshot, {"video_id": VIDEO, "comments": [row("a"), row("b")]})
        usage = {"input_tokens": 1000, "output_tokens": 10}

        def post(request, **kwargs):
            verdicts = dict.fromkeys(json.loads(json.loads(request.data)["input"][0]["content"])["comments"], True)
            return stream({"status": "completed", "model": "gpt-6-luna", "service_tier": "default", "usage": usage,
                           "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(verdicts)}]}]})

        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "SECRETS", set()), patch.object(core, "say"), \
                patch.object(urllib.request, "urlopen", side_effect=post):
            diagnostics = core.RunDiagnostics(Path(tmp) / "talk.mkv", Path(tmp) / "talk.summary.html", "")
            token = core.CURRENT_RUN.set(diagnostics)
            try:
                youtube_comments.filter_youtube_comments(Path(tmp), snapshot, "Title", plan_auth())
            finally:
                core.CURRENT_RUN.reset(token)
        rows = diagnostics.run["text_usage"]
        self.assertEqual([row.get("billing") for row in rows], ["chatgpt-plan"])
        self.assertRegex(report_usage.console_line(diagnostics.run),
                         r" · ChatGPT plan · ≈ \$\d+\.\d{3} at API rates, not charged$")

    def test_error_lines_keep_file_names_that_look_like_keys(self):
        name = "desk-recording-2026.mkv"
        failure = core.AppError(f"Cannot read /tmp/{name}: sk-unit-test-key-0000 and {TOKEN}.")
        expected = f"ERROR: Cannot read /tmp/{name}: [key redacted] and [redacted]."
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "SECRETS", {TOKEN}):
            source = Path(tmp) / name
            source.write_bytes(b"fixture")
            args = parse_options(["-f", str(source), "--output-dir", tmp, "--transcription-model", core.ONLINE_MODE])
            args.cache_dir = Path(tmp) / ".cache"
            lines = []
            with patch.dict(os.environ), patch.object(billing, "resolve", return_value=None), \
                    patch.object(billing, "api_key", return_value="sk-unit-test-key-0000"), \
                    patch.object(recording_pipeline, "process_file", side_effect=failure), \
                    patch.object(core, "say", side_effect=lines.append):
                recording_pipeline.process_files([source], args)
            self.assertIn(expected, lines)
            # The monitor prints its error line the same way.
            monitor = parse_options(["--monitor-dir", tmp, "--output-dir", tmp])
            clock = {"now": 0.0}

            def sleep(seconds):
                clock["now"] += seconds
                if clock["now"] > 600:
                    raise KeyboardInterrupt
                source.write_bytes(source.read_bytes() + b"x") if clock["now"] < 20 else None

            lines.clear()
            with patch.object(billing, "api_key", return_value="sk-unit-test-key-0000"), \
                    patch.object(billing, "console_line", return_value="Billing: test"), \
                    patch.object(recording_monitor, "obs_mkv_readiness", return_value=(True, "ready")), \
                    patch.object(recording_pipeline, "completed_pair", return_value=False), \
                    patch.object(recording_pipeline, "process_files", side_effect=failure), \
                    patch.object(time, "monotonic", side_effect=lambda: clock["now"]), \
                    patch.object(time, "sleep", side_effect=sleep), patch.object(core, "say", side_effect=lines.append), \
                    self.assertRaises(KeyboardInterrupt):
                recording_monitor.monitor_directory(monitor)
            self.assertIn(expected, lines)

class BillingLineTests(unittest.TestCase):
    LINE = "Billing: ChatGPT plan · a***@example.com"

    MODELS = "Models for this account: gpt-6.3-astra, gpt-6-luna"

    def run_files(self, *options, count=2, models=""):
        with tempfile.TemporaryDirectory() as tmp:
            sources = [Path(tmp) / f"talk-{n}.mkv" for n in range(count)]
            for source in sources:
                source.write_bytes(b"fixture")
            args = parse_options([*(arg for source in sources for arg in ("-f", str(source))), "--output-dir", tmp, *options])
            args.cache_dir = Path(tmp) / ".cache"
            lines = []
            with patch.dict(os.environ), patch.object(billing, "resolve", return_value=plan_auth()), \
                    patch.object(billing, "api_key", return_value=""), \
                    patch.object(billing, "console_line", return_value=self.LINE) as line, \
                    patch.object(billing, "models_line", return_value=models), \
                    patch.object(recording_pipeline, "process_file"), \
                    patch.object(recording_pipeline, "check_platform_mode"), patch.object(core, "require_platform"), \
                    patch.object(core, "say", side_effect=lines.append):
                recording_pipeline.process_files(sources, args)
            return lines, line

    def test_one_line_per_run_naming_audio_only_when_gpt_transcribe_hears_it(self):
        cases = {(core.ONLINE_MODE,): True, (core.COMBINED_MODE,): True, ("whisperx",): False,
                 (core.ONLINE_MODE, "--summary-only"): False}
        for options, audio in cases.items():
            with self.subTest(options=options):
                lines, line = self.run_files("--transcription-model", *options)
                self.assertEqual(lines.count(self.LINE), 1)
                self.assertLess(lines.index(self.LINE), next(i for i, text in enumerate(lines) if text.startswith("\n[1/2]")))
                line.assert_called_once_with(audio_api=audio)

    def test_the_account_models_follow_the_billing_line_once_when_there_is_a_list(self):
        lines, _ = self.run_files(models=self.MODELS)
        self.assertEqual(lines[lines.index(self.LINE) + 1], self.MODELS)
        self.assertEqual(lines.count(self.MODELS), 1)
        lines, _ = self.run_files()
        self.assertFalse(any(text.startswith("Models for this account") for text in lines))
        self.assertNotIn("", lines)

    def test_offline_prints_no_billing_line(self):
        with patch.object(billing, "models_line", side_effect=AssertionError("no request with --offline")):
            lines, line = self.run_files("--offline")
        line.assert_not_called()
        self.assertNotIn(self.LINE, lines)

    def test_monitor_prints_the_line_once_at_start_and_not_per_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = parse_options(["--monitor-dir", tmp, "--output-dir", tmp])
            lines = []
            with patch.object(billing, "console_line", return_value=self.LINE), \
                    patch.object(core, "say", side_effect=lines.append), \
                    patch.object(time, "sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                recording_monitor.monitor_directory(args)
            self.assertEqual(lines.count(self.LINE), 1)
            offline = parse_options(["--monitor-dir", tmp, "--output-dir", tmp, "--offline"])
            with patch.object(billing, "console_line", return_value=self.LINE) as line, patch.object(core, "say"), \
                    patch.object(time, "sleep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                recording_monitor.monitor_directory(offline)
            line.assert_not_called()
        # The recording the monitor hands to process_files prints no second line.
        lines, line = self.run_files("--transcription-model", core.ONLINE_MODE, count=1)
        line.assert_called_once()
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "talk.mkv"
            source.write_bytes(b"fixture")
            args = parse_options(["--monitor-dir", tmp, "--output-dir", tmp, "--transcription-model", core.ONLINE_MODE])
            args.cache_dir = Path(tmp) / ".cache"
            with patch.dict(os.environ), patch.object(billing, "resolve", return_value=None), \
                    patch.object(billing, "console_line", return_value=self.LINE) as line, \
                    patch.object(recording_pipeline, "process_file"), patch.object(core, "say"):
                recording_pipeline.process_files([source], args)
            line.assert_not_called()

    def test_judge_prints_the_line_for_requests_only(self):
        from tests.test_judge import TRANSCRIPT, example
        receipt = {"model": "test", "response_id": "rsp", "effort": "low", "usage": None, "service_tier": None,
                   "web_search_calls": 0, "web_urls": []}
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "talk.log.md"
            log.write_text(TRANSCRIPT)
            commands = {"research": ["research", "--log", str(log), "--cache", str(Path(tmp) / "case"), "--language", "en",
                                     "--no-search"],
                        "render": ["render", "--cache", str(Path(tmp) / "case")]}
            for name, argv in commands.items():
                with self.subTest(name), patch.object(sys, "argv", ["judge.sh", *argv]), patch.object(core, "load_env"), \
                        patch.object(billing, "console_line", return_value=self.LINE), \
                        patch.object(billing, "resolve", return_value=plan_auth()), \
                        patch.object(api, "call_once", return_value=(example(), receipt)), \
                        contextlib.redirect_stdout(io.StringIO()) as printed:
                    self.assertEqual(cli.main(), 0)
                lines = printed.getvalue().splitlines()
                self.assertEqual(lines.count(self.LINE), 1 if name == "research" else 0)
                if name == "research":
                    self.assertEqual(lines[0], self.LINE)

if __name__ == "__main__":
    unittest.main()
