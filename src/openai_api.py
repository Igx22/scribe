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
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal, NotRequired, Self, TypedDict, cast

import core

API_URL = "https://api.openai.com/v1/responses"
BillingSource = Literal["api-key", "chatgpt-plan"]


@dataclass(frozen=True)
class Auth:
    """What pays for a text request, with the bearer credential that proves it.

    `token` returns the credential to send now: an API key as it is, or the current access
    token of a ChatGPT sign-in, which its owner refreshes when it is about to expire.
    `renew` is called with a bearer the server has just refused (HTTP 401) and returns True
    when `token` now returns another one, so the request is worth sending once more; an API
    key has none.
    """
    source: BillingSource
    token: Callable[[], str]
    renew: Callable[[str], bool] | None = None


def key_auth(key: str | None) -> Auth | None:
    """Pay with an OpenAI API key; None when there is no key."""
    key = (key or "").strip()
    return Auth("api-key", lambda: key) if key else None


class Reasoning(TypedDict):
    """The reasoning effort a request asks for and a response reports."""
    effort: NotRequired[str | None]


class JsonSchemaFormat(TypedDict):
    type: Literal["json_schema"]
    name: str
    strict: bool
    schema: Mapping[str, object]


class TextSettings(TypedDict):
    format: JsonSchemaFormat


class Tool(TypedDict):
    type: Literal["web_search"]


class Request(TypedDict):
    """Body of one streamed Responses API request; only the judge sends `tools` and `include`."""
    model: str
    reasoning: Reasoning
    instructions: str
    input: str
    max_output_tokens: int
    store: bool
    stream: bool
    service_tier: NotRequired[str]
    text: NotRequired[TextSettings]
    tools: NotRequired[list[Tool]]
    include: NotRequired[list[str]]


class CacheWriteTokensDetails(TypedDict):
    ttl_30m_tokens: NotRequired[int]
    ttl_12h_tokens: NotRequired[int]


class InputTokensDetails(TypedDict):
    cached_tokens: NotRequired[int]
    cache_write_tokens: NotRequired[int]
    cache_write_tokens_details: NotRequired[CacheWriteTokensDetails]


class OutputTokensDetails(TypedDict):
    reasoning_tokens: NotRequired[int]


class Usage(TypedDict):
    """Token counts of one response; a stream snapshot may report only some of them."""
    input_tokens: NotRequired[int]
    output_tokens: NotRequired[int]
    total_tokens: NotRequired[int]
    input_tokens_details: NotRequired[InputTokensDetails]
    output_tokens_details: NotRequired[OutputTokensDetails]


class TextAnnotation(TypedDict):
    """A citation inside output text; only URL citations carry `url`."""
    url: NotRequired[str]


class ContentPart(TypedDict):
    """One part of a message: `output_text` with its text, or a `refusal`."""
    type: str
    text: NotRequired[str]
    annotations: NotRequired[list[TextAnnotation]]


class WebSearchSource(TypedDict):
    url: NotRequired[str]


class WebSearchAction(TypedDict):
    """What a web search call did: `search`, `open_page` or `find_in_page`."""
    type: str
    query: NotRequired[str]
    url: NotRequired[str]
    sources: NotRequired[list[WebSearchSource]]


class OutputItem(TypedDict):
    """One `output` entry. Messages carry `role`, `phase` and `content`; web search calls carry `action`."""
    type: str
    id: NotRequired[str]
    role: NotRequired[str]
    phase: NotRequired[str]
    content: NotRequired[list[ContentPart]]
    action: NotRequired[WebSearchAction]


class IncompleteDetails(TypedDict):
    reason: str


class ResponseError(TypedDict):
    code: str


class Response(TypedDict):
    """A Responses API response object, as the final stream event carries it and stages save it.

    Every key may be missing: stream snapshots, saved legacy results and the judge's replayed
    receipt carry only some of them.
    """
    id: NotRequired[str | None]
    model: NotRequired[str]
    status: NotRequired[str]
    reasoning: NotRequired[Reasoning | None]
    service_tier: NotRequired[str | None]
    usage: NotRequired[Usage | None]
    output: NotRequired[list[OutputItem]]
    incomplete_details: NotRequired[IncompleteDetails | None]
    error: NotRequired[ResponseError | None]


class StreamEvent(TypedDict):
    """One server-sent event of a streamed response; its `type` decides which other keys appear."""
    type: NotRequired[str]
    delta: NotRequired[str]
    item: NotRequired[OutputItem]
    item_id: NotRequired[str]
    output_index: NotRequired[int]
    response: NotRequired[Response]
    usage: NotRequired[Usage | None]
    code: NotRequired[str | None]
    error: NotRequired[ResponseError | None]


# The responses a stage collects while it runs, saved with its result for report labels.
CURRENT_RESPONSES: ContextVar[list[Response] | None] = ContextVar("scribe_responses", default=None)

TERMINAL_EVENTS = ("response.completed", "response.incomplete", "response.failed")

EFFORTS = ("low", "medium", "high", "xhigh", "max")
BARE_MODEL_EFFORT = "medium"


def parse_model_spec(value: str) -> tuple[str, str]:
    """Split one MODEL[:EFFORT] selection; a bare model uses BARE_MODEL_EFFORT."""
    model, separator, effort = value.strip().partition(":")
    effort = effort if separator else BARE_MODEL_EFFORT
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model) or effort not in EFFORTS:
        raise ValueError(f"Invalid model selection: {value!r}.")
    return model, effort


class StreamProgress:
    """Print observed tool activity and distinguish API usage from wire-size estimates."""

    def __init__(self, interval: float | None = None, *, request_bytes: int | None = None) -> None:
        self.interval = core.PROGRESS_INTERVAL if interval is None else interval
        self.request_bytes = request_bytes
        self.started = self.last_event = time.monotonic()
        self.first_delta: float | None = None
        self.text_bytes = 0
        self.tokens: dict[str, int] = {}
        self.final_token_fields: set[str] = set()
        # Web search call ID, or its output index until the ID is known -> its action type.
        self.web_calls: dict[str | int, str | None] = {}
        self.web_indices: dict[int, str] = {}
        self.reasoning_seen = False
        self.status: str | None = None
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stopped.set()
        self.thread.join()
        if self.status or exc[0] is not None:
            core.say(self.line(final=True))

    def _web_call(self, index: int | None, item_id: str | None, action: str | None) -> None:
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

    def event(self, event: StreamEvent) -> None:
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

    def line(self, now: float | None = None, *, final: bool = False) -> str:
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

    def run(self) -> None:
        while not self.stopped.wait(self.interval):
            core.say(self.line())


def read_stream(response: Iterable[bytes | str], progress: StreamProgress) -> object:
    """Return the final response object from a Responses API server-sent event stream.

    A final event with an empty `output` takes the items that `response.output_item.done` events
    streamed, and `usage.attribution` is dropped, so a saved response has the same shape whichever
    billing source paid for it.
    """
    final, data, items = None, [], []

    def dispatch() -> None:
        nonlocal final
        event = json.loads("\n".join(data))
        data.clear()
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        progress.event(event)
        if kind == "error":
            raise StreamError(event.get("code") or (event.get("error") or {}).get("code") or "")
        if kind == "response.output_item.done" and isinstance(event.get("item"), dict):
            items.append(event["item"])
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
    if isinstance(final, dict):
        if not final.get("output") and items:
            final["output"] = items
        if isinstance(usage := final.get("usage"), dict):
            usage.pop("attribution", None)
    return final


class StreamError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


NO_BILLING = ("No payment method is set up for OpenAI requests. Run ./scribe.sh --setup to choose one, "
              "or use --offline for a local transcript.")
PLAN_SIGNIN = "ChatGPT sign-in was not accepted. Run ./scribe.sh --setup to sign in again."
# A ChatGPT plan that is busy for a moment answers HTTP 503 with one of these codes; they are retried.
PLAN_RETRY_CODES = ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable")


class PlanNotEligible(core.AppError):
    """The signed-in ChatGPT account cannot spend its plan in apps: no later request can succeed."""


def plan_error(code: str | None) -> core.AppError | None:
    """Map ChatGPT plan error codes that must not be retried to user-facing errors.

    A spent plan limit never falls back to the API key: that would charge money the user did not choose to spend."""
    if code == "subscription_sharing_usage_limit_exceeded":
        return core.AppError("ChatGPT plan limit reached. Manage usage: https://chatgpt.com/settings/usage. "
                             "Completed stages are saved; run the same command again later. "
                             "To pay per request instead, choose the API key in ./scribe.sh --setup.")
    if code == "subscription_sharing_invalid_user":
        return core.AppError(PLAN_SIGNIN)
    if code == "subscription_sharing_user_not_eligible":
        return PlanNotEligible("This ChatGPT account cannot use its plan in apps. Choose the API key in ./scribe.sh --setup.")
    return None


def code_error(code: str | None, model: str) -> core.AppError | None:
    """Map OpenAI error codes that must not be retried to user-facing errors."""
    if code in ("insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached"):
        return core.AppError("OpenAI: API credits or the spending limit are exhausted. Check API Billing.")
    if code == "context_length_exceeded":
        return core.ContextBudgetError(f"OpenAI: the request exceeds the context limit for {model}.")
    return plan_error(code)


def failed_plan_code(result: object) -> str | None:
    """The ChatGPT plan error code of a `response.failed` final event; None for any other result."""
    if not isinstance(result, dict) or result.get("status") != "failed" or not isinstance(result.get("error"), dict):
        return None
    code = result["error"].get("code")
    return code if isinstance(code, str) and code.startswith("subscription_sharing_") else None


def http_error_detail(exc: urllib.error.HTTPError) -> tuple[str | None, str | None]:
    """Read the OpenAI error code and the parameter it names from an HTTP error body, then close the body.

    An unreadable or malformed body has neither, so the caller's status-code handling decides; so
    has a body of the form {"detail": "..."}, whose text is never shown."""
    try:
        body: object = json.loads(exc.read())
    except (ValueError, OSError, http.client.HTTPException):
        return None, None
    finally:
        exc.close()
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    param = error.get("param") if isinstance(error, dict) else None
    return code if isinstance(code, str) else None, param if isinstance(param, str) else None


def http_error_code(exc: urllib.error.HTTPError) -> str | None:
    """Read the OpenAI error code from an HTTP error body, then close the body."""
    return http_error_detail(exc)[0]


def drops_output_limit(auth: Auth, status: int, code: str | None, param: str | None) -> bool:
    """Whether the ChatGPT plan refused `max_output_tokens`; the request is then sent once more without it.

    Measured in December 2026, the plan route accepts and honors the limit, although OpenAI documents it
    as unsupported there."""
    return (auth.source == "chatgpt-plan" and status == 400
            and code == "subscription_sharing_unsupported_capability" and param == "max_output_tokens")


def redaction_key(auth: Auth | None) -> str:
    """The API key `auth` sends, to redact from messages; "" for a ChatGPT sign-in, whose tokens
    core.redacted already knows."""
    return auth.token() if auth is not None and auth.source == "api-key" else ""


def record_text_usage(result: Response, model: str, effort: str | None, service_tier: str | None = None,
                      web_search_calls: int = 0, billing: BillingSource = "api-key") -> None:
    """Add one request to the run's usage. Only a ChatGPT plan request names its billing source:
    rows of API-key requests keep the keys they always had."""
    if (run := core.CURRENT_RUN.get()) is not None:
        if isinstance(reasoning := result.get("reasoning"), dict):
            effort = reasoning.get("effort") or effort
        row: core.TextUsage = {
            "stage": run.stage, "model": result.get("model") or model, "effort": effort,
            "response_id": result.get("id"), "usage": result.get("usage"),
            "status": result.get("status"), "service_tier": result.get("service_tier") or service_tier}
        if web_search_calls:
            row["web_search_calls"] = web_search_calls
        if billing == "chatgpt-plan":
            row["billing"] = billing
        run.run.setdefault("text_usage", []).append(row)


def record_report_models(models: set[str] | None, settings: Mapping[str, object], responses: Iterable[object]) -> None:
    if models is None:
        return
    # Use returned modes where recorded. Legacy results still have validated request settings.
    completed = [item for item in responses if isinstance(item, dict) and item.get("status") == "completed"]
    for result in completed or [{}]:
        # Every stage's request settings name a model; only the comment filter sets a tier.
        model = result.get("model") or cast(str, settings["model"])
        tier = result.get("service_tier") or cast(str | None, settings.get("tier"))
        reasoning = result.get("reasoning") or {}
        effort = reasoning.get("effort") or settings.get("effort")
        label = "GPT-6 Luna" if model == "gpt-6-luna" else re.sub(r"^gpt-", "GPT-", model)
        if tier and tier not in ("default", "auto"):
            label += f" {tier.title()}"
        if effort:
            label += " · no reasoning" if effort == "none" else f" · {effort} reasoning"
        models.add(label)


def plan_body(params: Request, *, output_limit: bool = True) -> dict[str, object]:
    """The body the ChatGPT plan route accepts for `params`: a string `input` becomes one user message,
    and `service_tier`, which the plan ignores, is left out.

    Only the sent body changes: cache keys and request hashes are built from `params` and stay the same
    whichever billing source pays."""
    body: dict[str, object] = {key: value for key, value in params.items()
                               if key != "service_tier" and (output_limit or key != "max_output_tokens")}
    if isinstance(text := params.get("input"), str):
        body["input"] = [{"role": "user", "content": text}]
    return body


def http_request(auth: Auth, params: Request, *, compact: bool = False,
                 output_limit: bool = True) -> tuple[urllib.request.Request, int]:
    """The POST that sends one Responses API request, and the size of its body in bytes.

    The bearer is read from `auth` now, so build the request right before each attempt. `compact` drops
    the spaces of the JSON body: the judge sends that form, the pipeline stages the default one.
    `output_limit=False` leaves `max_output_tokens` out of a ChatGPT plan request."""
    plan = auth.source == "chatgpt-plan"
    body: Mapping[str, object] = plan_body(params, output_limit=output_limit) if plan else params
    text = compact_json(body) if compact else json.dumps(body, ensure_ascii=False)
    data = text.encode("utf-8")
    token = auth.token()
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    if plan:
        core.add_secret(token)
        headers["Accept"] = "text/event-stream"
    return urllib.request.Request(API_URL, data=data, method="POST", headers=headers), len(data)


def renews(auth: Auth, request: urllib.request.Request) -> bool:
    """After an HTTP 401: whether `auth` renewed the bearer `request` sent, so the request may go once more.

    Ask at most once per request. A failure to renew that the user must fix raises core.AppError."""
    if auth.renew is None:
        return False
    return auth.renew(str(request.get_header("Authorization") or "").removeprefix("Bearer "))


def api_request(auth: Auth | None, model: str, effort: str, instructions: str, text: str,
                schema: Mapping[str, object] | None = None, max_output_tokens: int = 12000, *,
                service_tier: str | None = None) -> str:
    if auth is None:
        raise core.AppError(NO_BILLING + " The local log is saved.")
    payload: Request = {"model": model, "reasoning": {"effort": effort},
                        "instructions": instructions, "input": text, "max_output_tokens": max_output_tokens,
                        "store": False, "stream": True}
    if service_tier is not None:
        payload["service_tier"] = service_tier
    if schema is not None:
        payload["text"] = {"format": {"type": "json_schema", "name": "reconciled_transcript",
                                      "strict": True, "schema": schema}}
    plan = auth.source == "chatgpt-plan"
    # Whole-recording answers can legitimately take longer than small parts. With streaming
    # this bounds silence between events, not the whole answer.
    timeout = max(600, min(3600, math.ceil(max_output_tokens / 40)))
    attempt, output_limit, renewed = 0, True, False

    def pause(reason: str) -> None:
        nonlocal attempt
        delay = 5 * (attempt + 1)
        core.say(f"  OpenAI {reason}; retrying in {delay} seconds.")
        time.sleep(delay)
        attempt += 1

    while True:
        request, size = http_request(auth, payload, output_limit=output_limit)
        try:
            with StreamProgress(request_bytes=size) as progress, \
                    urllib.request.urlopen(request, timeout=timeout, context=core.ssl_context()) as response:
                result = read_stream(response, progress)
            if code := failed_plan_code(result):
                raise StreamError(code)
            break
        except StreamError as exc:
            core.diagnostic("text API", f"stream error {exc.code or 'not provided'}", model=model, effort=effort,
                            attempt=attempt + 1)
            if error := code_error(exc.code, model):
                raise error from None
            if exc.code in PLAN_RETRY_CODES and attempt < 2:
                pause(f"stream error {exc.code}")
                continue
            raise core.AppError(f"OpenAI stream error, code {exc.code or 'not provided'}. "
                           "The transcript is saved; rerun after resolving the error.") from None
        except urllib.error.HTTPError as exc:
            core.diagnostic("text API", f"HTTP {exc.code}", model=model, effort=effort, attempt=attempt + 1)
            code, param = http_error_detail(exc)
            if exc.code == 401:
                # One renewal of a refused bearer, outside the retry attempts; a second 401 is final.
                if not renewed:
                    renewed = True
                    if renews(auth, request):
                        continue
                raise core.AppError(PLAN_SIGNIN if plan else
                                    "OpenAI: invalid API key. Check OPENAI_API_KEY in .env.") from None
            if mapped := code_error(code, model):
                raise mapped from None
            if output_limit and drops_output_limit(auth, exc.code, code, param):
                output_limit = False
                continue
            if exc.code == 404:
                account = "this ChatGPT account" if plan else "this API key"
                raise core.AppError(f"OpenAI: model {model} was not found or is unavailable to {account}. "
                               "Select an available model with --summarize-model MODEL:EFFORT.") from None
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                pause(f"HTTP {exc.code}")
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
    result = cast(Response, result)  # an object (checked above); its fields follow the Responses API
    record_text_usage(result, model, effort, service_tier, billing=auth.source)
    if (responses := CURRENT_RESPONSES.get()) is not None:
        responses.append(result)
    if result.get("status") != "completed":
        reason = (result.get("incomplete_details") or {}).get("reason", "unknown")
        raise core.AppError(f"OpenAI returned an incomplete response ({reason}); no summary was written.")
    text_parts: list[str] = []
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


def split_text(text: str, limit: int = 60000) -> list[str]:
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


def model_limits(model: str) -> tuple[int, int]:
    """Documented API profiles; unknown models use conservative fallback budgets."""
    for name in ("gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra",
                 "gpt-6-sol", "gpt-6-astra", "gpt-6-luna"):
        if model == name or re.fullmatch(re.escape(name) + r"-\d{4}-\d{2}-\d{2}", model):
            return 1050000, 128000
    return 128000, 16000


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
