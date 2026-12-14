"""Turn the current report run's API usage into a local price estimate."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from html import escape
import json
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING, NamedTuple, NotRequired, TypedDict, cast

if TYPE_CHECKING:
    import core


PRICING_FILE = Path(__file__).resolve().parent / "resources" / "api-pricing.json"
TIER_FACTOR = {"default": Decimal(1), "fast": Decimal(2), "priority": Decimal(2)}


class TextRates(TypedDict):
    """US dollars per million tokens of one text model, as decimal strings."""
    input: str
    cached_input: str
    output: str


class Pricing(TypedDict):
    """`src/resources/api-pricing.json`; empty when the file cannot be used."""
    checked: NotRequired[str]
    text_usd_per_million: NotRequired[dict[str, TextRates]]
    audio_usd_per_minute: NotRequired[dict[str, str]]
    # By tool type, the fee of one call; the tokens a tool reads are billed as model input.
    tool_usd_per_call: NotRequired[dict[str, str]]


class RequestCost(NamedTuple):
    """The estimated price of one text request in US dollars."""
    input: Decimal
    output: Decimal
    tools: Decimal  # the per-call fees; what a tool read is part of the input

    @property
    def total(self) -> Decimal:
        return self.input + self.output + self.tools

    def plus(self, other: RequestCost) -> RequestCost:
        return RequestCost(self.input + other.input, self.output + other.output, self.tools + other.tools)


NO_COST = RequestCost(Decimal(0), Decimal(0), Decimal(0))


@dataclass
class StageUsage:
    """One stage's requests. The costs estimate what was billed per request; the plan costs price the
    requests a ChatGPT plan paid at API rates, which were not charged, and are never added to them."""
    requests: int = 0
    plan: int = 0  # requests a ChatGPT plan paid
    priced: int = 0  # requests billed per request that have a price
    plan_priced: int = 0  # plan requests that have a price at API rates
    input_tokens: int = 0
    output_tokens: int = 0
    input_cost: Decimal = Decimal(0)
    output_cost: Decimal = Decimal(0)
    audio_seconds: Decimal = Decimal(0)
    audio_cost: Decimal = Decimal(0)
    web_search_calls: int = 0
    tool_cost: Decimal = Decimal(0)
    plan_cost: RequestCost = NO_COST  # immutable, so one default serves every stage
    models: set[tuple[str, str]] = field(default_factory=set)

    @property
    def cost(self) -> Decimal:
        return self.input_cost + self.output_cost + self.audio_cost + self.tool_cost

    @property
    def paid(self) -> int:
        """The requests billed per request, which a price estimate covers."""
        return self.requests - self.plan


def token_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def object_fields(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}  # JSON objects have string keys


def load_pricing() -> Pricing:
    """The committed price list; empty when the file cannot be read as a JSON object."""
    try:
        loaded = json.loads(PRICING_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cast(Pricing, loaded) if isinstance(loaded, dict) else {}


def request_cost(model: str, service_tier: str | None, usage: object, web_search_calls: int,
                 pricing: Pricing) -> RequestCost | None:
    """Price one Responses API request from the usage it returned.

    None when the usage is incomplete or the price list has no rate for the model, the service tier or
    the web searches. Every report prices its requests here, so the same request costs the same in each.
    """
    fields = object_fields(usage)
    counts = token_count(fields.get("input_tokens")), token_count(fields.get("output_tokens"))
    tier = TIER_FACTOR.get(str(service_tier))
    rates = pricing.get("text_usd_per_million", {}).get(re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model))
    fee = pricing.get("tool_usd_per_call", {}).get("web_search")
    if tier is None or rates is None or None in counts or (web_search_calls and fee is None):
        return None
    counts = cast(tuple[int, int], counts)  # neither is None (checked above)
    detail = object_fields(fields.get("input_tokens_details"))
    writes = object_fields(detail.get("cache_write_tokens_details"))
    cached = token_count(detail.get("cached_tokens", 0))
    written = token_count(detail.get("cache_write_tokens", 0))
    short = token_count(writes.get("ttl_30m_tokens", 0))
    long = token_count(writes.get("ttl_12h_tokens", 0))
    # ty does not narrow `None in (...)`; the sums after it only run once no count is None.
    if (None in (cached, written, short, long)
            or written != short + long or cached + written > counts[0]):  # ty: ignore[unsupported-operator]  # see above
        return None
    cached, written, short, long = cast(tuple[int, int, int, int], (cached, written, short, long))  # checked above
    input_rate = Decimal(rates["input"]) * tier
    cached_rate = Decimal(rates["cached_input"]) * tier
    output_rate = Decimal(rates["output"]) * tier
    if counts[0] > 272_000:
        input_rate *= 2
        cached_rate *= 2
        output_rate *= Decimal("1.5")
    input_cost = ((counts[0] - cached - written) * input_rate + cached * cached_rate
                  + short * input_rate * Decimal("1.25") + long * input_rate * Decimal("2.5"))
    return RequestCost(input_cost / 1_000_000, counts[1] * output_rate / 1_000_000,
                       web_search_calls * Decimal(fee or 0))


def stage_name(stage: str) -> str:
    if stage == "summary levels" or stage.startswith("summary level "):
        return "Video summaries"
    if stage.startswith("youtube comment-summary"):
        return "Comment summaries"
    if stage == "youtube comment-notes":
        return "Comment digest notes"
    return {"reconciliation": "Transcript reconciliation", "report header": "Report header",
            "debate judge": "Debate judge",
            "YouTube comment filter": "Comment filtering",
            "youtube best-comments": "Smartest comments"}.get(stage, "Other API requests")


def summarize_usage(run: core.DiagnosticRun, pricing: Pricing) -> defaultdict[str, StageUsage]:
    groups: defaultdict[str, StageUsage] = defaultdict(StageUsage)
    for row in run.get("audio_usage", []):
        group = groups["Cloud transcription"]
        group.requests += 1
        model = str(row.get("model") or "gpt-transcribe")
        group.models.add((model, "Reasoning not applicable"))
        seconds = object_fields(row.get("usage")).get("seconds")
        rate = pricing.get("audio_usd_per_minute", {}).get(model)
        # The isinstance check only narrows for ty: `type(...) in` already excludes everything else.
        if (type(seconds) in (int, float) and isinstance(seconds, (int, float))
                and math.isfinite(seconds) and seconds >= 0):
            duration = Decimal(str(seconds))
            group.audio_seconds += duration
            if rate is not None:
                group.priced += 1
                group.audio_cost += duration * Decimal(rate) / 60
    for row in run.get("text_usage", []):
        group = groups[stage_name(str(row.get("stage") or ""))]
        group.requests += 1
        effort = row.get("effort")
        reasoning = f"Reasoning: {effort}" if effort else "Reasoning not recorded"
        group.models.add((str(row.get("model") or "Unknown model"), reasoning))
        usage = object_fields(row.get("usage"))
        counts = token_count(usage.get("input_tokens")), token_count(usage.get("output_tokens"))
        group.input_tokens += counts[0] or 0
        group.output_tokens += counts[1] or 0
        searches = token_count(row.get("web_search_calls", 0)) or 0
        group.web_search_calls += searches
        cost = request_cost(str(row.get("model") or ""), row.get("service_tier"), usage, searches, pricing)
        if row.get("billing") == "chatgpt-plan":
            group.plan += 1
            if cost is not None:
                group.plan_priced += 1
                group.plan_cost = group.plan_cost.plus(cost)
        elif cost is not None:
            group.priced += 1
            group.input_cost += cost.input
            group.output_cost += cost.output
            group.tool_cost += cost.tools
    return groups


def priced_usage(run: core.DiagnosticRun) -> tuple[Pricing, defaultdict[str, StageUsage]]:
    """The run's usage by stage with the price list that priced it."""
    try:
        # A committed resource; malformed rates fail in summarize_usage and fall back to no prices.
        pricing: Pricing = load_pricing()
        return pricing, summarize_usage(run, pricing)
    except (ValueError, TypeError, KeyError, AttributeError, InvalidOperation):
        return {}, summarize_usage(run, {})


NOT_CHARGED = "not charged"
PLAN_NOTE = (" Amounts in italics are what these requests would cost at API rates; the ChatGPT plan paid for them,"
             " so they were not charged.")


def plan_label(plan: int, paid: int) -> str:
    """Names the requests a ChatGPT plan paid; the whole label when the plan paid for all of them."""
    return "ChatGPT plan" if not paid else f'{plan} request{"" if plan == 1 else "s"} on ChatGPT plan'


def api_rates(amount: Decimal, plan_priced: int, plan: int) -> str:
    """The plan requests' price at API rates, marked partial as an estimate is when some have no price."""
    return f'≈ ${amount:.3f} {"" if plan_priced == plan else "partial est. "}at API rates'


def plan_part(groups: Iterable[StageUsage]) -> tuple[int, int, RequestCost]:
    """The requests a ChatGPT plan paid, how many of them have a price, and their price at API rates."""
    plan, priced, cost = 0, 0, NO_COST
    for group in groups:
        plan, priced, cost = plan + group.plan, priced + group.plan_priced, cost.plus(group.plan_cost)
    return plan, priced, cost


def console_line(run: core.DiagnosticRun) -> str:
    """One line on what the run's API requests used and cost, for the console; empty when it made none.

    Dollars estimate the requests billed per request. A ChatGPT plan's requests follow with their price at
    API rates, which was not charged and is never added to the estimate."""
    stages = priced_usage(run)[1]
    requests = sum(stage.requests for stage in stages.values())
    if not requests:
        return ""
    audio = stages.get("Cloud transcription", StageUsage())
    parts = [f'{requests} request{"" if requests == 1 else "s"}']
    if requests > audio.requests:
        parts += [f"{sum(stage.input_tokens for stage in stages.values()):,} input",
                  f"{sum(stage.output_tokens for stage in stages.values()):,} output tokens"]
    if audio.requests:
        parts.append(f"{audio.audio_seconds:g} s of audio")
    if searches := sum(stage.web_search_calls for stage in stages.values()):
        parts.append(f'{searches} web search{"" if searches == 1 else "es"}')
    priced = sum(stage.priced for stage in stages.values())
    cost = sum(stage.cost for stage in stages.values())
    plan, plan_priced, plan_cost = plan_part(stages.values())
    if paid := requests - plan:
        parts.append(f'≈ ${cost:.3f} {"est." if priced == paid else "partial est."}' if priced else "cost unavailable")
    if plan:
        amount = ((": " if paid else " · ") + api_rates(plan_cost.total, plan_priced, plan)) if plan_priced else ""
        parts.append(f"{plan_label(plan, paid)}{amount}, {NOT_CHARGED}")
    return "API usage: " + " · ".join(parts)


def plan_total(plan: int, paid: int, plan_priced: int, amount: Decimal) -> str:
    """The footer's words for the plan requests: alone, the plan leads; beside an estimate, it follows it."""
    tag = f'<span class="api-usage-tag">{NOT_CHARGED}</span>'
    rates = f"<em>{api_rates(amount, plan_priced, plan)}</em>" if plan_priced else ""
    if not paid:
        return f"<strong>ChatGPT plan</strong> {tag}" + (f" · {rates}" if rates else "")
    return plan_label(plan, paid) + (f": {rates}" if rates else "") + f" {tag}"


def stage_total(row: StageUsage) -> str:
    """The last cell of a stage's row: its estimate, or its plan requests' price at API rates."""
    if not row.plan:
        total = f"${row.cost:.4f}" if row.priced else "Unavailable"
        if 0 < row.priced < row.paid:
            total += " (partial)"
    elif not row.paid:
        total = f"<em>${row.plan_cost.total:.4f}</em>" if row.plan_priced else "ChatGPT plan"
        if 0 < row.plan_priced < row.plan:
            total += " (partial)"
        total += f"<small>{NOT_CHARGED}</small>"
    else:
        total = f"${row.cost:.4f}" if row.priced else "Unavailable"
        if 0 < row.priced < row.paid:
            total += " (partial)"
        rates = f": <em>${row.plan_cost.total:.4f}</em>" if row.plan_priced else ""
        total += f"<small>{plan_label(row.plan, row.paid)}{rates}, {NOT_CHARGED}</small>"
    if row.web_search_calls:
        searches = f'{row.web_search_calls} web search{"" if row.web_search_calls == 1 else "es"}'
        if row.plan and not row.paid:
            fee = f"<em>${row.plan_cost.tools:.4f}</em>" if row.plan_priced else ""
        else:
            fee = f"${row.tool_cost:.4f}" if row.priced else ""
        total += f"<small>incl. {fee} for {searches}</small>" if fee else f"<small>{searches}</small>"
    return total


def stage_amounts(row: StageUsage) -> tuple[str, str]:
    """The input and output amounts under a stage's token counts; none when its requests had two payers."""
    if not row.plan:
        return (f"${row.input_cost:.4f}", f"${row.output_cost:.4f}") if row.priced else ("", "")
    if not row.paid and row.plan_priced:
        return f"<em>${row.plan_cost.input:.4f}</em>", f"<em>${row.plan_cost.output:.4f}</em>"
    return "", ""


def render_usage(run: core.DiagnosticRun | None) -> str:
    """The summary report's API usage footer. An estimate counts only the requests billed per request; the
    requests a ChatGPT plan paid show their price at API rates in italics, marked as not charged."""
    if run is None:
        return ""
    pricing, groups = priced_usage(run)
    requests = sum(group.requests for group in groups.values())
    priced = sum(group.priced for group in groups.values())
    plan, plan_priced, plan_cost = plan_part(groups.values())
    paid = requests - plan
    if not requests:
        return ('<section class="api-usage" aria-label="API usage for this run">'
                '<div class="api-usage-line"><strong>API usage</strong>'
                '<span>No new API usage recorded</span></div></section>')
    audio = groups.get("Cloud transcription", StageUsage())
    inputs = sum(group.input_tokens for group in groups.values())
    outputs = sum(group.output_tokens for group in groups.values())
    input_cost = sum(group.input_cost for group in groups.values())
    output_cost = sum(group.output_cost for group in groups.values())
    cost = input_cost + output_cost + audio.audio_cost + sum(group.tool_cost for group in groups.values())
    request_label = "request" if requests == 1 else "requests"
    price_label = "est." if priced == paid else "partial est."
    total = (f'<span class="api-usage-amount" aria-hidden="true">$</span>'
             f'<strong aria-label="Approximately {cost:.3f} US dollars">≈ {cost:.3f}</strong> {price_label}'
             if priced else "Cost unavailable" if paid else "")
    if plan:
        total += (" · " if total else "") + plan_total(plan, paid, plan_priced, plan_cost.total)
    # Token amounts on the line belong to one payer: the API key's, or the plan's when it paid every text request.
    if not plan:
        input_label = f' <small>· ${input_cost:.3f}</small>' if priced > audio.priced else ""
        output_label = f' <small>· ${output_cost:.3f}</small>' if priced > audio.priced else ""
    elif paid == audio.requests and plan_priced:
        input_label = f' <small>· <em>${plan_cost.input:.3f}</em></small>'
        output_label = f' <small>· <em>${plan_cost.output:.3f}</em></small>'
    else:
        input_label = output_label = ""
    rows = []
    for stage, row in groups.items():
        models = "".join(f'<div>{escape(model)}<small>{escape(reasoning)}</small></div>'
                         for model, reasoning in sorted(row.models))
        if stage == "Cloud transcription":
            metrics = f'<td colspan="2">{row.audio_seconds:g} s reported</td>'
        else:
            amounts = stage_amounts(row)
            metrics = "".join(f'<td>{tokens:,}' + (f'<small>{amount}</small>' if amount else "") + '</td>'
                              for tokens, amount in zip((row.input_tokens, row.output_tokens), amounts))
        rows.append(f'<tr><th scope="row">{escape(stage)} <small>· {row.requests}</small></th>'
                    f'<td class="api-usage-model">{models}</td>{metrics}<td>{stage_total(row)}</td></tr>')
    limited = (" Usage or pricing is unavailable for some requests. Totals include reported tokens and priced requests."
               if priced < paid or plan_priced < plan else "")
    if plan_priced:
        limited += PLAN_NOTE
    searched = (" A web search has a fee per call; what it read is part of the input."
                if any(group.web_search_calls for group in groups.values()) else "")
    date = f' Rates checked {escape(pricing["checked"])}.' if pricing.get("checked") else ""
    header = "At API rates" if plan and not paid else "Estimated cost"
    return (
        '<section class="api-usage" aria-label="API usage for this run"><div class="api-usage-line">'
        f'<span class="api-usage-heading"><strong>API usage</strong> · {requests} {request_label}</span>'
        f'<span><strong>{inputs:,}</strong> input{input_label}</span>'
        f'<span><strong>{outputs:,}</strong> output{output_label}</span>'
        f'<span class="api-usage-total">{total}</span></div>'
        '<details><summary>Cost breakdown</summary><div class="api-usage-table" tabindex="0" '
        'role="region" aria-label="Usage by stage"><table>'
        '<thead><tr><th scope="col">Stage</th><th scope="col" class="api-usage-model">Model / reasoning</th>'
        '<th scope="col">Input tokens</th>'
        f'<th scope="col">Output tokens</th><th scope="col">{header}</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        '<p>Estimates use recorded API responses from this run. Reused Scribe checkpoints carry no new cost.'
        f' Output includes reasoning tokens.{searched}{limited}{date} '
        '<a href="https://developers.openai.com/api/docs/pricing">OpenAI API pricing</a></p>'
        '</details></section>')
