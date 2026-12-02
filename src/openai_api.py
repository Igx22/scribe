"""OpenAI text requests, returned usage and model context limits."""
from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from contextvars import ContextVar

import core

API_URL = "https://api.openai.com/v1/responses"

CURRENT_RESPONSES = ContextVar("scribe_responses", default=None)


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
               "instructions": instructions, "input": text, "max_output_tokens": max_output_tokens, "store": False}
    if service_tier is not None:
        payload["service_tier"] = service_tier
    if schema is not None:
        payload["text"] = {"format": {"type": "json_schema", "name": "reconciled_transcript",
                                      "strict": True, "schema": schema}}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(API_URL, data=data, method="POST", headers={
        "Authorization": "Bearer " + key, "Content-Type": "application/json"})
    # Whole-recording answers can legitimately take longer than small parts.
    timeout = max(600, min(3600, math.ceil(max_output_tokens / 40)))
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=core.ssl_context()) as response:
                result = json.load(response)
            break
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
            if code in ("insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached"):
                raise core.AppError("OpenAI: API credits or the spending limit are exhausted. Check API Billing.") from None
            if code == "context_length_exceeded":
                raise core.ContextBudgetError(f"OpenAI: the request exceeds the context limit for {model}.") from None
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
        except (urllib.error.URLError, TimeoutError, OSError):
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
    usage = result.get("usage") or {}
    core.say(f"  OpenAI: {usage.get('input_tokens', '?')} input / "
        f"{usage.get('output_tokens', '?')} output tokens (including reasoning).")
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
