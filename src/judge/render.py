"""Build section data and render the fixed report layout without network access."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
import json
import re
from urllib.parse import urldefrag

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup, escape

from . import model

SECTIONS = ("heading", "verdict", "scores", "questions", "claims", "arguments", "sources",
            "derivations", "transcript", "limits", "resolution", "footer")
FORMAT_VERSION = 1
TURN_WITH_TIMES = re.compile(rf"\b(TURN[1-9]\d*) \(({model.STAMP})[–-]({model.STAMP})\)")
# A passage written as its first and last turn covers every turn between them.
TURN_RANGE = re.compile(r"\bTURN([1-9]\d*)[–-]TURN([1-9]\d*)(?:\.end)?\b")
# A Markdown link as hosted search writes it. The URL may hold one level of balanced parentheses.
CITATION = re.compile(r"\[(?P<label>[^\]\n]+)\]\((?P<url>https?://(?:[^\s()]|\([^\s()]*\))+)\)")
LINKABLE = re.compile(f"{CITATION.pattern}|{model.REFERENCE.pattern}")


# The lowest share, in percent of the leader's CORR points, that earns each piece below the king.
PIECES = ((90, "queen"), (70, "rook"), (50, "bishop"), (25, "knight"), (0, "pawn"))


def piece(points, leader):
    """The chess piece of a CORR total: a king for the top total, otherwise by its share of the leader's."""
    if points is None or not leader:
        return None
    if points == leader:
        return "king"
    return next(name for floor, name in PIECES if 100 * points >= floor * leader)


def scoreboard(judge):
    data = judge.data
    issues, speakers = data["issues"], data["speakers"]
    budget = sum(i["weight"] for i in issues)
    rows = []
    for issue in issues:
        positions = judge.by_issue[issue["id"]]
        grades = []
        for speaker in speakers:
            pos = positions.get(speaker["id"])
            grades.append([pos["scores"][axis]["value"] if pos else None for axis in model.AXES])
        rows.append({**{k: issue[k] for k in ("id", "question", "weight", "weight_reason")}, "grades": grades})
    axes = []
    for index, axis in enumerate(model.AXES):
        eligible = [r for r in rows if len(speakers) >= 2 and all(g[index] is not None for g in r["grades"])]
        weight = sum(r["weight"] for r in eligible)
        results = []
        for n, speaker in enumerate(speakers):
            terms = [(r["weight"], r["grades"][n][index]) for r in eligible]
            results.append({"name": speaker["name"], "points": sum(w * g for w, g in terms) if terms else None,
                            "formula": " + ".join(f"{w}×{g}" for w, g in terms), "piece": None})
        if axis == "CORR":
            leader = max((r["points"] for r in results if r["points"] is not None), default=None)
            for result in results:
                result["piece"] = piece(result["points"], leader)
        axes.append({"axis": axis, "eligible": [r["id"] for r in eligible], "weight": weight,
                     "maximum": weight * 4, "results": results, "interpretation": data["score_notes"][axis]})
    return {"speakers": speakers, "issues": rows, "axes": axes, "budget": budget,
            "coverage_note": data["score_notes"]["coverage"]}


def referrers(judge):
    """For each turn, the records and sections of the report whose text refers to it, in report order."""
    sections = {"verdict": "verdict", "score_notes": "scores", "source_note": "sources", "limits": "limits"}
    found = defaultdict(list)

    def note(place, value):
        for text in model.prose_values(value):
            keys = [match["id"] for match in model.REFERENCE.finditer(text)]
            for first, last in TURN_RANGE.findall(text):
                # A passage that spans the whole transcript says nothing about any one turn.
                if (int(first), int(last)) != (1, len(judge.turns)):
                    keys.extend(f"TURN{n}" for n in range(int(first) + 1, int(last)))
            for key in keys:
                if key in judge.turns and place not in found[key]:
                    found[key].append(place)
    for key, value in judge.data.items():
        if key == "positions":
            # An issue card shows a position in three places: its statement, its score reasons and its versions.
            for pos in value:
                later = {"scores": pos["scores"], "history_note": pos["history_note"]}
                note(pos["id"], {k: v for k, v in pos.items() if k not in later and k != "versions"})
                note(pos["id"] + "-reasons", later)
                for version in pos["versions"]:
                    note(version["id"], version)
        elif key in model.COLLECTIONS:
            for record in value:
                note(record["id"], record)
        elif key in sections:
            note(sections[key], value)
    return found


def section_data(judge):
    data = judge.data
    report = judge.report
    header = data["header"]
    duration = re.search(rf"^Duration: ({model.STAMP})\s*$", judge.preamble, re.M)
    version = re.search(r"^\*\*Version:\*\* ([\w.-]+)", judge.method["text"], re.M)
    method = "AI Debate Judge" + (" " + version[1] if version else "")
    heading = {**header, "assessed_on": report["assessed_on"], "method": method,
               "duration_seconds": model.seconds(duration[1]) if duration else None,
               "transcript_sha256": report["transcript"]["sha256"]}
    if re.search(r"^Excerpt:[ \t]*\S", judge.preamble, re.M):
        heading["excerpt_turn_count"] = len(judge.turns)
    claims, arguments = [], []
    citing_claims = defaultdict(list)
    for claim in data["claims"]:
        pos = judge.owners[claim["position_ref"]]
        claims.append({**claim, "issue_id": pos["issue_id"], "speaker": judge.by_id[pos["speaker_id"]]["name"]})
        for key in claim["evidence_refs"]:
            citing_claims[key].append(claim["id"])
    pos_args = defaultdict(list)
    for argument in data["arguments"]:
        pos = judge.owners[argument["position_ref"]]
        arguments.append({**argument, "issue_id": pos["issue_id"], "speaker": judge.by_id[pos["speaker_id"]]["name"]})
        pos_args[pos["id"]].append({"id": argument["id"], "statement": argument["statement"],
                                    "claims": [{k: judge.by_id[c][k] for k in ("id", "role", "statement")}
                                               for c in argument["claim_ids"]]})
    issues = []
    for issue in data["issues"]:
        positions = []
        for speaker in data["speakers"]:
            pos = judge.by_issue[issue["id"]].get(speaker["id"])
            if pos:
                positions.append({**pos, "speaker": speaker["name"], "arguments": pos_args[pos["id"]]})
            else:
                positions.append({"id": None, "speaker_id": speaker["id"], "speaker": speaker["name"],
                                  "arguments": []})
        issues.append({**issue, "positions": positions})
    # The research run opens the case and holds its search trace; an imported case has none to compare with.
    trace = report["runs"][0].get("web_urls")
    untraced = {s["id"] for s in model.untraced_sources(judge, trace)} if trace is not None else set()
    # Every supplied turn is shown. A claim's quotation is located in its turn so that the claim can
    # link to the quoted words; any other reference names the whole turn.
    quoted = defaultdict(list)
    for claim in claims:
        span = model.quote_span(judge.turns[claim["turn_id"]]["text"], claim["quote"])
        claim["quote_target"] = claim["id"] + "-quote" if span else claim["turn_id"]
        if span:
            quoted[claim["turn_id"]].append({"claim": claim["id"], "start": span[0], "end": span[1]})
    places = referrers(judge)
    spans = defaultdict(list)
    for key, turn in judge.turns.items():
        bucket = model.seconds(turn["start"]) // 600 if turn["start"] else None
        # A turn that has referrers without being cited lies inside a passage and is not named itself.
        spans[bucket].append({**turn, "cited": key in judge.cited_turns, "referrers": places[key],
                              "quotes": quoted[key]})
    return {"heading": heading, "verdict": data["verdict"], "scores": scoreboard(judge),
            "questions": {"issues": issues}, "claims": {"rows": claims},
            "arguments": {"rows": arguments, "groups": data["groups"]},
            "sources": {"note": data["source_note"],
                        "rows": [{**s, "claims": citing_claims[s["id"]], "untraced": s["id"] in untraced}
                                 for s in data["sources"]]},
            "derivations": {"rows": [{**d, "claims": citing_claims[d["id"]]} for d in data["derivations"]]},
            "transcript": {"groups": list(spans.values())}, "limits": {"notes": data["limits"]["notes"]},
            "resolution": {"rows": [{"issue_id": key, "test": judge.by_id[key]["would_resolve"]}
                                    for key in data["limits"]["resolution_issue_ids"]]},
            "footer": {"method": method, judge.method_key + "_sha256": judge.method["sha256"]}}


def format_date(value, lang, labels):
    if not value:
        return labels["undated"]
    day = date.fromisoformat(value)
    month = labels["months"][day.month - 1]
    return f"{day.day} {month} {day.year}" if lang == "ru" else f"{month} {day.day}, {day.year}"


def render(judge, sections):
    lang = sections["heading"]["language"]
    labels = json.loads((model.ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    env = Environment(loader=FileSystemLoader(model.ROOT), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)
    # Hosted search can append Markdown citations even to plain-text JSON fields. A citation names a
    # registered source only when their URLs are equal up to the fragment, which picks a place inside
    # one document. A query string can identify the page, so any other citation links to its own URL.
    web = [s for s in judge.data["sources"] if s["kind"] == "web"]
    source_ids = {s["url"]: s["id"] for s in web}
    documents = defaultdict(set)
    for source in web:
        documents[urldefrag(source["url"]).url].add(source["id"])

    def cited_source(url):
        owners = documents.get(urldefrag(url).url, ())
        return source_ids.get(url) or (next(iter(owners)) if len(owners) == 1 else None)

    def turn_link(key, at_end=False, target=None, passage=None):
        turn = judge.turns[key]
        timing = turn["end" if at_end else "start"] or labels["untimed"]
        title = turn["speaker"] + (f" · {turn['start']}–{turn['end']}" if turn["start"] else "")
        # A link back from the transcript finds the links that lead to its turn by data-turn, and the
        # two ends of a passage that covers it by data-passage.
        covers = Markup(' data-passage="{}-{}"').format(*passage) if passage else ""
        return Markup('<a class="turnref" href="#{}" data-turn="{}"{} title="{}">{}</a>').format(
            target or key, key, covers, title, timing)

    def backlink(place, arrow="↩ "):
        """A link from the transcript back to a record or a section that refers to it."""
        record = re.fullmatch(r"([A-Z]+)(\d+)(?:-VER(\d+)|-(reasons))?", place)
        name = labels["nav"][place] if not record else f"{labels['record_names'][record[1]]} {record[2]}"
        if record and record[3]:
            name += " · " + labels["backlink_parts"]["version"].format(record[3])
        elif record and record[4]:
            name += " · " + labels["backlink_parts"]["reasons"]
        return Markup('<a class="backlink" href="#{}"{}>{}{}</a>').format(
            place, Markup(' title="{}"').format(place) if record else "", arrow, name)

    def rich(text, source_id=None):
        before, separator, tail = text.rpartition(" (")
        last = CITATION.fullmatch(tail[:-1]) if separator and tail.endswith(")") else None
        cited = cited_source(last["url"]) if last else None
        if cited:
            last_sentence = before.rstrip(". ").rsplit(". ", 1)[-1]
            if cited == source_id or any(m["id"] == cited for m in model.REFERENCE.finditer(last_sentence)):
                text = before

        covered = {}
        for found in TURN_RANGE.finditer(text):
            covered[found.start()] = covered[found.start(2) - len("TURN")] = (found[1], found[2])

        def link(match):
            key = match["id"]
            if match["url"]:
                key = cited_source(match["url"])
                if not key:
                    return Markup('<a class="external" href="{}">{}</a>').format(match["url"], match["label"])
            if key in judge.turns:
                return turn_link(key, match["end"], passage=covered.get(match.start("id")))
            return Markup('<a class="record" href="#{}">{}</a>').format(key, key)
        return marked_text(text, LINKABLE, link)

    def passages(text):
        def linked_range(match):
            turn = judge.turns[match[1]]
            if (turn["start"], turn["end"]) == (match[2], match[3]):
                return f"{turn['id']}–{turn['id']}.end"
            return match[0]
        return rich(TURN_WITH_TIMES.sub(linked_range, text))

    def speech(turn):
        """The turn's words in pieces cut where a recognition marker or a quotation starts or ends."""
        quotes = turn["quotes"]
        parts, offset, last = [], 0, 0
        runs = []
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
                    titles = [labels["uncertain_voice" if kind == "speaker uncertain" else "uncertain_text"]
                              for kind in marker[1].split("; ")]
                    piece = Markup('<span class="asr" title="{}">{}</span>').format(" · ".join(titles), piece)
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
                       sentence=lambda v: v.rstrip() if v.rstrip().endswith((".", "?", "!", "…")) else v.rstrip() + ".",
                       confidence=lambda v: confidence.get(v.strip().rstrip(".").casefold(), v),
                       localdate=lambda v: format_date(v, lang, labels))
    css = [model.ROOT / "base.css", *(model.ROOT / "sections" / s / "style.css" for s in SECTIONS),
           model.ROOT / "responsive.css"]
    styles = "\n".join(p.read_text(encoding="utf-8").strip() for p in css if p.is_file())
    return env.get_template("report.html").render(s=sections, l=labels, axes=model.AXES, css=Markup(styles),
                                                  format_version=FORMAT_VERSION)


def marked_text(text, pattern, replacement):
    parts = []
    last = 0
    for match in pattern.finditer(text):
        parts.extend((escape(text[last:match.start()]), replacement(match)))
        last = match.end()
    parts.append(escape(text[last:]))
    return Markup("").join(parts)
