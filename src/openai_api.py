"""OpenAI text requests, returned usage and model context limits."""
from __future__ import annotations

import http.client
import json
import math
import re
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from contextvars import ContextVar

import core

API_URL = "https://api.openai.com/v1/responses"

CURRENT_RESPONSES = ContextVar("scribe_responses", default=None)

# Seconds between streamed-progress lines; long answers otherwise look hung.
PROGRESS_INTERVAL = 15
TERMINAL_EVENTS = ("response.completed", "response.incomplete", "response.failed")

EFFORTS = ("low", "medium", "high", "xhigh", "max")
BARE_MODEL_EFFORT = "medium"


def parse_model_spec(value):
    """Split one MODEL[:EFFORT] selection; a bare model uses BARE_MODEL_EFFORT."""
    model, separator, effort = value.strip().partition(":")
    effort = effort if separator else BARE_MODEL_EFFORT
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model) or effort not in EFFORTS:
        raise ValueError(f"Invalid model selection: {value!r}.")
    return model, effort


class StreamProgress:
    """Print observed tool activity and distinguish API usage from wire-size estimates."""

    def __init__(self, interval=None, *, request_bytes=None):
        self.interval = PROGRESS_INTERVAL if interval is None else interval
        self.request_bytes = request_bytes
        self.started = self.last_event = time.monotonic()
        self.first_delta = None
        self.text_bytes = 0
        self.tokens = {}
        self.final_token_fields = set()
        self.web_calls = {}
        self.web_indices = {}
        self.reasoning_seen = False
        self.status = None
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stopped.set()
        self.thread.join()
        if self.status or exc[0] is not None:
            core.say(self.line(final=True))

    def _web_call(self, index, item_id, action):
        # Lifecycle events and output items refer to the same call by ID and output index.
        if index is not None and item_id:
            self.web_indices[index] = item_id
            indexed_action = self.web_calls.pop(index, None)
            if indexed_action:
                self.web_calls[item_id] = indexed_action
        key = item_id or self.web_indices.get(index, index)
        if key is not None:
            self.web_calls.setdefault(key, None)
            if action in ("search", "open_page", "find_in_page"):
                self.web_calls[key] = action

    def event(self, event):
        kind = event.get("type") or ""
        response = event.get("response") or {}
        with self.lock:
            self.last_event = time.monotonic()
            if kind == "response.output_text.delta" and event.get("delta"):
                if self.first_delta is None:
                    self.first_delta = self.last_event
                self.text_bytes += len(event["delta"].encode("utf-8"))
            if kind in TERMINAL_EVENTS or kind == "error":
                self.status = kind.rsplit(".", 1)[-1]
            item = event.get("item") or {}
            if item.get("type") == "reasoning" or kind.startswith("response.reasoning_"):
                self.reasoning_seen = True
            if kind.startswith("response.web_search_call.") or item.get("type") == "web_search_call":
                self._web_call(event.get("output_index"), event.get("item_id") or item.get("id"),
                               (item.get("action") or {}).get("type"))
            for index, item in enumerate(response.get("output") or []):
                if item.get("type") == "reasoning":
                    self.reasoning_seen = True
                elif item.get("type") == "web_search_call":
                    self._web_call(index, item.get("id"), (item.get("action") or {}).get("type"))

            usage = response.get("usage") or event.get("usage")
            if usage:
                input_details = usage.get("input_tokens_details") or {}
                output_details = usage.get("output_tokens_details") or {}
                counts = {
                    "input": usage.get("input_tokens"),
                    "output": usage.get("output_tokens"),
                    "reasoning": output_details.get("reasoning_tokens"),
                    "total": usage.get("total_tokens"),
                    "cache read": input_details.get("cached_tokens"),
                    "cache write": input_details.get("cache_write_tokens"),
                }
                reported = {key: value for key, value in counts.items() if type(value) is int and value >= 0}
                self.tokens.update(reported)
                if kind in TERMINAL_EVENTS or kind == "error":
                    self.final_token_fields = set(reported)

    def line(self, now=None, *, final=False):
        with self.lock:
            now = time.monotonic() if now is None else now
            state = (self.status or "interrupted") if final else "progress"
            fields = [f"  OpenAI {state} · elapsed {core.clock(now - self.started)}"]
            missing = "not reported" if final else "pending"
            visible = (self.text_bytes + 3) // 4
            counts = {key: f"{value:,}" for key, value in self.tokens.items()}
            if final:
                for key in counts.keys() - self.final_token_fields:
                    counts[key] += " (last reported)"
            for key in ("input", "output", "reasoning"):
                shown = counts.get(key, missing)
                if key not in counts and not final:
                    if key == "input" and self.request_bytes is not None:
                        shown += f" (~{(self.request_bytes + 3) // 4:,} submitted)"
                    if key == "output" and self.first_delta is not None:
                        shown += f" (~{visible:,} visible)"
                    if key == "reasoning" and self.reasoning_seen:
                        shown += " (activity observed)"
                fields.append(f"{key} tokens {shown}")
            actions = Counter(a for a in self.web_calls.values() if a)
            web = f"web calls {len(self.web_calls)}"
            if actions:
                web += " (" + ", ".join(f"{name} {actions[name]}" for name in sorted(actions)) + ")"
            fields.append(web)
            fields.extend(f"{key} {counts[key]}" for key in ("total", "cache read", "cache write") if key in counts)
            if self.first_delta is not None and not final:
                rate = visible / max(now - self.first_delta, 1)
                fields.append(f"~{rate:.0f} visible tok/s")
            if not final and now - self.last_event >= self.interval:
                fields.append(f"no data for {core.clock(now - self.last_event)}")
            return " · ".join(fields)

    def run(self):
        while not self.stopped.wait(self.interval):
            core.say(self.line())


def read_stream(response, progress):
    """Return the final response object from a Responses API server-sent event stream."""
    final, data = None, []

    def dispatch():
        nonlocal final
        event = json.loads("\n".join(data))
        data.clear()
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        progress.event(event)
        if kind == "error":
            raise StreamError(event.get("code") or (event.get("error") or {}).get("code") or "")
        if kind in TERMINAL_EVENTS:
            final = event.get("response")

    for raw in response:
        line = (raw.decode("utf-8") if isinstance(raw, bytes) else raw).rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            dispatch()
    if data:
        dispatch()
    if final is None:
        raise ValueError("stream ended without a final response")
    return final


class StreamError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def code_error(code, model):
    """Map OpenAI error codes that must not be retried to user-facing errors."""
    if code in ("insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached"):
        return core.AppError("OpenAI: API credits or the spending limit are exhausted. Check API Billing.")
    if code == "context_length_exceeded":
        return core.ContextBudgetError(f"OpenAI: the request exceeds the context limit for {model}.")
    return None


def record_text_usage(result, model, effort, service_tier=None):
    if (run := core.CURRENT_RUN.get()) is not None:
        if isinstance(reasoning := result.get("reasoning"), dict):
            effort = reasoning.get("effort") or effort
        run.run.setdefault("text_usage", []).append({
            "stage": run.stage, "model": result.get("model") or model, "effort": effort,
            "response_id": result.get("id"), "usage": result.get("usage"),
            "status": result.get("status"), "service_tier": result.get("service_tier") or service_tier})


def record_report_models(models, settings, responses):
    if models is None:
        return
    # Use returned modes where recorded. Legacy results still have validated request settings.
    completed = [item for item in responses if isinstance(item, dict) and item.get("status") == "completed"]
    for result in completed or [{}]:
        model = result.get("model") or settings["model"]
        tier = result.get("service_tier") or settings.get("tier")
        reasoning = result.get("reasoning") or {}
        effort = reasoning.get("effort") or settings.get("effort")
        label = "GPT-6 Luna" if model == "gpt-6-luna" else re.sub(r"^gpt-", "GPT-", model)
        if tier and tier not in ("default", "auto"):
            label += f" {tier.title()}"
        if effort:
            label += " · no reasoning" if effort == "none" else f" · {effort} reasoning"
        models.add(label)


def api_request(key, model, effort, instructions, text, schema=None, max_output_tokens=12000, *, service_tier=None):
    if not key:
        raise core.AppError("OPENAI_API_KEY is required for text fusion and summaries; the local log is saved.")
    payload = {"model": model, "reasoning": {"effort": effort},
               "instructions": instructions, "input": text, "max_output_tokens": max_output_tokens, "store": False,
               "stream": True}
    if service_tier is not None:
        payload["service_tier"] = service_tier
    if schema is not None:
        payload["text"] = {"format": {"type": "json_schema", "name": "reconciled_transcript",
                                      "strict": True, "schema": schema}}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(API_URL, data=data, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    # Whole-recording answers can legitimately take longer than small parts. With streaming
    # this bounds silence between events, not the whole answer.
    timeout = max(600, min(3600, math.ceil(max_output_tokens / 40)))
    for attempt in range(3):
        try:
            with StreamProgress(request_bytes=len(data)) as progress, \
                    urllib.request.urlopen(request, timeout=timeout, context=core.ssl_context()) as response:
                result = read_stream(response, progress)
            break
        except StreamError as exc:
            core.diagnostic("text API", f"stream error {exc.code or 'not provided'}", model=model, effort=effort,
                            attempt=attempt + 1)
            if error := code_error(exc.code, model):
                raise error from None
            raise core.AppError(f"OpenAI stream error, code {exc.code or 'not provided'}. "
                           "The transcript is saved; rerun after resolving the error.") from None
        except urllib.error.HTTPError as exc:
            core.diagnostic("text API", f"HTTP {exc.code}", model=model, effort=effort, attempt=attempt + 1)
            try:
                error = json.loads(exc.read()).get("error", {})
            except (ValueError, OSError):
                error = {}
            finally:
                exc.close()
            code = error.get("code", "")
            if exc.code == 401:
                raise core.AppError("OpenAI: invalid API key. Check OPENAI_API_KEY in .env.") from None
            if mapped := code_error(code, model):
                raise mapped from None
            if exc.code == 404:
                raise core.AppError(f"OpenAI: model {model} was not found or is unavailable to this API key. "
                               "Select an available model with --summarize-model MODEL:EFFORT.") from None
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                delay = 5 * (attempt + 1)
                core.say(f"  OpenAI HTTP {exc.code}; retrying in {delay} seconds.")
                time.sleep(delay)
                continue
            # Do not echo server messages which might include fragments of input or secrets.
            raise core.AppError(f"OpenAI HTTP {exc.code}, code {code or 'not provided'}. "
                           "The transcript is saved; rerun after resolving the error.") from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            raise core.AppError("Could not receive an OpenAI response (network/timeout). The transcript is saved. "
                           "Rerun to reuse the transcript without processing the audio again.") from None
        except ValueError:
            raise core.AppError("OpenAI returned an invalid response. The transcript is saved.") from None
    if not isinstance(result, dict):
        raise core.AppError("OpenAI returned an invalid response. The transcript is saved.")
    record_text_usage(result, model, effort, service_tier)
    if CURRENT_RESPONSES.get() is not None:
        CURRENT_RESPONSES.get().append(result)
    if result.get("status") != "completed":
        reason = (result.get("incomplete_details") or {}).get("reason", "unknown")
        raise core.AppError(f"OpenAI returned an incomplete response ({reason}); no summary was written.")
    text_parts = []
    for item in result.get("output", []):
        if item.get("type") == "message":
            for content in item.get("content", []):
                if content.get("type") == "refusal":
                    raise core.AppError("OpenAI refused to generate a summary; the transcript is saved.")
                if content.get("type") == "output_text":
                    text_parts.append(content.get("text", ""))
    answer = "\n".join(text_parts).strip()
    if not answer:
        raise core.AppError("OpenAI returned an empty summary; the transcript is saved.")
    return answer


def split_text(text, limit=60000):
    chunks = []
    while len(text) > limit:
        boundary = text.rfind("\n\n", limit // 2, limit)
        if boundary < 0:
            boundary = text.rfind(" ", limit // 2, limit)
        if boundary < 0:
            boundary = limit
        chunks.append(text[:boundary])
        text = text[boundary:].lstrip()
    if text.strip():
        chunks.append(text)
    return chunks


def model_limits(model):
    """Documented API profiles; unknown models use conservative fallback budgets."""
    for name in ("gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra",
                 "gpt-6-sol", "gpt-6-astra", "gpt-6-luna"):
        if model == name or re.fullmatch(re.escape(name) + r"-\d{4}-\d{2}-\d{2}", model):
            return 1050000, 128000
    return 128000, 16000


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
