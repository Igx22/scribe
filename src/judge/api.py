"""One Responses API submission per research or revision; no model calls in the renderer."""
from __future__ import annotations

import copy
import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Iterable
from typing import Literal, NotRequired, TypedDict, cast
from urllib.parse import urlsplit

import core
import openai_api

from . import model

DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_EFFORT = "max"


class ResearchInput(TypedDict):
    """The `input` of a research request: the transcript's turns and what the judge may consult."""
    mode: Literal["research"]
    language: model.Language
    assessed_on: str
    web_search_available: bool
    filename: str
    transcript_header: str
    turns: list[model.Turn]


class RevisionInput(TypedDict):
    """The `input` of a revision request: the prior analysis, the paths it may change and the turns it cites."""
    mode: Literal["revise"]
    assessed_on: str
    web_search_available: Literal[False]
    language: model.Language
    requested_change: str
    allowed_paths: list[str]
    prior_analysis: model.Analysis
    cited_turns: list[model.Turn]


type RequestInput = ResearchInput | RevisionInput


class Receipt(TypedDict):
    """What a completed response reports besides the analysis; a run in report.json repeats these keys."""
    model: str
    response_id: str | None
    effort: str
    usage: openai_api.Usage | None
    service_tier: str | None
    web_search_calls: int
    web_urls: list[str]
    billing: NotRequired[Literal["chatgpt-plan"]]  # set when a ChatGPT plan paid: the request has no price


def research_input(transcript: model.TextSnapshot, language: model.Language, assessed_on: str,
                   search: bool) -> ResearchInput:
    header, turns = model.read_turns(transcript["text"])
    return {"mode": "research", "language": language, "assessed_on": assessed_on, "web_search_available": search,
            "filename": transcript["name"], "transcript_header": header, "turns": list(turns.values())}


# Research findings, evidence links, transcript quotations and entity identity stay frozen. Of an agreement only
# the judge's finding is prose: whether something was agreed, and its wording, speakers, turns and status, need research.
EDITORIAL_FIELDS: dict[str, tuple[model.RecordCollection, tuple[str, ...]]] = {
    "agreed": ("agreements", ("judge_note",)),
    "questions": ("issues", ("ruling", "ruling_refs", "would_resolve")),
    "claims": ("claims", ("role", "limitation")),
    "arguments": ("arguments", ("premise_check", "reply")),
    "sources": ("sources", ("limitation",)),
    "derivations": ("derivations", ("title", "limitation"))}


def edit_paths(judge: model.Judgment, selectors: Iterable[str]) -> list[str]:
    """Resolve user selections to stable, named paths and their dependent interpretations."""
    data = judge.data
    top = {"header": {"title"}, "verdict": set(data["verdict"]), "score_notes": set(data["score_notes"]),
           "limits": set(data["limits"])}
    summaries = {"verdict.lead", "verdict.comparison", "verdict.highlights"}
    options = {"source_note"}
    by_section = {"heading": {"header.title"}}
    for key, fields in top.items():
        by_section[key] = {f"{key}.{f}" for f in fields}
        options.update(by_section[key])
    by_section["scores"] = by_section["score_notes"]
    for section, (collection, fields) in EDITORIAL_FIELDS.items():
        paths: set[str] = set()
        for record in data[collection]:
            by_section[record["id"]] = {record["id"] + "." + f for f in fields}
            paths.update(by_section[record["id"]])
        by_section[section] = paths
        options.update(paths)
    by_section["sources"] = by_section["sources"] | {"source_note"}
    by_section["resolution"] = {"limits.resolution_issue_ids"} | {i["id"] + ".would_resolve" for i in data["issues"]}
    # A position on an agreed issue has no grades to reconsider: a revision cannot grade an agreed issue.
    score_owners = {p["id"] + ".scores." + a: (p["issue_id"], a) for p in data["positions"]
                    if p["issue_id"] not in judge.agreed_issues for a in model.AXES}
    options.update(score_owners)
    allowed: set[str] = set()
    for key in selectors:
        if key in by_section:
            allowed.update(by_section[key])
        elif key in options:
            allowed.add(key)
        else:
            raise ValueError(f"Unknown or locked edit {key!r}. Choose an editorial section, an editable record "
                             "field or a position score such as POS1.scores.CORR.")
    for path in tuple(allowed):
        if path in score_owners:
            issue_id, axis = score_owners[path]
            allowed.update({issue_id + ".ruling", issue_id + ".ruling_refs", "score_notes." + axis,
                            "score_notes.coverage", "limits.notes"} | summaries)
        elif path.endswith((".ruling", ".ruling_refs")):
            allowed.update(summaries)
    model.require(allowed, "The selected section has no editable records.")
    return sorted(allowed)


def revise_input(judge: model.Judgment, allowed: list[str], instruction: str) -> RevisionInput:
    return {"mode": "revise", "assessed_on": judge.report["assessed_on"], "web_search_available": False,
            "language": judge.data["header"]["language"], "requested_change": instruction, "allowed_paths": allowed,
            "prior_analysis": judge.data, "cited_turns": judge.cited_rows()}


def apply_edits(judge: model.Judgment, candidate: object, paths: Iterable[str]) -> model.Analysis:
    """Accept only selected values. A long echoed JSON response cannot silently replace evidence."""
    model.validate_shape(candidate)
    candidate = cast(model.Analysis, candidate)  # validated above
    merged = copy.deepcopy(judge.data)
    originals: dict[str, model.AnalysisRecord] = {}
    returned: dict[str, model.AnalysisRecord] = {}
    for collection in model.COLLECTIONS:
        before, after = merged[collection], candidate[collection]
        model.require([r["id"] for r in before] == [r["id"] for r in after],
                      f"The revision changed the {collection} identifiers or order.")
        originals.update((r["id"], r) for r in before)
        returned.update((r["id"], r) for r in after)
    # A path names analysis keys and record fields at run time, which ty cannot match to TypedDict keys;
    # edit_paths builds every path from the analysis that validate_shape checked.
    for path in paths:
        root, *fields = path.split(".")
        if not fields:
            merged[root] = candidate[root]  # ty: ignore[non-literal-typed-dict-key]  # see above
            continue
        if root in merged:
            dest, src = merged[root], candidate[root]  # ty: ignore[non-literal-typed-dict-key]  # see above
        else:
            dest, src = originals[root], returned[root]
        for part in fields[:-1]:
            dest, src = dest[part], src[part]  # ty: ignore[non-literal-typed-dict-key]  # see above
        dest[fields[-1]] = src[fields[-1]]  # ty: ignore[non-literal-typed-dict-key]  # see above
    return merged


def payload(algorithm: str, content: RequestInput, engine: str, effort: str, output_limit: int) -> openai_api.Request:
    params: openai_api.Request = {
        "model": engine, "reasoning": {"effort": effort}, "input": openai_api.compact_json(content),
        "instructions": algorithm, "store": False, "stream": True, "max_output_tokens": output_limit,
        "text": {"format": {"name": "debate_judgment", "type": "json_schema", "strict": True,
                            "schema": model.SCHEMA}}}
    if content["web_search_available"]:
        params.update(tools=[{"type": "web_search"}], include=["web_search_call.action.sources"])
    return params


def call_once(params: openai_api.Request, auth: openai_api.Auth | None) -> tuple[object, Receipt]:
    if auth is None:
        raise ValueError(openai_api.NO_BILLING)
    output_limit, renewed = True, False
    while True:
        request, size = openai_api.http_request(auth, params, compact=True, output_limit=output_limit)
        try:
            with openai_api.StreamProgress(request_bytes=size) as progress, \
                    urllib.request.urlopen(request, context=core.ssl_context(), timeout=1800) as response:
                result = openai_api.read_stream(response, progress)
            break
        except urllib.error.HTTPError as exc:
            code, param = openai_api.http_error_detail(exc)
            if exc.code == 401 and not renewed:
                renewed = True
                if openai_api.renews(auth, request):
                    continue
            if auth.source == "chatgpt-plan" and exc.code == 401:
                raise core.AppError(openai_api.PLAN_SIGNIN) from None
            if mapped := openai_api.plan_error(code):
                raise mapped from None
            if output_limit and openai_api.drops_output_limit(auth, exc.code, code, param):
                output_limit = False
                continue
            raise ValueError(f"OpenAI HTTP {exc.code} ({code or 'no code'}).") from None
        except openai_api.StreamError as exc:
            if mapped := openai_api.plan_error(exc.code):
                raise mapped from None
            raise ValueError(f"OpenAI connection or stream failed ({type(exc).__name__}).") from None
        except (OSError, http.client.HTTPException) as exc:
            raise ValueError(f"OpenAI connection or stream failed ({type(exc).__name__}).") from None
    if mapped := openai_api.plan_error(openai_api.failed_plan_code(result)):
        raise mapped
    model.require(isinstance(result, dict), "The API returned no response object.")
    result = cast(openai_api.Response, result)  # an object (required above); its fields follow the Responses API
    if result.get("status") != "completed":
        detail = result.get("incomplete_details") or result.get("error") or {}
        raise ValueError(f"OpenAI response {result.get('status')}: {detail.get('reason') or detail.get('code')}.")
    final_message: list[openai_api.ContentPart] = []
    urls: set[str] = set()
    searches = 0
    for item in result.get("output", []):
        if item["type"] == "web_search_call":
            searches += 1
            action = item.get("action") or {}
            if action.get("url"):
                urls.add(action["url"])
            urls.update(s["url"] for s in action.get("sources", []) if s.get("url"))
        if item["type"] == "message" and item.get("role", "assistant") == "assistant":
            for content in item["content"]:
                urls.update(a["url"] for a in content.get("annotations", []) if a.get("url"))
            if item.get("phase") != "commentary":
                final_message = item["content"]
    if any(part["type"] == "refusal" for part in final_message):
        raise ValueError("The model declined the assessment.")
    answer = "".join(part["text"] for part in final_message if part["type"] == "output_text")
    receipt: Receipt = {"model": result.get("model") or params["model"], "response_id": result.get("id"),
                        # payload always sets the requested effort; only a response may leave it out.
                        "effort": (result.get("reasoning") or {}).get("effort") or cast(str, params["reasoning"]["effort"]),
                        "usage": result.get("usage"), "service_tier": result.get("service_tier"),
                        "web_search_calls": searches, "web_urls": sorted(urls)}
    if auth.source == "chatgpt-plan":
        receipt["billing"] = "chatgpt-plan"
    try:
        return json.loads(answer), receipt
    except ValueError:
        raise ValueError("The complete API response did not contain one JSON object.") from None


def untraced_sources(judge: model.Judgment, receipt: Receipt) -> list[model.JudgeSource]:
    return model.untraced_sources(judge, receipt["web_urls"])
