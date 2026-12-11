"""Publication of the judged rubric cases as examples for readers of the repository, and the confidence check."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import judge_rubric_cases as cases
from tests import test_judge

model = test_judge.model


def alice_wins(report):
    return cases.expect(cases.grades(report), "Alice", CORR=4)


def bob_wins(report):
    return cases.expect(cases.grades(report), "Bob", CORR=4)


TURNS = [("Alice", "Four."), ("Bob", "Five.")]
ALGORITHM = model.digest("**Version:** 2.0")


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.out = Path(tmp.name, "run"), Path(tmp.name, "examples")
        self.saved = test_judge.report()
        for name in ("01-match", "02-differs"):
            self.save(name, self.saved)

    def save(self, name, report):
        (self.root / name).mkdir(parents=True, exist_ok=True)
        (self.root / name / "report.json").write_text(json.dumps(report), encoding="utf-8")

    def judged(self):
        return [(name, TURNS, check, cases.checked(check, self.saved))
                for name, check in (("01-match", alice_wins), ("02-differs", bob_wins))]

    def test_writes_each_report_and_an_index_that_shows_the_difference(self):
        cases.publish(self.root, self.judged(), self.out, ALGORITHM)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["01-match.html", "02-differs.html", "README.md"])
        page = (self.out / "01-match.html").read_text(encoding="utf-8")
        self.assertIn("<section id=\"verdict\">", page)
        dispute = page.index('<section class="rubric-dispute"')
        self.assertLess(dispute, page.index("<header>"))
        self.assertIn("Two pairs make [speaker uncertain; low-confidence speech: four].", page[dispute:page.index("<header>")])
        index =(self.out / "README.md").read_text(encoding="utf-8")
        self.assertIn("AI Debate Judge 2.0", index)
        self.assertIn(f"`{ALGORITHM[:12]}`", index)
        self.assertIn("1 of 2 cases match", index)
        self.assertIn("| [01-match](#01-match) | ✅ match |", index)
        self.assertIn("| [02-differs](#02-differs) | ❌ differs |", index)
        self.assertIn("- Bob.CORR: got 0, want one of [4]", index)
        self.assertIn("> **Alice:** Four.", index)
        self.assertIn("| Alice | 4 | 2 | — |", index)
        self.assertIn("def bob_wins(report):", index)
        self.assertIn(f"[Open the report]({cases.PAGES}01-match.html)", index)

    def test_removes_reports_of_cases_no_longer_listed_and_replaces_the_others(self):
        self.out.mkdir()
        (self.out / "00-renamed.html").write_text("old", encoding="utf-8")
        (self.out / "01-match.html").write_text("<p>an earlier dispute</p>", encoding="utf-8")
        cases.publish(self.root, self.judged(), self.out, ALGORITHM)
        self.assertFalse((self.out / "00-renamed.html").exists())
        self.assertIn("<section id=\"verdict\">", (self.out / "01-match.html").read_text(encoding="utf-8"))

    def test_refuses_a_set_with_a_case_not_judged(self):
        judged = self.judged() + [("03-missing", TURNS, alice_wins, [])]
        with self.assertRaisesRegex(ValueError, "no judgment for 03-missing"):
            cases.publish(self.root, judged, self.out, ALGORITHM)
        self.assertFalse(self.out.exists())

    def test_refuses_judgments_of_another_algorithm(self):
        other = model.make_report(test_judge.example(), model.snapshot("talk.log.md", test_judge.TRANSCRIPT),
                                  model.snapshot("algorithm.md", "**Version:** 1.9"), "2026-01-02",
                                  [test_judge.research_run()])
        self.save("02-differs", other)
        with self.assertRaisesRegex(ValueError, "another algorithm.md than the current one: 02-differs"):
            cases.publish(self.root, self.judged(), self.out, ALGORITHM)
        self.assertFalse(self.out.exists())

    def test_publish_refuses_a_partial_selection(self):
        argv = ["judge_rubric_cases.py", "--check", str(self.root), "--publish", "--only", "01"]
        with patch.object(sys, "argv", argv), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cases.main()


class ConfidenceTests(unittest.TestCase):
    @staticmethod
    def problems(*confidences):
        scores = {f"AX{i}": {"confidence": text} for i, text in enumerate(confidences)}
        return cases.confidence_words({"analysis": {"positions": [{"id": "POS1", "scores": scores}]}})

    def test_accepts_a_level_alone_or_followed_by_its_reason(self):
        self.assertEqual(self.problems("high", "Medium.", " low ", "высокая",
                                       "high because TURN1 supplies only one instance",
                                       "high that the available record is insufficient",
                                       "Низкая: источник один", "medium because the low-quality source"), [])

    def test_rejects_text_that_does_not_open_with_a_level(self):
        self.assertEqual(self.problems("", "certain", "follows from TURN2", "The confidence is high"),
                         ["POS1.AX0: confidence is ''", "POS1.AX1: confidence is 'certain'",
                          "POS1.AX2: confidence is 'follows from TURN2'",
                          "POS1.AX3: confidence is 'The confidence is high'"])



class AgreementCheckTests(unittest.TestCase):
    """The helpers of the rubric checks on agreements, applied to a hand-written judgment."""

    def test_agreed_and_disputed_issues_are_told_apart(self):
        report = test_judge.report(test_judge.agreed_example())
        self.assertEqual([a["id"] for a in cases.agreements(report, "issue")], ["AGR3"])
        self.assertEqual(cases.graded_agreed_issues(report), [])
        self.assertEqual(cases.agreed_issues(report), ["ISSUE7: not recorded as agreed",
                                                       "POS1.CORR=4: an agreed issue is graded",
                                                       "POS1.EVID=2: an agreed issue is graded",
                                                       "POS2.CORR=0: an agreed issue is graded",
                                                       "POS2.EVID=1: an agreed issue is graded"])
        report["analysis"]["positions"][2]["scores"]["CORR"]["value"] = 4
        self.assertEqual(cases.graded_agreed_issues(report), ["POS3.CORR=4: an agreed issue is graded"])
        self.assertEqual(cases.agreed_issue_leaves_the_totals(test_judge.report(test_judge.agreed_example())),
                         ["Alice.CORR: got 4, want one of [0]", "Bob.CORR: got 0, want one of [4]"])

    def test_a_judgment_saved_before_agreements_records_none(self):
        report = test_judge.report()
        del report["analysis"]["agreements"]
        self.assertEqual(cases.agreements(report), [])
        self.assertEqual(cases.no_agreement(report), [])


if __name__ == "__main__":
    unittest.main()
