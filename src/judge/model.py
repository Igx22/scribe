"""Validate the judge's structured evidence against the original transcript."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Container, Iterable, Iterator
from datetime import date
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, cast
from urllib.parse import urlsplit

import jsonschema

type Language = Literal["en", "ru"]
type Criterion = Literal["CORR", "EVID", "LOG"]
type Grade = Literal[0, 1, 2, 3, 4]
type Weight = Literal[1, 2, 3]
type VerificationStatus = Literal["supported", "supported_with_correction", "refuted", "conflicting_evidence",
                                  "insufficient_evidence", "not_verifiable_as_stated", "not_checked"]
type SourceKind = Literal["transcript", "web", "general_knowledge"]
type RecordCollection = Literal["speakers", "issues", "positions", "claims", "arguments", "groups", "sources",
                                "derivations"]


class TextSnapshot(TypedDict):
    """A named text kept in `report.json` with its SHA-256: the transcript or a method document."""
    name: str
    sha256: str
    text: str


class Turn(TypedDict):
    """One transcript turn as `read_turns` numbers it; an unresolved chunk has no times."""
    id: str
    start: str | None
    end: str | None
    speaker: str
    text: str


# The analysis objects below mirror report.schema.json; tests/test_judge.py keeps their keys aligned.
class ReportHeader(TypedDict):
    language: Language
    title: str
    conversation_date: str | None


class Speaker(TypedDict):
    id: str
    name: str


class Verdict(TypedDict):
    lead: str
    highlights: list[str]
    comparison: str
    temporal_note: str


class ScoreNotes(TypedDict):
    CORR: str
    EVID: str
    LOG: str
    coverage: str


class IssueCheck(TypedDict):
    basis: str
    finding: str


class Issue(TypedDict):
    id: str
    question: str
    weight: Weight
    weight_reason: str
    scope: str
    passages: str
    checks: list[IssueCheck]
    ruling: str
    ruling_refs: list[str]
    would_resolve: str


class Score(TypedDict):
    value: Grade | None
    confidence: str
    rationale: str


class PositionVersion(TypedDict):
    id: str
    description: str


class Position(TypedDict):
    id: str
    issue_id: str
    speaker_id: str
    statement: str
    turn_refs: list[str]
    clarity: str
    # The schema requires all three criteria; the code reads them by criterion.
    scores: dict[Criterion, Score]
    versions: list[PositionVersion]
    history_note: str | None


class Claim(TypedDict):
    id: str
    position_ref: str
    turn_id: str
    quote: str
    statement: str
    verification_status: VerificationStatus
    evidence_refs: list[str]
    role: str
    limitation: str


class Argument(TypedDict):
    id: str
    position_ref: str
    claim_ids: list[str]
    statement: str
    premise_check: str
    evid: Grade | None
    logic: Grade | None
    group_ids: list[str]
    reply: str


class EvidenceGroup(TypedDict):
    id: str
    description: str


class JudgeSource(TypedDict):
    """A source the judge checked claims against; `Judgment` requires an HTTP(S) URL for a web source only."""
    id: str
    kind: SourceKind
    title: str
    url: str | None
    period: str
    finding: str
    limitation: str


class Derivation(TypedDict):
    id: str
    title: str
    steps: str
    limitation: str


class Limits(TypedDict):
    notes: list[str]
    resolution_issue_ids: list[str]


class Analysis(TypedDict):
    """The model's structured judgment, validated against report.schema.json."""
    header: ReportHeader
    speakers: list[Speaker]
    verdict: Verdict
    score_notes: ScoreNotes
    issues: list[Issue]
    positions: list[Position]
    claims: list[Claim]
    arguments: list[Argument]
    groups: list[EvidenceGroup]
    source_note: str
    sources: list[JudgeSource]
    derivations: list[Derivation]
    limits: Limits


type AnalysisRecord = Speaker | Issue | Position | Claim | Argument | EvidenceGroup | JudgeSource | Derivation
type Record = Turn | AnalysisRecord | PositionVersion
"""Whatever an ID in the report names."""


class JudgeRun(TypedDict):
    """One API request in a report's run history: the research that opened the case or a revision."""
    mode: Literal["research", "revise"]
    request_sha256: str
    algorithm_sha256: str
    model: str
    response_id: str | None
    effort: str
    usage: object
    service_tier: NotRequired[str | None]  # absent from runs saved before it was recorded
    web_search_calls: int
    web_urls: list[str]
    allowed_paths: NotRequired[list[str]]  # revisions only
    instructions: NotRequired[str]  # revisions only
    parent_sha256: NotRequired[str]  # revisions; absent from those saved before it was recorded


class JudgeReport(TypedDict):
    """`report.json`, the master of a case. Schema version 2 keeps the method as `algorithm`, version 1 as `framework`."""
    schema_version: Literal[1, 2]
    assessed_on: str
    transcript: TextSnapshot
    algorithm: NotRequired[TextSnapshot]
    framework: NotRequired[TextSnapshot]
    research_method: NotRequired[TextSnapshot]
    runs: list[JudgeRun]
    analysis: Analysis


ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "report.schema.json").read_text(encoding="utf-8"))
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA)
AXES: tuple[Criterion, ...] = ("CORR", "EVID", "LOG")
COLLECTIONS: dict[RecordCollection, str] = {"speakers": "SPK", "issues": "ISSUE", "positions": "POS", "claims": "CLAIM",
                                             "arguments": "ARG", "groups": "GRP", "sources": "SRC", "derivations": "DERIV"}
REFERENCE = re.compile(r"\b(?P<id>(?:TURN|SPK|ISSUE|POS|ARG|CLAIM|SRC|DERIV|GRP)[0-9]+(?:-VER[0-9]+)?)(?P<end>\.end)?\b")
STAMP = r"(?:\d{2,}:)?\d{2,}:\d{2}"
TURN = re.compile(rf"^\[({STAMP})[–-]({STAMP})\][ \t]*([^\r\n]+)\r?$"
                  r"|^ADDITIONAL SPEECH — EXACT TIME AND SPEAKER UNRESOLVED\r?\nAudio chunk: [^\r\n]+", re.M)
# A report language is recognized by the script of its letters.
LANGUAGE_SCRIPTS: dict[Language, str] = {"en": "LATIN", "ru": "CYRILLIC"}
UNCERTAIN = re.compile(r"\[(speaker uncertain(?:; low-confidence speech)?|low-confidence speech):\s*([^\]]+)\]|\[unintelligible\]")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def snapshot(name: str, text: str) -> TextSnapshot:
    return {"name": name, "sha256": digest(text), "text": text}


def seconds(timecode: str) -> int:
    value = 0
    for part in timecode.split(":"):
        value = value * 60 + int(part)
    return value


def read_turns(raw: str) -> tuple[str, dict[str, Turn]]:
    """Turn numbers follow source order, including overlapping or unassigned speech."""
    marks = list(TURN.finditer(raw))
    if not marks:
        raise ValueError("The input needs a Scribe transcript with labelled, timestamped turns.")
    turns: dict[str, Turn] = {}
    for n, mark in enumerate(marks, 1):
        end = marks[n].start() if n < len(marks) else len(raw)
        key = f"TURN{n}"
        start, stop, speaker = mark.groups()
        if start and seconds(stop) < seconds(start):
            raise ValueError(f"{key}: the turn ends before it starts.")
        turns[key] = {"id": key, "start": start, "end": stop, "speaker": (speaker or "UNKNOWN SPEAKER").strip(),
                      "text": raw[mark.end():end].strip()}
    return raw[:marks[0].start()].strip(), turns


def detect_language(raw: str) -> Language:
    """The supported language whose script holds at least 51% of the letters spoken in the turns."""
    spoken = " ".join(UNCERTAIN.sub(lambda m: m[2] or "", turn["text"]) for turn in read_turns(raw)[1].values())
    scripts = [unicodedata.name(char, "").split(" ", 1)[0] for char in spoken if char.isalpha()]
    shares = {language: scripts.count(script) * 100 // max(len(scripts), 1)
              for language, script in LANGUAGE_SCRIPTS.items()}
    for language, share in shares.items():
        if share >= 51:
            return language
    found = ", ".join(f"{LANGUAGE_SCRIPTS[language].capitalize()} {share}%" for language, share in shares.items())
    raise ValueError("Cannot tell the report language from the transcript: no supported script reaches 51% "
                     f"of its letters ({found}). Pass --language {' or --language '.join(LANGUAGE_SCRIPTS)}.")


def spoken(text: str) -> str:
    # Wrappers describe the recognizer's uncertainty. Keep the original text for display.
    return UNCERTAIN.sub(lambda m: m[2] or m[0], text)


def normalized_quote(text: str) -> str:
    return " ".join(spoken(text).split())


def quote_span(text: str, quote: str) -> tuple[int, int] | None:
    """The offsets in `spoken(text)` of the words a quotation was checked against, or None."""
    words = normalized_quote(quote).split()
    found = re.search(r"\s+".join(map(re.escape, words)), spoken(text)) if words else None
    return found.span() if found else None


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def require_ref(value: str, allowed: Container[str], field: str) -> None:
    require(value in allowed, f"{field}: unknown or inapplicable reference {value!r}.")


def prose_values(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key not in {"quote", "url", "name"}:
                yield from prose_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from prose_values(child)
    elif isinstance(value, str):
        yield value


def validate_shape(analysis: object) -> None:
    try:
        VALIDATOR.validate(analysis)
    except jsonschema.ValidationError as exc:
        raise ValueError(f"Invalid analysis at {exc.json_path}: {exc.validator} constraint failed.") from None


class Judgment:
    """A checked report plus indices shared by the renderer and the revision request."""

    def __init__(self, report: JudgeReport) -> None:
        self.report = report
        require(isinstance(report, dict) and report.get("schema_version") in (1, 2), "Unsupported report format.")
        self.method_key: Literal["framework", "algorithm"] = "framework" if report["schema_version"] == 1 else "algorithm"
        snapshot_keys = ["transcript", self.method_key]
        if "research_method" in report:
            snapshot_keys.append("research_method")
        for key in snapshot_keys:
            saved = report.get(key)
            require(isinstance(saved, dict) and isinstance(saved.get("text"), str)
                    and saved.get("sha256") == digest(saved["text"]) and isinstance(saved.get("name"), str),
                    f"Invalid {key} snapshot or SHA-256.")
        self.method = report[self.method_key]
        self.research_method = report.get("research_method", self.method)
        require(isinstance(report.get("assessed_on"), str), "Missing assessment date.")
        # The research run opens the case; the report compares its citations with that run's search trace.
        require(isinstance(report.get("runs"), list) and report["runs"]
                and all(isinstance(run, dict) for run in report["runs"])
                and report["runs"][0].get("mode") == "research" and isinstance(report["runs"][0].get("web_urls"), list)
                and all(isinstance(url, str) for url in report["runs"][0]["web_urls"]), "Invalid run history.")
        date.fromisoformat(report["assessed_on"])
        self.preamble, self.turns = read_turns(report["transcript"]["text"])
        self.data = report["analysis"]
        validate_shape(self.data)
        self.by_id: dict[str, Record] = dict(self.turns)
        self.owners: dict[str, Position] = {}
        self.by_issue: dict[str, dict[str, Position]] = {issue["id"]: {} for issue in self.data["issues"]}
        self.cited_turns: set[str] = set()
        self._index()
        self._validate()

    def _index(self) -> None:
        for collection, prefix in COLLECTIONS.items():
            for row in self.data[collection]:
                key = row["id"]
                require(re.fullmatch(prefix + r"[1-9]\d*", key) and key not in self.by_id,
                        f"Invalid or duplicate ID {key!r} in {collection}.")
                self.by_id[key] = row
        for pos in self.data["positions"]:
            self.owners[pos["id"]] = pos
            for version in pos["versions"]:
                key = version["id"]
                require(re.fullmatch(pos["id"] + r"-VER[1-9]\d*", key) and key not in self.by_id,
                        f"Invalid or duplicate position version {key!r}.")
                self.owners[key] = pos
                self.by_id[key] = version

    def _validate(self) -> None:
        d = self.data
        if d["header"]["conversation_date"] is not None:
            date.fromisoformat(d["header"]["conversation_date"])
        require(d["header"]["title"].strip() and d["verdict"]["lead"].strip(), "Missing title or verdict.")
        speakers = {p["id"]: p["name"] for p in d["speakers"]}
        labels = {t["speaker"] for t in self.turns.values()} - {"UNKNOWN SPEAKER"}
        require(len(set(speakers.values())) == len(speakers) and set(speakers.values()) <= labels,
                "Scored speakers must have distinct labels grounded in the transcript.")
        for pos in d["positions"]:
            pid = pos["id"]
            require_ref(pos["issue_id"], self.by_issue, pid)
            require_ref(pos["speaker_id"], speakers, pid)
            issue = self.by_issue[pos["issue_id"]]
            require(pos["speaker_id"] not in issue, f"Duplicate aggregate position in {pos['issue_id']}.")
            issue[pos["speaker_id"]] = pos
            require(pos["turn_refs"], f"{pid}: supply transcript anchors.")
            for key in pos["turn_refs"]:
                self._speaker_turn(key.removesuffix(".end"), speakers[pos["speaker_id"]], pid)
            for axis, score in pos["scores"].items():
                require(score["confidence"].strip() and score["rationale"].strip(),
                        f"{pid}.{axis}: supply confidence and a rationale, including for null scores.")
        require(all(self.by_issue.values()), "Each scored issue needs an attributable position.")
        evidence = {r["id"] for field in ("sources", "derivations") for r in d[field]}
        for claim in d["claims"]:
            key = claim["id"]
            require(claim["statement"].strip() and claim["role"].strip(), f"{key}: missing claim statement or role.")
            require_ref(claim["position_ref"], self.owners, key)
            speaker = speakers[self.owners[claim["position_ref"]]["speaker_id"]]
            self._speaker_turn(claim["turn_id"], speaker, key)
            quote = normalized_quote(claim["quote"])
            require(quote and quote in normalized_quote(self.turns[claim["turn_id"]]["text"]),
                    f"{key}: quotation does not match {claim['turn_id']}.")
            for ref in claim["evidence_refs"]:
                # A claim that answers or restates another turn may point at that turn beside its sources.
                if ref in self.turns:
                    self.cited_turns.add(ref)
                else:
                    require_ref(ref, evidence, key)
            if claim["verification_status"] in {"supported", "supported_with_correction", "refuted", "conflicting_evidence"}:
                require(claim["evidence_refs"], f"{key}: a checked claim needs an evidence reference.")
        claim_ids = {item["id"] for item in d["claims"]}
        group_ids = {item["id"] for item in d["groups"]}
        for arg in d["arguments"]:
            require_ref(arg["position_ref"], self.owners, arg["id"])
            for key in arg["claim_ids"]:
                require_ref(key, claim_ids, arg["id"])
            for key in arg["group_ids"]:
                require_ref(key, group_ids, arg["id"])
        for source in d["sources"]:
            if source["kind"] == "web":
                url = urlsplit(source["url"] or "")
                require(url.scheme in {"https", "http"} and url.hostname and not url.username and not url.password,
                        f"{source['id']}: expected an HTTP(S) source URL.")
            else:
                require(source["url"] is None, f"{source['id']}: only a web source has a URL.")
        for issue in d["issues"]:
            for key in issue["ruling_refs"]:
                require_ref(key, self.by_id, issue["id"])
        for key in d["limits"]["resolution_issue_ids"]:
            require_ref(key, self.by_issue, "limits.resolution_issue_ids")
        for text in prose_values(d):
            for match in REFERENCE.finditer(text):
                key = match["id"]
                require_ref(key, self.by_id, "analysis")
                if key in self.turns:
                    self.cited_turns.add(key)
                elif match["end"]:
                    raise ValueError(f"{key}.end is only valid for a transcript turn.")

    def _speaker_turn(self, key: str, speaker: str, owner: str) -> None:
        require_ref(key, self.turns, owner)
        require(self.turns[key]["speaker"] == speaker, f"{owner}: {key} belongs to another speaker.")

    def cited_rows(self) -> list[Turn]:
        return [turn for key, turn in self.turns.items() if key in self.cited_turns]


def untraced_sources(judge: Judgment, web_urls: Iterable[str]) -> list[JudgeSource]:
    """Web sources whose host and path are absent from the request's search trace.

    Advisory only: the trace records pages under tracking query strings that the model drops from its
    citations, so a miss is reported and marked in the report and never withholds it.
    """
    def page(url: str) -> tuple[str | None, str]:
        parts = urlsplit(url)
        return parts.hostname, parts.path.rstrip("/")
    consulted = {page(url) for url in web_urls}
    # Judgment requires an HTTP(S) URL of a web source.
    return [source for source in judge.data["sources"]
            if source["kind"] == "web" and page(cast(str, source["url"])) not in consulted]


def make_report(analysis: Analysis, transcript: TextSnapshot, algorithm: TextSnapshot, assessed_on: str,
                runs: list[JudgeRun], *, research_method: TextSnapshot | None = None) -> JudgeReport:
    report: JudgeReport = {"schema_version": 2, "assessed_on": assessed_on, "transcript": transcript,
                           "algorithm": algorithm, "runs": runs, "analysis": analysis}
    if research_method is not None and research_method != algorithm:
        report["research_method"] = research_method
    return report
