"""Build section data and render the fixed report layout without network access."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date
from decimal import Decimal
import json
import re
from typing import Literal, NotRequired, TypedDict, cast
from urllib.parse import urldefrag

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup, escape

import report_usage

from . import model

SECTIONS = ("heading", "verdict", "scores", "agreed", "questions", "claims", "arguments", "sources",
            "derivations", "transcript", "limits", "resolution", "usage", "footer")
# Report parts drawn from the data of the sections above: a template and a style, but no section data of their own.
PARTS = ("outline",)
FORMAT_VERSION = 1
TURN_WITH_TIMES = re.compile(rf"\b(TURN[1-9]\d*) \(({model.STAMP})[–-]({model.STAMP})\)")
# A passage written as its first and last turn covers every turn between them.
TURN_RANGE = re.compile(r"\bTURN([1-9]\d*)[–-]TURN([1-9]\d*)(?:\.end)?\b")
# A Markdown link as hosted search writes it. The URL may hold one level of balanced parentheses.
CITATION = re.compile(r"\[(?P<label>[^\]\n]+)\]\((?P<url>https?://(?:[^\s()]|\([^\s()]*\))+)\)")
LINKABLE = re.compile(f"{CITATION.pattern}|{model.REFERENCE.pattern}")

type Piece = Literal["king", "queen", "rook", "bishop", "knight", "pawn"]


# The section data below is what `sections/<name>.json` holds and the templates read.
class Heading(model.ReportHeader):
    assessed_on: str
    method: str
    duration_seconds: int | None
    transcript_sha256: str
    excerpt_turn_count: NotRequired[int]  # only for an excerpt


class AgreementMark(TypedDict):
    """An agreement that a position's grades take as given, and whether the judge's check confirmed it."""
    id: str
    confirmed: bool


class ScoreboardIssue(TypedDict):
    id: str
    question: str
    weight: model.Weight
    weight_reason: str
    grades: list[list[model.Grade | None]]  # by speaker, then by criterion
    agreement: str | None  # the agreement that leaves the issue ungraded and outside the totals


class SpeakerTotal(TypedDict):
    name: str
    points: int | None  # None when no issue counts on this criterion
    formula: str
    piece: Piece | None  # correctness only


class CriterionTotal(TypedDict):
    axis: model.Criterion
    eligible: list[str]  # the issues every speaker was graded on
    weight: int
    maximum: int
    results: list[SpeakerTotal]
    interpretation: str


class Scoreboard(TypedDict):
    speakers: list[model.Speaker]
    issues: list[ScoreboardIssue]
    axes: list[CriterionTotal]
    budget: int  # the weight of the disputed issues
    disputed: int  # the number of issues that are not agreed
    agreed: list[str]  # the agreed issues, outside every total
    coverage_note: str


class ClaimSummary(TypedDict):
    id: str
    role: str
    statement: str


class ArgumentSummary(TypedDict):
    id: str
    statement: str
    claims: list[ClaimSummary]


class PositionCard(model.Position):
    speaker: str
    arguments: list[ArgumentSummary]
    rests: list[AgreementMark]


class AbsentPosition(TypedDict):
    """A speaker who holds no position on the issue."""
    id: None
    speaker_id: str
    speaker: str
    arguments: list[ArgumentSummary]


class IssueCard(model.Issue):
    positions: list[PositionCard | AbsentPosition]  # in speaker order
    agreement: model.Agreement | None  # set when the speakers share the answer


class QuestionsSection(TypedDict):
    issues: list[IssueCard]


class ClaimRow(model.Claim):
    issue_id: str
    speaker: str
    agreements: list[str]  # the agreed facts formed from it
    quote_target: NotRequired[str]  # set on every row once its quotation is located


class ClaimsSection(TypedDict):
    rows: list[ClaimRow]


class ArgumentRow(model.Argument):
    issue_id: str
    speaker: str
    agreements: list[str]  # the agreement that leaves it without local grades


class ArgumentsSection(TypedDict):
    rows: list[ArgumentRow]
    groups: list[model.EvidenceGroup]


class SourceRow(model.JudgeSource):
    claims: list[str]  # the claims and then the agreements citing it
    untraced: bool


class SourcesSection(TypedDict):
    note: str
    rows: list[SourceRow]


class DerivationRow(model.Derivation):
    claims: list[str]  # the claims and then the agreements citing it


class DerivationsSection(TypedDict):
    rows: list[DerivationRow]


class QuoteSpan(TypedDict):
    """Where a claim's quotation lies in `model.spoken` of its turn's text."""
    claim: str
    start: int
    end: int


class TranscriptTurn(model.Turn):
    cited: bool
    referrers: list[str]
    quotes: list[QuoteSpan]


class TranscriptSection(TypedDict):
    groups: list[list[TranscriptTurn]]  # by ten-minute span


class LimitsSection(TypedDict):
    notes: list[str]


class ResolutionRow(TypedDict):
    issue_id: str
    test: str


class ResolutionSection(TypedDict):
    rows: list[ResolutionRow]


class AgreementRow(model.Agreement):
    speakers: list[str]  # names, in the order of speaker_ids
    confirmed: bool
    used_by: list[str]  # the positions whose grades take it as given


class AgreedSection(TypedDict):
    """What the speakers share, one table per kind; a kind without rows has no table."""
    fact: list[AgreementRow]
    argument: list[AgreementRow]
    issue: list[AgreementRow]


class UsageRun(TypedDict):
    """One saved request of the case: the usage it returned and its price by the current price list.

    A token count the response did not report is None. Dollars are decimal strings, None when the
    request has no price; for a request a ChatGPT plan paid they are its price at API rates, not charged.
    """
    mode: Literal["research", "revise"]
    model: str
    effort: str
    input_tokens: int | None
    cached_tokens: int  # read from the prompt cache, part of the input
    cache_write_tokens: int  # written to the prompt cache, part of the input
    output_tokens: int | None
    reasoning_tokens: int  # part of the output
    web_search_calls: int
    input_cost: str | None
    output_cost: str | None
    web_search_cost: str | None
    cost: str | None
    billing: NotRequired[Literal["chatgpt-plan"]]  # set when a ChatGPT plan paid: the dollars were not charged


class PlanUsage(TypedDict):
    """The requests a ChatGPT plan paid and their price at API rates; dollars are decimal strings."""
    runs: int
    priced: int  # the plan requests that have a price at API rates
    input_cost: str
    output_cost: str
    web_search_cost: str
    cost: str


class UsageSection(TypedDict):
    """What the judgment's own requests used. The totals add the reported tokens and the priced requests
    an API key paid; the requests a ChatGPT plan paid are priced at API rates apart and never added."""
    runs: list[UsageRun]
    input_tokens: int
    output_tokens: int
    web_search_calls: int
    input_cost: str
    output_cost: str
    web_search_cost: str
    cost: str
    priced: int  # the requests an API key paid that have a price
    rates_checked: str | None  # the date of the price list
    plan: NotRequired[PlanUsage]  # absent when no ChatGPT plan paid


class SectionData(TypedDict):
    """Everything the report shows, by section; each section is also saved as `sections/<name>.json`."""
    heading: Heading
    verdict: model.Verdict
    scores: Scoreboard
    agreed: AgreedSection
    questions: QuestionsSection
    claims: ClaimsSection
    arguments: ArgumentsSection
    sources: SourcesSection
    derivations: DerivationsSection
    transcript: TranscriptSection
    limits: LimitsSection
    resolution: ResolutionSection
    usage: UsageSection
    # "method" and "<method key>_sha256": the key follows the report's schema version.
    footer: dict[str, str]


class Labels(TypedDict):
    """The keys of `locales/<language>.json` read here; the templates read the rest."""
    months: list[str]
    undated: str
    untimed: str
    unheard: str
    uncertain_voice: str
    uncertain_text: str
    uncertain_voice_note: str
    uncertain_text_note: str
    confidence: dict[str, str]
    nav: dict[str, str]
    record_names: dict[str, str]
    backlink_parts: dict[str, str]
    statuses: dict[str, str]
    pieces: dict[str, str]


class RecordTip(TypedDict):
    """What pointing at a link to a record shows: its name, a short text and the judge's check, if any."""
    head: str
    text: str
    status: str  # the judge's check; for a source, the period it covers
    confirmed: bool


# The lowest share, in percent of the leader's CORR points, that earns each piece below the king.
PIECES: tuple[tuple[int, Piece], ...] = ((90, "queen"), (70, "rook"), (50, "bishop"), (25, "knight"), (0, "pawn"))


def piece(points: int | None, leader: int | None) -> Piece | None:
    """The chess piece of a CORR total: a king for the top total, otherwise by its share of the leader's."""
    if points is None or not leader:
        return None
    if points == leader:
        return "king"
    return next(name for floor, name in PIECES if 100 * points >= floor * leader)


def marks(judge: model.Judgment, pos: model.Position | None) -> list[AgreementMark]:
    """The agreements a position's grades take as given."""
    return [{"id": key, "confirmed": cast(model.Agreement, judge.by_id[key])["verification_status"] in model.CONFIRMED}
            for key in (pos["agreement_refs"] if pos else [])]


def scoreboard(judge: model.Judgment) -> Scoreboard:
    data = judge.data
    issues, speakers = data["issues"], data["speakers"]
    # An agreed issue has no grades: it is outside every total and outside the budget coverage is measured against.
    disputed = [i for i in issues if i["id"] not in judge.agreed_issues]
    budget = sum(i["weight"] for i in disputed)
    rows: list[ScoreboardIssue] = []
    for issue in issues:
        positions = judge.by_issue[issue["id"]]
        grades = [[pos["scores"][axis]["value"] if (pos := positions.get(speaker["id"])) else None for axis in model.AXES]
                  for speaker in speakers]
        agreement = judge.agreed_issues.get(issue["id"])
        # The issue's fields named here and its grades.
        rows.append(cast(ScoreboardIssue, {**{k: issue[k] for k in ("id", "question", "weight", "weight_reason")},
                                           "grades": grades,
                                           "agreement": agreement["id"] if agreement else None}))
    axes: list[CriterionTotal] = []
    for index, axis in enumerate(model.AXES):
        eligible = [r for r in rows if len(speakers) >= 2 and not r["agreement"]
                    and all(g[index] is not None for g in r["grades"])]
        weight = sum(r["weight"] for r in eligible)
        results: list[SpeakerTotal] = []
        for n, speaker in enumerate(speakers):
            # An eligible issue has a grade from every speaker on this criterion.
            terms = cast(list[tuple[model.Weight, model.Grade]], [(r["weight"], r["grades"][n][index]) for r in eligible])
            results.append({"name": speaker["name"], "points": sum(w * g for w, g in terms) if terms else None,
                            "formula": " + ".join(f"{w}×{g}" for w, g in terms), "piece": None})
        if axis == "CORR":
            leader = max((r["points"] for r in results if r["points"] is not None), default=None)
            for result in results:
                result["piece"] = piece(result["points"], leader)
        axes.append({"axis": axis, "eligible": [r["id"] for r in eligible], "weight": weight,
                     "maximum": weight * 4, "results": results, "interpretation": data["score_notes"][axis]})
    return {"speakers": speakers, "issues": rows, "axes": axes, "budget": budget, "disputed": len(disputed),
            "agreed": list(judge.agreed_issues), "coverage_note": data["score_notes"]["coverage"]}


def usage(report: model.JudgeReport) -> UsageSection:
    """The saved runs with their prices. A rebuilt report prices them again by the price list of that day.

    A request a ChatGPT plan paid is priced like an API-key request with the same usage; its price stays
    out of the totals, which estimate what was charged."""
    pricing = report_usage.load_pricing()
    runs: list[UsageRun] = []
    spent = plan_spent = report_usage.NO_COST
    for run in report["runs"]:
        returned = report_usage.object_fields(run.get("usage"))
        read = report_usage.object_fields(returned.get("input_tokens_details"))
        thought = report_usage.object_fields(returned.get("output_tokens_details"))
        searches = run.get("web_search_calls", 0)
        plan = run.get("billing") == "chatgpt-plan"
        cost = report_usage.request_cost(run["model"], run.get("service_tier"), returned, searches, pricing)
        if cost and plan:
            plan_spent = plan_spent.plus(cost)
        elif cost:
            spent = spent.plus(cost)
        row: UsageRun = {
            "mode": run["mode"], "model": run["model"], "effort": run["effort"],
            "input_tokens": report_usage.token_count(returned.get("input_tokens")),
            "cached_tokens": report_usage.token_count(read.get("cached_tokens")) or 0,
            "cache_write_tokens": report_usage.token_count(read.get("cache_write_tokens")) or 0,
            "output_tokens": report_usage.token_count(returned.get("output_tokens")),
            "reasoning_tokens": report_usage.token_count(thought.get("reasoning_tokens")) or 0,
            "web_search_calls": searches,
            "input_cost": str(cost.input) if cost else None, "output_cost": str(cost.output) if cost else None,
            "web_search_cost": str(cost.tools) if cost else None, "cost": str(cost.total) if cost else None}
        if plan:
            row["billing"] = "chatgpt-plan"
        runs.append(row)
    section: UsageSection = {
        "runs": runs, "input_tokens": sum(run["input_tokens"] or 0 for run in runs),
        "output_tokens": sum(run["output_tokens"] or 0 for run in runs),
        "web_search_calls": sum(run["web_search_calls"] for run in runs),
        "input_cost": str(spent.input), "output_cost": str(spent.output), "web_search_cost": str(spent.tools),
        "cost": str(spent.total), "priced": sum(run["cost"] is not None and "billing" not in run for run in runs),
        "rates_checked": pricing.get("checked")}
    if plan_runs := [run for run in runs if "billing" in run]:
        section["plan"] = {"runs": len(plan_runs), "priced": sum(run["cost"] is not None for run in plan_runs),
                           "input_cost": str(plan_spent.input), "output_cost": str(plan_spent.output),
                           "web_search_cost": str(plan_spent.tools), "cost": str(plan_spent.total)}
    return section


def referrers(judge: model.Judgment) -> defaultdict[str, list[str]]:
    """For each turn, the records and sections of the report whose text refers to it, in report order."""
    sections = {"verdict": "verdict", "score_notes": "scores", "source_note": "sources", "limits": "limits"}
    found: defaultdict[str, list[str]] = defaultdict(list)

    def note(place: str, value: object) -> None:
        for text in model.prose_values(value):
            keys = [match["id"] for match in model.REFERENCE.finditer(text)]
            for first, last in TURN_RANGE.findall(text):
                # A passage that spans the whole transcript says nothing about any one turn.
                if (int(first), int(last)) != (1, len(judge.turns)):
                    keys.extend(f"TURN{n}" for n in range(int(first) + 1, int(last)))
            for key in keys:
                if key in judge.turns and place not in found[key]:
                    found[key].append(place)
    # The agreements are shown after the scores and before the issues.
    data = cast(dict[str, object], judge.data)
    order = [key for key in data if key != "agreements"]
    order.insert(order.index("score_notes") + 1, "agreements")
    for key in order:
        value = data[key]
        if key == "positions":
            # An issue card shows a position in three places: its statement, its score reasons and its versions.
            for pos in cast(list[model.Position], value):
                later = {"scores": pos["scores"], "history_note": pos["history_note"]}
                note(pos["id"], {k: v for k, v in pos.items() if k not in later and k != "versions"})
                note(pos["id"] + "-reasons", later)
                for version in pos["versions"]:
                    note(version["id"], version)
        elif key in model.COLLECTIONS:
            for record in cast(list[model.AnalysisRecord], value):
                note(record["id"], record)
        elif key in sections:
            note(sections[key], value)
    return found


def section_data(judge: model.Judgment) -> SectionData:
    data = judge.data
    report = judge.report
    header = data["header"]
    duration = re.search(rf"^Duration: ({model.STAMP})\s*$", judge.preamble, re.M)
    version = re.search(r"^\*\*Version:\*\* ([\w.-]+)", judge.method["text"], re.M)
    method = "AI Debate Judge" + (" " + version[1] if version else "")
    heading: Heading = {**header, "assessed_on": report["assessed_on"], "method": method,
                        "duration_seconds": model.seconds(duration[1]) if duration else None,
                        "transcript_sha256": report["transcript"]["sha256"]}
    if re.search(r"^Excerpt:[ \t]*\S", judge.preamble, re.M):
        heading["excerpt_turn_count"] = len(judge.turns)
    claims, arguments = [], []
    citing_claims: defaultdict[str, list[str]] = defaultdict(list)
    for claim in data["claims"]:
        pos = judge.owners[claim["position_ref"]]
        # An SPK ID names a speaker, a CLAIM ID a claim and an ISSUE ID an issue.
        claims.append({**claim, "issue_id": pos["issue_id"],
                       "speaker": cast(model.Speaker, judge.by_id[pos["speaker_id"]])["name"],
                       "agreements": judge.agreed_about.get(claim["id"], [])})
        for key in claim["evidence_refs"]:
            citing_claims[key].append(claim["id"])
    pos_args: defaultdict[str, list[ArgumentSummary]] = defaultdict(list)
    for argument in data["arguments"]:
        pos = judge.owners[argument["position_ref"]]
        arguments.append({**argument, "issue_id": pos["issue_id"],
                          "speaker": cast(model.Speaker, judge.by_id[pos["speaker_id"]])["name"],
                          "agreements": judge.agreed_about.get(argument["id"], [])})
        pos_args[pos["id"]].append({"id": argument["id"], "statement": argument["statement"],
                                    "claims": [cast(ClaimSummary, {k: cast(model.Claim, judge.by_id[c])[k]
                                                                   for k in ("id", "role", "statement")})
                                               for c in argument["claim_ids"]]})
    issues: list[IssueCard] = []
    for issue in data["issues"]:
        positions: list[PositionCard | AbsentPosition] = []
        for speaker in data["speakers"]:
            pos = judge.by_issue[issue["id"]].get(speaker["id"])
            if pos:
                positions.append({**pos, "speaker": speaker["name"], "arguments": pos_args[pos["id"]],
                                  "rests": marks(judge, pos)})
            else:
                positions.append({"id": None, "speaker_id": speaker["id"], "speaker": speaker["name"],
                                  "arguments": []})
        issues.append({**issue, "positions": positions, "agreement": judge.agreed_issues.get(issue["id"])})
    agreed: AgreedSection = {"fact": [], "argument": [], "issue": []}
    for agreement in data["agreements"]:
        for key in agreement["evidence_refs"]:
            citing_claims[key].append(agreement["id"])
        agreed[agreement["kind"]].append({
            **agreement, "speakers": [cast(model.Speaker, judge.by_id[key])["name"] for key in agreement["speaker_ids"]],
            "confirmed": agreement["verification_status"] in model.CONFIRMED,
            "used_by": [p["id"] for p in data["positions"] if agreement["id"] in p["agreement_refs"]]})
    # The research run opens the case and holds its search trace.
    untraced = {s["id"] for s in model.untraced_sources(judge, report["runs"][0]["web_urls"])}
    # Every supplied turn is shown. A claim's quotation is located in its turn so that the claim can
    # link to the quoted words; any other reference names the whole turn.
    quoted: defaultdict[str, list[QuoteSpan]] = defaultdict(list)
    for claim in claims:
        span = model.quote_span(judge.turns[claim["turn_id"]]["text"], claim["quote"])
        claim["quote_target"] = claim["id"] + "-quote" if span else claim["turn_id"]
        if span:
            quoted[claim["turn_id"]].append({"claim": claim["id"], "start": span[0], "end": span[1]})
    places = referrers(judge)
    spans: defaultdict[int | None, list[TranscriptTurn]] = defaultdict(list)
    for key, turn in judge.turns.items():
        bucket = model.seconds(turn["start"]) // 600 if turn["start"] else None
        # A turn that has referrers without being cited lies inside a passage and is not named itself.
        spans[bucket].append({**turn, "cited": key in judge.cited_turns, "referrers": places[key],
                              "quotes": quoted[key]})
    return {"heading": heading, "verdict": data["verdict"], "scores": scoreboard(judge), "agreed": agreed,
            "questions": {"issues": issues}, "claims": {"rows": claims},
            "arguments": {"rows": arguments, "groups": data["groups"]},
            "sources": {"note": data["source_note"],
                        "rows": [{**s, "claims": citing_claims[s["id"]], "untraced": s["id"] in untraced}
                                 for s in data["sources"]]},
            "derivations": {"rows": [{**d, "claims": citing_claims[d["id"]]} for d in data["derivations"]]},
            "transcript": {"groups": list(spans.values())}, "limits": {"notes": data["limits"]["notes"]},
            "resolution": {"rows": [{"issue_id": key, "test": cast(model.Issue, judge.by_id[key])["would_resolve"]}
                                    for key in data["limits"]["resolution_issue_ids"]]},
            "usage": usage(report),
            "footer": {"method": method, judge.method_key + "_sha256": judge.method["sha256"]}}


TIP_LENGTH = 320  # characters of a record's text in its tip, cut at a word
TURN_TIP_LENGTH = 600  # characters of a turn's words in its tip
# The kinds of a recognition marker as `model.UNCERTAIN` writes them, each with the word naming it in its tip.
UNCERTAIN_KINDS = {"speaker uncertain": "voice", "low-confidence speech": "text"}


def uncertain_tip(kinds: str) -> str:
    """The key of the tip of words under a recognition marker: `uncertain-voice-text` for both kinds."""
    return "uncertain-" + "-".join(UNCERTAIN_KINDS[kind] for kind in kinds.split("; "))


def record_tips(judge: model.Judgment, labels: Labels) -> dict[str, RecordTip]:
    """A tip for every record a link can name, for every turn the report links to, its quotations included, for
    each kind of recognition marker and for each chess piece."""
    names = {speaker["id"]: speaker["name"] for speaker in judge.data["speakers"]}

    def cut(text: str, limit: int = TIP_LENGTH) -> str:
        text = " ".join(text.split())
        return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + " …"

    def plain(text: str) -> str:
        """The text without markup: a citation keeps its label and a turn becomes its time."""
        def readable(match: re.Match[str]) -> str:
            if match["url"]:
                return str(match["label"])
            turn = judge.turns.get(match["id"])
            time = turn["end" if match["end"] else "start"] if turn else None
            return time or match[0]
        return cut(LINKABLE.sub(readable, text))

    def heard(text: str) -> str:
        """A turn's words with each recognition marker replaced by the words it holds or the unheard label."""
        return model.UNCERTAIN.sub(lambda match: match[2] or labels["unheard"], text)

    def said(turn: model.Turn) -> str:
        return turn["speaker"] + (f" · {turn['start']}–{turn['end']}" if turn["start"] else "")

    def tip(name: str, text: str, status: model.VerificationStatus | None = None) -> RecordTip:
        return {"head": name, "text": plain(text), "status": labels["statuses"][status] if status else "",
                "confirmed": status is None or status in model.CONFIRMED}

    def own_citation_dropped(text: str, url: str | None) -> str:
        """A source's finding without its closing citation of the source's own document, which the tip names."""
        before, separator, tail = text.rpartition(" (")
        last = CITATION.fullmatch(tail[:-1]) if separator and tail.endswith(")") else None
        return before if last and url and urldefrag(last["url"]).url == urldefrag(url).url else text

    tips: dict[str, RecordTip] = {}
    words = {"speaker uncertain": (labels["uncertain_voice"], labels["uncertain_voice_note"]),
             "low-confidence speech": (labels["uncertain_text"], labels["uncertain_text_note"])}
    for marker in ("speaker uncertain", "low-confidence speech", "speaker uncertain; low-confidence speech"):
        kinds = [words[kind] for kind in marker.split("; ")]
        tips[uncertain_tip(marker)] = {"head": " · ".join(head for head, _ in kinds),
                                       "text": " ".join(note for _, note in kinds), "status": "", "confirmed": True}
    for piece, meaning in labels["pieces"].items():
        tips["piece-" + piece] = {"head": meaning, "text": "", "status": "", "confirmed": True}
    # A turn is shown by its words; a link to a quotation shows the whole turn, the quotation in its context.
    linked = {key for key, places in referrers(judge).items() if places}
    linked |= {claim["turn_id"] for claim in judge.data["claims"]}
    for key in sorted(linked, key=lambda turn: int(turn.removeprefix("TURN"))):
        turn = judge.turns[key]
        tips[key] = {"head": said(turn), "text": cut(heard(turn["text"]), TURN_TIP_LENGTH), "status": "", "confirmed": True}
    for key, row in judge.by_id.items():
        record = re.fullmatch(r"([A-Z]+)(\d+)(?:-VER(\d+))?", key)
        if not record or record[1] == "TURN":
            continue
        name = f"{labels['record_names'][record[1]]} {record[2]}"
        if record[3]:
            name += " · " + labels["backlink_parts"]["version"].format(record[3])
        owner = judge.owners.get(key)
        if record[1] in ("ARG", "CLAIM"):
            owner = judge.owners[cast(model.Argument | model.Claim, row)["position_ref"]]
        if owner:
            name += " · " + names[owner["speaker_id"]]
        if record[3]:
            tips[key] = tip(name, cast(model.PositionVersion, row)["description"])
        elif record[1] in ("CLAIM", "AGR"):
            text = cast(model.Claim, row)["statement"] if record[1] == "CLAIM" else cast(model.Agreement, row)["wording"]
            tips[key] = tip(name, text, cast(model.Claim | model.Agreement, row)["verification_status"])
        elif record[1] == "SRC":
            # A source is named by its title, with the period it covers and what the judge found in it.
            source = cast(model.JudgeSource, row)
            tips[key] = {"head": f"{name} · {source['title']}", "text": plain(own_citation_dropped(source["finding"], source["url"])),
                         "status": plain(source["period"]), "confirmed": True}
        else:
            field = {"SPK": "name", "ISSUE": "question", "POS": "statement", "ARG": "statement",
                     "DERIV": "title", "GRP": "description"}[record[1]]
            tips[key] = tip(name, cast(dict[str, str], row)[field])
    return tips


def format_date(value: str | None, lang: model.Language, labels: Labels) -> str:
    if not value:
        return labels["undated"]
    day = date.fromisoformat(value)
    month = labels["months"][day.month - 1]
    return f"{day.day} {month} {day.year}" if lang == "ru" else f"{month} {day.day}, {day.year}"


def render(judge: model.Judgment, sections: SectionData) -> str:
    lang = sections["heading"]["language"]
    # A committed locale file.
    labels = cast(Labels, json.loads((model.ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8")))
    env = Environment(loader=FileSystemLoader(model.ROOT), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    # Hosted search can append Markdown citations even to plain-text JSON fields. A citation names a
    # registered source only when their URLs are equal up to the fragment, which picks a place inside
    # one document. A query string can identify the page, so any other citation links to its own URL.
    web = [s for s in judge.data["sources"] if s["kind"] == "web"]
    source_ids = {s["url"]: s["id"] for s in web}
    documents: defaultdict[str, set[str]] = defaultdict(set)
    for source in web:
        # Judgment requires an HTTP(S) URL of a web source.
        documents[urldefrag(cast(str, source["url"])).url].add(source["id"])

    def cited_source(url: str) -> str | None:
        owners = documents.get(urldefrag(url).url, ())
        return source_ids.get(url) or (next(iter(owners)) if len(owners) == 1 else None)

    def turn_link(key: str, at_end: bool | str | None = False, target: str | None = None,
                  passage: tuple[str, str] | None = None) -> Markup:
        turn = judge.turns[key]
        timing = turn["end" if at_end else "start"] or labels["untimed"]
        # A link back from the transcript finds the links that lead to its turn by data-turn, and the
        # two ends of a passage that covers it by data-passage.
        covers = Markup(' data-passage="{}-{}"').format(*passage) if passage else ""
        # The speaker, the time and the words come in the link's tip.
        return Markup('<a class="turnref" href="#{}" data-turn="{}"{}>{}</a>').format(target or key, key, covers, timing)

    def backlink(place: str, arrow: str = "↩ ") -> Markup:
        """A link from the transcript back to a record or a section that refers to it; a record's link shows its tip."""
        record = re.fullmatch(r"([A-Z]+)(\d+)(?:-VER(\d+)|-(reasons))?", place)
        name = labels["nav"][place] if not record else f"{labels['record_names'][record[1]]} {record[2]}"
        if record and record[3]:
            name += " · " + labels["backlink_parts"]["version"].format(record[3])
        elif record and record[4]:
            name += " · " + labels["backlink_parts"]["reasons"]
        return Markup('<a class="backlink" href="#{}">{}{}</a>').format(place, arrow, name)

    def rich(text: str, source_id: str | None = None) -> Markup:
        before, separator, tail = text.rpartition(" (")
        last = CITATION.fullmatch(tail[:-1]) if separator and tail.endswith(")") else None
        cited = cited_source(last["url"]) if last else None
        if cited:
            last_sentence = before.rstrip(". ").rsplit(". ", 1)[-1]
            if cited == source_id or any(m["id"] == cited for m in model.REFERENCE.finditer(last_sentence)):
                text = before

        covered: dict[int, tuple[str, str]] = {}
        for found in TURN_RANGE.finditer(text):
            covered[found.start()] = covered[found.start(2) - len("TURN")] = (found[1], found[2])

        def link(match: re.Match[str]) -> Markup:
            key = match["id"]
            if match["url"]:
                key = cited_source(match["url"])
                if not key:
                    return Markup('<a class="external" href="{}">{}</a>').format(match["url"], match["label"])
            if key in judge.turns:
                return turn_link(key, match["end"], passage=covered.get(match.start("id")))
            return Markup('<a class="record" href="#{}">{}</a>').format(key, key)
        return marked_text(text, LINKABLE, link)

    def passages(text: str) -> Markup:
        def linked_range(match: re.Match[str]) -> str:
            turn = judge.turns[match[1]]
            if (turn["start"], turn["end"]) == (match[2], match[3]):
                return f"{turn['id']}–{turn['id']}.end"
            return match[0]
        return rich(TURN_WITH_TIMES.sub(linked_range, text))

    def speech(turn: TranscriptTurn) -> Markup:
        """The turn's words in pieces cut where a recognition marker or a quotation starts or ends."""
        quotes = turn["quotes"]
        parts, offset, last = [], 0, 0
        runs: list[tuple[str, re.Match[str] | None]] = []
        for match in model.UNCERTAIN.finditer(turn["text"]):
            runs.extend(((turn["text"][last:match.start()], None), (match[2] or match[0], match)))
            last = match.end()
        runs.append((turn["text"][last:], None))
        for text, marker in runs:
            end = offset + len(text)
            unheard = marker is not None and marker[1] is None
            cuts = {q[edge] for q in quotes for edge in ("start", "end") if offset < q[edge] < end and not unheard}
            edges = [offset, *sorted(cuts), end]
            for start, stop in zip(edges, edges[1:]):
                if start == stop:
                    continue
                piece = escape(text[start - offset:stop - offset])
                if unheard:
                    piece = Markup('<span class="unheard">{}</span>').format(labels["unheard"])
                elif marker:
                    piece = Markup('<span class="asr" data-tip="{}">{}</span>').format(uncertain_tip(marker[1]), piece)
                owners = [q["claim"] for q in quotes if q["start"] < stop and q["end"] > start]
                # An unheard run is one piece, so a quotation that starts inside it is anchored before it.
                parts.extend(Markup('<span class="quotestart" id="{}-quote">{}</span>').format(q["claim"], backlink(q["claim"]))
                             for q in quotes if start <= q["start"] < stop)
                if owners:
                    piece = Markup('<mark class="quoted" data-claims="{}">{}</mark>').format(" ".join(owners), piece)
                parts.append(piece)
            offset = end
        return Markup("").join(parts)

    confidence = {**labels["confidence"], **{v.casefold(): v for v in labels["confidence"].values()}}
    env.filters.update(rich=rich, speech=speech, passages=passages, backlink=backlink,
                       quoteref=lambda claim: turn_link(claim["turn_id"], target=claim["quote_target"]),
                       grade=lambda v: "—" if v is None else str(v),
                       # The evidence a finding does not already name in its text, so that no link is repeated.
                       unnamed=lambda refs, text: [r for r in refs if r not in {m["id"] for m in model.REFERENCE.finditer(text)}],
                       sentence=lambda v: v.rstrip() if v.rstrip().endswith((".", "?", "!", "…")) else v.rstrip() + ".",
                       confidence=lambda v: confidence.get(v.strip().rstrip(".").casefold(), v),
                       localdate=lambda v: format_date(v, lang, labels),
                       # Thousands are set apart by a comma in English and by a no-break space in Russian.
                       count=lambda v: f"{v:,}".replace(",", "\u00a0" if lang == "ru" else ","),
                       usd=lambda v, places=4: f"${Decimal(v):.{places}f}")
    css = [model.ROOT / "base.css", *(model.ROOT / "sections" / s / "style.css" for s in (*SECTIONS, *PARTS)),
           model.ROOT / "responsive.css"]
    styles = "\n".join(p.read_text(encoding="utf-8").strip() for p in css if p.is_file())
    return env.get_template("report.html").render(s=sections, l=labels, axes=model.AXES, css=Markup(styles),
                                                  format_version=FORMAT_VERSION, tips=record_tips(judge, labels))


def marked_text(text: str, pattern: re.Pattern[str], replacement: Callable[[re.Match[str]], Markup]) -> Markup:
    parts = []
    last = 0
    for match in pattern.finditer(text):
        parts.extend((escape(text[last:match.start()]), replacement(match)))
        last = match.end()
    parts.append(escape(text[last:]))
    return Markup("").join(parts)
