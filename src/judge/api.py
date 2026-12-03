"""One Responses API submission per research or revision; no model calls in the renderer."""
from __future__ import annotations

import copy
import http.client
import json
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlsplit

import core
import openai_api

from . import model

DEFAULT_MODEL = "gpt-6.2-astra"
DEFAULT_EFFORT = "xhigh"


def research_input(transcript, language, assessed_on, search):
    header, turns = model.read_turns(transcript["text"])
    return {"mode": "research", "language": language, "assessed_on": assessed_on, "web_search_available": search,
            "filename": transcript["name"], "transcript_header": header, "turns": list(turns.values())}


# Research findings, evidence links, transcript quotations and entity identity stay frozen.
EDITORIAL_FIELDS = {"questions": ("issues", ("ruling", "ruling_refs", "would_resolve")),
                    "claims": ("claims", ("role", "limitation")),
                    "arguments": ("arguments", ("premise_check", "reply")),
                    "sources": ("sources", ("limitation",)),
                    "derivations": ("derivations", ("title", "limitation"))}


def edit_paths(judge, selectors):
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
        paths = set()
        for record in data[collection]:
            by_section[record["id"]] = {record["id"] + "." + f for f in fields}
            paths.update(by_section[record["id"]])
        by_section[section] = paths
        options.update(paths)
    by_section["sources"] = by_section["sources"] | {"source_note"}
    by_section["resolution"] = {"limits.resolution_issue_ids"} | {i["id"] + ".would_resolve" for i in data["issues"]}
    score_owners = {p["id"] + ".scores." + a: (p["issue_id"], a) for p in data["positions"] for a in model.AXES}
    options.update(score_owners)
    allowed = set()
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


def revise_input(judge, allowed, instruction):
    return {"mode": "revise", "assessed_on": judge.report["assessed_on"], "web_search_available": False,
            "language": judge.data["header"]["language"], "requested_change": instruction, "allowed_paths": allowed,
            "prior_analysis": judge.data, "cited_turns": judge.cited_rows()}


def apply_edits(judge, candidate, paths):
    """Accept only selected values. A long echoed JSON response cannot silently replace evidence."""
    model.validate_shape(candidate)
    merged = copy.deepcopy(judge.data)
    originals = {}
    returned = {}
    for collection in model.COLLECTIONS:
        before, after = merged[collection], candidate[collection]
        model.require([r["id"] for r in before] == [r["id"] for r in after],
                      f"The revision changed the {collection} identifiers or order.")
        originals.update((r["id"], r) for r in before)
        returned.update((r["id"], r) for r in after)
    for path in paths:
        root, *fields = path.split(".")
        if not fields:
            merged[root] = candidate[root]
            continue
        if root in merged:
            dest, src = merged[root], candidate[root]
        else:
            dest, src = originals[root], returned[root]
        for part in fields[:-1]:
            dest, src = dest[part], src[part]
        dest[fields[-1]] = src[fields[-1]]
    return merged


def payload(algorithm, content, engine, effort, output_limit):
    params = {"model": engine, "reasoning": {"effort": effort}, "input": openai_api.compact_json(content),
              "instructions": algorithm, "store": False, "stream": True, "max_output_tokens": output_limit,
              "text": {"format": {"name": "debate_judgment", "type": "json_schema", "strict": True,
                                  "schema": model.SCHEMA}}}
    if content["web_search_available"]:
        params.update(tools=[{"type": "web_search"}], include=["web_search_call.action.sources"])
    return params


def call_once(params, key):
    if not key:
        raise ValueError("Set OPENAI_API_KEY in the environment or in the project's .env.")
    request = urllib.request.Request(openai_api.API_URL, data=openai_api.compact_json(params).encode("utf-8"),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with openai_api.StreamProgress(request_bytes=len(request.data)) as progress, \
                urllib.request.urlopen(request, context=core.ssl_context(), timeout=1800) as response:
            result = openai_api.read_stream(response, progress)
    except urllib.error.HTTPError as exc:
        try:
            code = json.loads(exc.read()).get("error", {}).get("code")
        except (ValueError, AttributeError):
            code = None
        finally:
            exc.close()
        raise ValueError(f"OpenAI HTTP {exc.code} ({code or 'no code'}).") from None
    except (OSError, http.client.HTTPException, openai_api.StreamError) as exc:
        raise ValueError(f"OpenAI connection or stream failed ({type(exc).__name__}).") from None
    model.require(isinstance(result, dict), "The API returned no response object.")
    if result.get("status") != "completed":
        detail = result.get("incomplete_details") or result.get("error") or {}
        raise ValueError(f"OpenAI response {result.get('status')}: {detail.get('reason') or detail.get('code')}.")
    final_message = []
    urls = set()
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
    receipt = {"model": result.get("model") or params["model"], "response_id": result.get("id"),
               "effort": (result.get("reasoning") or {}).get("effort") or params["reasoning"]["effort"], "usage": result.get("usage"),
               "service_tier": result.get("service_tier"), "web_search_calls": searches, "web_urls": sorted(urls)}
    try:
        return json.loads(answer), receipt
    except ValueError:
        raise ValueError("The complete API response did not contain one JSON object.") from None


def check_sources(judge, receipt):
    def normalized(url):
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.startswith("utm_")]
        return (parts.hostname, parts.port, parts.path.rstrip("/"), tuple(sorted(query)))
    consulted = {normalized(url) for url in receipt["web_urls"]}
    for source in judge.data["sources"]:
        if source["kind"] == "web":
            model.require(receipt["web_search_calls"] and normalized(source["url"]) in consulted,
                          f"{source['id']}: the web source is absent from this request's search trace.")
