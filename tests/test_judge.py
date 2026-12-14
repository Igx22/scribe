"""The standalone judge contract, shared accounting and local publication."""
import contextlib
import copy
from datetime import date
import email.message
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import cast
import unittest
from unittest.mock import patch
import urllib.error

import core
import openai_api
from tests import judge_options

try:
    from judge import api, bundle, cli, model, render
    import markupsafe  # Installed with jinja2; escapes text the way the report does.
except ModuleNotFoundError as exc:
    if exc.name not in {"jinja2", "jsonschema", "markupsafe"}:
        raise
    raise unittest.SkipTest("Install src/judge/requirements.txt for the standalone judge suite.") from None


TRANSCRIPT = """Duration: 00:15

[00:01–00:09] Alice
Two pairs make [speaker uncertain; low-confidence speech: four].

[00:01–00:10] Bob
I counted five.

ADDITIONAL SPEECH — EXACT TIME AND SPEAKER UNRESOLVED
Audio chunk: 00:10–00:15
[unintelligible]
"""


def example():
    issue = {"id": "ISSUE7", "question": "How many?", "weight": 2, "weight_reason": "The central question.",
             "scope": "Pairs of objects.", "passages": "TURN1–TURN2.end",
             "checks": [{"basis": "DERIV9 → CLAIM3", "finding": "Two plus two equals four."}],
             "ruling": "Two pairs have four objects.", "ruling_refs": ["CLAIM3"], "would_resolve": "Count the pairs."}
    positions = []
    for n, grades in ((1, [4, 2, None]), (2, [0, 1, None])):
        positions.append({"id": f"POS{n}", "issue_id": "ISSUE7", "speaker_id": f"SPK{n}",
                          "statement": ["Four.", "Five."][n - 1], "turn_refs": [f"TURN{n}"],
                          "clarity": "The number is explicit.", "versions": [], "history_note": None,
                          "scores": {a: {"value": v, "confidence": "High", "rationale": "Based on the quoted turn."}
                                     for a, v in zip(model.AXES, grades)}, "agreement_refs": []})
    positions[0]["versions"] = [{"id": "POS1-VER1", "description": "TURN1 supplies a count."}]
    return {"header": {"language": "en", "title": "Alice and Bob", "conversation_date": None},
            "speakers": [{"id": "SPK1", "name": "Alice"}, {"id": "SPK2", "name": "Bob"}],
            "verdict": {"lead": "Four.", "highlights": ["See ISSUE7 DERIV9."], "comparison": "CORR favors Alice.",
                        "temporal_note": "The recording date is unknown."},
            "score_notes": {"CORR": "Comparable.", "EVID": "Both give grounds.", "LOG": "Unavailable.",
                            "coverage": "One issue."}, "issues": [issue], "positions": positions,
            "claims": [{"id": "CLAIM3", "position_ref": "POS1-VER1", "turn_id": "TURN1", "quote": "make four",
                        "statement": "Two pairs make four.", "verification_status": "supported",
                        "evidence_refs": ["DERIV9", "SRC4"], "role": "count", "limitation": "Two pairs."}],
            "arguments": [{"id": "ARG6", "position_ref": "POS1", "claim_ids": ["CLAIM3"],
                           "statement": "Count by twos.", "premise_check": "Two objects per pair.", "evid": 2,
                           "logic": None, "group_ids": ["GRP1"], "reply": "Shares the definition."}],
            "groups": [{"id": "GRP1", "description": "One count."}], "agreements": [],
            "sources": [{"id": "SRC4", "kind": "transcript", "title": "Recording", "url": None, "period": "This talk",
                         "finding": "Confirms what was said.", "limitation": "The count needs checking."}],
            "source_note": "One transcript.", "derivations": [{"id": "DERIV9", "title": "Adding pairs",
                        "steps": "2 + 2 = 4.", "limitation": "Ordinary addition."}],
            "limits": {"notes": ["TURN3 has no precise time."], "resolution_issue_ids": ["ISSUE7"]}}


def research_run(*web_urls):
    """The run that opens a case; its search opened `web_urls`."""
    run: model.JudgeRun = {"mode": "research", "request_sha256": "0" * 64, "algorithm_sha256": "0" * 64,
                           "model": "test", "response_id": None, "effort": "low", "usage": None,
                           "web_search_calls": len(web_urls), "web_urls": list(web_urls)}
    return run


def report(data=None):
    return model.make_report(example() if data is None else data, model.snapshot("talk.log.md", TRANSCRIPT),
                             model.snapshot("algorithm.md", "**Version:** 2.0"), "2026-01-02", [research_run()])


def agreed_example():
    """ISSUE7 stays disputed and rests on an agreed fact the judge refuted and an agreed argument it confirmed;
    ISSUE8 is agreed, so its positions have no grades."""
    data = example()
    data["issues"].append({**copy.deepcopy(data["issues"][0]), "id": "ISSUE8", "question": "Is a pair two?", "weight": 1,
                           "passages": "TURN1", "ruling": "Both say a pair is two (AGR3).", "ruling_refs": ["AGR3"]})
    for n, speaker in ((3, 1), (4, 2)):
        data["positions"].append({
            "id": f"POS{n}", "issue_id": "ISSUE8", "speaker_id": f"SPK{speaker}", "statement": "A pair is two.",
            "turn_refs": [f"TURN{speaker}"], "clarity": "Explicit.", "versions": [], "history_note": None,
            "scores": {a: {"value": None, "confidence": "High", "rationale": "The speakers agree (AGR3)."}
                       for a in model.AXES}, "agreement_refs": []})
    data["positions"][0]["agreement_refs"] = ["AGR1", "AGR2"]
    data["positions"][1]["agreement_refs"] = ["AGR1"]
    data["arguments"][0].update(evid=None, logic=None)
    both = ["SPK1", "SPK2"]
    data["agreements"] = [
        {"id": "AGR1", "kind": "fact", "issue_id": "ISSUE7", "record_ids": ["CLAIM3"], "speaker_ids": both,
         "wording": "Two pairs make five.", "form": "accepted", "turn_refs": ["TURN1", "TURN2"],
         "verification_status": "refuted", "evidence_refs": ["DERIV9"], "judge_note": "Two pairs make four (DERIV9)."},
        {"id": "AGR2", "kind": "argument", "issue_id": "ISSUE7", "record_ids": ["ARG6"], "speaker_ids": both,
         "wording": "Count by twos.", "form": "refined", "turn_refs": ["TURN1", "TURN2"],
         "verification_status": "supported", "evidence_refs": ["DERIV9"], "judge_note": "Valid counting."},
        {"id": "AGR3", "kind": "issue", "issue_id": "ISSUE8", "record_ids": [], "speaker_ids": both,
         "wording": "A pair is two.", "form": "mutual", "turn_refs": ["TURN1", "TURN2"],
         "verification_status": "supported", "evidence_refs": ["DERIV9"],
         "judge_note": "Bob says so in TURN2 as well."}]
    return data


def passage_report():
    """Five turns; the issue's passage runs from TURN2 to TURN5 and the source's period spans the transcript."""
    data = example()
    data["issues"][0]["passages"] = "TURN2–TURN5.end"
    data["sources"][0]["period"] = "The whole talk, TURN1–TURN5.end."
    case = report(data)
    extra = "\n[00:11–00:12] Bob\nFive, I think.\n\n[00:14–00:15] Bob\nNever mind.\n"
    case["transcript"] = model.snapshot("talk.log.md", TRANSCRIPT.replace("\nADDITIONAL SPEECH", extra + "\nADDITIONAL SPEECH"))
    return case


def grade_lines(html):
    """(" minor" or "", axis, value markup) for each line of raw scores in the issue index, in document order."""
    index = html.split('<table class="issue-index">')[1].split("</table>")[0]
    return re.findall(r'<span class="grade-line( minor)?" title="(\w+) · [^"]*">'
                      r'(?:<span class="axis-icon[^>]*>.*?</span>)?'
                      r'<span class="num">(.*?)</span></span>(?=<span class="grade-line|</td>)', index, re.S)


def grade_cells(html):
    """The CORR, EVID and LOG value markup of each participant cell in the issue index."""
    values = [value for _, _, value in grade_lines(html)]
    return [values[i:i + len(model.AXES)] for i in range(0, len(values), len(model.AXES))]


class Markup(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.ids, self.links, self.sections = [], [], []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a" and attrs["href"].startswith("#"):
            self.links.append(attrs["href"][1:])
        if tag == "section":
            self.sections.append(attrs["id"])


class JudgeTests(unittest.TestCase):
    def setUp(self):
        # A model configured on the developer's machine must not reach the defaults under test.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(cli.MODEL_ENV, None)

    def test_report_structure_and_source_evidence(self):
        for language in ("en", "ru"):
            with self.subTest(language=language):
                data = example()
                data["header"]["language"] = language
                data["verdict"]["lead"] = "Literal <em> & {{ 2+2 }}."
                judge = model.Judgment(report(data))
                sections = render.section_data(judge)
                html = render.render(judge, sections)
                page = Markup(html)
                self.assertEqual(page.sections, ["verdict", "scores", "agreed", "questions", "claims", "arguments", "sources",
                                                 "limits"])
                # Fourteen section views; the navigation leads to the eight main sections in page order.
                self.assertEqual(len(render.SECTIONS), 14)
                nav = re.findall(r'<a href="#(\w+)">', html.split("<nav")[1].split("</nav>")[0])
                self.assertEqual(nav, page.sections)
                self.assertEqual(len(page.ids), len(set(page.ids)))
                self.assertLessEqual(set(page.links), set(page.ids))
                self.assertEqual(set(sections), set(render.SECTIONS))
                self.assertEqual(sections["sources"]["rows"][0]["claims"], ["CLAIM3"])
                self.assertIn("Literal &lt;em&gt; &amp; {{ 2+2 }}.", html)
                self.assertIn('class="asr"', html)
                self.assertIn('class="unheard"', html)
                self.assertIn('id="POS1-VER1"', html)
                # The footer names the method; its text stays in report.json and is not embedded.
                self.assertIn("· AI Debate Judge 2.0 &nbsp;", html)
                self.assertNotIn("download=", html)
                self.assertNotIn("data:text/plain", html)
                self.assertEqual([t["id"] for t in judge.cited_rows()], ["TURN1", "TURN2", "TURN3"])

    def test_the_outline_leads_to_every_heading_in_page_order(self):
        class Headings(HTMLParser):
            """The targets the outline must list, in page order: the top, each section, its issues and named h3s."""
            def __init__(self, source):
                super().__init__()
                self.targets = []
                self.feed(source)

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if (tag in ("body", "section") or (tag == "article" and attrs.get("class") == "issue")
                        or (tag == "h3" and "id" in attrs)):
                    self.targets.append(attrs["id"])

        for language in ("en", "ru"):
            with self.subTest(language=language):
                data = agreed_example()
                data["header"]["language"] = language
                data["issues"][1]["question"] = "Is a <pair> two?"
                judge = model.Judgment(report(data))
                html = render.render(judge, render.section_data(judge))
                labels = json.loads((model.ROOT / "locales" / f"{language}.json").read_text(encoding="utf-8"))
                outline = html.split('<div class="outline" id="outline"')[1].split("</div>")[0]
                rows = re.findall(r'<a class="outline-row( sub)?" href="#([\w-]+)" title="([^"]*)"><i></i><span>(.*?)</span></a>',
                                  outline)
                targets = [target for _, target, _, _ in rows]
                self.assertEqual(targets, Headings(html).targets)
                self.assertEqual(targets, ["top", "verdict", "scores", "agreed", "questions", "ISSUE7", "ISSUE8", "claims",
                                           "arguments", "sources", "derivations", "transcript", "limits", "resolution"])
                self.assertIn('<body id="top">', html)
                # Sections are long ticks; issues and sub-headings are short ones under their section.
                subs = [target for sub, target, _, _ in rows if sub]
                self.assertEqual(subs, ["ISSUE7", "ISSUE8", "derivations", "transcript", "resolution"])
                ticks = re.findall(r'<i( class="sub")?></i>', outline.split("</button>")[0])
                self.assertEqual([bool(tick) for tick in ticks], [bool(sub) for sub, _, _, _ in rows])
                self.assertIn(f'style="--entries: {len(rows)}"', html)
                # A row shows its heading's text: the title, a section's heading, an issue's ID and question.
                shown = {target: (title, text) for _, target, title, text in rows}
                self.assertEqual(shown["top"], ("Alice and Bob", "Alice and Bob"))
                for target, heading in (("verdict", "<h2>{}</h2>"), ("limits", "<h2>{}</h2>"),
                                        ("transcript", '<h3 id="transcript">{}</h3>')):
                    self.assertEqual(shown[target], (labels[target], labels[target]))
                    self.assertIn(heading.format(markupsafe.escape(labels[target])), html)
                self.assertEqual(shown["ISSUE8"], ("ISSUE8. Is a &lt;pair&gt; two?",
                                                   '<b class="record">ISSUE8</b>Is a &lt;pair&gt; two?'))
                self.assertEqual(outline.count(f'aria-label="{labels["outline_label"]}"'), 2)

    def test_usage_block_prices_every_saved_request_by_the_current_price_list(self):
        pricing = {"checked": "2026-01-01", "tool_usd_per_call": {"web_search": "0.01"},
                   "text_usd_per_million": {"gpt-6.2-astra": {"input": "8", "cached_input": "0.40", "output": "40"}}}
        research = {**research_run(), "model": "gpt-6.2-astra-2026-01-01", "effort": "max", "service_tier": "default",
                    "web_search_calls": 24,
                    "usage": {"input_tokens": 243_055, "output_tokens": 59_533,
                              "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 28_817,
                                  "cache_write_tokens_details": {"ttl_30m_tokens": 28_817, "ttl_12h_tokens": 0}},
                              "output_tokens_details": {"reasoning_tokens": 18_638}}}
        # A revision saved before the service tier was recorded has usage and no price.
        revision = {**research_run(), "mode": "revise", "model": "gpt-6.2-astra", "effort": "high",
                    "usage": {"input_tokens": 1_000, "output_tokens": 500}}
        expected = {"en": ("requests: 2", "<strong>244,055</strong> input · $2.002", "web searches: <strong>24</strong> · $0.240",
                           "<strong>≈ $4.623</strong> partial est.", "<small>28,817 written to cache</small>",
                           "<small>18,638 for reasoning</small>", "Revision 1</th>", "<td>Unavailable</td>",
                           "<td>$4.6234</td>", "Rates checked 2026-01-01."),
                    "ru": ("запросов: 2", "<strong>244\u00a0055</strong> входных · $2.002", "Правка 1</th>",
                           "частичная оценка", "<small>18\u00a0638 на рассуждение</small>")}
        for language, texts in expected.items():
            with self.subTest(language=language), patch.object(render.report_usage, "load_pricing", return_value=pricing):
                data = example()
                data["header"]["language"] = language
                case = report(data)
                case["runs"] = [research, revision]
                judge = model.Judgment(case)
                sections = render.section_data(judge)
                html = render.render(judge, sections)
                block = html.split('<aside class="usage" id="usage"')[1].split("</aside>")[0]
                for text in texts:
                    self.assertIn(text, block)
                self.assertEqual(sections["usage"]["priced"], 1)
                self.assertEqual(sections["usage"]["cost"], "4.623394")
                self.assertEqual(block.count("<tfoot>"), 1)
        # One request without usage: its tokens and price are unknown, and one row needs no total.
        judge = model.Judgment(report())
        block = render.render(judge, render.section_data(judge)).split('<aside class="usage"')[1].split("</aside>")[0]
        self.assertIn("requests: 1", block)
        self.assertIn("Cost unavailable", block)
        self.assertNotIn("<tfoot>", block)
        self.assertNotIn("web searches:", block)

    def test_analysis_types_name_the_fields_of_the_response_schema(self):
        top, defs = model.SCHEMA["properties"], model.SCHEMA["$defs"]
        objects = {model.Analysis: model.SCHEMA, model.ReportHeader: top["header"], model.Verdict: top["verdict"],
                   model.ScoreNotes: top["score_notes"], model.Limits: top["limits"], model.Speaker: defs["speaker"],
                   model.IssueCheck: defs["check"], model.Issue: defs["issue"], model.Score: defs["score"],
                   model.PositionVersion: defs["version"], model.Position: defs["position"], model.Claim: defs["claim"],
                   model.Argument: defs["argument"], model.EvidenceGroup: defs["group"], model.Agreement: defs["agreement"],
                   model.JudgeSource: defs["source"], model.Derivation: defs["derivation"]}
        for typed, schema in objects.items():
            with self.subTest(typed.__name__):
                self.assertEqual(typed.__required_keys__ | typed.__optional_keys__, set(schema["properties"]))
                # At runtime a NotRequired key counts as required under `from __future__ import annotations`.
                self.assertEqual(typed.__required_keys__, set(schema["required"]))
                # The literal key order is the order of the schema: saved files and request hashes follow it.
                self.assertEqual([k for k in typed.__annotations__ if k in schema["properties"]], list(schema["properties"]))
        # A position's scores are a mapping by criterion.
        self.assertEqual(set(model.AXES), set(defs["position"]["properties"]["scores"]["properties"]))

    def test_excerpt_header_and_turn_numbering_in_both_languages(self):
        for lang, count, duration, numbering in (
                ("en", "Selected turns — 3", "Full recording — 0 min 15 s", "refer to the original recording"),
                ("ru", "Реплик в выборке — 3", "Вся запись — 0 мин 15 с", "указывают на исходную запись")):
            for is_excerpt in (False, True):
                with self.subTest(lang=lang, is_excerpt=is_excerpt):
                    case = report()
                    case["analysis"]["header"]["language"] = lang
                    if is_excerpt:
                        case["transcript"] = model.snapshot("selection.log.md", "Excerpt: Three turns.\n" + TRANSCRIPT)
                    judge = model.Judgment(case)
                    sections = render.section_data(judge)
                    self.assertEqual(sections["heading"].get("excerpt_turn_count"), 3 if is_excerpt else None)
                    html = render.render(judge, sections)
                    for expected in (count, duration, numbering):
                        self.assertEqual(expected in html, is_excerpt, expected)

    def test_transcript_shows_every_turn_and_a_claim_links_to_its_quoted_words(self):
        case = report()
        case["transcript"] = model.snapshot("talk.log.md", TRANSCRIPT + "\n[00:14–00:15] Bob\nNever mind.\n")
        judge = model.Judgment(case)
        sections = render.section_data(judge)
        turns = [turn for group in sections["transcript"]["groups"] for turn in group]
        self.assertEqual([(t["id"], t["cited"]) for t in turns],
                         [("TURN1", True), ("TURN2", True), ("TURN4", False), ("TURN3", True)])
        # The quotation was checked against the words without the recognizer's wrappers.
        self.assertEqual(turns[0]["quotes"], [{"claim": "CLAIM3", "start": 10, "end": 19}])
        html = render.render(judge, sections)
        self.assertIn('<div class="turn" id="TURN4">', html)
        row = html.split('<tr id="CLAIM3">')[1].split("</tr>")[0]
        # Both the timestamp and the quotation itself lead to the quoted words.
        self.assertEqual(row.count('href="#CLAIM3-quote"'), 2)
        self.assertIn('<a href="#CLAIM3-quote" data-turn="TURN1">make four</a>', row)
        # A quotation that crosses a recognition marker is highlighted in pieces behind one anchor.
        self.assertIn('Two pairs <span class="quotestart" id="CLAIM3-quote"><a class="backlink" href="#CLAIM3">'
                      '↩ Claim 3</a></span><mark class="quoted" data-claims="CLAIM3">make </mark>'
                      '<mark class="quoted" data-claims="CLAIM3"><span class="asr"', html)
        # A turn names the places that refer to it; its own number is internal and stays out of sight.
        # A position is named where its statement, its version or its score reasons are shown.
        self.assertEqual(turns[0]["referrers"], ["ISSUE7", "POS1", "POS1-VER1", "CLAIM3"])
        self.assertIn('<a class="backlink" href="#POS1-VER1">Position 1 · version 1</a>', html)
        self.assertEqual(turns[2]["referrers"], [])
        self.assertIn('<a class="backlink" href="#ISSUE7">Issue 7</a>', html)
        self.assertNotIn(">TURN1<", html)
        page = Markup(html)
        self.assertEqual(len(page.ids), len(set(page.ids)))
        self.assertLessEqual(set(page.links), set(page.ids))

    @unittest.skipUnless(shutil.which("node"), "Node.js is optional for offline JavaScript checks")
    def test_a_reader_returns_from_a_turn_to_the_links_that_cite_it(self):
        for name, case, agreements in (("single turns", report(), 0), ("passage", passage_report(), 0),
                                       ("agreements", report(agreed_example()), 3)):
            with self.subTest(name):
                judge = model.Judgment(case)
                result = subprocess.run([cast(str, shutil.which("node")), str(Path(__file__).with_name("judge_anchors_check.cjs"))],
                                        input=render.render(judge, render.section_data(judge)),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f" and {agreements} agreements followed", result.stdout)

    def test_a_link_to_a_record_has_a_tip_with_its_short_text(self):
        data = agreed_example()
        data["arguments"][0]["statement"] = "Count by twos from TURN2 to TURN2.end, as [the guide](https://example.org/g) says."
        data["issues"][0]["question"] = "word " * 100
        data["sources"][0].update(kind="web", url="https://example.org/count#pairs",
                                  finding="Counts the pairs. ([example.org](https://example.org/count))")
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        tips = json.loads(html.split("const RECORD_TIPS = ")[1].split(";\n")[0])
        # A record is named with its speaker; turns become times and a citation keeps its label.
        self.assertEqual(tips["ARG6"], {"head": "Argument 6 · Alice", "text": "Count by twos from 00:01 to 00:10, as the guide says.",
                                        "status": "", "confirmed": True})
        # The judge's check of a claim or agreement comes with its text; a refuted one is not confirmed.
        self.assertEqual((tips["AGR1"]["status"], tips["AGR1"]["confirmed"]), ("Refuted", False))
        self.assertEqual(tips["POS1-VER1"]["head"], "Position 1 · version 1 · Alice")
        # A long text is cut at a word.
        self.assertTrue(tips["ISSUE7"]["text"].endswith("word …"))
        self.assertLessEqual(len(tips["ISSUE7"]["text"]), render.TIP_LENGTH + 2)
        # A turn's tip holds its speaker, time and words; a link to a quotation shows its turn.
        turn = judge.turns["TURN2"]
        self.assertEqual(tips["TURN2"]["head"], f"{turn['speaker']} · {turn['start']}–{turn['end']}")
        self.assertEqual(tips["TURN2"]["text"], " ".join(turn["text"].split()))
        self.assertFalse(any(key.endswith("-quote") for key in tips))
        self.assertNotIn('class="turnref" href="#TURN2" data-turn="TURN2" title=', html)
        self.assertIn('<div class="tip" id="record-tip" role="tooltip">', html)
        # A source is named with its title; its period and the judge's finding follow, without the closing
        # citation of the source's own document.
        self.assertEqual(tips["SRC4"], {"head": "Source 4 · Recording", "text": "Counts the pairs.", "status": "This talk",
                                        "confirmed": True})
        # Words under a recognition marker name the tip of the marker's kinds instead of a native title.
        self.assertIn('<span class="asr" data-tip="uncertain-voice-text">four</span>', html)
        self.assertEqual(tips["uncertain-voice-text"], {
            "head": "Uncertain speaker attribution · Uncertain recognition",
            "text": "The words may belong to another speaker. The words may have been misheard.", "status": "", "confirmed": True})
        self.assertEqual(tips["uncertain-voice"]["head"], "Uncertain speaker attribution")
        self.assertNotIn('class="asr" title=', html)
        # A link back from the transcript shows the tip of the record it names, so it carries no native title.
        self.assertNotIn('class="backlink" href="#CLAIM3" title=', html)

    def test_a_passage_covers_the_turns_between_its_ends(self):
        judge = model.Judgment(passage_report())
        sections = render.section_data(judge)
        turns = {turn["id"]: turn for group in sections["transcript"]["groups"] for turn in group}
        # TURN4 lies inside the issue's passage; the source's passage spans the transcript and covers nothing.
        self.assertEqual((turns["TURN4"]["cited"], turns["TURN4"]["referrers"]), (False, ["ISSUE7"]))
        html = render.render(judge, sections)
        self.assertIn('<div class="turn covered" id="TURN4">', html)
        self.assertIn('href="#TURN2" data-turn="TURN2" data-passage="2-5"', html)
        self.assertIn('href="#TURN5" data-turn="TURN5" data-passage="2-5"', html)

    def test_hosted_citations_link_to_checked_sources_and_confidence_is_localized(self):
        data = example()
        data["header"]["language"] = "ru"
        data["sources"][0].update(kind="web", url="https://example.org/paper_(study)")
        data["verdict"]["lead"] = "A finding ([example.org](https://example.org/paper_(study)))."
        data["verdict"]["highlights"] = ["See SRC4. ([example.org](https://example.org/paper_(study)))"]
        data["sources"][0]["finding"] = "A source finding. ([example.org](https://example.org/paper_(study)))"
        data["claims"][0]["role"] = "count."
        data["issues"][0]["passages"] = "TURN1 (00:01–00:09)"
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        self.assertIn('A finding (<a class="record" href="#SRC4">SRC4</a>).', html)
        self.assertIn('CORR 4.</b> Высокая.', html)
        self.assertNotIn("[example.org]", html)
        self.assertNotIn('SRC4</a>. (<a', html)
        self.assertIn('A source finding.</td>', html)
        self.assertNotIn("count..", html)
        self.assertNotIn("00:01</a> (00:01", html)
        self.assertEqual(judge.data["verdict"]["lead"], data["verdict"]["lead"])

    def test_citation_names_a_source_only_when_the_urls_match_up_to_the_fragment(self):
        data = example()
        data["sources"][0].update(kind="web", url="https://example.org/paper?id=7#page=2")
        data["sources"][0]["finding"] = "A source finding. ([example.org](https://example.org/paper?id=7#page=9))"
        data["verdict"]["lead"] = "Same document ([example.org](https://example.org/paper?id=7))."
        # The query can identify the page, so a different one is not this source.
        data["verdict"]["comparison"] = "Another page ([example.org](https://example.org/paper?id=8#page=2))."
        data["verdict"]["temporal_note"] = "Elsewhere ([example.com](https://example.com/a_(b)?x=1&y=2))."
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        self.assertIn('Same document (<a class="record" href="#SRC4">SRC4</a>).', html)
        self.assertIn('A source finding.</td>', html)
        self.assertIn('Another page (<a class="external" href="https://example.org/paper?id=8#page=2">example.org</a>).',
                      html)
        self.assertIn('Elsewhere (<a class="external" href="https://example.com/a_(b)?x=1&amp;y=2">example.com</a>).',
                      html)
        self.assertNotIn("](http", html)
        # Two sources inside one document: only an exact URL says which one is meant.
        data["sources"].append({**data["sources"][0], "id": "SRC5", "url": "https://example.org/paper?id=7#page=5"})
        data["verdict"]["highlights"] = ["Exact ([example.org](https://example.org/paper?id=7#page=5)).",
                                         "Unclear ([example.org](https://example.org/paper?id=7#page=9))."]
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        self.assertIn('Exact (<a class="record" href="#SRC5">SRC5</a>).', html)
        self.assertIn('Unclear (<a class="external" href="https://example.org/paper?id=7#page=9">example.org</a>).', html)

    def test_weighted_sets_distinguish_zero_null_and_missing_positions(self):
        judge = model.Judgment(report())
        board = render.scoreboard(judge)
        corr, evid, logic = board["axes"]
        self.assertEqual([r["points"] for r in corr["results"]], [8, 0])
        self.assertEqual([r["points"] for r in evid["results"]], [4, 2])
        self.assertEqual((corr["eligible"], corr["maximum"]), (["ISSUE7"], 8))
        self.assertEqual((logic["eligible"], logic["maximum"], logic["results"][0]["points"]), ([], 0, None))
        data = example()
        data["positions"].pop()
        judge = model.Judgment(report(data))
        sections = render.section_data(judge)
        board = sections["scores"]
        self.assertEqual(board["issues"][0]["grades"][1], [None, None, None])
        self.assertFalse(any(a["eligible"] for a in board["axes"]))
        html = render.render(judge, sections)
        self.assertEqual(html.count('<div class="speaker">'), 2)
        self.assertIn("this speaker&#39;s position", html)
        self.assertNotIn('href="#None"', html)

    def test_each_axis_totals_only_the_issues_both_speakers_were_graded_on(self):
        """Four issues with gaps on different axes: a missing grade drops the issue from that axis for both."""
        weights = {"ISSUE1": 3, "ISSUE2": 2, "ISSUE3": 3, "ISSUE4": 2}
        # CORR, EVID, LOG for the first speaker, then for the second.
        grades = {"ISSUE1": ([4, 3, 3], [1, 1, 2]), "ISSUE2": ([2, 2, None], [4, None, 3]),
                  "ISSUE3": ([None, 0, 1], [None, 1, 1]), "ISSUE4": ([3, None, 4], [3, 2, 4])}
        data = example()
        issue, positions = data["issues"][0], data["positions"]
        data["issues"], data["positions"] = [], []
        for key, weight in weights.items():
            data["issues"].append({**issue, "id": key, "weight": weight})
            for speaker, values in enumerate(grades[key]):
                position = copy.deepcopy(positions[speaker])
                position.update(id=f"POS{len(data['positions']) + 1}", issue_id=key)
                if data["positions"]:
                    position["versions"] = []
                for axis, value in zip(model.AXES, values):
                    position["scores"][axis]["value"] = value
                data["positions"].append(position)
        data["verdict"]["highlights"] = ["See ISSUE1 DERIV9."]
        data["limits"]["resolution_issue_ids"] = ["ISSUE1"]
        board = render.scoreboard(model.Judgment(report(data)))
        self.assertEqual(board["budget"], 10)
        expected = {"CORR": (["ISSUE1", "ISSUE2", "ISSUE4"], [22, 17], 28, 7),
                    "EVID": (["ISSUE1", "ISSUE3"], [9, 6], 24, 6),
                    "LOG": (["ISSUE1", "ISSUE3", "ISSUE4"], [20, 17], 32, 8)}
        for axis in board["axes"]:
            with self.subTest(axis=axis["axis"]):
                found = (axis["eligible"], [r["points"] for r in axis["results"]], axis["maximum"], axis["weight"])
                self.assertEqual(found, expected[axis["axis"]])

    def test_scoreboard_leaves_coverage_to_the_calculation_and_marks_an_empty_shared_set(self):
        for language, coverage in (("en", "Coverage 1/1 issues, 2/2 weight units."),
                                   ("ru", "Охват 1/1 вопросов, 2/2 единиц веса.")):
            with self.subTest(language=language):
                data = example()
                data["header"]["language"] = language
                judge = model.Judgment(report(data))
                html = render.render(judge, render.section_data(judge))
                board = html.split('<table class="scoreboard">')[1].split("</table>")[0]
                # The axis, one column per speaker, the shared issues, the maximum and the interpretation.
                self.assertEqual(board.count('<th scope="col">'), 6)
                self.assertNotIn("2/2", board)
                # Only LOG has no shared issue: a dash for its shared issues and its maximum; the speakers'
                # own dashes sit inside a span.
                self.assertEqual(len(re.findall(r'<td data-label="[^"]+">—</td>', board)), 2)
                self.assertIn(coverage, html)

    def test_scores_section_puts_the_totals_first_under_plain_names(self):
        names = {"en": ("Scores", "Total points", "Criterion", "Issues counted", "Grades by issue",
                        r"\bax[ie]s\b"),
                 "ru": ("Баллы", "Итоговые баллы", "Критерий", "Учтённые вопросы", "Оценки по вопросам",
                        r"(?<![а-яё])ос(ь|и|ей|ям|ях)(?![а-яё])")}
        for language, (title, totals, criterion, counted, grades, axis_word) in names.items():
            with self.subTest(language=language):
                data = example()
                data["header"]["language"] = language
                judge = model.Judgment(report(data))
                html = render.render(judge, render.section_data(judge))
                section = html.split('<section id="scores">')[1].split("</section>")[0]
                texts = json.loads((model.ROOT / "locales" / f"{language}.json").read_text(encoding="utf-8"))
                self.assertIn(f"<h2>{title}</h2>", section)
                # The totals open the section with the paragraph on counting them; the grades they are built
                # from follow, and the note on reading the grade cells comes right after those cells.
                order = [section.index(mark) for mark in ('<table class="scoreboard">',
                                                          f"<p>{texts['board_intro']}</p>",
                                                          '<table class="issue-index">',
                                                          str(markupsafe.escape(texts["score_intro"])),
                                                          '<details class="details">')]
                self.assertEqual(order, sorted(order))
                for caption in (totals, grades):
                    self.assertIn(f"<caption>{caption}</caption>", section)
                for header in (criterion, counted):
                    self.assertIn(f'<th scope="col">{header}</th>', section)
                # The section's own texts speak of criteria; the code keeps the word axis.
                self.assertNotRegex(re.sub(r"<[^>]+>", " ", section), re.compile(axis_word, re.I))

    def test_both_score_tables_show_corr_plain_and_evid_and_log_smaller_after_their_icons(self):
        judge = model.Judgment(report())
        html = render.render(judge, render.section_data(judge))
        board = html.split('<table class="scoreboard">')[1].split("</table>")[0]
        speakers = render.scoreboard(judge)["speakers"]
        # A zero is a grade, and no score is colored; the maximum is plain text in its own column.
        self.assertIn(["0", "1", "—"], grade_cells(html))
        self.assertNotIn('class="corr"', html)
        # The leader's chess piece stays on the line of its total.
        self.assertIn('<span class="grade-line"><span class="num">8</span><span class="chess chess-king"', board)
        self.assertIn('<td data-label="Maximum">8</td>', board)
        # On the scoreboard EVID and LOG points follow their labeled icons; LOG has no shared issue: a dash.
        self.assertEqual(board.count('<span class="grade-line minor">'), 2 * len(speakers))
        for axis in ("EVID", "LOG"):
            self.assertIn(f'<span class="grade-line minor"><span class="axis-icon icon-{axis.lower()}" role="img" '
                          f'aria-label="{axis}">', board)
        self.assertRegex(board, re.compile(r'aria-label="LOG">.*?</span><span class="num">—</span>', re.S))
        data = example()
        data["positions"][0]["scores"]["CORR"]["value"] = None
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        self.assertIn(["—", "2", "—"], grade_cells(html))

    def test_each_participant_cell_lists_the_raw_scores_one_per_line_with_labeled_axis_icons(self):
        judge = model.Judgment(report())
        html = render.render(judge, render.section_data(judge))
        index = html.split('<table class="issue-index">')[1].split("</table>")[0]
        board = render.scoreboard(judge)
        # The header names only the participant: CORR is the top line, and an icon marks each smaller line.
        # The participants follow the issue ID, ahead of the question, the weight and its reason.
        names = [p["name"] for p in board["speakers"]]
        self.assertEqual(re.findall(r'<th scope="col">([^<]*)</th>', index),
                         ["Issue", *names, "Full question", "Weight in the dispute", "Reason for weight"])
        row = index.split("<tbody>")[1].split("</tr>")[0]
        self.assertEqual(re.findall(r'<td data-label="([^"]*)"', row),
                         ["Issue", *names, "Full question", "Weight in the dispute", "Reason for weight"])
        lines = grade_lines(html)
        self.assertEqual(len(lines), len(model.AXES) * len(board["issues"]) * len(board["speakers"]))
        self.assertEqual([axis for _, axis, _ in lines], list(model.AXES) * (len(lines) // len(model.AXES)))
        # Only correctness keeps the full size and needs no icon; each line has the title of its own axis.
        self.assertEqual({(minor, axis) for minor, axis, _ in lines}, {("", "CORR"), (" minor", "EVID"),
                                                                       (" minor", "LOG")})
        self.assertRegex(index, r'title="CORR · [^"]+"><span class="num">')
        self.assertNotIn("icon-corr", index)
        for axis, icon in (("EVID", "speakerphone"), ("LOG", "logic-and")):
            self.assertRegex(index, rf'title="{axis} · [^"]+"><span class="axis-icon icon-{axis.lower()}" '
                                    rf'role="img" aria-label="{axis}">\s*<svg[^>]+icon-tabler-{icon}"')

    def test_issue_weight_reads_as_a_multiplier_in_the_dispute(self):
        for language, header in (("en", "Weight in the dispute"), ("ru", "Вес в споре")):
            with self.subTest(language=language):
                data = example()
                data["header"]["language"] = language
                judge = model.Judgment(report(data))
                html = render.render(judge, render.section_data(judge))
                index = html.split('<table class="issue-index">')[1].split("</table>")[0]
                self.assertIn(f'<th scope="col">{header}</th>', index)
                for row in render.scoreboard(judge)["issues"]:
                    self.assertIn(f'<td data-label="{header}">×&nbsp;{row["weight"]}</td>', index)

    def test_each_scoreboard_axis_is_followed_by_its_own_embedded_icon(self):
        judge = model.Judgment(report())
        html = render.render(judge, render.section_data(judge))
        board = html.split('<table class="scoreboard">')[1].split("</table>")[0]
        for axis, icon in zip(model.AXES, ("check", "speakerphone", "logic-and")):
            # The icon is decorative and inline: the report stays one file that works offline.
            self.assertRegex(board, rf'<b>{axis}</b><span class="axis-icon icon-{axis.lower()}" aria-hidden="true">'
                                    rf'\s*<svg[^>]+icon-tabler-{icon}"')
        # Besides the criterion names, an icon heads each smaller line or is a chess piece of the CORR totals.
        self.assertEqual(html.count("<svg"), 3 + html.count('class="grade-line minor"') + html.count('class="chess '))
        self.assertNotIn("<img", html)

    def test_chess_piece_follows_the_share_of_the_leaders_correctness_points(self):
        cases = [((30, 30), "king"), ((27, 30), "queen"), ((26, 30), "rook"), ((21, 30), "rook"),
                 ((20, 30), "bishop"), ((15, 30), "bishop"), ((14, 30), "knight"), ((8, 30), "knight"),
                 ((7, 30), "pawn"), ((0, 30), "pawn"), ((None, 30), None), ((0, 0), None), ((3, None), None)]
        for (points, leader), expected in cases:
            with self.subTest(points=points, leader=leader):
                self.assertEqual(render.piece(points, leader), expected)

    def test_only_the_correctness_totals_carry_chess_pieces_explained_by_a_legend(self):
        judge = model.Judgment(report())
        html = render.render(judge, render.section_data(judge))
        board = html.split('<table class="scoreboard">')[1].split("</table>")[0]
        rows = board.split("<tbody>")[1].split("</tr>")
        corr = next(row for row in rows if "<b>CORR</b>" in row)
        # The leader gets a king; a total of zero against eight is a pawn. Each piece names its meaning.
        self.assertEqual(re.findall(r'class="chess chess-(\w+)" role="img"', corr), ["king", "pawn"])
        self.assertIn('aria-label="King: leads on correctness" data-tip="piece-king"', corr)
        self.assertNotIn("title=", corr)
        tips = json.loads(html.split("const RECORD_TIPS = ")[1].split(";\n")[0])
        self.assertEqual(tips["piece-king"], {"head": "King: leads on correctness", "text": "", "status": "", "confirmed": True})
        self.assertEqual(sum("chess" in row for row in rows), 1)
        legend = html.split('<p class="chess-legend">')[1].split("</p>")[0]
        self.assertEqual(re.findall(r'class="chess chess-(\w+)" aria-hidden="true"', legend),
                         ["king", "queen", "rook", "bishop", "knight", "pawn"])
        data = example()
        for position in data["positions"]:
            position["scores"]["CORR"]["value"] = None
        judge = model.Judgment(report(data))
        html = render.render(judge, render.section_data(judge))
        # Without CORR totals there is nothing to rank: no pieces and no legend.
        self.assertNotIn('class="chess', html)

    def test_every_speaker_link_has_its_target_in_the_participants_line(self):
        judge = model.Judgment(report())
        html = render.render(judge, render.section_data(judge))
        section = html.split('<section id="scores">')[1].split("</section>")[0]
        speakers = render.scoreboard(judge)["speakers"]
        # The participants line holds the only SPK anchors; links from the issue analysis land there.
        self.assertTrue(re.search(r'href="#SPK\d+"', html))
        for target in set(re.findall(r'href="#(SPK\d+)"', html)):
            self.assertEqual(html.count(f'id="{target}"'), 1)
            self.assertIn(f'id="{target}"', section)
        self.assertEqual(len(re.findall(r'id="SPK\d+"', section)), len(speakers))

    def test_invalid_links_transcript_and_scores_are_rejected(self):
        for collection, index, key, invalid in [("claims", 0, "quote", "invented"), ("claims", 0, "turn_id", "TURN2"),
                ("claims", 0, "evidence_refs", ["SRC9"]), ("claims", 0, "position_ref", "POS1-VER2"),
                ("positions", 1, "id", "POS1"), ("positions", 0, "turn_refs", ["TURN1", "TURN2"]),
                ("issues", 0, "weight", 4),
                ("arguments", 0, "group_ids", ["GRP9"]), ("sources", 0, "url", "wrong")]:
            with self.subTest(collection=collection, key=key):
                data = example()
                data[collection][index][key] = invalid
                with self.assertRaises(ValueError):
                    model.Judgment(report(data))
        obj = report()
        obj["transcript"]["text"] += "!"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            model.Judgment(obj)
        data = example()
        data["verdict"]["comparison"] = "See ISSUE99."
        with self.assertRaisesRegex(ValueError, "ISSUE99"):
            model.Judgment(report(data))
        data = example()
        data["sources"][0].update(kind="web", url="javascript:alert(1)")
        with self.assertRaisesRegex(ValueError, "HTTP"):
            model.Judgment(report(data))

    def test_general_knowledge_source_is_labelled_and_takes_no_url_or_trace(self):
        data = example()
        data["sources"].append({"id": "SRC5", "kind": "general_knowledge", "title": "A pair is two objects",
                                "url": None, "period": "Timeless", "finding": "A pair holds two objects.",
                                "limitation": "General knowledge; no source was consulted."})
        data["claims"][0]["evidence_refs"].append("SRC5")
        judge = model.Judgment(report(data))
        for language, label in (("en", "General knowledge; no source was consulted"),
                                ("ru", "Общеизвестный факт; источник не открывался")):
            with self.subTest(language=language):
                judge.data["header"]["language"] = language
                html = render.render(judge, render.section_data(judge))
                row = html[html.index('<tr id="SRC5">'):]
                row = row[:row.index("</tr>")]
                self.assertIn(label, row)
                self.assertNotIn("<a class=\"external\"", row)
        self.assertEqual(api.untraced_sources(judge, cast(api.Receipt, {"web_urls": []})), [])
        data["sources"][-1]["url"] = "https://example.org/pairs"
        with self.assertRaisesRegex(ValueError, "only a web source has a URL"):
            model.Judgment(report(data))

    def test_claim_evidence_may_name_a_turn_and_that_turn_is_shown(self):
        data = example()
        data["verdict"]["highlights"] = []
        data["issues"][0]["passages"] = "TURN1"
        data["limits"]["notes"] = []
        data["claims"][0]["evidence_refs"].append("TURN2")
        judge = model.Judgment(report(data))
        self.assertIn("TURN2", [turn["id"] for turn in judge.cited_rows()])
        html = render.render(judge, render.section_data(judge))
        self.assertIn('id="TURN2"', html)
        data["claims"][0]["evidence_refs"].append("TURN99")
        with self.assertRaisesRegex(ValueError, "TURN99"):
            model.Judgment(report(data))

    def test_agreement_records_are_checked_for_consistency(self):
        def rejected(change, message, transcript=TRANSCRIPT):
            data = agreed_example()
            change(data)
            case = report(data)
            case["transcript"] = model.snapshot("talk.log.md", transcript)
            with self.assertRaisesRegex(ValueError, message):
                model.Judgment(case)

        model.Judgment(report(agreed_example()))
        # A claim's check may name an agreement it takes as given beside its sources; an agreement's own check may not.
        resting = agreed_example()
        resting["claims"][0]["evidence_refs"].append("AGR2")
        judge = model.Judgment(report(resting))
        claims = render.render(judge, render.section_data(judge)).split('<section id="claims">')[1].split("</section>")[0]
        self.assertIn('href="#AGR2"', claims)
        agreement = lambda n: (lambda data: data["agreements"][n - 1])
        cases = {
            "an unknown record": (lambda d: agreement(1)(d).update(record_ids=["CLAIM99"]), "CLAIM99"),
            "an unknown turn": (lambda d: agreement(1)(d).update(turn_refs=["TURN1", "TURN99"]), "TURN99"),
            "an unknown issue": (lambda d: agreement(1)(d).update(issue_id="ISSUE99"), "ISSUE99"),
            "an argument that is a claim": (lambda d: agreement(2)(d).update(record_ids=["CLAIM3"]), "CLAIM3"),
            "a speaker without a turn": (lambda d: agreement(1)(d).update(turn_refs=["TURN1"]), "no turn of SPK2"),
            "one speaker": (lambda d: agreement(1)(d).update(speaker_ids=["SPK1"]), "at least two"),
            "the same speaker twice": (lambda d: agreement(1)(d).update(speaker_ids=["SPK1", "SPK1"]), "at least two"),
            "a grade on an agreed issue": (lambda d: d["positions"][3]["scores"]["LOG"].update(value=0),
                                           "POS4: a position on an agreed issue has no grades"),
            "a local grade on an agreed argument": (lambda d: d["arguments"][0].update(logic=3),
                                                    "ARG6: an agreed argument has no local grades"),
            "a check without evidence": (lambda d: agreement(1)(d).update(evidence_refs=[]), "needs an evidence"),
            "unknown evidence": (lambda d: agreement(1)(d).update(evidence_refs=["SRC99"]), "SRC99"),
            "an agreement as evidence of an agreement": (lambda d: agreement(1)(d).update(evidence_refs=["AGR2"]), "AGR2"),
            "an unknown agreement behind a claim": (lambda d: d["claims"][0]["evidence_refs"].append("AGR9"), "AGR9"),
            "an unknown agreement": (lambda d: d["positions"][0].update(agreement_refs=["AGR9"]), "AGR9"),
            "grades resting on an agreed issue": (lambda d: d["positions"][0].update(agreement_refs=["AGR3"]),
                                                  "not on an agreed issue"),
            "an issue agreed twice": (lambda d: d["agreements"].append({**agreement(3)(d), "id": "AGR4"}),
                                      "ISSUE8 is agreed twice"),
            "an empty finding": (lambda d: agreement(1)(d).update(judge_note=" "), "missing wording or finding"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                rejected(change, message)
        # With a third speaker, a fact may be shared by two; the third cannot rest a grade on it.
        carol = TRANSCRIPT + "\n[00:14–00:15] Carol\nFive pairs.\n"

        def shared_by_alice_and_carol(data):
            data["speakers"].append({"id": "SPK3", "name": "Carol"})
            agreement(1)(data).update(speaker_ids=["SPK1", "SPK3"], turn_refs=["TURN1", "TURN4"])
        with self.subTest("a speaker who does not share it"):
            rejected(shared_by_alice_and_carol, "POS2: its speaker does not share AGR1", carol)
        with self.subTest("an agreed issue a position holder does not share"):
            rejected(lambda d: (shared_by_alice_and_carol(d), agreement(3)(d).update(speaker_ids=["SPK1", "SPK3"],
                                                                                     turn_refs=["TURN1", "TURN4"])),
                     "a speaker with a position on ISSUE8 does not share it", carol)

    def test_totals_and_coverage_count_only_the_disputed_issues(self):
        judge = model.Judgment(report(agreed_example()))
        board = render.scoreboard(judge)
        self.assertEqual((board["budget"], board["disputed"], board["agreed"]), (2, 1, ["ISSUE8"]))
        self.assertEqual([(a["eligible"], a["maximum"]) for a in board["axes"]],
                         [(["ISSUE7"], 8), (["ISSUE7"], 8), ([], 0)])
        self.assertEqual([r["points"] for r in board["axes"][0]["results"]], [8, 0])
        html = render.render(judge, render.section_data(judge))
        self.assertIn("Coverage 1/1 issues, 2/2 weight units.", html)
        self.assertIn("stay outside the totals (1 of 2): ", html)
        # Every issue agreed: nothing is compared, every total is a dash and nothing is divided.
        data = example()
        for position in data["positions"]:
            position["scores"] = {a: {"value": None, "confidence": "High", "rationale": "Agreed (AGR1)."}
                                  for a in model.AXES}
        data["agreements"] = [{"id": "AGR1", "kind": "issue", "issue_id": "ISSUE7", "record_ids": [],
                               "speaker_ids": ["SPK1", "SPK2"], "wording": "Four.", "form": "accepted",
                               "turn_refs": ["TURN1", "TURN2"], "verification_status": "supported",
                               "evidence_refs": ["DERIV9"], "judge_note": "Two pairs make four."}]
        judge = model.Judgment(report(data))
        board = render.scoreboard(judge)
        self.assertEqual((board["budget"], board["disputed"]), (0, 0))
        self.assertTrue(all(a["maximum"] == 0 and {r["points"] for r in a["results"]} == {None} for a in board["axes"]))
        for language, coverage in (("en", "Coverage —: no issue remains disputed."),
                                   ("ru", "Охват —: спорных вопросов не осталось.")):
            with self.subTest(language=language):
                judge.data["header"]["language"] = language
                html = render.render(judge, render.section_data(judge))
                self.assertEqual(html.count(coverage), len(model.AXES))
                self.assertNotIn("/0", html)
                scoreboard = html.split('<table class="scoreboard">')[1].split("</table>")[0]
                self.assertNotRegex(scoreboard, r'<span class="num">\d')

    def test_agreed_section_tables_tags_and_marks(self):
        judge = model.Judgment(report(agreed_example()))
        sections = render.section_data(judge)
        agreed = sections["agreed"]
        self.assertEqual([[r["id"] for r in rows] for rows in (agreed["fact"], agreed["argument"], agreed["issue"])],
                         [["AGR1"], ["AGR2"], ["AGR3"]])
        self.assertEqual(sections["agreed"]["fact"][0]["used_by"], ["POS1", "POS2"])
        html = render.render(judge, sections)
        # Rendering is deterministic.
        self.assertEqual(html, render.render(judge, render.section_data(judge)))
        page = Markup(html)
        self.assertEqual(len(page.ids), len(set(page.ids)))
        self.assertLessEqual(set(page.links), set(page.ids))
        agreed = html.split('<section id="agreed">')[1].split("</section>")[0]
        self.assertEqual(re.findall(r"<caption>([^<]*)</caption>", agreed),
                         ["Agreed facts", "Agreed arguments", "Agreed issues"])
        self.assertIn('<tr id="AGR1" class="unconfirmed">', agreed)
        self.assertIn('<tr id="AGR2">', agreed)
        self.assertIn('<span class="code-status" lang="en">refuted</span>', agreed)
        # The finding passes through the same filter as other prose: its IDs become links.
        self.assertIn('Two pairs make four (<a class="record" href="#DERIV9">DERIV9</a>).', agreed)
        # Evidence the finding names is not linked a second time; evidence it does not name follows it.
        self.assertEqual(agreed.split('<tr id="AGR1"')[1].split("</tr>")[0].count('href="#DERIV9"'), 1)
        self.assertIn('Valid counting. <span class="refs"><a class="record" href="#DERIV9">DERIV9</a></span>', agreed)
        self.assertIn('data-turn="TURN2"', agreed)
        # The agreed issue: a tag in place of the grades, and the shared answer where the ruling is.
        index = html.split('<table class="issue-index">')[1].split("</table>")[0]
        row = index.split('href="#ISSUE8"')[1].split("</tr>")[0]
        self.assertEqual(row.count('<a class="agreed-tag" href="#AGR3">agreed · AGR3</a>'), 2)
        self.assertNotIn("grade-line", row)
        card = html.split('<article class="issue" id="ISSUE8">')[1].split("</article>")[0]
        # The card says at once that the issue is agreed, and shows the judge's check of the answer by the ruling.
        self.assertLess(card.index('class="agreed-line"'), card.index('<p class="scope">'))
        self.assertLess(card.index('<table'), card.index('class="agreed-banner"'))
        self.assertLess(card.index('class="agreed-banner"'), card.index('<p class="result">'))
        self.assertEqual(card.count('<a class="agreed-tag" href="#AGR3">agreed · AGR3</a>'), 2)
        self.assertIn("Bob says so in", card)
        self.assertEqual(re.findall(r'<td data-label="[^"]*"><span class="num">(.*?)</span>', card), ["—"] * 6)
        # The scoreboard shows only grades; the card's judge checks open with what each position's grades take as
        # given, and the agreement the judge refuted carries the stronger mark.
        self.assertNotIn("AGR1", index.split('href="#ISSUE7"')[1].split("</tr>")[0])
        self.assertNotIn("“Given” lists the agreements", html)
        checks = html.split('<article class="issue" id="ISSUE7">')[1].split('<div class="verify">')[1].split("</ul>")[0]
        self.assertTrue(checks.split("<li")[1].startswith(' class="given"><div class="proofchain"><strong>Given: the grades '
                                                          'take these as true</strong>'))
        self.assertIn('AGR1 !</a>', checks.split("<li")[1])
        self.assertIn('<a class="record" href="#AGR2"', checks.split("<li")[1])
        self.assertNotIn("rests-line", html)
        # Claims, arguments, sources and derivations name the agreements formed from them or citing them.
        claim = html.split('<tr id="CLAIM3">')[1].split("</tr>")[0]
        self.assertIn('<a class="agreed-tag" href="#AGR1">agreed · AGR1</a>', claim)
        argument = html.split('<tr id="ARG6">')[1].split("</tr>")[0]
        self.assertIn('<a class="agreed-tag" href="#AGR2">agreed · AGR2</a>', argument)
        self.assertNotIn("— / —", argument)
        self.assertEqual(sections["derivations"]["rows"][0]["claims"], ["CLAIM3", "AGR1", "AGR2", "AGR3"])
        self.assertIn('<th scope="col">Claims and agreements</th>', html)
        # A cited turn leads back to each agreement that cites it.
        turns = {turn["id"]: turn for group in sections["transcript"]["groups"] for turn in group}
        self.assertEqual(turns["TURN2"]["referrers"][:3], ["AGR1", "AGR2", "AGR3"])
        self.assertIn('<a class="backlink" href="#AGR3">Agreement 3</a>', html)
        # A kind without agreements has no table.
        data = agreed_example()
        data["agreements"].pop(1)
        data["positions"][0]["agreement_refs"] = ["AGR1"]
        data["arguments"][0].update(evid=2)
        judge = model.Judgment(report(data))
        agreed = render.render(judge, render.section_data(judge)).split('<section id="agreed">')[1].split("</section>")[0]
        self.assertEqual(re.findall(r"<caption>([^<]*)</caption>", agreed), ["Agreed facts", "Agreed issues"])

    def test_positions_resting_on_the_same_agreements_share_one_given_line(self):
        def given_lines(data):
            judge = model.Judgment(report(data))
            card = render.render(judge, render.section_data(judge)).split('<article class="issue" id="ISSUE7">')[1]
            return re.findall(r"<p>(.*?)</p>", card.split('<li class="given">')[1].split("</li>")[0])
        # Different agreements, or a position that rests on none: one line per position that rests on any.
        speaker_line = r'<a class="record" href="#SPK\d">SPK\d</a> · \w+ → <a class="record" href="#POS\d">POS\d</a>: '
        lines = given_lines(agreed_example())
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(re.match(speaker_line, line) for line in lines))
        data = agreed_example()
        data["positions"][1]["agreement_refs"] = []
        self.assertEqual(len(given_lines(data)), 1)
        self.assertRegex(given_lines(data)[0], speaker_line)
        # The same agreements under every position: one line names them for both.
        data = agreed_example()
        data["positions"][1]["agreement_refs"] = ["AGR1", "AGR2"]
        self.assertEqual(given_lines(data), ['Both positions: <a class="record unconfirmed" href="#AGR1">AGR1 !</a> · '
                                             '<a class="record" href="#AGR2">AGR2</a>'])

    def test_a_report_without_agreements_keeps_the_section_with_one_line(self):
        for language, line in (("en", "The speakers did not explicitly agree on any fact, argument or issue."),
                               ("ru", "Участники не согласились явно ни по одному факту, аргументу или вопросу.")):
            with self.subTest(language=language):
                data = example()
                data["header"]["language"] = language
                judge = model.Judgment(report(data))
                html = render.render(judge, render.section_data(judge))
                agreed = html.split('<section id="agreed">')[1].split("</section>")[0]
                self.assertIn(f'<p class="note">{line}</p>', agreed)
                self.assertNotIn("<table", agreed)
                self.assertNotIn('class="agreed-tag', html)
                self.assertNotIn('class="given"', html)

    def test_a_case_saved_before_agreements_loads_renders_and_stays_revisable(self):
        old = report()
        for position in old["analysis"]["positions"]:
            del position["agreement_refs"]
        del old["analysis"]["agreements"]
        # A new answer from the model must carry the new fields.
        with self.assertRaisesRegex(ValueError, "required constraint"):
            model.Judgment(copy.deepcopy(old))
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "case"
            cache.mkdir()
            saved = json.dumps(old, ensure_ascii=False, indent=2) + "\n"
            (cache / "report.json").write_text(saved, encoding="utf-8")
            judge = bundle.load(cache)
            self.assertEqual(judge.data["agreements"], [])
            self.assertEqual([p["agreement_refs"] for p in judge.data["positions"]], [[], []])
            self.assertEqual(judge.report, old)
            self.assertIn("The speakers did not explicitly agree", render.render(judge, render.section_data(judge)))
            receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
            edited = example()
            edited["verdict"]["lead"] = "Two pairs."
            args = judge_options(["revise", "--cache", str(cache), "--edit", "verdict.lead", "--instructions", "shorten"])
            with patch.object(api, "call_once", return_value=(edited, receipt)) as post:
                cli.execute(args)
                self.assertEqual(json.loads(post.call_args.args[0]["input"])["prior_analysis"], example())
            revised = bundle.load(cache)
            self.assertEqual(revised.data["verdict"]["lead"], "Two pairs.")
            self.assertEqual(revised.report["analysis"]["agreements"], [])
            kept, = (cache / "revisions").iterdir()
            self.assertEqual(kept.read_text(encoding="utf-8"), saved)

    def test_a_revision_may_rewrite_an_agreements_finding_and_nothing_else_about_it(self):
        judge = model.Judgment(report(agreed_example()))
        self.assertEqual(api.edit_paths(judge, ["agreed"]), ["AGR1.judge_note", "AGR2.judge_note", "AGR3.judge_note"])
        paths = api.edit_paths(judge, ["AGR1"])
        self.assertEqual(paths, ["AGR1.judge_note"])
        candidate = copy.deepcopy(judge.data)
        candidate["agreements"][0].update(kind="issue", wording="Two pairs make four.", speaker_ids=["SPK2", "SPK1"],
                                          turn_refs=["TURN2"], verification_status="supported", form="mutual",
                                          judge_note="Rewritten (DERIV9).")
        candidate["positions"][2]["scores"]["CORR"]["value"] = 4
        candidate["positions"][1]["agreement_refs"] = []
        merged = api.apply_edits(judge, candidate, paths)
        expected = copy.deepcopy(judge.data)
        expected["agreements"][0]["judge_note"] = "Rewritten (DERIV9)."
        self.assertEqual(merged, expected)
        model.Judgment(report(merged))
        # A score edit cannot place a grade on an agreed issue.
        for locked in ("POS3.scores.CORR", "AGR1.wording", "AGR1.verification_status", "POS1.agreement_refs"):
            with self.subTest(locked=locked), self.assertRaisesRegex(ValueError, "locked"):
                api.edit_paths(judge, [locked])
        self.assertIn("POS1.scores.CORR", api.edit_paths(judge, ["POS1.scores.CORR"]))
        candidate["agreements"].pop()
        with self.assertRaisesRegex(ValueError, "agreements identifiers"):
            api.apply_edits(judge, candidate, paths)

    def test_web_source_is_matched_to_the_search_trace_by_host_and_path(self):
        data = example()
        data["sources"][0].update(kind="web", url="https://example.org/paper#p2")
        judge = model.Judgment(report(data))

        def untraced(*urls):
            return [source["id"] for source in api.untraced_sources(judge, cast(api.Receipt, {"web_urls": list(urls)}))]
        self.assertEqual(untraced(), ["SRC4"])
        self.assertEqual(untraced("https://example.org/other", "https://example.com/paper"), ["SRC4"])
        # The trace often records a consulted page under a tracking query the model drops from its citation.
        self.assertEqual(untraced("https://example.org/paper/?ref=newsletter"), [])

    def test_untraced_web_source_warns_and_the_report_is_still_published(self):
        data = example()
        data["sources"][0].update(kind="web", url="https://example.org/paper")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path, dest = root / "talk.log.md", root / "case"
            path.write_text(TRANSCRIPT)
            args = judge_options(["research", "--log", str(path), "--cache", str(dest), "--language", "en"])
            receipt = {"model": "test", "effort": "low", "web_search_calls": 1,
                       "web_urls": ["https://example.org/other"], "usage": None}
            console = io.StringIO()
            with patch.object(api, "call_once", return_value=(data, receipt)), contextlib.redirect_stdout(console):
                cli.execute(args)
            self.assertRegex(console.getvalue(), r"WARNING: 1 web source\(s\) absent.*\n  SRC4 https://example\.org/paper\n")
            self.assertEqual(json.loads((dest / "report.json").read_bytes())["analysis"]["sources"], data["sources"])
            self.assertFalse((dest / ".response.json").exists())
            # The reader of the HTML sees the same warning, in the source's own table cell.
            self.assertIn('<span class="untraced">An additional check did not find this page among those AI Judge opened',
                          (dest / "report.html").read_text(encoding="utf-8"))

    def test_report_marks_only_web_sources_missing_from_a_saved_search_trace(self):
        data = example()
        data["sources"][0].update(kind="web", url="https://example.org/paper")

        def marked(*web_urls):
            judge = model.Judgment(model.make_report(data, model.snapshot("talk.log.md", TRANSCRIPT),
                                                     model.snapshot("algorithm.md", "**Version:** 2.0"), "2026-01-02",
                                                     [research_run(*web_urls)]))
            return 'class="untraced"' in render.render(judge, render.section_data(judge))
        self.assertTrue(marked("https://example.org/other"))
        self.assertTrue(marked())
        self.assertFalse(marked("https://example.org/paper?utm=x"))

    def test_a_case_must_open_with_a_research_run_and_its_search_trace(self):
        for runs in ([{"mode": "import"}], [{"mode": "revise", "web_urls": []}], [{"mode": "research"}],
                     [{"mode": "research", "web_urls": [None]}]):
            saved = report()
            saved["runs"] = cast(list[model.JudgeRun], runs)  # malformed on purpose
            with self.subTest(runs=runs), self.assertRaisesRegex(ValueError, "Invalid run history"):
                model.Judgment(saved)

    def test_stream_uses_only_final_json_and_preserves_hosted_search_receipt(self):
        data = example()
        params = api.payload("method", cast(api.RequestInput, {"web_search_available": True}), "example", "low", 4000)
        response = {"status": "completed", "model": "returned-model", "id": "rsp",
                    "reasoning": {"effort": "low"}, "usage": {"input_tokens": 20, "output_tokens": 30},
                    "output": [{"type": "message", "phase": "commentary",
                                "content": [{"type": "output_text", "text": "Looking up a source."}]},
                               {"type": "web_search_call",
                                "action": {"type": "search", "sources": [{"url": "https://example.org/paper"}]}},
                               {"type": "message", "role": "assistant",
                                "content": [{"type": "output_text", "text": json.dumps(data)}]}]}
        event = {"type": "response.completed", "response": response}
        stream = io.BytesIO(("data: " + json.dumps(event) + "\n\n").encode())
        with patch.object(api.urllib.request, "urlopen", return_value=stream) as post:
            actual, receipt = api.call_once(params, openai_api.key_auth("synthetic-key"))
        self.assertEqual(actual, data)
        self.assertEqual(receipt["web_search_calls"], 1)
        self.assertEqual(receipt["web_urls"], ["https://example.org/paper"])
        self.assertEqual(receipt["usage"], response["usage"])
        post.assert_called_once()
        sent = post.call_args.args[0]
        self.assertEqual(sent.data, openai_api.compact_json(params).encode())
        self.assertEqual((sent.full_url, sent.get_method()), (openai_api.API_URL, "POST"))
        self.assertEqual(sent.header_items(), [("Authorization", "Bearer synthetic-key"),
                                               ("Content-type", "application/json")])

    def test_cache_mismatch_and_incomplete_response_do_not_start_another_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "talk.log.md"
            path.write_text(TRANSCRIPT)
            args = judge_options(["research", "--log", str(path), "--cache", str(root / "case"),
                                  "--language", "en", "--no-search"])
            receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
            with patch.object(api, "call_once", return_value=(example(), receipt)) as post:
                cli.execute(args)
                self.assertNotIn("tools", post.call_args.args[0])
                path.write_text(TRANSCRIPT + "\nNew context.")
                with self.assertRaisesRegex(ValueError, "different judgment"):
                    cli.execute(args)
                post.assert_called_once()
        event = {"type": "response.incomplete", "response": {"status": "incomplete",
                 "incomplete_details": {"reason": "max_output_tokens"}}}
        stream = io.BytesIO(("data: " + json.dumps(event) + "\n\n").encode())
        with patch.object(api.urllib.request, "urlopen", return_value=stream) as post:
            with self.assertRaisesRegex(ValueError, "max_output_tokens"):
                api.call_once(cast(openai_api.Request, {"model": "test"}), openai_api.key_auth("synthetic-key"))
            post.assert_called_once()

    def test_malformed_http_error_body_reports_status_without_code(self):
        for body in (b"[]", b'{"error": "quota"}', b'{"detail": "Input must be a list"}'):
            with self.subTest(body=body):
                error = urllib.error.HTTPError(openai_api.API_URL, 400, "bad", email.message.Message(),
                                               io.BytesIO(body))
                with patch.object(api.urllib.request, "urlopen", side_effect=error):
                    with self.assertRaisesRegex(ValueError, r"^OpenAI HTTP 400 \(no code\)\.$"):
                        api.call_once(cast(openai_api.Request, {"model": "test"}), openai_api.key_auth("synthetic-key"))

    def test_research_accepts_a_transcript_held_by_the_caller(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = judge_options(["research", "--log", "talk.log.md", "--cache", str(root / "case"),
                                  "--html", str(root / "talk.judge.html")])
            receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
            with patch.object(api, "call_once", return_value=(example(), receipt)):
                cli.execute(args, model.snapshot("talk.log.md", TRANSCRIPT))
            self.assertFalse((root / "talk.log.md").exists())
            saved = json.loads((root / "case/report.json").read_bytes())
            self.assertEqual(saved["transcript"], model.snapshot("talk.log.md", TRANSCRIPT))
            self.assertTrue(bundle.same_case_html(root / "talk.judge.html", saved["transcript"]["sha256"]))

    def test_publication_failure_reuses_the_paid_response_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript, dest = root / "talk.log.md", root / "case"
            transcript.write_text(TRANSCRIPT)
            args = judge_options(["research", "--log", str(transcript), "--cache", str(dest),
                                  "--language", "en"])
            receipt = {"model": "test", "effort": "high", "web_search_calls": 0, "web_urls": [], "usage": None}
            checkpoint = dest / ".response.json"
            with patch.object(api, "call_once", return_value=(example(), receipt)) as post, patch.object(cli, "date") as day:
                day.today.return_value = date(2026, 1, 29)
                with patch.object(bundle, "outputs", side_effect=OSError("local render interrupted")):
                    with self.assertRaisesRegex(OSError, "local render interrupted"):
                        cli.execute(args)
                self.assertFalse((dest / "report.json").exists())
                self.assertEqual(json.loads(checkpoint.read_bytes())["analysis"], example())
                day.today.return_value = date(2026, 1, 30)
                selected = args.judge_model
                args.judge_model = (selected[0], "low")
                with self.assertRaisesRegex(ValueError, "different request"):
                    cli.execute(args)
                args.judge_model = selected
                cli.execute(args)
                post.assert_called_once()
            self.assertFalse(checkpoint.exists())
            saved = json.loads((dest / "report.json").read_bytes())
            self.assertEqual(saved["runs"][0]["model"], "test")
            self.assertEqual(saved["assessed_on"], "2026-01-29")

    def test_revision_applies_named_fields_and_refreshes_dependent_views(self):
        judge = model.Judgment(report())
        paths = api.edit_paths(judge, ["POS2.scores.CORR", "derivations", "sources", "ARG6.reply"])
        self.assertIn("ISSUE7.ruling", paths)
        self.assertIn("score_notes.CORR", paths)
        candidate = copy.deepcopy(judge.data)
        candidate["positions"][1]["scores"]["CORR"]["value"] = 3
        candidate["issues"][0]["weight"] = 1
        candidate["claims"][0]["verification_status"] = "refuted"
        candidate["source_note"] = "Edited wording."
        merged = api.apply_edits(judge, candidate, paths)
        self.assertEqual(merged["source_note"], "Edited wording.")
        self.assertEqual(merged["issues"][0]["weight"], 2)
        self.assertEqual(merged["claims"], judge.data["claims"])
        board = render.scoreboard(model.Judgment(report(merged)))
        self.assertEqual(board["axes"][0]["results"][1]["points"], 6)
        with self.assertRaisesRegex(ValueError, "locked"):
            api.edit_paths(judge, ["CLAIM3.quote"])
        candidate["claims"] = []
        with self.assertRaisesRegex(ValueError, "identifiers"):
            api.apply_edits(judge, candidate, paths)

    def test_normal_commands_research_revise_in_place_and_offline_render(self):
        parse = judge_options
        algorithm = (model.ROOT / "prompts" / "algorithm.md").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            transcript, cache, html = tmp / "talk.log.md", tmp / "case", tmp / "out" / "review.html"
            transcript.write_text(TRANSCRIPT)
            research = ["research", "--log", str(transcript), "--cache", str(cache), "--language", "en"]
            receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}

            def files():
                return {p.relative_to(cache): p.read_bytes() for p in cache.rglob("*") if p.is_file()}

            with patch.object(api, "call_once", return_value=(example(), receipt)) as call:
                self.assertEqual(cli.execute(parse(research + ["--html", str(html)])), html)
                params = call.call_args.args[0]
                self.assertTrue(params["text"]["format"]["strict"])
                self.assertEqual(params["tools"], [{"type": "web_search"}])
                self.assertEqual(params["instructions"], algorithm)
                self.assertEqual((params["model"], params["reasoning"]), ("gpt-6.3-astra", {"effort": "max"}))
                self.assertEqual(len(json.loads(params["input"])["turns"]), 3)
                cli.execute(parse(research))
                call.assert_called_once()
            before = files()
            original = before[Path("report.json")]
            restored = before[Path("report.html")]
            self.assertEqual(html.read_bytes(), restored)
            self.assertFalse((cache / ".response.json").exists())
            transcript.unlink()
            (cache / "sections" / "scores.json").unlink()
            (cache / "report.html").unlink()
            html.unlink()
            with patch.object(api, "call_once", side_effect=AssertionError("network during offline render")):
                self.assertEqual(cli.execute(parse(["render", "--cache", str(cache)])), cache / "report.html")
                self.assertEqual(before, files())
                self.assertFalse(html.exists())
                (cache / "report.html").unlink()
                cli.execute(parse(["render", "--cache", str(cache), "--html", str(html)]))
                self.assertEqual(before, files())
                self.assertEqual(html.read_bytes(), restored)
                html.write_text("unrelated file")
                with self.assertRaisesRegex(ValueError, "new HTML filename"):
                    cli.execute(parse(["render", "--cache", str(cache), "--html", str(html)]))
                with self.assertRaisesRegex(ValueError, "new HTML filename"):
                    cli.execute(parse(["revise", "--cache", str(cache), "--edit", "verdict.lead",
                                       "--instructions", "shorten", "--html", str(html)]))

            html = tmp / "revised.html"
            first = ["revise", "--cache", str(cache), "--edit", "verdict.lead", "--instructions", "shorten"]
            edited = example()
            edited["verdict"]["lead"] = "Two pairs."
            with patch.object(api, "call_once", return_value=(edited, receipt)) as call:
                cli.execute(parse(first + ["--html", str(html)]))
                params = call.call_args.args[0]
                self.assertEqual(params["instructions"], algorithm)
                self.assertNotIn("tools", params)
                self.assertEqual((params["model"], params["reasoning"]), ("gpt-6.3-astra", {"effort": "max"}))
                content = json.loads(params["input"])
                self.assertEqual(content["prior_analysis"], example())
                self.assertEqual(content["allowed_paths"], ["verdict.lead"])
                cli.execute(parse(first))
                # Repeating the research keeps the revision that followed it.
                transcript.write_text(TRANSCRIPT)
                cli.execute(parse(research))
                call.assert_called_once()
            revised = (cache / "report.json").read_bytes()
            saved = json.loads(revised)
            self.assertEqual(saved["analysis"], edited)
            self.assertEqual([run["mode"] for run in saved["runs"]], ["research", "revise"])
            self.assertEqual((cache / "report.html").read_bytes(), html.read_bytes())
            self.assertIn("Two pairs.", html.read_text())
            kept = list((cache / "revisions").iterdir())
            self.assertEqual([(p.name[:5], p.read_bytes()) for p in kept], [("0001-", original)])

            second = ["revise", "--cache", str(cache), "--edit", "verdict.lead", "--instructions", "one word"]
            shorter = copy.deepcopy(edited)
            shorter["verdict"]["lead"] = "Four."
            with patch.object(api, "call_once", return_value=(shorter, receipt)) as call:
                cli.execute(parse(second))
                self.assertEqual(json.loads(call.call_args.args[0]["input"])["prior_analysis"], edited)
                cli.execute(parse(second))
                call.assert_called_once()
            history = {p.name[:5]: p.read_bytes() for p in (cache / "revisions").iterdir()}
            self.assertEqual(history, {"0001-": original, "0002-": revised})
            self.assertEqual(json.loads((cache / "report.json").read_bytes())["analysis"], shorter)

            # A restored master starts another branch without disturbing the kept ones.
            (cache / "report.json").write_bytes(original)
            with patch.object(api, "call_once", return_value=(shorter, receipt)) as call:
                cli.execute(parse(second))
                call.assert_called_once()
            self.assertEqual(len(list((cache / "revisions").iterdir())), 2)
            self.assertEqual(json.loads((cache / "report.json").read_bytes())["analysis"], shorter)

    def test_model_selection_takes_scribes_form_and_precedence(self):
        research = ["research", "--log", "talk.log.md", "--cache", "case"]
        revise = ["revise", "--cache", "case", "--edit", "verdict", "--instructions", "shorten"]
        parse = cli.parser().parse_args
        self.assertEqual(parse(research).judge_model, ("gpt-6.3-astra", "max"))
        self.assertEqual(parse(revise).judge_model, ("gpt-6.3-astra", "max"))
        self.assertEqual(parse(research + ["--judge-model", " gpt-6.2-sol:max "]).judge_model, ("gpt-6.2-sol", "max"))
        self.assertEqual(parse(revise + ["--judge-model", "gpt-6-luna"]).judge_model, ("gpt-6-luna", "medium"))
        for options in (["--judge-model", "gpt-6.3-astra:invalid"], ["--judge-model", ":xhigh"], ["--judge-model", "none"],
                        ["--judge-model", "gpt-6.3-astra", "--effort", "high"]):
            for command in (research, revise):
                with self.subTest(options=options, command=command[0]), self.assertRaises(SystemExit), \
                        patch.object(sys, "stderr", io.StringIO()) as errors:
                    parse(command + options)
                self.assertIn("Use MODEL[:EFFORT]" if len(options) == 2 else "arguments: --effort",
                              errors.getvalue())  # ty: ignore[possibly-unresolved-reference]  # bound before the body runs
        # One configured selection replaces the built-in default of both commands; the option overrides it.
        with patch.dict(os.environ, {cli.MODEL_ENV: "gpt-6-luna:high"}):
            configured = cli.parser().parse_args
            for command in (research, revise):
                self.assertEqual(configured(command).judge_model, ("gpt-6-luna", "high"))
                self.assertEqual(configured(command + ["--judge-model", "gpt-6.2-sol:low"]).judge_model, ("gpt-6.2-sol", "low"))
        with patch.dict(os.environ, {cli.MODEL_ENV: "gpt-6-luna:invalid"}):
            broken = cli.parser().parse_args
            self.assertEqual(broken(research + ["--judge-model", "gpt-6.2-sol"]).judge_model, ("gpt-6.2-sol", "medium"))
            self.assertEqual(broken(["render", "--cache", "case"]).mode, "render")
            with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()) as errors:
                broken(research)
            self.assertIn("Use MODEL[:EFFORT]", errors.getvalue())  # ty: ignore[possibly-unresolved-reference]  # bound before the body runs

    def test_env_file_selects_the_model_below_the_process_environment_and_the_option(self):
        receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log, env_file = root / "talk.log.md", root / ".env"
            log.write_text(TRANSCRIPT)
            env_file.write_text(f"{cli.MODEL_ENV}=gpt-6-luna:high\n")
            load_env = core.load_env

            def requested(name, *options, **environment):
                command = ["judge.sh", "research", "--log", str(log), "--cache", str(root / name), "--language", "en"]
                with patch.dict(os.environ, environment), patch.object(sys, "argv", command + list(options)), \
                        patch.object(core, "load_env", lambda: load_env(env_file)), \
                        patch.object(api, "call_once", return_value=(example(), receipt)) as call, \
                        patch.object(sys, "stdout", io.StringIO()):
                    self.assertEqual(cli.main(), 0)
                params = call.call_args.args[0]
                return params["model"], params["reasoning"]["effort"]

            self.assertEqual(requested("file"), ("gpt-6-luna", "high"))
            self.assertEqual(requested("process", **{cli.MODEL_ENV: "gpt-6.2-sol:low"}), ("gpt-6.2-sol", "low"))
            self.assertEqual(requested("option", "--judge-model", "gpt-6.3-astra:max", **{cli.MODEL_ENV: "gpt-6.2-sol:low"}),
                             ("gpt-6.3-astra", "max"))

    def test_report_language_follows_the_transcript_unless_requested(self):
        russian = TRANSCRIPT.replace("Two pairs make [speaker uncertain; low-confidence speech: four].",
                                     "Две пары, как известно, это make [speaker uncertain; low-confidence speech: four].")
        russian = russian.replace("I counted five.", "Я насчитал пять.")
        self.assertEqual(model.detect_language(TRANSCRIPT), "en")
        self.assertEqual(model.detect_language(russian), "ru")
        turn = "[00:01–00:09] Alice\n"
        # Recognition wrappers and speaker labels are not speech; 51 letters in 100 decide.
        self.assertEqual(model.detect_language(turn + "д" * 51 + " " + "a" * 49 + " [unintelligible]"), "ru")
        for text in ("д" * 50 + " " + "a" * 50, "αβγ " * 9 + "да no", "12:30 — 45%"):
            with self.subTest(text=text[:8]), self.assertRaisesRegex(ValueError, "Pass --language en or --language ru"):
                model.detect_language(turn + text)
        parse = judge_options
        with self.assertRaises(SystemExit), patch.object(sys, "stderr", io.StringIO()):
            parse(["research", "--log", "talk.log.md", "--cache", "case", "--language", "de"])
        receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
        answer = example()
        answer["header"]["language"] = "ru"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            log = root / "talk.log.md"
            log.write_text(russian)
            command = ["research", "--log", str(log), "--cache", str(root / "case")]
            with patch.object(api, "call_once", return_value=(answer, receipt)) as call:
                cli.execute(parse(command))
                self.assertEqual(json.loads(call.call_args.args[0]["input"])["language"], "ru")
                # The detected language makes the same request as the explicit one.
                cli.execute(parse(command + ["--language", "ru"]))
                call.assert_called_once()
                # An explicit language overrides the transcript's, and the answer has to honor it.
                with self.assertRaisesRegex(ValueError, "differs from the request"):
                    cli.execute(parse(command[:4] + [str(root / "english"), "--language", "en"]))
                self.assertEqual(json.loads(call.call_args.args[0]["input"])["language"], "en")
            self.assertEqual(bundle.load(root / "case").data["header"]["language"], "ru")
            log.write_text("[00:01–00:09] Alice\n" + "д" * 50 + " " + "a" * 50)
            with patch.object(api, "call_once", side_effect=AssertionError("request without a language")):
                with self.assertRaisesRegex(ValueError, "Cannot tell the report language"):
                    cli.execute(parse(["research", "--log", str(log), "--cache", str(root / "mixed")]))

    def test_commands_refuse_directories_without_their_own_case(self):
        parse = judge_options
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript, foreign, absent = root / "talk.log.md", root / "notes", root / "absent"
            transcript.write_text(TRANSCRIPT)
            foreign.mkdir()
            (foreign / "keep.txt").write_text("mine")
            with patch.object(api, "call_once", side_effect=AssertionError("request for a refused directory")):
                with self.assertRaisesRegex(ValueError, "new cache directory"):
                    cli.execute(parse(["research", "--log", str(transcript), "--cache", str(foreign),
                                       "--language", "en"]))
                for command in (["render"], ["revise", "--edit", "verdict", "--instructions", "shorten"]):
                    for cache in (foreign, absent):
                        with self.subTest(command=command[0], cache=cache.name):
                            with self.assertRaisesRegex(ValueError, "Run research first"):
                                cli.execute(parse(command + ["--cache", str(cache)]))
                with self.assertRaisesRegex(ValueError, "Transcript not found"):
                    cli.execute(parse(["research", "--log", str(root / "missing.log.md"), "--cache", str(absent),
                                       "--language", "en"]))
            self.assertEqual([p.name for p in foreign.iterdir()], ["keep.txt"])
            self.assertFalse(absent.exists())

    def test_revision_sends_only_current_algorithm_even_for_archived_methods(self):
        algorithm = model.snapshot("algorithm.md", (model.ROOT / "prompts" / "algorithm.md").read_text(encoding="utf-8"))
        historical = model.snapshot("framework.md", "Historical human reference only.")
        obsolete = model.snapshot("algorithm.md", "Earlier operational instructions only.")
        for version in (1, 2):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                original = report()
                if version == 1:
                    original.pop("algorithm")
                    original.update(schema_version=1, framework=historical)
                else:
                    original.update(algorithm=obsolete, research_method=historical)
                cache = Path(tmp) / "case"
                bundle.commit(model.Judgment(original), cache)
                args = judge_options(["revise", "--cache", str(cache), "--edit", "verdict.lead",
                                      "--instructions", "shorten"])
                receipt = {"model": "test", "effort": "low", "web_search_calls": 0, "web_urls": [], "usage": None}
                with patch.object(api, "call_once", return_value=(example(), receipt)) as post:
                    cli.execute(args)
                    cli.execute(args)
                    post.assert_called_once()
                    params = post.call_args.args[0]
                    self.assertEqual(params["instructions"], algorithm["text"])
                    self.assertNotIn("tools", params)
                    self.assertNotIn(historical["text"], json.dumps(params))
                    self.assertNotIn(obsolete["text"], json.dumps(params))
                    self.assertEqual(json.loads(params["input"])["prior_analysis"], original["analysis"])
                revised = bundle.load(cache)
                self.assertEqual(revised.method, algorithm)
                self.assertEqual(revised.research_method, historical)
                self.assertEqual(revised.report["runs"][-1]["algorithm_sha256"], algorithm["sha256"])
                kept, = (cache / "revisions").iterdir()
                self.assertEqual(json.loads(kept.read_bytes()), original)

    def test_failed_validation_preserves_the_master_and_keeps_the_paid_response(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "case"
            bundle.commit(model.Judgment(report()), cache)
            old = (cache / "report.json").read_bytes()
            args = judge_options(["revise", "--cache", str(cache), "--edit", "verdict",
                                  "--instructions", "revise"])
            invalid = example()
            invalid["verdict"]["lead"] = "See CLAIM999."
            with patch.object(api, "call_once", return_value=(invalid, {"usage": None})) as post:
                for _ in range(2):
                    with self.assertRaisesRegex(ValueError, "CLAIM999"):
                        cli.execute(args)
                post.assert_called_once()
                args.instructions = "something else"
                with self.assertRaisesRegex(ValueError, "different request"):
                    cli.execute(args)
                post.assert_called_once()
            self.assertEqual(old, (cache / "report.json").read_bytes())
            self.assertFalse((cache / "revisions").exists())
            self.assertEqual(json.loads((cache / ".response.json").read_bytes())["analysis"], invalid)


class LauncherTests(unittest.TestCase):
    def test_launcher_checks_the_environment_and_keeps_the_callers_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            checkout, cwd = root / "app", root / "caller"
            (checkout / "src/judge").mkdir(parents=True)
            cwd.mkdir()
            shutil.copy2(core.APP_DIR / "judge.sh", checkout / "judge.sh")
            (checkout / "src/judge/__main__.py").write_text("import os, sys; print(os.getcwd(), *sys.argv[1:])")

            def run(**env):
                return subprocess.run(["/bin/bash", str(checkout / "judge.sh"), "render", "--cache", "case"], cwd=cwd,
                                      env={**os.environ, **env}, capture_output=True, text=True, timeout=20)

            result = run()
            self.assertEqual(result.returncode, 2)
            self.assertIn("scribe.sh --setup", result.stderr)
            # The stand-in answers the dependency probe and pip itself; anything else reaches the real interpreter.
            python = checkout / "data/.venv/bin/python3"
            python.parent.mkdir(parents=True)
            python.write_text(f"""#!/bin/bash
case " $* " in
    *" -c "*) exit "${{JUDGE_TEST_PROBE:-0}}" ;;
    *" -m pip "*) echo "PIP $*"; exit 0 ;;
esac
exec {shlex.quote(sys.executable)} "$@"
""")
            python.chmod(0o755)
            result = run()
            self.assertEqual((result.returncode, result.stdout), (0, f"{cwd} render --cache case\n"), result.stderr)
            result = run(JUDGE_TEST_PROBE="1")
            self.assertIn(f"-r {checkout}/src/judge/requirements.txt\n", result.stdout)
            self.assertTrue(result.stdout.endswith(f"{cwd} render --cache case\n"), result.stdout)


class LocaleTests(unittest.TestCase):
    def test_every_locale_has_the_english_keys_and_placeholders(self):
        def shape(value):
            """Keys in order, list lengths and the number of `{}` placeholders: what the templates rely on."""
            if isinstance(value, dict):
                return {key: shape(item) for key, item in value.items()}
            if isinstance(value, list):
                return [shape(item) for item in value]
            return value.count("{}") if isinstance(value, str) else type(value).__name__

        english = json.loads((model.ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
        for path in sorted((model.ROOT / "locales").glob("*.json")):
            with self.subTest(locale=path.stem):
                texts = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(json.dumps(shape(texts)), json.dumps(shape(english)))
